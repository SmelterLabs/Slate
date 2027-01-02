"""Accounts and bearer tokens.

Token format: `slate_<token id>_<secret>`. The token id is a normal 12-char base62 id (no `_`),
so the plaintext splits unambiguously. Only `sha256(plaintext)` is stored; the plaintext is
returned once, by `create_token()` or `bootstrap()`, and never again.

Scopes are ranked: `admin` includes `write`, which includes `read`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from slate import dates
from slate.dates import validate_timezone, zone_for
from slate.ids import new_id
from slate.models import SYSTEM_HANDLE, Account, AccountKind, Event, Role, Source, Token, utcnow
from slate.service.core import Actor, apply_change, one_change, stamp_used
from slate.service.errors import Conflict, Forbidden, Gone, Invalid, NotFound

SCOPE_RANK = {"read": 1, "write": 2, "admin": 3}
HANDLE_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
TOKEN_RE = re.compile(r"^slate_([0-9A-Za-z]{12})_([A-Za-z0-9_-]{20,})$")
THEMES = ("auto", "light", "dark")
# How the board is drawn: Classic, or Quiet glass. Absent is Classic.
STYLES = ("classic", "glass")
# Clock display: follow the browser's language (auto/absent), 12-hour, or 24-hour.
TIME_FORMATS = ("auto", "12h", "24h")
# Day/month order for quick add and file-name dates: follow browser (auto/absent), MM/DD, or DD/MM.
DATE_ORDERS = ("auto", "mdy", "dmy")
# Inbox reasons a person can choose to get as phone/desktop notifications (service/push.py).
PUSH_REASONS = (
    "mention",
    "reply",
    "chat",
    "assigned",
    "waiting",
    "unblocked",
    "nudge",
    "due",
    "reminder",
    "digest",
    "health",
    "access",
    "failed",
    "stalled",
    "closed",
    "comment",
    "status",
    "update",
    "archived",
    "moved",
    "watching",
)
# Email uses the same reason vocabulary and applies its level floor at delivery.
EMAIL_REASONS = PUSH_REASONS
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
# What auto-watch can follow (service/watchers.py; kept here so prefs need no import cycle).
AUTO_WATCH = ("created", "assigned", "commented")
# Room for the remembered views (last tab and unsaved toolbar changes per scope) besides the rest.
PREFS_MAX_BYTES = 32_768
# last_used_at is bookkeeping; refresh it at most this often to avoid a write per request.
LAST_USED_RESOLUTION = timedelta(seconds=60)


@dataclass(frozen=True)
class Principal:
    """An authenticated caller: the account, the token's scopes, and the token id."""

    account: Account
    scopes: frozenset[str]
    token_id: str
    browser_session: bool = False
    limited: bool = False
    oauth_client: str | None = None
    exchanged: bool = False

    def has(self, scope: str) -> bool:
        return has_scope(self.scopes, scope)

    @property
    def is_admin(self) -> bool:
        """`access.grants_admin`: `_lookup` already drops `admin` from a limited token."""
        from slate.service.access import grants_admin

        return grants_admin(self.account.role, self.scopes)


def has_scope(held: frozenset[str] | set[str], required: str) -> bool:
    return max((SCOPE_RANK[s] for s in held), default=0) >= SCOPE_RANK[required]


def hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def _normalize_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> str:
    unknown = set(scopes) - SCOPE_RANK.keys()
    if unknown or not scopes:
        raise Invalid(f"scopes must be a non-empty subset of {sorted(SCOPE_RANK)}")
    return " ".join(sorted(set(scopes), key=SCOPE_RANK.__getitem__))


def _validate_account(handle: str, display_name: str, kind: str) -> AccountKind:
    if not HANDLE_RE.match(handle):
        raise Invalid("handle must be 2-32 chars: lowercase letter, then a-z 0-9 _ -")
    if handle == SYSTEM_HANDLE:
        raise Invalid(f"`{SYSTEM_HANDLE}` is Slate's own account; choose another handle")
    if not display_name.strip():
        raise Invalid("display_name is required")
    try:
        return AccountKind(kind)
    except ValueError:
        raise Invalid("kind must be 'person' or 'agent'") from None


# --- Reads ---------------------------------------------------------------------------------


def list_accounts(session: Session) -> list[Account]:
    return list(session.scalars(select(Account).order_by(Account.handle)))


def get_account(session: Session, account_id: str) -> Account:
    account = session.get(Account, account_id)
    if account is None:
        raise NotFound(f"account {account_id} not found")
    return account


def list_tokens(session: Session, account_id: str, *, include_revoked: bool = False) -> list[Token]:
    """An account's tokens, newest first. Never the hash: callers show `id`, `label`, `scopes`,
    `created_at`, `last_used_at`, `revoked_at`."""
    get_account(session, account_id)
    q = select(Token).where(Token.account_id == account_id)
    caller_id = session.info.get("slate_authenticated_token_id")
    caller = session.get(Token, caller_id) if caller_id else None
    if caller is not None and caller.limit_json:
        q = q.where(Token.id == caller.id)
    if not include_revoked:
        q = q.where(Token.revoked_at.is_(None))
    return list(session.scalars(q.order_by(Token.created_at.desc(), Token.id.desc())))


def is_owner_of(by: Principal, account: Account) -> bool:
    """True when `by` is the enabled workspace person (member/admin/owner) who owns `account`."""
    return (
        account.owner_account_id is not None
        and account.owner_account_id == by.account.id
        and by.account.kind == AccountKind.person
        and by.account.role != Role.guest
    )


def is_default_guest_browser(token: Token, account: Account | None) -> bool:
    """True only for a guest person's default unpinned browser session (`{"level": "edit"}`),
    never for an exchanged API token session."""
    return bool(
        token.browser_session
        and account is not None
        and account.kind == AccountKind.person
        and account.role == Role.guest
        and token.limit_json == {"level": "edit"}
        and not token.oauth_client
        and not token.source_token_id
    )


def token_is_limited(token: Token | None, account: Account | None = None) -> bool:
    """True when `token` carries a narrowing `limit_json` (anything other than a guest person's
    default `{"level": "edit"}` browser session)."""
    return bool(
        token is not None and token.limit_json and not is_default_guest_browser(token, account)
    )


def require_account_power(session: Session, what: str, *, token_id: str | None = None) -> None:
    """Refuse a credential that was handed to a tool when it would change what belongs to the
    whole account behind it: how its person signs in, where its notifications go, its other
    credentials. Those outlive the credential and reach past its limit, so a token limited to
    some lists, or issued to an OAuth client, never touches them — even if exchanged into a
    browser cookie session. `token_id` defaults to the session's caller; no caller is Slate's own
    work."""
    token_id = token_id or session.info.get("slate_authenticated_token_id")
    token = session.get(Token, token_id) if token_id else None
    if token is None:
        return
    if token.oauth_client:
        raise Forbidden(f"a connected assistant cannot {what}; do it in Slate yourself")
    account = session.get(Account, token.account_id)
    if token_is_limited(token, account):
        raise Forbidden(f"a token limited to some lists or a level cannot {what}")


def ends_at(session: Session, by: Principal) -> datetime | None:
    """When the caller's own credential ends: its own expiry for non-session tokens, or the source
    token's expiry (bounded by this session's expiry) for an exchanged browser session whose source
    token expires. Direct browser sessions return None."""
    token = session.get(Token, by.token_id)
    if token is None:
        return None
    if not token.browser_session:
        return token.expires_at
    if token.source_token_id:
        source = session.get(Token, token.source_token_id)
        if source is None:
            return token.expires_at
        if source.expires_at is not None:
            if token.expires_at is not None:
                return min(token.expires_at, source.expires_at)
            return source.expires_at
    return None


def _has_unrestricted_write_token(session: Session, by: Principal) -> bool:
    token = session.get(Token, by.token_id, populate_existing=True)
    return bool(
        token is not None
        and token.account_id == by.account.id
        and token.revoked_at is None
        and (token.expires_at is None or token.expires_at > utcnow())
        and not token.limit_json
        and not token.oauth_client
        and has_scope(by.scopes, "write")
    )


def require_self_or_admin(by: Principal, account_id: str) -> None:
    if not by.is_admin and by.account.id != account_id:
        raise Forbidden("only an admin or the account itself can see this")


def require_self_owner_or_admin(session: Session, by: Principal, account_id: str) -> Account:
    """Allow an admin, the account itself, or the owning member of a personal agent."""
    account = get_account(session, account_id)
    if by.is_admin or by.account.id == account.id or is_owner_of(by, account):
        return account
    raise Forbidden("only an admin, the owning member or the account itself can see this")


def list_personal_agents(session: Session, owner_account_id: str) -> list[Account]:
    return list(
        session.scalars(
            select(Account)
            .where(
                Account.owner_account_id == owner_account_id,
                Account.kind == AccountKind.agent,
            )
            .order_by(Account.handle)
        )
    )


def usage(
    session: Session, account_id: str, *, days: int = 14, now: datetime | None = None
) -> dict[str, Any]:
    """What an account has been doing: events per workspace-local day (oldest first, zero days
    included) split by source, the busiest event types, totals, and its live tokens with
    `last_used_at`. Request counts and rate-limit refusals are in-process counters the router
    adds (`slate.ratelimit`)."""
    account = get_account(session, account_id)
    now = now or utcnow()
    today = now.astimezone(dates.workspace_zone()).date()
    first = today - timedelta(days=days - 1)
    start = datetime.combine(first, time.min, tzinfo=dates.workspace_zone()).astimezone(UTC)
    by_day: dict[str, dict[str, int]] = {
        (first + timedelta(days=i)).isoformat(): {} for i in range(days)
    }
    types: dict[str, int] = {}
    rows = session.execute(
        select(Event.at, Event.source, Event.type).where(
            Event.actor_id == account.id, Event.at >= start
        )
    )
    total = 0
    for at, source, type_ in rows:
        day = at.astimezone(dates.workspace_zone()).date().isoformat()
        src = source.value if hasattr(source, "value") else str(source)
        bucket = by_day.setdefault(day, {})
        bucket[src] = bucket.get(src, 0) + 1
        types[type_] = types.get(type_, 0) + 1
        total += 1
    all_time = (
        session.scalar(select(func.count()).select_from(Event).where(Event.actor_id == account.id))
        or 0
    )
    last_event = session.scalar(select(func.max(Event.at)).where(Event.actor_id == account.id))
    return {
        "account_id": account.id,
        "days": [{"day": d, "events": sum(v.values()), "by_source": v} for d, v in by_day.items()],
        "events_in_window": total,
        "events_all_time": all_time,
        "last_event_at": last_event,
        "top_types": [
            {"type": t, "count": c}
            for t, c in sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ],
        "tokens": list_tokens(session, account.id),
    }


def account_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Account)) or 0


def _bootstrapped(session: Session) -> bool:
    """Someone besides Slate's own account exists (which a scheduler alarm can create first)."""
    return (
        session.scalar(select(Account.id).where(Account.handle != SYSTEM_HANDLE).limit(1))
        is not None
    )


def resolve_token(session: Session, plaintext: str, *, touch: bool = True) -> Principal | None:
    """Bearer token -> Principal, or None if malformed, unknown, revoked or disabled.

    Updates `last_used_at` (bookkeeping, no event; see `core.BOOKKEEPING`) at most once a
    minute. `touch=False` only reads; the caller then calls `touch_token()` when
    `needs_touch()` says so (the async REST auth does that write off the event loop).
    """
    principal = _lookup(session, plaintext)
    if principal is not None and touch and needs_touch(session, principal.token_id):
        touch_token(session, principal.token_id)
    return principal


def authenticate(
    session: Session, plaintext: str, *, cookie: bool = False, touch: bool = True
) -> Principal | None:
    """The one token check every door uses (REST, the live stream, MCP): `resolve_token`, and
    a credential read from the browser cookie must be a browser session, not a pasted API
    token. The caller then checks the scope it needs and binds the caller's access."""
    principal = resolve_token(session, (plaintext or "").strip(), touch=touch)
    if principal is not None and cookie:
        token = session.get(Token, principal.token_id)
        if token is None or not token.browser_session:
            return None
    return principal


def needs_touch(session: Session, token_id: str) -> bool:
    token = session.get(Token, token_id)
    return token is not None and (
        token.last_used_at is None or utcnow() - token.last_used_at >= LAST_USED_RESOLUTION
    )


def touch_token(session: Session, token_id: str) -> None:
    """Stamp `last_used_at` now, or soon if something is writing (`core.stamp_used`)."""
    token = session.get(Token, token_id)
    if token is not None:
        stamp_used(session, token, utcnow())


def _principal_for_token(session: Session, token: Token | None) -> Principal | None:
    from slate.service import access

    if token is None or token.revoked_at is not None:
        return None
    account = session.get(Account, token.account_id)
    if account is None or account.disabled_at is not None:
        return None
    if access.is_token_expired(session, token, account):
        return None
    if token.source_token_id:
        source = session.get(Token, token.source_token_id)
        if (
            source is None
            or source.revoked_at is not None
            or access.is_token_expired(session, source, account)
        ):
            return None
    if account.owner_account_id is not None:
        owner = session.get(Account, account.owner_account_id)
        if owner is None or owner.disabled_at is not None:
            return None
    scopes = set(token.scopes.split())
    if (
        account.role not in (Role.owner, Role.admin)
        or token.limit_json
        or token.oauth_client
        or account.owner_account_id is not None
        or access.scope_narrows(account)
    ):
        # The token's scope never outranks the account's role: admin needs an admin role,
        # a list-limited or OAuth token is never an admin token, and neither an agent confined to
        # some lists nor a member-owned personal agent holds workspace admin scope.
        scopes.discard("admin")
        if not scopes:
            scopes = {"write"}
    return Principal(
        account=account,
        scopes=frozenset(scopes),
        token_id=token.id,
        browser_session=bool(token.browser_session),
        limited=token_is_limited(token, account),
        oauth_client=token.oauth_client,
        exchanged=bool(token.source_token_id),
    )


def principal_for_token_id(session: Session, token_id: str) -> Principal | None:
    """Re-validate an existing token row by id (e.g. a server-bound OAuth consent session)."""
    if not token_id:
        return None
    return _principal_for_token(session, session.get(Token, token_id))


def _lookup(session: Session, plaintext: str) -> Principal | None:
    match = TOKEN_RE.match(plaintext or "")
    if not match:
        return None
    token = session.get(Token, match.group(1))
    if token is None or token.revoked_at is not None:
        return None
    if not hmac.compare_digest(token.token_hash, hash_token(plaintext)):
        return None
    return _principal_for_token(session, token)


# --- Writes --------------------------------------------------------------------------------


WAKE_MODES = ("push", "pull", "manual")


def _wake(value: str) -> str:
    if value not in WAKE_MODES:
        raise Invalid("wake must be push, pull or manual")
    return value


@one_change
def create_account(
    session: Session,
    actor: Actor,
    *,
    handle: str,
    display_name: str,
    kind: str,
    role: str = "member",
    wake: str = "push",
    initial_shares: dict[str, Any] | None = None,
) -> Account:
    """Create an account, optionally granting initial list shares in the same transaction.
    `role` is member by default; `guest` sees only what is shared with it
    (service/permissions.py). Only the owner creates admins; nobody creates a second owner."""
    account_kind = _validate_account(handle, display_name, kind)
    try:
        account_role = Role(role)
    except ValueError:
        raise Invalid("role must be admin, member or guest") from None
    if account_role == Role.owner:
        raise Invalid("there is one owner; hand ownership over from the Members page instead")
    if account_role == Role.admin:
        creator = session.get(Account, actor.account_id)
        if creator is None or creator.role != Role.owner:
            raise Forbidden("only the owner can create admins")
    account_wake = _wake(wake)
    if session.scalar(select(Account.id).where(Account.handle == handle)):
        raise Conflict(f"handle '{handle}' is taken")
    share_list_ids: list[str] = []
    share_level = None
    if initial_shares is not None:
        from slate.models import Share
        from slate.service import permissions

        unknown = set(initial_shares) - {"list_ids", "level"}
        if unknown:
            raise Invalid(f"unknown initial_shares keys: {sorted(unknown)}")
        raw_ids = initial_shares.get("list_ids") or []
        if not isinstance(raw_ids, list) or not all(isinstance(i, str) for i in raw_ids):
            raise Invalid("initial_shares.list_ids must be a list of list ids")
        share_list_ids, share_level = permissions._validate_initial_list_shares(
            session,
            display_name=display_name,
            kind=account_kind,
            role=account_role,
            list_ids=raw_ids,
            level=initial_shares.get("level") or "edit",
        )
    with apply_change(session, actor) as cx:
        account = cx.create(
            Account(
                handle=handle,
                display_name=display_name.strip(),
                kind=account_kind,
                role=account_role,
                wake=account_wake,
            ),
            "account.created",
        )
        for list_id in share_list_ids:
            cx.create(
                Share(
                    account_id=account.id,
                    scope_kind="list",
                    scope_id=list_id,
                    level=share_level,
                    created_by=actor.account_id,
                ),
                "share.granted",
            )
        return account


def _normalize_agent_scope(session: Session, scope: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate optional account-level boundaries `{section_ids?, list_ids?, level?,
    denied_actions?}`; None or empty = no extra narrowing beyond the owner and workspace rules."""
    if not scope:
        return None
    from slate.models import List, Section
    from slate.service import agent_rules

    unknown = set(scope) - {"section_ids", "list_ids", "level", "denied_actions"}
    if unknown:
        raise Invalid(f"unknown agent scope keys: {sorted(unknown)}")
    out: dict[str, Any] = {}
    for key, model in (("section_ids", Section), ("list_ids", List)):
        ids = scope.get(key) or []
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise Invalid(f"{key} must be a list of ids")
        for i in ids:
            if session.get(model, i) is None:
                raise Invalid(f"{key}: {i} not found")
        if ids:
            out[key] = sorted(set(ids))
    level = scope.get("level")
    if level is not None:
        if level not in ("view", "comment", "edit"):
            raise Invalid("level must be view, comment or edit")
        out["level"] = level
    denied_actions = scope.get("denied_actions") or []
    if not isinstance(denied_actions, list) or not all(isinstance(k, str) for k in denied_actions):
        raise Invalid("denied_actions must be a list of action keys")
    bad_actions = sorted(set(denied_actions) - set(agent_rules.ACTIONS))
    if bad_actions:
        known = ", ".join(agent_rules.ACTIONS)
        raise Invalid(f"unknown denied_actions: {', '.join(bad_actions)}; known: {known}")
    if denied_actions:
        out["denied_actions"] = [k for k in agent_rules.ACTIONS if k in set(denied_actions)]
    return out or None


MAX_PERSONAL_AGENTS = 20


@one_change
def create_personal_agent(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    handle: str,
    display_name: str,
    wake: str = "push",
    scope: dict[str, Any] | None = None,
) -> Account:
    """Register a member-owned BYO personal agent whose effective access is permanently capped
    by the owning member's access, the narrower `scope` chosen here, and workspace agent rules."""
    from slate.service import agent_rules

    if by.account.kind != AccountKind.person or by.account.role == Role.guest:
        raise Forbidden("only a workspace member, admin or owner can register a personal agent")
    if not _has_unrestricted_write_token(session, by):
        raise Forbidden("registering a personal agent requires an unrestricted write credential")
    if not by.is_admin and not agent_rules.allow_member_byo(session):
        raise Forbidden("workspace policy does not allow members to register personal agents")
    _validate_account(handle, display_name, "agent")
    account_wake = _wake(wake)
    if session.scalar(select(Account.id).where(Account.handle == handle)):
        raise Conflict(f"handle '{handle}' is taken")
    mine = list_personal_agents(session, by.account.id)
    if sum(a.disabled_at is None for a in mine) >= MAX_PERSONAL_AGENTS:
        raise Invalid(f"one person keeps at most {MAX_PERSONAL_AGENTS} personal agents")
    scope_json = _normalize_agent_scope(session, scope)
    with apply_change(session, actor) as cx:
        return cx.create(
            Account(
                handle=handle,
                display_name=display_name.strip(),
                kind=AccountKind.agent,
                role=Role.member,
                wake=account_wake,
                owner_account_id=by.account.id,
                scope_json=scope_json,
            ),
            "account.created",
        )


def _normalize_limit(session: Session, limit: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate a token limit `{section_ids?, list_ids?, level?}`; None or empty = no limit."""
    if not limit:
        return None
    from slate.models import List, Section

    unknown = set(limit) - {"section_ids", "list_ids", "level"}
    if unknown:
        raise Invalid(f"unknown token limit keys: {sorted(unknown)}")
    out: dict[str, Any] = {}
    for key, model in (("section_ids", Section), ("list_ids", List)):
        ids = limit.get(key) or []
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise Invalid(f"{key} must be a list of ids")
        for i in ids:
            if session.get(model, i) is None:
                raise Invalid(f"{key}: {i} not found")
        if ids:
            out[key] = sorted(set(ids))
    level = limit.get("level")
    if level is not None:
        if level not in ("view", "comment", "edit"):
            raise Invalid("level must be view, comment or edit")
        out["level"] = level
    return out or None


def create_token(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    scopes: list[str],
    label: str | None = None,
    limit: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
    browser_session: bool = False,
    user_agent: str | None = None,
    oauth_client: str | None = None,
    source_token_id: str | None = None,
    by: Principal | None = None,
) -> tuple[Token, str]:
    """Issue a token. Returns (token row, plaintext); the plaintext is not recoverable later.

    `limit` narrows the token below its account's access (service/access.py):
    `{"list_ids": [...], "section_ids": [...], "level": "view|comment|edit"}`. A limited token
    is never an admin token. `expires_at` sets an optional UTC expiry. `by` is the caller: only
    the owner mints tokens for the owner account (an admin holding an owner token would be the
    owner), and a token made with an expiring token ends no later than that one. `oauth_client`
    is the client a remote assistant's token is issued to."""
    scope_str = _normalize_scopes(scopes)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        else:
            expires_at = expires_at.astimezone(UTC)
        if expires_at <= utcnow():
            raise Invalid("expires_at must be in the future")
    account = get_account(session, account_id)
    if account.handle == SYSTEM_HANDLE:
        raise Invalid("`slate` is Slate's own account: it takes no tokens")
    if by is not None:
        require_account_power(session, "issue tokens", token_id=by.token_id)
        ends = ends_at(session, by)
        if ends is not None and (expires_at is None or expires_at > ends):
            expires_at = ends
        if not by.is_admin:
            from slate.service import agent_rules

            if not (is_owner_of(by, account) and _has_unrestricted_write_token(session, by)):
                raise Forbidden("only an admin or the agent's owning member can issue tokens")
            if not agent_rules.allow_member_byo(session):
                raise Forbidden(
                    "workspace policy does not allow members to issue tokens for personal agents"
                )
        _require_outranks(by, account, "issue tokens for")
        if (
            account.kind == AccountKind.person
            and account.id != by.account.id
            and by.account.role != Role.owner
            and session.scalar(select(Token.id).where(Token.account_id == account.id).limit(1))
        ):
            # A token for another person lets its holder act as that person. An admin hands a
            # newly invited person their first sign-in token (Invite); any later one is the
            # owner's to issue (agents' tokens stay the admins' job).
            raise Forbidden(
                "only the workspace owner can issue another token for a person who already has one"
            )
    if account.disabled_at is not None:
        raise Invalid("account is disabled")
    limit_json = _normalize_limit(session, limit)
    if "admin" in scope_str.split() and (
        limit_json
        or account.role not in (Role.owner, Role.admin)
        or account.owner_account_id is not None
    ):
        # Kept for old callers: an admin scope on a member or personal agent works as write.
        scope_str = _normalize_scopes([s for s in scope_str.split() if s != "admin"] or ["write"])
    token_id = new_id()
    plaintext = f"slate_{token_id}_{secrets.token_urlsafe(32)}"
    ua = (user_agent or "").strip()[:200] or None
    token = Token(
        id=token_id,
        account_id=account.id,
        token_hash=hash_token(plaintext),
        scopes=scope_str,
        label=label,
        limit_json=limit_json,
        expires_at=expires_at,
        browser_session=browser_session,
        user_agent=ua,
        oauth_client=oauth_client,
        source_token_id=source_token_id,
    )
    with apply_change(session, actor) as cx:
        cx.create(token, "session.created" if browser_session else "token.created")
    return token, plaintext


_DEFAULT_LIMIT = object()


def create_browser_session(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    label: str | None = None,
    days: int = 30,
    expires_at: datetime | None = None,
    scopes: list[str] | None = None,
    limit: dict[str, Any] | None | object = _DEFAULT_LIMIT,
    user_agent: str | None = None,
    source_token_id: str | None = None,
) -> tuple[Token, str]:
    """Mint an HttpOnly browser-session token for a human account whose power matches its role."""
    account = get_account(session, account_id)
    if account.kind != AccountKind.person:
        raise Invalid("browser sessions are only for person accounts")
    if account.disabled_at is not None:
        raise Invalid("account is disabled")
    if account.role in (Role.owner, Role.admin):
        default_scopes = ["read", "write", "admin"]
        default_limit: dict[str, Any] | None = None
    elif account.role == Role.member:
        default_scopes = ["read", "write"]
        default_limit = None
    else:
        default_scopes = ["read", "write"]
        default_limit = {"level": "edit"}
    chosen_scopes = list(scopes) if scopes is not None else default_scopes
    chosen_limit = default_limit if limit is _DEFAULT_LIMIT else limit
    return create_token(
        session,
        actor,
        account_id=account.id,
        scopes=chosen_scopes,
        label=label or "Browser session",
        limit=chosen_limit,  # type: ignore[arg-type]
        expires_at=expires_at if expires_at is not None else utcnow() + timedelta(days=days),
        browser_session=True,
        user_agent=user_agent,
        source_token_id=source_token_id,
    )


def exchange_session(
    session: Session,
    plaintext: str,
    *,
    label: str | None = None,
    user_agent: str | None = None,
    days: int = 30,
) -> tuple[Account, Token, str] | None:
    """Exchange a valid existing Slate token for an HttpOnly browser cookie session without
    privilege escalation: inherits the source token's exact scopes, `limit_json`, and
    `oauth_client`, and caps `expires_at` at `min(source.expires_at, now + days)`."""
    principal = resolve_token(session, (plaintext or "").strip(), touch=False)
    if principal is None:
        return None
    source = session.get(Token, principal.token_id)
    if source is None or source.revoked_at is not None:
        return None
    account = principal.account
    now = utcnow()
    ceiling = now + timedelta(days=days)
    if source.expires_at is not None:
        src_exp = (
            source.expires_at.replace(tzinfo=UTC)
            if source.expires_at.tzinfo is None
            else source.expires_at.astimezone(UTC)
        )
        expires_at = min(src_exp, ceiling)
    else:
        expires_at = ceiling
    if expires_at <= now:
        return None
    scope_str = _normalize_scopes(source.scopes.split())
    if "admin" in scope_str.split() and (
        source.limit_json
        or source.oauth_client
        or account.role not in (Role.owner, Role.admin)
        or account.owner_account_id is not None
    ):
        scope_str = _normalize_scopes([s for s in scope_str.split() if s != "admin"] or ["write"])
    token_id = new_id()
    cookie_plaintext = f"slate_{token_id}_{secrets.token_urlsafe(32)}"
    ua = (user_agent or "").strip()[:200] or None
    copied_limit = dict(source.limit_json) if isinstance(source.limit_json, dict) else None
    token = Token(
        id=token_id,
        account_id=account.id,
        token_hash=hash_token(cookie_plaintext),
        scopes=scope_str,
        label=label or "Browser session",
        limit_json=copied_limit,
        expires_at=expires_at,
        browser_session=True,
        user_agent=ua,
        oauth_client=source.oauth_client,
        source_token_id=source.source_token_id or source.id,
    )
    with apply_change(session, Actor(account_id=account.id, source=Source.api)) as cx:
        cx.create(token, "session.created")
    return account, token, cookie_plaintext


def unrevoked_exchanged_from(session: Session, source_token_ids: list[str]) -> list[Token]:
    """Unrevoked browser sessions exchanged from any token id in `source_token_ids`."""
    if not source_token_ids:
        return []
    return list(
        session.scalars(
            select(Token).where(
                Token.source_token_id.in_(source_token_ids),
                Token.revoked_at.is_(None),
            )
        )
    )


def has_joined(session: Session, account: Account) -> bool:
    """Whether the person has, or ever had, a way in of their own."""
    from slate.service import access

    with access.unrestricted(session), session.no_autoflush:
        return bool(
            account.password_hash
            or session.scalar(select(Token.id).where(Token.account_id == account.id).limit(1))
        )


def unrevoked_sessions(session: Session, account_id: str) -> list[Token]:
    """Every browser session not revoked, newest first. What ends sessions uses this: an expired
    one is not over, since an admin can extend it (`collaboration.extend`)."""
    get_account(session, account_id)
    return list(
        session.scalars(
            select(Token)
            .where(
                Token.account_id == account_id,
                Token.browser_session.is_(True),
                Token.revoked_at.is_(None),
            )
            .order_by(Token.created_at.desc(), Token.id.desc())
        )
    )


def list_sessions(session: Session, account_id: str) -> list[Token]:
    """Active (non-revoked, non-expired) browser sessions for an account, newest first."""
    from slate.service import access

    account = get_account(session, account_id)
    now = utcnow()
    return [
        t
        for t in unrevoked_sessions(session, account_id)
        if not access.is_token_expired(session, t, account, now)
    ]


def revoke_all_sessions(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    by: Principal,
    keep_token_id: str | None = None,
) -> int:
    """Sign out everywhere: revoke every browser session for `account_id`, expired ones too."""
    require_self_or_admin(by, account_id)
    target = get_account(session, account_id)
    _require_outranks(by, target, "revoke sessions of")
    caller = session.get(Token, by.token_id)
    if (
        caller is not None
        and not by.is_admin
        and (
            token_is_limited(caller, target)
            or caller.oauth_client
            or not set(caller.scopes.split()) & {"write", "admin"}
        )
    ):
        raise Forbidden("a scoped or read-only credential cannot revoke other sessions")
    to_revoke = [t for t in unrevoked_sessions(session, account_id) if t.id != keep_token_id]
    if not to_revoke:
        return 0
    now = utcnow()
    with apply_change(session, actor) as cx:
        for tok in to_revoke:
            cx.set(tok, "revoked_at", now, "token.revoked")
    return len(to_revoke)


def _require_outranks(by: Principal, account: Account, what: str) -> None:
    """The owner outranks admins: only the owner (or the account itself) may `what` an admin
    or the owner account. Otherwise one admin could act as another (a token on its account),
    lock it out, or do the same to the owner."""
    if by.account.id == account.id or account.role not in (Role.owner, Role.admin):
        return
    if account.role == Role.owner or by.account.role != Role.owner:
        raise Forbidden(f"only the owner can {what} an admin or the owner account")


def revoke_token(session: Session, actor: Actor, *, token_id: str, by: Principal) -> Token:
    """Revoke a token. Allowed to an admin, the owning member of a personal agent, or the
    token's own account. Idempotent. The owner's tokens are revoked only by the owner."""
    token = session.get(Token, token_id)
    if token is None:
        raise NotFound(f"token {token_id} not found")
    target = get_account(session, token.account_id)
    if not by.is_admin and token.account_id != by.account.id and not is_owner_of(by, target):
        raise Forbidden("only an admin, the owning member or the token's own account can revoke it")
    caller = session.get(Token, by.token_id)
    if (
        caller is not None
        and token.id != caller.id
        and (
            caller.limit_json
            or caller.oauth_client
            or not set(caller.scopes.split()) & {"write", "admin"}
        )
    ):
        # A scoped or read-only token, or a connected assistant's, revokes only itself: a leaked
        # one must not be able to sign its account out everywhere.
        raise Forbidden("a scoped, read-only or assistant credential can revoke only itself")
    _require_outranks(by, target, "revoke tokens of")
    if token.revoked_at is None:
        from slate.service import access

        with access.unrestricted(session):
            derived = unrevoked_exchanged_from(session, [token.id])
        now = utcnow()
        with apply_change(session, actor) as cx:
            cx.set(token, "revoked_at", now, "token.revoked")
            for child in derived:
                cx.set(child, "revoked_at", now, "token.revoked")
    return token


_UNSET: Any = object()


def timezone_of(account: Account | None) -> ZoneInfo:
    """Resolve an account's IANA timezone preference, falling back to the workspace timezone."""
    return zone_for(account.timezone if account is not None else None)


def timezone_name(account: Account | None) -> str:
    """Effective IANA timezone name for an account (its own preference or workspace default)."""
    if account is not None and account.timezone:
        return account.timezone
    return dates.workspace_timezone()


def set_timezone(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    timezone: str | None,
    by: Principal | None = None,
) -> Account:
    """Set or clear an account's IANA timezone preference (null falls back to workspace zone)."""
    account = get_account(session, account_id)
    if by is not None:
        require_self_or_admin(by, account_id)
        _require_outranks(by, account, "change the timezone of")
    cleaned = validate_timezone(timezone)
    with apply_change(session, actor) as cx:
        cx.set(account, "timezone", cleaned, "account.updated")
    return account


def update_account(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    by: Principal,
    display_name: str | None = None,
    disabled: bool | None = None,
    wake: str | None = None,
    scope: Any = _UNSET,
    timezone: str | None = _UNSET,
) -> Account:
    """Rename or disable/enable an account, set an agent's `wake` mode, or narrow an agent's
    `scope` (admin, or the owning member of a personal agent). A disabled account's tokens stop
    working at once and it drops off the roster; its history and assignments stay. You cannot
    disable your own account (that is how an admin locks themselves out), an agent cannot change
    its own `scope`, and a member turns back on only an agent they turned off themselves."""
    account = get_account(session, account_id)
    if not by.is_admin and not (
        is_owner_of(by, account) and _has_unrestricted_write_token(session, by)
    ):
        raise Forbidden("only an admin or the agent's owning member can change this account")
    if account.handle == SYSTEM_HANDLE:
        raise Invalid(
            "`slate` is Slate's own account: due dates, reminders and automations are recorded "
            "as it. It cannot be renamed, disabled or woken."
        )
    if display_name is not None and not display_name.strip():
        raise Invalid("display_name is required")
    if disabled and account.id == by.account.id:
        raise Invalid("you cannot disable your own account")
    if scope is not _UNSET and account.kind != AccountKind.agent:
        raise Invalid("scope can only be set on an agent account")
    if scope is not _UNSET and account.id == by.account.id:
        raise Forbidden("an agent cannot change its own scope")
    if disabled is False and account.disabled_at is not None:
        if account.handle == _erased_handle(account.id):
            raise Invalid("this account was erased; create a new one instead")
        if not by.is_admin and _disabled_by(session, account.id) != by.account.id:
            raise Forbidden("an admin turned this agent off; ask them to turn it back on")
    scope_json = _normalize_agent_scope(session, scope) if scope is not _UNSET else _UNSET
    _require_outranks(by, account, "rename, disable or enable")
    with apply_change(session, actor) as cx:
        if display_name is not None:
            cx.set(account, "display_name", display_name.strip(), "account.updated")
        if wake is not None:
            cx.set(account, "wake", _wake(wake), "account.updated")
        if scope_json is not _UNSET:
            cx.set(account, "scope_json", scope_json, "account.updated")
        if timezone is not _UNSET:
            cx.set(account, "timezone", validate_timezone(timezone), "account.updated")
        if disabled is True and account.disabled_at is None:
            cx.set(account, "disabled_at", utcnow(), "account.disabled")
        elif disabled is False and account.disabled_at is not None:
            cx.set(account, "disabled_at", None, "account.enabled")
    return account


def _erased_handle(account_id: str) -> str:
    return f"deleted_{account_id.lower()}"


def _disabled_by(session: Session, account_id: str) -> str | None:
    """Who last disabled the account."""
    return session.scalar(
        select(Event.actor_id)
        .where(Event.type == "account.disabled", Event.subject_id == account_id)
        .order_by(Event.id.desc())
        .limit(1)
    )


_bootstrap_lock = threading.Lock()
_bootstrap_secret: str | None = None


def init_bootstrap_secret(session: Session) -> str | None:
    """Ensure a one-time setup secret exists when the database is not yet bootstrapped."""
    import logging

    from slate.settings import BOOTSTRAP_SECRET_MIN_LENGTH, settings

    global _bootstrap_secret
    with _bootstrap_lock:
        env_val = settings.bootstrap_secret.strip()
        if _bootstrapped(session):
            if env_val and len(env_val) < BOOTSTRAP_SECRET_MIN_LENGTH:
                logging.getLogger(__name__).warning(
                    "SLATE_BOOTSTRAP_SECRET is shorter than %d characters and is ignored once "
                    "Slate is claimed; remove it from your environment.",
                    BOOTSTRAP_SECRET_MIN_LENGTH,
                )
            _bootstrap_secret = None
            return None
        if env_val:
            if len(env_val) < BOOTSTRAP_SECRET_MIN_LENGTH:
                raise ValueError(
                    f"bootstrap_secret must be at least {BOOTSTRAP_SECRET_MIN_LENGTH} characters "
                    "when set"
                )
            _bootstrap_secret = env_val
            return _bootstrap_secret
        if _bootstrap_secret is None:
            _bootstrap_secret = f"setup_{secrets.token_urlsafe(24)}"
        return _bootstrap_secret


def current_bootstrap_secret() -> str | None:
    """The active one-time setup secret (env override or first-boot generated)."""
    from slate.settings import BOOTSTRAP_SECRET_MIN_LENGTH, settings

    env_val = settings.bootstrap_secret.strip()
    if env_val:
        if len(env_val) < BOOTSTRAP_SECRET_MIN_LENGTH:
            return None
        return env_val
    with _bootstrap_lock:
        return _bootstrap_secret


def clear_bootstrap_secret() -> None:
    global _bootstrap_secret
    with _bootstrap_lock:
        _bootstrap_secret = None


def seed_starter_workspace(session: Session, actor: Actor) -> dict[str, Any]:
    """Seed a clean starter section, list, and 3 onboarding cards on first setup."""
    from slate.service import items as items_svc
    from slate.service import lists as lists_svc
    from slate.service import sections as sections_svc

    sec = sections_svc.create_section(
        session, actor, name="Getting Started", audience="personal", color="blue"
    )
    lst = lists_svc.create_list(session, actor, section_id=sec.id, name="My First List")
    starter_cards = (
        (
            "Welcome to Slate",
            "Organize your work across Board, List, and Table views. "
            "Edit or archive these starter cards anytime.",
        ),
        (
            "Add your first real task",
            "Use Quick Add or click + Add in any column. "
            "Set due dates, priorities, tags, and checklists as needed.",
        ),
        (
            "Connect an agent or invite a teammate",
            "Open Settings to pair an AI agent, invite people to a project, "
            "or set your personal timezone and calendar feed.",
        ),
    )
    created_ids: list[str] = []
    for title, body in starter_cards:
        item = items_svc.create_item(session, actor, list_id=lst.id, title=title, body_md=body)
        created_ids.append(item.id)
    return {"section_id": sec.id, "list_id": lst.id, "item_ids": created_ids}


def bootstrap(
    session: Session,
    *,
    handle: str,
    display_name: str,
    email: str | None = None,
    password: str | None = None,
    timezone: str | None = None,
    seed_starter: bool = True,
) -> tuple[Account, Token, str]:
    """First run only: create the first person account with an admin token.

    The new account is the actor of its own creation events (there is no one else yet).
    Raises `Gone` once any account exists. When `seed_starter` is true, also creates a
    starter section, list, and 3 onboarding cards.
    """
    from slate.service import human_auth

    _validate_account(handle, display_name, "person")
    email_norm = human_auth.normalize_email(email)
    pw_hash = human_auth.hash_password(password) if password is not None else None
    tz_norm = validate_timezone(timezone)
    if _bootstrapped(session):
        raise Gone("Slate is already bootstrapped")
    account = Account(
        id=new_id(),
        handle=handle,
        display_name=display_name.strip(),
        kind=AccountKind.person,
        role=Role.owner,
        email=email_norm,
        email_verified=bool(email_norm),
        password_hash=pw_hash,
        timezone=tz_norm,
    )
    actor = Actor(account_id=account.id, source=Source.api)
    with apply_change(session, actor) as cx:
        # Checked again under the write lock: two first requests at once must not both win.
        if _bootstrapped(session):
            raise Gone("Slate is already bootstrapped")
        cx.create(account, "account.created")
        from slate.service import workspace_settings

        workspace_settings.apply_bootstrap_timezone(session, cx, tz_norm)
        token, plaintext = create_token(
            session, actor, account_id=account.id, scopes=["admin"], label="bootstrap"
        )
    clear_bootstrap_secret()
    from slate.service import views

    views.seed_default_views(session, actor)
    if seed_starter:
        seed_starter_workspace(session, actor)
    return account, token, plaintext


def reset_owner(
    session: Session,
    *,
    handle: str | None = None,
    new_password: str | None = None,
    issue_token: bool = False,
    revoke_sessions: bool = False,
) -> dict[str, Any]:
    """CLI owner recovery: re-enable the workspace owner, reset password, revoke sessions,
    and/or issue a 24-hour admin recovery token."""
    from slate.service import human_auth

    owner = session.scalar(select(Account).where(Account.role == Role.owner))
    if owner is None:
        raise NotFound("no owner account exists; bootstrap Slate first")
    if handle and owner.handle != handle.strip().lower():
        raise Invalid(f"account '{handle}' is not the workspace owner (owner is '{owner.handle}')")
    pw_hash = human_auth.hash_password(new_password) if new_password is not None else None
    actor = Actor(account_id=owner.id, source=Source.system)
    plaintext: str | None = None
    revoked_count = 0
    with apply_change(session, actor) as cx:
        if owner.disabled_at is not None:
            cx.set(owner, "disabled_at", None, "account.enabled")
        if pw_hash is not None:
            cx.set(owner, "password_hash", pw_hash, "account.password_changed")
        if revoke_sessions:
            now = utcnow()
            for tok in unrevoked_sessions(session, owner.id):
                cx.set(tok, "revoked_at", now, "token.revoked")
                revoked_count += 1
        if issue_token:
            _, plaintext = create_token(
                session,
                actor,
                account_id=owner.id,
                scopes=["admin"],
                label="owner-recovery",
                expires_at=utcnow() + timedelta(hours=24),
            )
    return {"account": owner, "token": plaintext, "revoked_sessions": revoked_count}


def delete_account(session: Session, actor: Actor, *, account_id: str, by: Principal) -> Account:
    """Self-service or admin account erasure: anonymizes identity, revokes all credentials, and
    removes personal subscriptions/shares while keeping the append-only event log intact."""
    from slate.models import (
        CalendarFeed,
        Favorite,
        Invitation,
        ItemRead,
        MagicLink,
        PushSubscription,
        Share,
        Watcher,
    )

    require_self_or_admin(by, account_id)
    require_account_power(session, "erase an account", token_id=by.token_id)
    account = get_account(session, account_id)
    if account.handle == SYSTEM_HANDLE:
        raise Invalid("`slate` is Slate's own account and cannot be erased")
    if account.role == Role.owner:
        raise Invalid("transfer workspace ownership before erasing the owner account")
    _require_outranks(by, account, "erase")
    now = utcnow()
    erased_handle = _erased_handle(account.id)
    with apply_change(session, actor) as cx:
        # Query everything before mutating so SQLAlchemy autoflush sees no uncovered writes.
        active_tokens = list(
            session.scalars(
                select(Token).where(Token.account_id == account.id, Token.revoked_at.is_(None))
            )
        )
        pending_invites = list(
            session.scalars(
                select(Invitation).where(
                    Invitation.account_id == account.id, Invitation.revoked_at.is_(None)
                )
            )
        )
        personal_rows: list[Any] = []
        for model in (
            CalendarFeed,
            PushSubscription,
            Favorite,
            Watcher,
            ItemRead,
            Share,
            MagicLink,
        ):
            personal_rows.extend(
                session.scalars(select(model).where(model.account_id == account.id))
            )

        covered: list[Any] = [account, *active_tokens, *pending_invites, *personal_rows]
        account.handle = erased_handle
        account.display_name = "Deleted user"
        account.email = None
        account.email_verified = False
        account.password_hash = None
        account.oidc_issuer = None
        account.oidc_sub = None
        account.prefs_json = {}
        account.disabled_at = now
        for tok in active_tokens:
            tok.revoked_at = now
        for inv in pending_invites:
            inv.revoked_at = now
        for row in personal_rows:
            session.delete(row)
        cx.record(
            "account.erased",
            subject_id=account.id,
            after={"account_id": account.id, "handle": erased_handle},
            covers=covered,
        )
    return account


def get_prefs(account: Account) -> dict[str, Any]:
    prefs = dict(account.prefs_json or {})
    prefs.pop("chat_renudge_minutes", None)
    return prefs


def _validate_prefs(prefs: dict[str, Any]) -> None:
    theme = prefs.get("theme")
    if theme is not None and theme not in THEMES:
        raise Invalid(f"theme must be one of {list(THEMES)}")
    style = prefs.get("style")
    if style is not None and style not in STYLES:
        raise Invalid(f"style must be one of {list(STYLES)}")
    time_format = prefs.get("time_format")
    if time_format is not None and time_format not in TIME_FORMATS:
        raise Invalid(f"time_format must be one of {list(TIME_FORMATS)}")
    date_order = prefs.get("date_order")
    if date_order is not None and date_order not in DATE_ORDERS:
        raise Invalid(f"date_order must be one of {list(DATE_ORDERS)}")
    collapsed = prefs.get("collapsed")
    if collapsed is not None:
        ok = isinstance(collapsed, dict) and all(
            isinstance(cols, dict) and all(isinstance(v, bool) for v in cols.values())
            for cols in collapsed.values()
        )
        if not ok:
            raise Invalid("collapsed must map a view key to {column key: true|false}")
    digest = prefs.get("digest")
    if digest is not None and not isinstance(digest, bool):
        raise Invalid("digest must be true or false")
    hour = prefs.get("digest_hour")
    if hour is not None and (
        isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23
    ):
        raise Invalid("digest_hour must be a whole hour, 0 to 23 (workspace time)")
    push = prefs.get("push_reasons")
    if push is not None and not (
        isinstance(push, list) and all(isinstance(r, str) and r in PUSH_REASONS for r in push)
    ):
        raise Invalid(f"push_reasons must be a list of {', '.join(PUSH_REASONS)}")
    mail = prefs.get("email_reasons")
    if mail is not None and not (
        isinstance(mail, list) and all(isinstance(r, str) and r in EMAIL_REASONS for r in mail)
    ):
        raise Invalid(f"email_reasons must be a list of {', '.join(EMAIL_REASONS)}")
    to = prefs.get("email_to")
    if to is not None and not (isinstance(to, str) and len(to) <= 254 and EMAIL_RE.match(to)):
        raise Invalid("email_to must be one email address")
    minutes = prefs.get("escalate_after_minutes")
    if minutes is not None and (
        isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= 2**31 - 1
    ):
        raise Invalid("escalate_after_minutes must be a nonnegative whole number of minutes")
    quiet = prefs.get("quiet_hours")
    if quiet is not None and not (
        isinstance(quiet, dict)
        and quiet.keys() == {"from", "to"}
        and all(
            isinstance(t, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t)
            for t in quiet.values()
        )
    ):
        raise Invalid("quiet_hours needs from and to in HH:MM")
    auto = prefs.get("auto_watch")
    if auto is not None and not (
        isinstance(auto, dict)
        and all(k in AUTO_WATCH and isinstance(v, bool) for k, v in auto.items())
    ):
        raise Invalid(f"auto_watch must map {', '.join(AUTO_WATCH)} to true or false")
    last_view = prefs.get("last_view")
    if last_view is not None and not (
        isinstance(last_view, dict) and all(isinstance(v, str) for v in last_view.values())
    ):
        raise Invalid("last_view must map a scope key to a view id")
    view_drafts = prefs.get("view_drafts")
    if view_drafts is not None and not (
        isinstance(view_drafts, dict) and all(isinstance(v, dict) for v in view_drafts.values())
    ):
        raise Invalid("view_drafts must map a view key to the changed view settings")
    also_show = prefs.get("also_show")
    if also_show is not None and not (
        isinstance(also_show, dict)
        and all(
            isinstance(list_id, str)
            and isinstance(entry, dict)
            and entry.keys() <= {"sections", "everyone", "hide_own"}
            and isinstance(section_ids := entry.get("sections"), list)
            and len(section_ids) <= 100
            and all(isinstance(section_id, str) for section_id in section_ids)
            and isinstance(entry.get("everyone", False), bool)
            and isinstance(entry.get("hide_own", False), bool)
            for list_id, entry in also_show.items()
        )
    ):
        raise Invalid(
            "also_show must map list ids to objects with sections (up to 100 string ids) "
            "and optional everyone and hide_own (true or false)"
        )
    lead_days = prefs.get("lead_days")
    if lead_days is not None and (
        isinstance(lead_days, bool) or not isinstance(lead_days, int) or not 0 <= lead_days <= 365
    ):
        raise Invalid("lead_days must be a whole number of days, 0 (off) to 365")
    sweep_weekday = prefs.get("sweep_weekday")
    if sweep_weekday is not None and (
        isinstance(sweep_weekday, bool)
        or not isinstance(sweep_weekday, int)
        or not 0 <= sweep_weekday <= 6
    ):
        raise Invalid("sweep_weekday must be 0 (Monday) to 6 (Sunday)")
    muted_channels = prefs.get("muted_channels")
    if muted_channels is not None and not (
        isinstance(muted_channels, list)
        and len(muted_channels) <= 500
        and all(isinstance(k, str) and 0 < len(k) <= 64 for k in muted_channels)
    ):
        raise Invalid("muted_channels must be a list of up to 500 channel keys")
    if len(json.dumps(prefs)) > PREFS_MAX_BYTES:
        raise Invalid(f"prefs are limited to {PREFS_MAX_BYTES} bytes")


@one_change
def set_prefs(session: Session, actor: Actor, changes: dict[str, Any]) -> dict[str, Any]:
    """Merge `changes` into the actor's own board prefs; a key set to None is removed.

    Prefs follow the account, not the device: the board reads them from /me and the live
    `account.prefs_changed` event, so a theme or a folded column shows the same everywhere.
    """
    if changes.keys() & {"email_to", "email_reasons"}:
        # Mail carries what the whole account hears about, not what this token reads.
        require_account_power(session, "change where notifications are emailed")
    account = get_account(session, actor.account_id)
    prefs = get_prefs(account)
    for key, value in changes.items():
        if key in ("chat_renudge_minutes", "email_to_confirmed"):  # the second is Slate's to set
            continue
        if value is None:
            prefs.pop(key, None)
        else:
            prefs[key] = value
    _validate_prefs(prefs)
    if "email_to" in changes:
        # Mail goes only where the address's owner agreed (service/email.py): the sign-in address
        # once proven, or one confirmed with a mailed code. A new address starts unconfirmed.
        to = prefs.get("email_to")
        if to and account.email_verified and to.lower() == account.email:
            prefs["email_to_confirmed"] = to
        elif prefs.get("email_to_confirmed") != to:
            prefs.pop("email_to_confirmed", None)
    with apply_change(session, actor) as cx:
        cx.set(account, "prefs_json", prefs, "account.prefs_changed")
    return prefs
