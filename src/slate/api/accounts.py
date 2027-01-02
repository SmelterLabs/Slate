"""Bootstrap, /me, accounts and tokens."""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
)
from sqlalchemy import select

from slate import dates, mailer
from slate.api import collaboration
from slate.api.auth import AdminAuth, DbSession, ReadAuth, WriteAuth
from slate.models import SYSTEM_HANDLE, Account, Token
from slate.models import Role as AccountRole
from slate.ratelimit import limiter
from slate.service import access, accounts, agent_rules, aiadd, lists
from slate.service.errors import Forbidden
from slate.settings import safe_link_schemes, settings

router = APIRouter(tags=["accounts"])
bootstrap_attempts = collaboration.Attempts()  # per client address: failed bootstrap probes

Scope = Literal["read", "write", "admin"]
Role = Literal["owner", "admin", "member", "guest"]
Level = Literal["view", "comment", "edit"]
SectionLevel = Literal["view", "comment", "edit", "partner"]


class TokenLimit(BaseModel):
    """Narrow a token below its account: only these sections/lists, at most this level."""

    model_config = ConfigDict(extra="forbid")

    section_ids: list[str] = Field(default_factory=list)
    list_ids: list[str] = Field(default_factory=list)
    level: Level | None = None


class MyAccess(BaseModel):
    """What this token reaches (service/access.py). `all: true` = every section and list."""

    all: bool
    level: Level = Field(description="The most this token can do anywhere")
    manage: bool = Field(description="Owner or admin with an unlimited token")
    general: bool = Field(description="The General chat channel")
    limited: bool = Field(default=False, description="The token narrows the account (limit)")
    sections: dict[str, SectionLevel | None] = Field(
        default_factory=dict, description="Section id -> level (null: seen through a list)"
    )
    lists: dict[str, Level] = Field(default_factory=dict)


HANDLE_PATTERN = accounts.HANDLE_RE.pattern


class AgentScope(BaseModel):
    """Narrower list/section/level/action boundaries on a personal or scoped agent."""

    model_config = ConfigDict(extra="forbid")

    section_ids: list[str] = Field(default_factory=list)
    list_ids: list[str] = Field(default_factory=list)
    level: Level | None = None
    denied_actions: list[str] = Field(
        default_factory=list,
        description="Additional action keys denied for this agent on top of workspace rules",
    )


class PersonalAgentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handle: str = Field(pattern=HANDLE_PATTERN)
    display_name: str = Field(min_length=1, max_length=100)
    wake: Literal["push", "pull", "manual"] = Field(
        default="push",
        description="How this personal agent is woken: push, pull, or manual",
    )
    scope: AgentScope | None = Field(
        default=None,
        description="Optional narrower list, section, level, and denied_actions boundaries",
    )


class EffectiveProjectOut(BaseModel):
    id: str
    name: str
    level: SectionLevel | None
    private: bool


class EffectiveListOut(BaseModel):
    id: str
    section_id: str
    name: str
    level: Level
    private: bool


class EffectiveActionOut(BaseModel):
    key: str
    label: str
    allowed: bool
    denied_by: Literal["workspace", "owner"] | None = None


class SignOffRulesOut(BaseModel):
    hold_done: bool
    completion_mode: Literal["review_required", "auto_close"]
    runtime_approvals: Literal["workspace_member_only", "not_applicable"]


class EffectiveAccessOut(BaseModel):
    """Exact effective projects/lists, allowed/denied actions, and human-sign-off rules."""

    account_id: str
    handle: str
    display_name: str
    kind: Literal["person", "agent"]
    role: Role
    owner_account_id: str | None = None
    owner_active: bool | None = None
    token_id: str | None = None
    token_label: str | None = None
    all_lists: bool
    max_level: Level | None
    general: bool
    limited: bool
    projects: list[EffectiveProjectOut]
    lists: list[EffectiveListOut]
    actions_allowed: list[str]
    actions_denied: list[str]
    actions: list[EffectiveActionOut]
    sign_off: SignOffRulesOut


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    handle: str
    display_name: str
    kind: Literal["person", "agent"]
    role: Role = "member"
    created_at: datetime
    disabled_at: datetime | None
    wake: Literal["push", "pull", "manual"] = Field(
        default="push",
        description="How an agent is woken for a task: push (a runner; Run now), pull (its own "
        "product's scheduler polls Slate; Nudge), manual (a person carries it; Copy brief)",
    )
    owner_account_id: str | None = Field(
        default=None,
        description="Owning workspace member for a BYO personal agent; null for shared accounts",
    )
    scope: dict | None = Field(
        default=None,
        validation_alias=AliasChoices("scope_json", "scope"),
        description="Optional narrower {section_ids, list_ids, level, denied_actions} boundary",
    )
    timezone: str | None = Field(
        default=None,
        description="Optional IANA timezone preference; null falls back to SLATE_TIMEZONE",
    )


class Prefs(BaseModel):
    """How the board looks for this account, on every device. Unknown keys are kept."""

    model_config = ConfigDict(extra="allow")

    theme: Literal["auto", "light", "dark"] | None = None
    style: Literal["classic", "glass"] | None = Field(
        default=None, description="How the board is drawn: classic (absent) or glass (Quiet glass)"
    )
    time_format: Literal["auto", "12h", "24h"] | None = Field(
        default=None,
        description="Clock format: auto (absent, follow browser language), 12h, or 24h",
    )
    date_order: Literal["auto", "mdy", "dmy"] | None = Field(
        default=None,
        description="Day/month order for quick-add slash dates and file-name dates: "
        "auto (absent, follow browser language in quick add and skip ambiguous file-name dates), "
        "mdy (month/day), or dmy (day/month)",
    )
    collapsed: dict[str, dict[str, StrictBool]] | None = Field(
        default=None, description="Per view key: column key -> folded (true) or open (false)"
    )
    last_view: dict[str, str] | None = Field(
        default=None,
        description="Per scope key (`everything`, `section:<id>`, `list:<id>`): the view tab "
        "last open there, shown again when you come back",
    )
    quiet_hours: dict[str, str] | None = Field(
        default=None, description="Workspace times from and to (HH:MM)"
    )
    escalate_after_minutes: int | None = Field(
        default=None,
        ge=0,
        strict=True,
        description="Default 120 minutes. Zero disables escalation.",
    )
    email_to: str | None = Field(
        default=None,
        description="Where email notifications go (one address; null removes it), once confirmed "
        "with a mailed code (`POST /email/confirmation`, `POST /email/confirm`). The server keeps "
        "the confirmed one in `email_to_confirmed`; a caller cannot set that",
    )
    email_reasons: list[str] | None = Field(
        default=None,
        description="Inbox reasons emailed when still unseen after 5 minutes (as push_reasons, "
        "); default mention and waiting",
    )
    view_drafts: dict[str, dict] | None = Field(
        default=None,
        description="Per view key: unsaved toolbar changes (layout, sort, filters...) as the "
        "settings that differ from the saved view; they stay until Save or Revert",
    )
    lead_days: StrictInt | None = Field(
        default=None,
        ge=0,
        le=365,
        description="Hide open cards with no start_at due more than N days away (default 14; "
        "0 turns the rule off)",
    )
    sweep_weekday: StrictInt | None = Field(
        default=None,
        ge=0,
        le=6,
        description="Weekly sweep day: 0 = Monday .. 6 = Sunday (default 4, Friday)",
    )


class MeOut(BaseModel):
    account: AccountOut
    scopes: list[Scope]
    token_id: str
    prefs: dict = Field(default_factory=dict, description="Board prefs; see PATCH /me/prefs")
    access: MyAccess | None = None
    ai_add: bool = Field(
        default=False, description="AI add is set up (POST /items/ai); the board shows its switch"
    )
    inbox_list_id: str | None = Field(
        default=None,
        description="Workspace default filing list when the caller can file in it, else null",
    )
    email: bool = Field(
        default=False,
        description="Email notifications are set up (SLATE_SMTP_HOST); the board shows the "
        "Email column in Notifications",
    )
    timezone: str = Field(default="UTC", description="Effective IANA timezone for this account")
    workspace_timezone: str = Field(
        default="UTC",
        description="The workspace's IANA timezone: a date with no time, and a time sent with "
        "no offset, are read in it",
    )
    default_due_time: str = Field(
        default="17:00",
        description="Workspace default HH:MM clock time for date-only due dates",
    )
    agent_start_time: str = Field(
        default="06:00",
        description="Workspace default HH:MM clock time for date-only agent starts",
    )
    link_schemes: list[str] = Field(
        default=["http", "https"],
        description="URL schemes accepted for an agent's url and thread.url (the badge's Open "
        "link); the board opens no other scheme. Set with SLATE_LINK_SCHEMES",
    )
    session_expires_at: datetime | None = Field(
        default=None,
        description="When this browser session cookie ends; null for bearer tokens",
    )
    session_exchanged: bool = Field(
        default=False,
        description="True when this browser session was exchanged from an API token",
    )
    account_email: str | None = Field(
        default=None, description="Verified/configured sign-in email address for this account"
    )
    has_password: bool = Field(
        default=False, description="Whether this account has a local password set"
    )
    allow_member_byo: bool = Field(
        default=True,
        description="Whether workspace members may register and connect their own personal agents",
    )
    system_account_id: str | None = Field(
        default=None,
        description="Account id of Slate's built-in system account (`slate`) so system events "
        "such as reminders display as Slate",
    )


class InitialShares(BaseModel):
    """Initial list shares granted atomically when creating an account."""

    model_config = ConfigDict(extra="forbid")

    list_ids: list[str] = Field(
        default_factory=list, description="List ids to share with the new account"
    )
    level: Level = Field(
        default="edit", description="Share level for each list: view, comment or edit"
    )


class AccountIn(BaseModel):
    handle: str = Field(pattern=HANDLE_PATTERN)
    display_name: str = Field(min_length=1, max_length=100)
    kind: Literal["person", "agent"]
    role: Literal["admin", "member", "guest"] = Field(
        default="member", description="guest: sees only what is shared with it"
    )
    wake: Literal["push", "pull", "manual"] = Field(
        default="push",
        description="Agents: push (a runner), pull (its own scheduler polls Slate), manual",
    )
    initial_shares: InitialShares | None = Field(
        default=None,
        description="Optional list shares granted atomically with the account; a guest agent "
        "may only receive lists from one project",
    )


class BootstrapIn(BaseModel):
    handle: str = Field(pattern=HANDLE_PATTERN)
    display_name: str = Field(min_length=1, max_length=100)
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, min_length=10, max_length=128)
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="Optional IANA timezone preference for the owner account",
    )
    seed_starter: bool = Field(
        default=True,
        description="Seed a starter section, list, and 3 onboarding cards on first setup",
    )
    setup_secret: str | None = Field(
        default=None,
        max_length=200,
        description="One-time setup secret printed to server logs on first boot (required for "
        "non-loopback requests or when SLATE_BOOTSTRAP_SECRET is configured)",
    )


class TokenIn(BaseModel):
    scopes: list[Scope] = Field(min_length=1)
    label: str | None = Field(default=None, max_length=100)
    limit: TokenLimit | None = Field(
        default=None, description="Only these sections/lists, at most this level"
    )
    expires_at: datetime | None = Field(
        default=None, description="Optional UTC expiry for API or agent tokens"
    )


class TokenCreatedOut(BaseModel):
    """Includes the plaintext `token`. This is the only response that ever does."""

    id: str
    account_id: str
    scopes: list[Scope]
    label: str | None
    created_at: datetime
    expires_at: datetime | None = None
    browser_session: bool = False
    limit: dict | None = None
    token: str


class TokenOut(BaseModel):
    """A token as listed: never the plaintext or its hash."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    account_id: str
    scopes: list[Scope]
    label: str | None
    created_at: datetime
    last_used_at: datetime | None = Field(description="Refreshed at most once a minute")
    revoked_at: datetime | None
    expires_at: datetime | None = None
    browser_session: bool = False
    user_agent: str | None = None
    limit: dict | None = Field(
        default=None,
        validation_alias=AliasChoices("limit_json", "limit"),
        description="{section_ids, list_ids, level} or null (the account's full access)",
    )

    @field_validator("scopes", mode="before")
    @classmethod
    def _split(cls, v: object) -> object:
        return v.split() if isinstance(v, str) else v


class SessionOut(BaseModel):
    """One active browser device session for the current account."""

    id: str
    label: str | None = None
    user_agent: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    current: bool = False


class RevokeSessionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keep_current: bool = Field(
        default=False,
        description="When true, revoke every other browser session and keep this device signed in",
    )


class RevokeSessionsOut(BaseModel):
    revoked: int


class AccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    disabled: StrictBool | None = Field(
        default=None, description="true stops every token of the account at once; false undoes"
    )
    wake: Literal["push", "pull", "manual"] | None = Field(
        default=None, description="Agents: how it is woken for a task (push, pull, manual)"
    )
    scope: AgentScope | None = Field(
        default=None,
        description="Agents: optional narrower {section_ids, list_ids, level, denied_actions} "
        "boundaries (null clears)",
    )
    timezone: str | None = Field(
        default=None, max_length=64, description="Optional IANA timezone preference (null clears)"
    )


class TimezoneUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="IANA timezone name (e.g. America/New_York), or null to use workspace default",
    )


class UsageDay(BaseModel):
    day: str = Field(description="Local (workspace timezone) date, YYYY-MM-DD")
    events: int
    by_source: dict[str, int] = Field(description="Events that day per source (ui, api, mcp...)")


class TypeCount(BaseModel):
    type: str
    count: int


class TokenUsage(TokenOut):
    requests: dict[str, int] = Field(
        description="Requests since the server started, by kind: read, write"
    )


class UsageOut(BaseModel):
    account_id: str
    days: list[UsageDay] = Field(description="Oldest first; days with no events included")
    events_in_window: int
    events_all_time: int
    last_event_at: datetime | None
    top_types: list[TypeCount] = Field(description="Busiest event types in the window")
    tokens: list[TokenUsage] = Field(description="Live tokens with last use and request counts")
    throttled: int = Field(description="Requests refused by the rate limit since server start")
    rate_limit: dict[str, int] = Field(
        description="Per-token limits per minute: reads, writes (0 = off)"
    )


class BootstrapOut(BaseModel):
    account: AccountOut
    token_id: str
    scopes: list[Scope]
    token: str


def _token_out(token: Token, plaintext: str) -> TokenCreatedOut:
    return TokenCreatedOut(
        id=token.id,
        account_id=token.account_id,
        scopes=token.scopes.split(),
        label=token.label,
        created_at=token.created_at,
        expires_at=token.expires_at,
        browser_session=bool(token.browser_session),
        limit=token.limit_json,
        token=plaintext,
    )


def usage_view(session, account_id: str, days: int) -> dict:
    """`accounts.usage()` plus the in-process counters (requests per token, throttled)."""
    out = accounts.usage(session, account_id, days=days)
    out["tokens"] = [
        {**TokenOut.model_validate(t).model_dump(), "requests": limiter.counts(t.id)}
        for t in out["tokens"]
    ]
    out["throttled"] = limiter.throttled.get(account_id, 0)
    on = settings.rate_limit_enabled
    out["rate_limit"] = {
        "reads": settings.rate_limit_reads_per_minute if on else 0,
        "writes": settings.rate_limit_writes_per_minute if on else 0,
    }
    return out


def _ordered(scopes: frozenset[str]) -> list[str]:
    return sorted(scopes, key=accounts.SCOPE_RANK.__getitem__)


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "testclient"})
_LOOPBACK_HOST_HEADERS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
_PROXY_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-proto",
    "x-forwarded-host",
    "x-real-ip",
    "forwarded",
)


def is_loopback_request(request: Request) -> bool:
    """True only when direct peer is loopback, no proxy headers exist, and Host is local."""
    if any(request.headers.get(h) for h in _PROXY_HEADERS):
        return False
    peer = request.client.host if request.client else ""
    if peer not in _LOOPBACK_HOSTS:
        return False
    raw_host = (request.headers.get("host") or "").strip().lower()
    if raw_host:
        if raw_host.startswith("["):
            hostname = raw_host[1:].partition("]")[0]
        else:
            hostname = raw_host.partition(":")[0]
        if hostname not in _LOOPBACK_HOST_HEADERS:
            return False
    return True


def bootstrap_requires_secret(request: Request) -> bool:
    """Require the one-time setup secret for non-loopback requests or explicit env config."""
    return bool(settings.bootstrap_secret.strip()) or not is_loopback_request(request)


@router.post("/bootstrap", status_code=status.HTTP_201_CREATED, response_model=BootstrapOut)
def bootstrap(
    body: BootstrapIn, request: Request, response: Response, session: DbSession
) -> BootstrapOut:
    """First run only (no accounts yet): create the owner account and initial admin token.

    Guarded by the one-time setup secret printed to server logs on first boot (loopback setup
    wizard without `SLATE_BOOTSTRAP_SECRET` is allowed directly). Browser requests also receive
    an HttpOnly `slate_session` cookie. Returns 410 Gone once any account exists.
    """
    key = collaboration.client_key(request)
    bootstrap_attempts.take(key, spend=False)
    supplied = (body.setup_secret or request.headers.get("x-slate-setup-secret") or "").strip()
    expected = accounts.current_bootstrap_secret()
    if supplied:
        if not expected or not hmac.compare_digest(supplied, expected):
            bootstrap_attempts.take(key, spend=True)
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="invalid setup secret")
    elif bootstrap_requires_secret(request):
        bootstrap_attempts.take(key, spend=True)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="setup_secret is required to claim this Slate server; check the server logs",
        )
    account, token, plaintext = accounts.bootstrap(
        session,
        handle=body.handle,
        display_name=body.display_name,
        email=body.email,
        password=body.password,
        timezone=body.timezone,
        seed_starter=body.seed_starter,
    )
    if request.headers.get("x-slate-client") == "browser":
        from slate.models import Source
        from slate.service.core import Actor

        _, cookie_plaintext = accounts.create_browser_session(
            session,
            Actor(account_id=account.id, source=Source.ui),
            account_id=account.id,
            label="Setup browser session",
            user_agent=request.headers.get("user-agent"),
        )
        collaboration.set_session_cookie(response, request, cookie_plaintext)
    response.headers["Cache-Control"] = "no-store"
    return BootstrapOut(
        account=AccountOut.model_validate(account),
        token_id=token.id,
        scopes=token.scopes.split(),
        token=plaintext,
    )


def my_access(session, account: Account) -> MyAccess:
    found = access.caller(session) or access.Access(account.id, account.role)
    level = access.LEVEL_NAME[found.cap]
    if found.lists is None:
        return MyAccess(
            all=True, level=level, manage=found.is_admin, general=True, limited=found.limited
        )
    return MyAccess(
        all=False,
        level=level,
        manage=False,
        general=found.general,
        limited=found.limited,
        sections={sid: access.LEVEL_NAME[lvl] for sid, lvl in (found.sections or {}).items()},
        lists={lid: access.LEVEL_NAME[lvl] for lid, lvl in found.lists.items()},
    )


def me_view(session, principal: accounts.Principal) -> MeOut:
    """One self-metadata contract for REST and local MCP."""
    token = session.get(Token, principal.token_id)
    inbox = lists.inbox_list_id(session)
    visible_inbox = inbox if (inbox and lists.can_file_inbox(session, inbox)) else None
    with access.unrestricted(session):
        system_account_id = session.scalar(
            select(Account.id).where(Account.handle == SYSTEM_HANDLE)
        )
    return MeOut(
        account=AccountOut.model_validate(principal.account),
        scopes=_ordered(principal.scopes),
        token_id=principal.token_id,
        prefs=accounts.get_prefs(principal.account),
        access=my_access(session, principal.account),
        ai_add=(
            aiadd.enabled(session, is_guest=True)
            if principal.account.role == AccountRole.guest
            else aiadd.enabled(session)
        ),
        inbox_list_id=visible_inbox,
        email=mailer.enabled(),
        link_schemes=safe_link_schemes(settings.link_schemes),
        timezone=accounts.timezone_name(principal.account),
        workspace_timezone=dates.workspace_timezone(),
        default_due_time=dates.format_hhmm(dates.default_due_time()),
        agent_start_time=dates.format_hhmm(dates.agent_start_time()),
        session_expires_at=access.visible_session_expires_at(session, token, principal.account),
        session_exchanged=principal.exchanged,
        allow_member_byo=agent_rules.allow_member_byo(session),
        system_account_id=system_account_id,
        account_email=principal.account.email,
        has_password=bool(principal.account.password_hash),
    )


@router.get("/me", response_model=MeOut)
def me(auth: ReadAuth, session: DbSession, request: Request, response: Response) -> MeOut:
    """Who this token is, its scopes, board prefs and `access`: the role's reach through this
    token (every list, or the sections/lists it can see with their level). The board hides
    what `access` rules out; the server enforces it regardless. A browser session also gets
    its cookie's lifetime renewed here (`session_expires_at` says when the session itself
    ends)."""
    out = me_view(session, auth.principal)
    cookie = request.cookies.get(collaboration.COOKIE)
    if auth.principal.browser_session and cookie and not request.headers.get("authorization"):
        collaboration.set_session_cookie(response, request, cookie)
        response.headers["Cache-Control"] = "no-store"
    return out


@router.patch("/me/prefs", response_model=dict)
def set_my_prefs(body: Prefs, auth: WriteAuth, session: DbSession) -> dict:
    """Merge into your board prefs (a key sent as null is removed) and return them all. The
    change reaches your other devices live as `account.prefs_changed`."""
    changes = body.model_dump(exclude_unset=True)
    return accounts.set_prefs(session, auth.actor, changes)


@router.get("/me/agents", response_model=list[AccountOut])
def list_my_personal_agents(auth: ReadAuth, session: DbSession) -> list[Account]:
    """List BYO personal agents owned by the current account."""
    return accounts.list_personal_agents(session, auth.account.id)


@router.post("/me/agents", status_code=status.HTTP_201_CREATED, response_model=AccountOut)
def create_my_personal_agent(body: PersonalAgentIn, auth: WriteAuth, session: DbSession) -> Account:
    """Register a member-owned BYO personal agent whose effective access is permanently capped
    by your own project/list access, the narrower `scope` you choose here, and workspace
    admin deny-list rules. Controlled by the workspace `allow_member_byo` policy toggle."""
    return accounts.create_personal_agent(
        session,
        auth.actor,
        by=auth.principal,
        handle=body.handle,
        display_name=body.display_name,
        wake=body.wake,
        scope=body.scope.model_dump(exclude_defaults=True) if body.scope else None,
    )


@router.put("/me/timezone", response_model=AccountOut)
def set_my_timezone(body: TimezoneUpdateIn, auth: WriteAuth, session: DbSession) -> Account:
    """Set or clear the signed-in account's IANA timezone preference (null uses workspace zone)."""
    return accounts.set_timezone(
        session,
        auth.actor,
        account_id=auth.account.id,
        timezone=body.timezone,
        by=auth.principal,
    )


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(_: AdminAuth, session: DbSession) -> list[Account]:
    return accounts.list_accounts(session)


@router.post("/accounts", status_code=status.HTTP_201_CREATED, response_model=AccountOut)
def create_account(
    body: AccountIn,
    auth: AdminAuth,
    session: DbSession,
) -> Account:
    """Create a person or agent, optionally granting `initial_shares` in the same transaction.
    `role` defaults to member; a guest sees only what is shared with it (and a guest agent
    works in one project only); only the owner creates admins."""
    return accounts.create_account(
        session,
        auth.actor,
        handle=body.handle,
        display_name=body.display_name,
        kind=body.kind,
        role=body.role,
        wake=body.wake,
        initial_shares=body.initial_shares.model_dump() if body.initial_shares else None,
    )


@router.patch("/accounts/{account_id}", response_model=AccountOut)
def update_account(
    account_id: str, body: AccountPatch, auth: WriteAuth, session: DbSession
) -> Account:
    """Rename an account, disable/enable it, set an agent's `wake` mode, or narrow an agent's
    `scope` (admin, or the owning member of a personal agent). `disabled: true` stops every
    token of the account at once; `disabled: false` re-enables it. You cannot disable yourself.
    The `slate` account is Slate's own and cannot be changed: 422."""
    raw = body.model_dump(exclude_unset=True)
    if "scope" in raw and body.scope is not None:
        raw["scope"] = body.scope.model_dump(exclude_defaults=True)
    return accounts.update_account(
        session,
        auth.actor,
        account_id=account_id,
        by=auth.principal,
        **raw,
    )


def _limited_to_itself(session, auth, account_id: str, may: str) -> bool:
    """Whether the caller is a limited credential, refused when it asks about another account:
    what an account reaches and does goes past the few places such a credential was given."""
    caller = access.caller(session)
    if caller is None or not caller.limited or auth.principal.is_admin:
        return False
    if caller.account_id != account_id:
        raise Forbidden(f"a limited credential can {may}")
    return True


@router.get("/accounts/{account_id}/effective-access", response_model=EffectiveAccessOut)
def effective_access_preview(
    account_id: str,
    auth: ReadAuth,
    session: DbSession,
    token_id: str | None = None,
) -> dict:
    """Preview the exact effective access for an account or specific credential: reachable
    projects and lists with levels, actions allowed and denied (workspace + owner guardrails),
    and active human-sign-off rules. Allowed to an admin, the owning member of a personal
    agent, or the account itself (a limited token previews only its own credential)."""
    accounts.require_self_owner_or_admin(session, auth.principal, account_id)
    if _limited_to_itself(session, auth, account_id, "preview only its own access"):
        if token_id is not None and token_id != auth.principal.token_id:
            raise Forbidden("a limited credential can preview only its own access")
        token_id = auth.principal.token_id
    return access.effective_preview(session, account_id, token_id=token_id)


@router.get("/accounts/{account_id}/tokens", response_model=list[TokenOut])
def list_tokens(
    account_id: str, auth: ReadAuth, session: DbSession, include_revoked: bool = False
) -> list[Token]:
    """An account's tokens, newest first, with `last_used_at` (never the secret). Admins,
    the owning member of a personal agent, or the account itself can list them."""
    accounts.require_self_owner_or_admin(session, auth.principal, account_id)
    return accounts.list_tokens(session, account_id, include_revoked=include_revoked)


@router.get("/accounts/{account_id}/usage", response_model=UsageOut)
def account_usage(
    account_id: str,
    auth: ReadAuth,
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> dict:
    """What an account has been doing: events per day by source (`ui`, `api`, `mcp`,
    `system`), its busiest event types, and each live token's last use and request counts.
    Request counts and `throttled` are since the server last started. Admins, the owning
    member of a personal agent, or the account itself (a limited token reads only its own)."""
    accounts.require_self_owner_or_admin(session, auth.principal, account_id)
    _limited_to_itself(session, auth, account_id, "read only its own usage")
    return usage_view(session, account_id, days)


@router.post(
    "/accounts/{account_id}/tokens",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenCreatedOut,
)
def create_token(
    account_id: str,
    body: TokenIn,
    auth: WriteAuth,
    session: DbSession,
) -> TokenCreatedOut:
    """Issue a token for an account (admin, or the owning member of a personal agent). The
    plaintext is in this response and nowhere else. `limit` narrows it to some sections/lists
    and a level (an agent that may only touch one list); a token never reaches further than
    its account's role, owner ceiling, and shares."""
    token, plaintext = accounts.create_token(
        session,
        auth.actor,
        account_id=account_id,
        scopes=list(body.scopes),
        label=body.label,
        limit=body.limit.model_dump(exclude_defaults=True) if body.limit else None,
        expires_at=body.expires_at,
        by=auth.principal,
    )
    return _token_out(token, plaintext)


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: str,
    auth: ReadAuth,
    session: DbSession,
) -> Response:
    """Revoke a token. Admins can revoke any token; any account can revoke its own."""
    accounts.revoke_token(session, auth.actor, token_id=token_id, by=auth.principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", response_model=list[SessionOut])
def list_my_sessions(auth: ReadAuth, session: DbSession) -> list[SessionOut]:
    """List active browser device sessions for the current account (none to a limited token,
    which sees only itself)."""
    caller = session.get(Token, auth.principal.token_id)
    if accounts.token_is_limited(caller, auth.account) or (caller and caller.oauth_client):
        return []
    rows = accounts.list_sessions(session, auth.account.id)
    return [
        SessionOut(
            id=t.id,
            label=t.label,
            user_agent=t.user_agent,
            created_at=t.created_at,
            last_used_at=t.last_used_at,
            expires_at=access.visible_session_expires_at(session, t, auth.account),
            current=t.id == auth.principal.token_id,
        )
        for t in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_session(session_id: str, auth: ReadAuth, session: DbSession) -> Response:
    """Revoke one browser device session (self or admin)."""
    accounts.revoke_token(session, auth.actor, token_id=session_id, by=auth.principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if session_id == auth.principal.token_id:
        response.delete_cookie(
            collaboration.COOKIE, path="/api/v1", httponly=True, samesite="strict"
        )
    return response


@router.post("/sessions/revoke-all", response_model=RevokeSessionsOut)
def revoke_all_my_sessions(
    auth: ReadAuth,
    session: DbSession,
    response: Response,
    body: RevokeSessionsIn | None = None,
) -> RevokeSessionsOut:
    """Sign out everywhere: revoke all active browser sessions for the current account."""
    keep_current = bool(body and body.keep_current)
    revoked = accounts.revoke_all_sessions(
        session,
        auth.actor,
        account_id=auth.account.id,
        by=auth.principal,
        keep_token_id=auth.principal.token_id if keep_current else None,
    )
    if not keep_current:
        response.delete_cookie(
            collaboration.COOKIE, path="/api/v1", httponly=True, samesite="strict"
        )
    return RevokeSessionsOut(revoked=revoked)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def erase_my_account(auth: WriteAuth, session: DbSession) -> Response:
    """Self-service account erasure: anonymize this account, revoke all sessions/tokens, and
    remove personal subscriptions and shares. The workspace owner must transfer ownership first."""
    accounts.delete_account(session, auth.actor, account_id=auth.account.id, by=auth.principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(collaboration.COOKIE, path="/api/v1", httponly=True, samesite="strict")
    return response


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(account_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Erase and anonymize an account (self-service or admin). The owner cannot be erased."""
    accounts.delete_account(session, auth.actor, account_id=account_id, by=auth.principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if account_id == auth.account.id:
        response.delete_cookie(
            collaboration.COOKIE, path="/api/v1", httponly=True, samesite="strict"
        )
    return response
