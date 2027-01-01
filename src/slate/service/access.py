"""Workspace permissions: roles, shares, token limits, and the two hooks that enforce them.

Who sees what (ClickUp's model, without spaces/folders: a section is the space):

- **owner** and **admin** see and change everything. Only they manage accounts, roles and
  shares; only the owner makes or unmakes admins.
- **member** sees every section and list that is not private, at `edit`.
- **guest** sees nothing until something is shared with them.
- A **share** grants one account `view`, `comment` or `edit` on one section or list. A section
  share covers the section's lists that are not private; a list share reaches into a private
  list (or a private section). Shares only add; the highest grant wins.
- A **private** section or list drops out of members' default reach; owners and admins still
  see it.
- A **token** reaches no further than its account: `read` caps at `view`; `write`/`admin` at
  `edit`. `Token.limit_json` can narrow it further to some sections/lists and a lower level,
  which is how an agent gets a token for one list only.

Enforcement is not in the routes. `attach()` puts an `Access` on the request's session (REST
`api.auth`, MCP `mcp_server`), and two hooks on every `Session` (`slate.db`) do the rest:

- `read_criteria()` (do_orm_execute) adds `with_loader_criteria` for every table that belongs
  to a list or an item, plus events and chat messages, so an ORM read can never return a row
  the caller may not see: searches, boards, check-in, export and the audit log
  included. An unseen row is simply absent (404, not 403: no existence leak).
- `check_write()` (called from `core.Change` for every create/set/delete/record) raises
  `Forbidden` when the actor's level on the row's list is too low: `comment` for comments,
  reactions and chat, `view` for personal bookkeeping (watching, reminders, read marks), `edit`
  for the rest.

A session with no `Access` (scheduler, CLI, tests calling services directly) is unrestricted,
and so is an owner or admin using an unlimited token: both skip the hooks entirely.

What an *agent* may do at all, whatever its token, is the workspace deny-list in
`service/agent_rules.py`, checked by `core.Change` next to `check_object()` / `check_record()`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Table, and_, case, exists, false, func, literal, or_, select, true
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import FromStatement, ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import TextClause

from slate.connection_models import AgentConnection
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    Attachment,
    AttachmentBlob,
    Automation,
    ChannelRead,
    ChatWake,
    Checklist,
    ChecklistItem,
    Comment,
    CommentReaction,
    Doc,
    DocComment,
    DocFile,
    DocLink,
    DocTag,
    DocVersion,
    DocWake,
    Event,
    InboxMark,
    InboxState,
    Invitation,
    Item,
    ItemAssignee,
    ItemCustomFieldValue,
    ItemLink,
    LinkKind,
    List,
    ListCustomField,
    Message,
    MessageFile,
    MessageReaction,
    Recurrence,
    Reminder,
    Role,
    ScopeKind,
    Section,
    Share,
    ShareLevel,
    Status,
    StatusKind,
    Token,
    View,
    Watcher,
    WorkspaceSetting,
    utcnow,
)
from slate.service import guests
from slate.service.errors import Forbidden, NotFound

ACCESS_KEY = "slate_access"
# The bound caller's `Access`, kept even when it is unrestricted (and ACCESS_KEY is absent so
# the read and write hooks cost nothing): "is this caller an admin" and the per-account event
# rules read it. Absent for Slate's own sessions (scheduler, CLI).
CALLER_KEY = "slate_caller"
VIEW, COMMENT, EDIT, PARTNER = 1, 2, 3, 4
PARTNER_SESSION_DAYS = 30
LEVEL_RANK = {
    ShareLevel.view: VIEW,
    ShareLevel.comment: COMMENT,
    ShareLevel.edit: EDIT,
    ShareLevel.partner: PARTNER,
}
LEVEL_NAME = {0: None, VIEW: "view", COMMENT: "comment", EDIT: "edit", PARTNER: "partner"}
ROLE_RANK = {Role.guest: 0, Role.member: 1, Role.admin: 2, Role.owner: 3}


def grants_admin(role: Role | str | None, scopes: Any, limit: Any = None) -> bool:
    """The one rule for "is this caller an admin": an owner or admin account, through a token
    that carries the `admin` scope and is not limited to some sections or lists."""
    return Role(role or Role.member) in (Role.owner, Role.admin) and "admin" in scopes and not limit


def scope_narrows(account: Account) -> bool:
    """Whether an agent's own boundary (`Account.scope_json`) limits what it reaches. Such an
    agent is no admin, whatever its role. `denied_actions` alone limits what it does, not where."""
    scope = account.scope_json
    return isinstance(scope, dict) and any(
        scope.get(key) for key in ("list_ids", "section_ids", "level")
    )


def level_rank(level: str | ShareLevel | None) -> int:
    if level is None:
        return 0
    return LEVEL_RANK[ShareLevel(level)]


@dataclass(frozen=True)
class Access:
    """What one caller (account + token) can reach. `lists is None` means every list at `cap`."""

    account_id: str
    role: Role
    cap: int = EDIT
    lists: dict[str, int] | None = None
    # Sections the caller sees in the sidebar, with the level of their own share or default.
    # 0 = visible only because one of its lists is (no section-wide rights).
    sections: dict[str, int] | None = None
    general: bool = True  # the General chat channel
    limited: bool = False  # the token narrows the account (Token.limit_json)
    # Project agents (guest-role agents) whose own chat (`agent:<id>`) this restricted caller
    # reads: those in one project only (`_project_agents`) whose places the caller can see,
    # with the caller's best level there. None when unrestricted.
    agents: dict[str, int] | None = None
    # Every enabled project agent: its chat follows its project, never General.
    project_agent_ids: frozenset[str] = frozenset()
    # When each of those agents was shared into a place the caller sees (the earliest live
    # share): its chat is readable from then on, not before (`agent_chat_since`).
    agent_since: dict[str, datetime] | None = None
    admin_scope: bool = True  # the token carries the `admin` scope (no token: Slate's own)

    @property
    def unrestricted(self) -> bool:
        return self.lists is None

    @property
    def is_admin(self) -> bool:
        return grants_admin(self.role, ("admin",) if self.admin_scope else (), self.limited)

    def is_partner(self, section_id: str | None) -> bool:
        """Whether this caller holds Partner authority on private section `section_id`."""
        return section_id is not None and self.section_level(section_id) >= PARTNER

    def can_manage_section(self, section_id: str | None) -> bool:
        """Owner/admin (unlimited admin token) or a Partner on this private section."""
        return self.is_admin or self.is_partner(section_id)

    def partner_sections(self) -> frozenset[str]:
        """Private sections where this caller holds Partner authority."""
        return frozenset(sid for sid, lvl in (self.sections or {}).items() if lvl >= PARTNER)

    def list_level(self, list_id: str | None) -> int:
        if list_id is None:
            return 0
        if self.lists is None:
            return self.cap
        return self.lists.get(list_id, 0)

    def section_level(self, section_id: str | None) -> int:
        if section_id is None:
            return 0
        if self.sections is None:
            return self.cap
        return self.sections.get(section_id, 0)

    def channel_level(self, channel: str) -> int:
        kind, _, ref = channel.partition(":")
        if kind == "list":
            return self.list_level(ref)
        if kind == "section":
            return self.section_level(ref)
        if kind == "agent":
            # Your own chat. A project agent's chat (a guest-role agent, in one project only)
            # belongs to its project: whoever sees the project reads it. A workspace agent's
            # chat is a workspace conversation, like General (docs/chat.md "Agent chats").
            if ref == self.account_id:
                return self.cap
            if ref in self.project_agent_ids:
                return (self.agents or {}).get(ref, 0)
            return self.cap if self.general else 0
        return self.cap if self.general else 0

    def agent_chat_since(self, channel: str) -> datetime | None:
        """The moment before which `channel` (`agent:<id>`) is history this caller may not
        read: None for an unrestricted caller, a member, or the agent itself."""
        kind, _, ref = channel.partition(":")
        if kind != "agent" or ref == self.account_id or self.general:
            return None
        return (self.agent_since or {}).get(ref)

    def doc_level(self, place: tuple[str | None, str | None]) -> int:
        """The level on a doc page, from its top page's `(section_id, list_id)`: the list's,
        else the section's (0 when the section is only visible through one of its lists), else
        the workspace's (General's: members yes, guests and list-limited tokens no)."""
        section_id, list_id = place
        if list_id is not None:
            return self.list_level(list_id)
        if section_id is not None:
            return self.section_level(section_id)
        return self.cap if self.general else 0

    def doc_sections(self) -> list[str]:
        return [sid for sid, lvl in (self.sections or {}).items() if lvl]

    def visible_channels(self) -> list[str] | None:
        if self.lists is None:
            return None
        out = [f"list:{lid}" for lid in self.lists]
        out += [f"section:{sid}" for sid, lvl in (self.sections or {}).items() if lvl]
        if self.general:
            out.append("general")
        out += [f"agent:{aid}" for aid, lvl in (self.agents or {}).items() if lvl]
        out.append(f"agent:{self.account_id}")
        return out


def _apply_boundary(
    lists: dict[str, int],
    sections: dict[str, int],
    section_of: dict[str, str],
    boundary: dict[str, Any] | None,
    *,
    keep_partner: bool = False,
) -> tuple[dict[str, int], dict[str, int], bool]:
    """Narrow `lists` and `sections` by a `{section_ids?, list_ids?, level?}` boundary.
    Returns `(lists, sections, restricted_lists)`. When `keep_partner` is true (a guest's
    default browser session with `{"level": "edit"}`), `partner` shares on private sections
    are preserved so promoting a signed-in guest takes effect immediately."""
    if not boundary:
        return lists, sections, False
    allow_lists = set(boundary.get("list_ids") or [])
    allow_sections = set(boundary.get("section_ids") or [])
    restricted_lists = bool(allow_lists or allow_sections)
    if restricted_lists:
        lists = {
            lid: lvl
            for lid, lvl in lists.items()
            if lid in allow_lists or section_of.get(lid) in allow_sections
        }
        sections = {sid: lvl for sid, lvl in sections.items() if sid in allow_sections}
    bound_cap = level_rank(boundary.get("level"))
    if bound_cap:
        lists = {lid: min(lvl, bound_cap) for lid, lvl in lists.items()}
        sections = {
            sid: (
                lvl
                if keep_partner and bound_cap >= EDIT and lvl == PARTNER
                else min(lvl, bound_cap)
            )
            for sid, lvl in sections.items()
        }
    return lists, sections, restricted_lists


def compute(session: Session, account: Account, token: Token | None = None) -> Access:
    """The `Access` for `account` through `token`. Reads sections, lists and the account's
    shares; call it before `attach()` so its own reads are not filtered.

    For a member-owned personal agent (`account.owner_account_id` set), effective access is
    ALWAYS the intersection of:
      (a) the owning member's current project/list/section access,
      (b) the narrower list/section/level boundaries on `account.scope_json`, and
      (c) any token limit (`token.limit_json`).
    A personal agent never receives workspace admin scope, and a disabled owner immediately
    reduces its effective access to empty."""
    role = Role(account.role or Role.member)
    scopes = set((token.scopes if token is not None else "admin").split())
    if (
        token is not None
        and token.browser_session
        and account.kind == AccountKind.person
        and not token.limit_json
    ):
        scopes = (
            {"read", "write", "admin"} if role in (Role.owner, Role.admin) else {"read", "write"}
        )
    cap = EDIT if scopes & {"write", "admin"} else VIEW
    limit = (token.limit_json if token is not None else None) or None
    if limit:
        cap = min(cap, level_rank(limit.get("level")) or EDIT)
    acct_scope = (
        account.scope_json if isinstance(account.scope_json, dict) and account.scope_json else None
    )
    if acct_scope and acct_scope.get("level"):
        cap = min(cap, level_rank(acct_scope.get("level")) or EDIT)

    owner_access: Access | None = None
    is_personal = account.owner_account_id is not None
    if is_personal:
        owner = session.get(Account, account.owner_account_id)
        if owner is None or owner.disabled_at is not None:
            return Access(
                account.id,
                Role.guest,
                0,
                lists={},
                sections={},
                general=False,
                limited=True,
                admin_scope=False,
            )
        owner_access = compute(session, owner, token=None)
        cap = min(cap, owner_access.cap)
        if owner_access.role == Role.guest:
            role = Role.guest  # never more than its person: what a guest may not see, it may not

    full = role in (Role.owner, Role.admin) and not is_personal
    admin_scope = "admin" in scopes and not is_personal
    has_scope_narrowing = scope_narrows(account)
    if full and not limit and not has_scope_narrowing:
        return Access(account.id, role, cap, admin_scope=admin_scope)
    if (
        role == Role.member
        and not is_personal
        and not limit
        and not has_scope_narrowing
        and not _any_private(session)
    ):
        return Access(account.id, role, cap, admin_scope=admin_scope)

    rows = session.execute(
        select(List.id, List.section_id, List.private, Section.private).join(
            Section, Section.id == List.section_id
        )
    ).all()
    section_rows = session.execute(select(Section.id, Section.private)).all()
    section_of = {lid: sid for lid, sid, _, _ in rows}
    if owner_access is not None:
        # (a) A member-owned personal agent inherits its owning member's current project/list/
        # section access as its unbypassable ceiling (never exceeds the owner, never inherits
        # Partner authority, and immediately narrows whenever the owner's shares or role change).
        sections = {}
        for sid, _private in section_rows:
            lvl = min(owner_access.section_level(sid), EDIT)
            if lvl > 0:
                sections[sid] = lvl
        lists = {}
        for lid, _sid, _list_private, _section_private in rows:
            lvl = owner_access.list_level(lid)
            if lvl > 0:
                lists[lid] = lvl
    else:
        shares = session.execute(
            select(Share.scope_kind, Share.scope_id, Share.level).where(
                Share.account_id == account.id
            )
        ).all()
        sec_share = {sid: level_rank(lvl) for kind, sid, lvl in shares if kind == "section"}
        list_share = {lid: level_rank(lvl) for kind, lid, lvl in shares if kind == "list"}
        is_person = account.kind == AccountKind.person
        sections = {}
        for sid, private in section_rows:
            lvl = _section_rule(role, private, sec_share.get(sid, 0), is_person=is_person)
            if lvl:
                sections[sid] = lvl
        lists = {}
        for lid, sid, list_private, _section_private in rows:
            lvl = _list_rule(
                role, list_private, min(sections.get(sid, 0), EDIT), list_share.get(lid, 0)
            )
            if lvl:
                lists[lid] = lvl

    # (b) Apply account-level boundaries chosen by the owning member (or admin).
    lists, sections, scope_restricted = _apply_boundary(lists, sections, section_of, acct_scope)
    # (c) Apply token-level limits. A guest browser session carries `{"level": "edit"}` with no
    # section/list pin so its reach follows the account's shares, including Partner shares.
    is_default_guest_browser = bool(
        token is not None
        and token.browser_session
        and account.kind == AccountKind.person
        and limit == {"level": "edit"}
    )
    lists, sections, token_restricted = _apply_boundary(
        lists, sections, section_of, limit, keep_partner=is_default_guest_browser
    )

    lists = {lid: min(lvl, cap) for lid, lvl in lists.items() if min(lvl, cap) > 0}
    sections = {
        sid: (lvl if lvl == PARTNER and cap >= EDIT else min(lvl, cap))
        for sid, lvl in sections.items()
        if (lvl == PARTNER and cap >= EDIT) or min(lvl, cap) > 0
    }
    for lid in lists:
        sections.setdefault(section_of[lid], 0)
    restricted_lists = scope_restricted or token_restricted
    general = role != Role.guest and not restricted_lists
    if owner_access is not None:
        general = general and owner_access.general
    agents, agent_since, project_agent_ids = _project_agents(session, lists, sections)
    return Access(
        account.id,
        role,
        cap,
        lists=lists,
        sections=sections,
        general=general,
        limited=bool(limit or has_scope_narrowing or is_personal),
        agents=agents,
        agent_since=agent_since,
        admin_scope=admin_scope,
        project_agent_ids=project_agent_ids,
    )


def agent_projects(session: Session, agent_id: str) -> set[str]:
    """The sections (projects) an agent is shared into, directly or through one of their
    lists."""
    rows = session.execute(
        select(Share.scope_kind, Share.scope_id).where(Share.account_id == agent_id)
    ).all()
    section_of = dict(
        session.execute(
            select(List.id, List.section_id).where(
                List.id.in_([sid for kind, sid in rows if kind == "list"])
            )
        ).all()
    )
    return {sid if kind == "section" else section_of.get(sid, sid) for kind, sid in rows}


def _section_rule(role: Role, private: bool, share: int, *, is_person: bool = True) -> int:
    """An account's level on a section: owners and admins edit every one, members every one
    that is not private; a share can only add to that. `partner` applies only to a person on
    a private section (never on a public section, never for an agent or owner/admin)."""
    full = role in (Role.owner, Role.admin)
    if full:
        return EDIT
    if share == PARTNER and (not private or not is_person):
        share = EDIT
    return max(EDIT if role == Role.member and not private else 0, share)


def _list_rule(role: Role, private: bool, section_level: int, share: int) -> int:
    """An account's level on a list: its section's (capped at edit), unless the list is private
    (then only an owner or admin keeps it); a share can only add to that."""
    full = role in (Role.owner, Role.admin)
    inherited = min(section_level, EDIT)
    return max(0 if private and not full else inherited, min(share, EDIT))


def levels_on(
    session: Session, scope_kind: str, scope_id: str, *, assume_private: bool = False
) -> dict[str, int]:
    """Every enabled account's level on one section or list, as `compute` (with no token
    limit) would give it, in a fixed number of queries whatever the roster's size. With
    `assume_private=True`, computes the levels as if this scope's `private` flag were on."""
    section_id = scope_id
    list_private = False
    if scope_kind == "list":
        section_id, list_private = session.execute(
            select(List.section_id, List.private).where(List.id == scope_id)
        ).one()
        if assume_private:
            list_private = True
    section_private = bool(session.scalar(select(Section.private).where(Section.id == section_id)))
    if assume_private and scope_kind == "section":
        section_private = True
    shares: dict[tuple[str, str], int] = {}
    for account_id, kind, lvl in session.execute(
        select(Share.account_id, Share.scope_kind, Share.level).where(
            or_(
                and_(Share.scope_kind == "section", Share.scope_id == section_id),
                and_(Share.scope_kind == "list", Share.scope_id == scope_id),
            )
        )
    ):
        shares[(account_id, kind)] = level_rank(lvl)
    out: dict[str, int] = {}
    accounts_rows = session.execute(
        select(
            Account.id, Account.role, Account.kind, Account.owner_account_id, Account.scope_json
        ).where(Account.disabled_at.is_(None))
    ).all()

    def _narrow_scope(lvl: int, scope_json: Any) -> int:
        if not lvl or not isinstance(scope_json, dict) or not scope_json:
            return lvl
        allow_lists = set(scope_json.get("list_ids") or [])
        allow_sections = set(scope_json.get("section_ids") or [])
        if allow_lists or allow_sections:
            if scope_kind == "list":
                if scope_id not in allow_lists and section_id not in allow_sections:
                    return 0
            elif section_id not in allow_sections:
                return 0
        bound_cap = level_rank(scope_json.get("level"))
        return min(lvl, bound_cap) if bound_cap else lvl

    for account_id, role, kind, owner_id, scope_json in accounts_rows:
        if owner_id is not None:
            continue
        role = Role(role or Role.member)
        lvl = _section_rule(
            role,
            section_private,
            shares.get((account_id, "section"), 0),
            is_person=(kind == AccountKind.person),
        )
        if scope_kind == "list":
            lvl = _list_rule(role, list_private, lvl, shares.get((account_id, "list"), 0))
        lvl = _narrow_scope(lvl, scope_json)
        if lvl:
            out[account_id] = lvl
    # Member-owned personal agents inherit their owning member's current level, narrowed by scope
    # (never Partner authority).
    for account_id, _role, _kind, owner_id, scope_json in accounts_rows:
        if owner_id is None:
            continue
        owner_lvl = _narrow_scope(min(out.get(owner_id, 0), EDIT), scope_json)
        if owner_lvl > 0:
            out[account_id] = owner_lvl
    return out


def _project_agents(
    session: Session, lists: dict[str, int], sections: dict[str, int]
) -> tuple[dict[str, int], dict[str, datetime], frozenset[str]]:
    """Project agents (enabled guest-role agents): the caller's best level on the places one is
    shared into and the earliest such share's date, for those it can see (a project's guests
    read and talk in its agent's chat from the moment it joined the project; a share revoked and
    granted again starts the clock over), plus the ids of all of them, disabled ones too: what
    was said in a project's chat does not become the workspace's when its agent is turned off or
    erased. An agent shared into
    more than one project (`agent_projects`, which `permissions.share` refuses) has a chat
    nobody restricted reads: it would carry one project's talk to another's guests. A
    workspace agent is never a project agent (docs/collaboration.md "Members-only chat")."""
    rows = session.execute(
        select(Share.account_id, Share.scope_kind, Share.scope_id, Share.created_at)
        .join(Account, Account.id == Share.account_id)
        .where(
            Account.kind == AccountKind.agent,
            Account.role == Role.guest,
            Account.disabled_at.is_(None),
        )
    ).all()
    ids = frozenset(
        session.scalars(
            select(Account.id).where(Account.kind == AccountKind.agent, Account.role == Role.guest)
        )
    )
    section_of = dict(session.execute(select(List.id, List.section_id)).all())
    projects: dict[str, set[str]] = {}
    for agent_id, kind, scope_id, _ in rows:
        place = scope_id if kind == "section" else section_of.get(scope_id, scope_id)
        projects.setdefault(agent_id, set()).add(place)
    out: dict[str, int] = {}
    since: dict[str, datetime] = {}
    for agent_id, kind, scope_id, created_at in rows:
        if len(projects[agent_id]) > 1:
            continue
        lvl = sections.get(scope_id, 0) if kind == "section" else lists.get(scope_id, 0)
        if not lvl:
            continue
        if lvl > out.get(agent_id, 0):
            out[agent_id] = lvl
        if agent_id not in since or created_at < since[agent_id]:
            since[agent_id] = created_at
    return out, since, ids


def has_partner_share(session: Session, account_id: str) -> bool:
    """Whether `account_id` is an active person holding at least one Partner share on a private
    section. A partner's browser session renews while used instead of ending after 30 days."""
    with unrestricted(session), session.no_autoflush:
        account = session.get(Account, account_id)
        if account is None or account.disabled_at is not None or account.kind != AccountKind.person:
            return False
        return (
            session.scalar(
                select(Share.id)
                .join(Section, Section.id == Share.scope_id)
                .where(
                    Share.account_id == account_id,
                    Share.scope_kind == "section",
                    Share.level == ShareLevel.partner,
                    Section.private.is_(True),
                )
                .limit(1)
            )
            is not None
        )


def session_deadline(session: Session, token: Token, account: Account) -> datetime | None:
    """Effective expiry instant for `token`. For a partner's browser session, active use slides
    the 30-day inactivity deadline forward from `last_used_at` (or `created_at`)."""
    if not token.browser_session or token.expires_at is None:
        return token.expires_at
    if has_partner_share(session, account.id):
        anchor = token.last_used_at or token.created_at
        sliding = anchor + timedelta(days=PARTNER_SESSION_DAYS)
        return sliding if sliding > token.expires_at else token.expires_at
    return token.expires_at


def is_token_expired(
    session: Session, token: Token, account: Account, now: datetime | None = None
) -> bool:
    """Whether `token` has expired for `account`, respecting sliding renewal for partners."""
    deadline = session_deadline(session, token, account)
    return deadline is not None and deadline <= (now or utcnow())


def visible_session_expires_at(
    session: Session, token: Token | None, account: Account
) -> datetime | None:
    """The fixed end date shown to the user for a browser session: null for bearer tokens and
    for partners whose access renews automatically while in use."""
    if token is None or not token.browser_session:
        return None
    if has_partner_share(session, account.id):
        return None
    return token.expires_at


def _any_private(session: Session) -> bool:
    return bool(
        session.scalar(select(Section.id).where(Section.private.is_(True)).limit(1))
        or session.scalar(select(List.id).where(List.private.is_(True)).limit(1))
    )


def bind(session: Session, account: Account, token_id: str) -> Access:
    """Compute and attach the access of `account` using token `token_id`."""
    found = compute(session, account, session.get(Token, token_id))
    attach(session, found)
    session.info["slate_authenticated_token_id"] = token_id
    return found


def refresh(session: Session) -> None:
    """Look at the bound caller's token, account and reach again, for a request that has been
    waiting: `Forbidden` when the token or the account no longer works."""
    found = caller(session)
    if found is None:
        return
    gate = EventGate(found.account_id, session.info.get("slate_authenticated_token_id"))
    gate.load(session)
    if gate.denied or gate.reader is None:
        raise Forbidden("this token no longer works")
    attach(session, gate.reader)


def attach(session: Session, access: Access) -> None:
    """Make `access` govern every later read and write on `session` (no-op when unrestricted
    and not limited: the hooks then cost nothing)."""
    session.info[CALLER_KEY] = access
    if access.unrestricted and access.cap == EDIT:
        session.info.pop(ACCESS_KEY, None)
        return
    session.info[ACCESS_KEY] = access


def current(session: Session) -> Access | None:
    """The caller's `Access` when it filters anything (None: unrestricted, or Slate's own)."""
    return session.info.get(ACCESS_KEY)


def caller(session: Session) -> Access | None:
    """The bound caller's `Access`, restricted or not (None: Slate's own session)."""
    return session.info.get(CALLER_KEY)


def is_admin(session: Session, account_id: str | None = None) -> bool:
    """Whether the session's caller is an owner or admin through an unlimited admin token
    (`grants_admin`). With no bound caller (scheduler, CLI, a service called directly) it is
    the role of `account_id` when one is named, else Slate's own session: an admin."""
    found = caller(session)
    if found is not None:
        return found.is_admin
    if account_id is None:
        return True
    with session.no_autoflush:
        account = session.get(Account, account_id)
    return account is not None and account.role in (Role.owner, Role.admin)


@dataclass
class _Detach:
    session: Session
    saved: Any = field(default=None)

    def __enter__(self) -> None:
        self.saved = self.session.info.pop(ACCESS_KEY, None)

    def __exit__(self, *exc: object) -> None:
        if self.saved is not None:
            self.session.info[ACCESS_KEY] = self.saved


def unrestricted(session: Session) -> _Detach:
    """`with access.unrestricted(session):` reads without the caller's filter, for bookkeeping
    that must see the whole table (slug uniqueness, computing someone else's access)."""
    return _Detach(session)


_BOUND_KEYS = (
    ACCESS_KEY,
    CALLER_KEY,
    "slate_connection_event_access",
    "slate_connection_event_manager",
)


@contextmanager
def reading_as(session: Session, who: Account | Access) -> Iterator[Access]:
    """`with access.reading_as(session, who):` reads as `who` (an account, or an access already
    computed) would, through its read filter, for background work done on its behalf (a push
    it is sent, an automation it wrote), then restores the session."""
    saved = {k: session.info[k] for k in _BOUND_KEYS if k in session.info}
    if isinstance(who, Access):
        found = who
    else:
        with unrestricted(session):
            found = compute(session, who)
    attach(session, found)
    try:
        yield found
    finally:
        for k in _BOUND_KEYS:
            session.info.pop(k, None)
        session.info.update(saved)


# --- Read filter -----------------------------------------------------------------------------

_items = Item.__table__
_messages = Message.__table__
_accounts = Account.__table__
_comments = Comment.__table__
_attachments = Attachment.__table__
_doc_comments = DocComment.__table__
_events = Event.__table__
_docs = Doc.__table__
_views = View.__table__
# The same tables under the names `_has` looks one row up by.
_seen_items = _items.alias("seen_items")
_seen_messages = _messages.alias("seen_messages")
_seen_comments = _comments.alias("seen_comments")
_seen_attachments = _attachments.alias("seen_attachments")
_seen_doc_comments = _doc_comments.alias("seen_doc_comments")
_BOUND_CRITERIA_KEY = "slate_bound_criteria"
_RESTRICTED_CRITERIA_KEY = "slate_restricted_criteria"
# Events about one account's own settings and bookkeeping: only that account and an admin
# read them, whatever else the caller can see (`_owned`, `EventGate._owns`).
PERSONAL_PREFIXES = (
    "agent.connection_",
    "auth.",
    "calendar_feed.",
    "favorite.",
    "inbox.",
    "invitation.",
    "oauth.",
    "push.",
    "session.",
    "token.",
    "webhook.",  # Historical subscription events remain private.
)
PERSONAL_TYPES = (
    "account.prefs_changed",
    "account.digest",
    "account.password_changed",
    "account.oidc_linked",
    "channel.read",
    "item.read",
    "message.file_uploaded",  # until it is sent, a file is its uploader's alone
    "message.file_discarded",
)
# Events for owners and admins only: they carry the server's own errors and versions.
ADMIN_PREFIXES = ("health.", "updates.")


def is_personal(type_: str) -> bool:
    return type_ in PERSONAL_TYPES or type_.startswith(PERSONAL_PREFIXES)


def _owner_tables() -> list[Any]:
    from slate.models import (
        CalendarFeed,
        Favorite,
        Invitation,
        MagicLink,
        OAuthAuthCode,
        PushSubscription,
    )

    return [
        Token.__table__,
        CalendarFeed.__table__,
        Favorite.__table__,
        Invitation.__table__,
        PushSubscription.__table__,
        MagicLink.__table__,
        OAuthAuthCode.__table__,
    ]


def _view_events(c: Any, me: str) -> Any:
    """SQL: the event is not about a saved view someone else keeps unshared."""
    t = View.__table__
    hidden = select(t.c.id).where(t.c.shared.is_(False), t.c.owner_id != me)
    return or_(~c.type.startswith("view."), c.subject_id.not_in(hidden))


def _template_events(c: Any, me: str) -> Any:
    """SQL: the event is not about a template someone else keeps unshared."""
    return or_(
        ~c.type.startswith("template."),
        *(
            or_(j["shared"].as_boolean().is_(True), j["owner_id"].as_string() == me)
            for j in (c.after_json, c.before_json)
        ),
    )


def _owned(c: Any, me: str) -> Any:
    """SQL: the event is neither personal nor for admins only, or it is `me`'s (subject, payload
    or owning row)."""
    personal = or_(
        c.type.in_(PERSONAL_TYPES),
        *(c.type.startswith(p) for p in (*PERSONAL_PREFIXES, *ADMIN_PREFIXES)),
    )
    return or_(
        ~personal,
        c.subject_id == me,
        c.after_json["account_id"].as_string() == me,
        c.before_json["account_id"].as_string() == me,
        *(c.subject_id.in_(select(t.c.id).where(t.c.account_id == me)) for t in _owner_tables()),
    )


_EXPLICIT_FILTERED_TABLES: frozenset[Table] = frozenset(
    {
        _items,
        List.__table__,
        Section.__table__,
        _messages,
        ChatWake.__table__,
        _events,
        _docs,
        DocVersion.__table__,
        DocFile.__table__,
        _doc_comments,
        DocWake.__table__,
        DocTag.__table__,
        DocLink.__table__,
        _views,
        Automation.__table__,
        ItemLink.__table__,
        CommentReaction.__table__,
        AttachmentBlob.__table__,
        MessageReaction.__table__,
        MessageFile.__table__,
    }
)
_ITEM_SCOPED: list[type] = []
_LIST_SCOPED: list[type] = []
_ITEM_SCOPED_BY_TABLE: dict[Table, type] = {}
_LIST_SCOPED_BY_TABLE: dict[Table, type] = {}
_FILTERED_TABLES: frozenset[Table] = frozenset()
_FILTERED_TABLES_ORDERED: tuple[Table, ...] = ()
# Slate's own landing views (service/views.py SEED_VIEWS): generic lenses, so everyone's.
_SEED_VIEW_IDS: list[str] = []


def _classify() -> None:
    global _FILTERED_TABLES, _FILTERED_TABLES_ORDERED
    from slate.db import Base
    from slate.service.views import SEED_VIEWS

    _SEED_VIEW_IDS[:] = [spec["id"] for spec in SEED_VIEWS]
    _ITEM_SCOPED.clear()
    _LIST_SCOPED.clear()
    _ITEM_SCOPED_BY_TABLE.clear()
    _LIST_SCOPED_BY_TABLE.clear()
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        cols = mapper.columns
        if cls in (Item, Event, Message, List, Section, Doc):
            continue
        if "item_id" in cols:
            _ITEM_SCOPED.append(cls)
            _ITEM_SCOPED_BY_TABLE[cls.__table__] = cls
        elif "list_id" in cols:
            _LIST_SCOPED.append(cls)
            if cls is not Automation:
                _LIST_SCOPED_BY_TABLE[cls.__table__] = cls
    _FILTERED_TABLES = (
        _EXPLICIT_FILTERED_TABLES
        | frozenset(_ITEM_SCOPED_BY_TABLE)
        | frozenset(_LIST_SCOPED_BY_TABLE)
    )
    _FILTERED_TABLES_ORDERED = tuple(sorted(_FILTERED_TABLES, key=lambda t: t.name))


def _has(t: Any, row_id: Any, *conditions: Any) -> Any:
    """SQL: `t` (a `_seen_*` alias) has the row `row_id` (a column of the row being judged) and it
    meets `conditions`, by one primary-key lookup per row. `IN (SELECT every visible task)` lists
    the whole board for every read of a few rows, and two of them on a link make SQLite try every
    pair of visible tasks."""
    return exists(select(t.c.id).where(t.c.id == row_id, *conditions).correlate_except(t))


def _item_seen(item_id: Any, lists: list[str]) -> Any:
    """SQL: the task `item_id` is in one of `lists`."""
    return _has(_seen_items, item_id, _seen_items.c.list_id.in_(lists))


def _visible_docs(lists: list[str], sections: list[str], general: bool) -> Any:
    """Ids of the doc pages whose top page sits somewhere visible. Only a top page carries a
    place, so a recursive CTE hands it down to every subpage."""
    tree = (
        select(_docs.c.id, _docs.c.section_id, _docs.c.list_id)
        .where(_docs.c.parent_id.is_(None))
        .cte("doc_tree", recursive=True)
    )
    child = _docs.alias("doc_child")
    tree = tree.union_all(
        select(child.c.id, tree.c.section_id, tree.c.list_id).where(child.c.parent_id == tree.c.id)
    )
    return select(tree.c.id).where(
        or_(
            tree.c.list_id.in_(lists),
            and_(tree.c.list_id.is_(None), tree.c.section_id.in_(sections)),
            and_(
                tree.c.list_id.is_(None),
                tree.c.section_id.is_(None),
                true() if general else false(),
            ),
        )
    )


def _chat_visible(
    c: Any,
    channels: list[str],
    agent_chats: str,
    lists: list[str],
    sections: list[str],
    members: Any = None,
    project_chats: list[str] = (),  # type: ignore[assignment]
    all_project_chats: list[str] = (),  # type: ignore[assignment]
) -> Any:
    """Whether a message (`c`: `messages` columns, under any alias) is in a channel the caller
    reads: one of `channels` (lists, sections, General, the caller's own agent chat, and for a
    member the chats of the project agents of projects it sees), any workspace agent's chat
    when `agent_chats` is the `agent:%` pattern (members; `all_project_chats` never match it),
    or one of `project_chats` from the moment a share put its agent into a list or section the
    caller sees (guests and list-limited tokens). A guest (`members` false) never reads a
    members-only message (`Message.members_only`)."""
    placed = or_(
        c.channel.in_(channels),
        and_(c.channel.like(agent_chats), c.channel.not_in(all_project_chats)),
        and_(
            c.channel.in_(project_chats),
            exists(
                select(Share.id).where(
                    (literal("agent:") + Share.account_id) == c.channel,
                    Share.created_at <= c.created_at,
                    or_(
                        and_(Share.scope_kind == "section", Share.scope_id.in_(sections)),
                        and_(Share.scope_kind == "list", Share.scope_id.in_(lists)),
                    ),
                )
            ),
        ),
    )
    if members is None:
        return placed
    return and_(placed, or_(members, c.members_only.is_(False)))


def _message_seen(message_id: Any, *reach: Any) -> Any:
    """SQL: the message `message_id` is in a channel the caller reads (`_chat_visible`)."""
    return _has(_seen_messages, message_id, _chat_visible(_seen_messages.c, *reach))


def _referenced_tables(state: ORMExecuteState) -> set[Table] | None:
    """Tables referenced anywhere in `state.statement`, or `None` when the statement must fall
    back to attaching every cached criterion (raw/wrapped SQL, existing loader options, or
    mapped relationships)."""
    stmt = state.statement
    if (
        isinstance(stmt, (FromStatement, TextClause))
        or getattr(stmt, "_with_options", ())
        or any(m.relationships for m in state.all_mappers)
    ):
        return None
    return {el._deannotate() for el in visitors.iterate(stmt) if isinstance(el, Table)}


def _bound_criteria(
    info: dict[Any, Any], bound: Access
) -> tuple[dict[Table, tuple[Any, ...]], tuple[Any, ...]]:
    """Per-table and full `with_loader_criteria` tuples for a bound caller (`View`, `Event`),
    cached in `session.info` by live `bound` identity."""
    cached = info.get(_BOUND_CRITERIA_KEY)
    if cached is not None and cached[0] is bound:
        return cached[1], cached[2]
    owner = bound.account_id
    view_opt = with_loader_criteria(
        View, lambda c: or_(c.shared.is_(True), c.owner_id == owner), include_aliases=True
    )
    event_view_opt = with_loader_criteria(
        Event,
        lambda c: and_(_view_events(c, owner), _template_events(c, owner)),
        include_aliases=True,
    )
    if bound.is_admin:
        event_opts: tuple[Any, ...] = (event_view_opt,)
    else:
        event_opts = (
            event_view_opt,
            with_loader_criteria(Event, lambda c: _owned(c, owner), include_aliases=True),
        )
    by_table: dict[Table, tuple[Any, ...]] = {_views: (view_opt,), _events: event_opts}
    all_opts: tuple[Any, ...] = (view_opt, *event_opts)
    info[_BOUND_CRITERIA_KEY] = (bound, by_table, all_opts)
    return by_table, all_opts


class _RestrictedCriteriaCache:
    """Per-table `with_loader_criteria` cache for one restricted `Access` instance.

    Each table's criteria tuple is built lazily on first reference and cached for the lifetime
    of `access` on the session; `_visible_docs()` is built only when a doc- or event-filtered
    table is queried. Every lambda captures only plain local values (never `self`) so
    SQLAlchemy's compiled statement cache stays shared across different restricted callers.
    """

    def __init__(self, access: Access) -> None:
        self.access = access
        self._lists = list(access.lists or ())
        self._sections = list(access.sections or {})
        self._me = access.account_id
        # Agents' chats (`agent:<id>`) follow General; a pattern, so an agent added after this
        # access was computed is still seen. The pattern never matches when General is not. A
        # project's agent chat is dated from its share (`_chat_visible`), so it is not a channel
        # here (`chat_channels`); wakes have no date and keep the plain channel list.
        self._agent_chats = "agent:%" if access.general else "\x00"
        self._channels = access.visible_channels() or []
        project_chats = [f"agent:{aid}" for aid, lvl in (access.agents or {}).items() if lvl]
        self._all_project_chats = [f"agent:{aid}" for aid in access.project_agent_ids]
        chat_channels = [
            ch for ch in self._channels if not ch.startswith("agent:") or ch == f"agent:{self._me}"
        ]
        if access.general:
            # A member reads the chat of a project it sees whole, as it reads the project's channel.
            chat_channels += project_chats
            project_chats = []
        self._chat_channels = chat_channels
        self._project_chats = project_chats
        self._full_sections = access.doc_sections()
        self._seed_views = list(_SEED_VIEW_IDS)
        self._ws = true() if access.general else false()
        self._is_guest = access.role == Role.guest
        self._members = false() if self._is_guest else true()
        self._docs: Any = None
        self._by_table: dict[Table, tuple[Any, ...]] = {}
        self._all: tuple[Any, ...] | None = None

    def _get_docs(self) -> Any:
        if self._docs is None:
            self._docs = _visible_docs(self._lists, self._full_sections, self.access.general)
        return self._docs

    def for_table(self, table: Table) -> tuple[Any, ...]:
        opts = self._by_table.get(table)
        if opts is None:
            opts = self._build_table(table)
            self._by_table[table] = opts
        return opts

    def all_options(self) -> tuple[Any, ...]:
        if self._all is None:
            opts: list[Any] = []
            for table in _FILTERED_TABLES_ORDERED:
                opts.extend(self.for_table(table))
            self._all = tuple(opts)
        return self._all

    def _build_table(self, table: Table) -> tuple[Any, ...]:
        # Lambdas, so the criteria follow aliases (`statuses AS item_status`); the closure values
        # become bound parameters, so the statement cache stays shared between callers.
        lists = self._lists
        sections = self._sections
        me = self._me
        agent_chats = self._agent_chats
        channels = self._channels
        chat_channels = self._chat_channels
        project_chats = self._project_chats
        all_project_chats = self._all_project_chats
        full_sections = self._full_sections
        seed_views = self._seed_views
        ws = self._ws
        members = self._members

        opt: Any
        if table is _items:
            opt = with_loader_criteria(Item, lambda c: c.list_id.in_(lists), include_aliases=True)
        elif table is List.__table__:
            opt = with_loader_criteria(List, lambda c: c.id.in_(lists), include_aliases=True)
        elif table is Section.__table__:
            opt = with_loader_criteria(Section, lambda c: c.id.in_(sections), include_aliases=True)
        elif table is _messages:
            opt = with_loader_criteria(
                Message,
                lambda c: _chat_visible(
                    c,
                    chat_channels,
                    agent_chats,
                    lists,
                    full_sections,
                    members,
                    project_chats,
                    all_project_chats,
                ),
                include_aliases=True,
            )
        elif table is ChatWake.__table__:
            # A guest is not shown a workspace agent's open turn ("My Agent is working…"): it is
            # answering a member, and its answer is members-only (`Message.members_only`).
            opt = with_loader_criteria(
                ChatWake,
                lambda c: and_(
                    or_(
                        c.channel.in_(channels),
                        and_(c.channel.like(agent_chats), c.channel.not_in(all_project_chats)),
                    ),
                    or_(
                        members,
                        c.account_id.not_in(guests.workspace_agents()),
                    ),
                ),
                include_aliases=True,
            )
        elif table is _events:
            docs = self._get_docs()
            opt = with_loader_criteria(
                Event,
                lambda c: or_(
                    _item_seen(c.item_id, lists),
                    c.subject_id.in_(lists),
                    c.subject_id.in_(select(Recurrence.id).where(Recurrence.list_id.in_(lists))),
                    c.subject_id.in_(full_sections),
                    _message_seen(
                        c.subject_id,
                        chat_channels,
                        agent_chats,
                        lists,
                        full_sections,
                        members,
                        project_chats,
                        all_project_chats,
                    ),
                    c.subject_id.in_(docs),
                    c.subject_id == me,
                    # Workspace-wide news, as the live gate passes it (personal ones are filtered
                    # for every caller above).
                    and_(
                        ws,
                        or_(
                            c.type.startswith("tag."),
                            c.type.startswith("account."),
                        ),
                    ),
                    and_(
                        c.type.startswith("share."),
                        or_(
                            c.subject_id.in_(select(Share.id).where(Share.account_id == me)),
                            c.before_json["account_id"].as_string() == me,
                            c.after_json["account_id"].as_string() == me,
                        ),
                    ),
                ),
                include_aliases=True,
            )
        # Docs are never joined under an alias, so a plain expression will do.
        elif table is _docs:
            opt = with_loader_criteria(Doc, Doc.id.in_(self._get_docs()))
        elif table is DocVersion.__table__:
            opt = with_loader_criteria(DocVersion, DocVersion.doc_id.in_(self._get_docs()))
        elif table is DocFile.__table__:
            opt = with_loader_criteria(DocFile, DocFile.doc_id.in_(self._get_docs()))
        elif table is _doc_comments:
            opt = with_loader_criteria(DocComment, DocComment.doc_id.in_(self._get_docs()))
        elif table is DocWake.__table__:
            opt = with_loader_criteria(DocWake, DocWake.doc_id.in_(self._get_docs()))
        elif table is DocTag.__table__:
            opt = with_loader_criteria(DocTag, DocTag.doc_id.in_(self._get_docs()))
        elif table is DocLink.__table__:
            opt = with_loader_criteria(DocLink, DocLink.doc_id.in_(self._get_docs()))
        elif table is _views:
            # A saved view follows its scope; a workspace-wide one is General's, except Slate's
            # own landing views and the caller's own.
            opt = with_loader_criteria(
                View,
                lambda c: or_(
                    c.id.in_(seed_views),
                    c.owner_id == me,
                    and_(c.scope_kind == ScopeKind.list, c.scope_id.in_(lists)),
                    and_(c.scope_kind == ScopeKind.section, c.scope_id.in_(full_sections)),
                    and_(c.scope_kind == ScopeKind.everything, ws),
                ),
                include_aliases=True,
            )
        elif table is Automation.__table__:
            # A rule scoped to a section the caller sees, or to a list; one for the whole
            # workspace (and its webhook URL) is General's.
            opt = with_loader_criteria(
                Automation,
                lambda c: or_(
                    c.list_id.in_(lists),
                    and_(c.list_id.is_(None), c.section_id.in_(full_sections)),
                    and_(c.list_id.is_(None), c.section_id.is_(None), ws),
                ),
                include_aliases=True,
            )
        elif table is ItemLink.__table__:
            opt = with_loader_criteria(
                ItemLink,
                lambda c: and_(_item_seen(c.from_item_id, lists), _item_seen(c.to_item_id, lists)),
                include_aliases=True,
            )
        # Rows one hop from a task or a message (no `item_id` or `channel` of their own to
        # classify by): a reaction follows its comment or message, a file's bytes their
        # attachment, a chat file its message (unsent, it is its uploader's alone).
        elif table is CommentReaction.__table__:
            opt = with_loader_criteria(
                CommentReaction,
                lambda c: _has(
                    _seen_comments, c.comment_id, _item_seen(_seen_comments.c.item_id, lists)
                ),
                include_aliases=True,
            )
        elif table is AttachmentBlob.__table__:
            opt = with_loader_criteria(
                AttachmentBlob,
                lambda c: _has(
                    _seen_attachments,
                    c.attachment_id,
                    _item_seen(_seen_attachments.c.item_id, lists),
                ),
                include_aliases=True,
            )
        elif table is MessageReaction.__table__:
            opt = with_loader_criteria(
                MessageReaction,
                lambda c: _message_seen(
                    c.message_id,
                    chat_channels,
                    agent_chats,
                    lists,
                    full_sections,
                    members,
                    project_chats,
                    all_project_chats,
                ),
                include_aliases=True,
            )
        elif table is MessageFile.__table__:
            opt = with_loader_criteria(
                MessageFile,
                lambda c: or_(
                    and_(c.message_id.is_(None), c.uploaded_by == me),
                    _message_seen(
                        c.message_id,
                        chat_channels,
                        agent_chats,
                        lists,
                        full_sections,
                        members,
                        project_chats,
                        all_project_chats,
                    ),
                ),
                include_aliases=True,
            )
        elif (cls := _ITEM_SCOPED_BY_TABLE.get(table)) is not None:
            # A row with no item or no list belongs to the whole workspace (General).
            if cls.item_id.nullable:
                opt = with_loader_criteria(
                    cls,
                    lambda c: or_(
                        and_(c.item_id.is_(None), ws),
                        _item_seen(c.item_id, lists),
                    ),
                    include_aliases=True,
                )
            else:
                opt = with_loader_criteria(
                    cls,
                    lambda c: _item_seen(c.item_id, lists),
                    include_aliases=True,
                )
        elif (cls := _LIST_SCOPED_BY_TABLE.get(table)) is not None:
            if cls.list_id.nullable:
                opt = with_loader_criteria(
                    cls,
                    lambda c: or_(and_(c.list_id.is_(None), ws), c.list_id.in_(lists)),
                    include_aliases=True,
                )
            else:
                opt = with_loader_criteria(
                    cls, lambda c: c.list_id.in_(lists), include_aliases=True
                )
        else:
            return ()

        if self._is_guest:
            extra = _guest_criteria_by_table().get(table)
            if extra:
                return (opt, *extra)
        return (opt,)


def _restricted_criteria(info: dict[Any, Any], access: Access) -> _RestrictedCriteriaCache:
    cached: _RestrictedCriteriaCache | None = info.get(_RESTRICTED_CRITERIA_KEY)
    if cached is not None and cached.access is access:
        return cached
    if not _FILTERED_TABLES:
        _classify()
    cached = _RestrictedCriteriaCache(access)
    info[_RESTRICTED_CRITERIA_KEY] = cached
    return cached


def read_criteria(state: ORMExecuteState) -> None:
    if not state.is_select:
        return
    info = state.session.info
    # Personal events are private even for members with unrestricted project access, and a
    # saved view that is not shared (and its history) is its owner's alone, admins included.
    bound: Access | None = info.get(CALLER_KEY)
    access: Access | None = info.get(ACCESS_KEY)
    restricted = (
        access is not None
        and access.lists is not None
        and not state.execution_options.get("slate_unfiltered")
    )
    if bound is None and not restricted:
        return

    tables = _referenced_tables(state)
    opts: list[Any] = []
    if bound is not None:
        if tables is None:
            opts.extend(_bound_criteria(info, bound)[1])
        elif _views in tables or _events in tables:
            by_table = _bound_criteria(info, bound)[0]
            if _views in tables:
                opts.extend(by_table[_views])
            if _events in tables:
                opts.extend(by_table[_events])
    if restricted:
        assert access is not None
        if tables is None:
            opts.extend(_restricted_criteria(info, access).all_options())
        else:
            if not _FILTERED_TABLES:
                _classify()
            matched = tables & _FILTERED_TABLES
            if matched:
                cache = _restricted_criteria(info, access)
                if len(matched) == 1:
                    opts.extend(cache.for_table(next(iter(matched))))
                else:
                    for table in sorted(matched, key=lambda t: t.name):
                        opts.extend(cache.for_table(table))
    if opts:
        state.statement = state.statement.options(*opts)


def count_events(session: Session) -> int:
    """How many events the session's caller can read. The filter opens every row to decide, so for
    an admin, from whom it keeps only other people's unshared views and templates, everything is
    counted from an index and only the events about views and templates are opened."""
    everything = select(func.count()).select_from(Event)
    bound = caller(session)
    if bound is None or not bound.is_admin:
        return session.scalar(everything) or 0
    c, me = _events.c, bound.account_id
    # `startswith` cannot use the index on the type; "/" is the character after ".".
    about = or_(*(and_(c.type >= f"{kind}.", c.type < f"{kind}/") for kind in ("view", "template")))
    seen = and_(_view_events(c, me), _template_events(c, me))
    kept = select(func.count()).select_from(_events).where(about, seen.is_not(True))
    # On the connection: the session would add the filter to these.
    return session.connection().scalar(
        select(everything.scalar_subquery() - kept.scalar_subquery())
    )


# --- What a guest never sees ----------------------------------------------------------------
#
# A project's guest sees no trace of a workspace agent (service/guests.py). Rows are kept out by
# `_guest_criteria` (with them every event a workspace agent made, and an `item.assigned` that
# only adds or removes one); what a visible row says about one (an id in a snapshot, a handle
# among a card's assignees) is blanked by `scrub()`. `event_snapshots()` calls it, so every
# reader of stored events (history, audit, inbox, activity, check-in, work context, export) is
# covered in one place; the live gate (`EventGate._for_guest`) uses the same `_scrubbed`, and
# the views that carry account ids call `scrub()`. tests/test_guest_boundary.py walks every GET
# route as a guest to keep it so.

_HIDDEN_KEY = "slate_hidden_agents"


def hidden_agents(session: Session) -> tuple[frozenset[str], frozenset[str]]:
    """`(ids, handles)` of the workspace agents this session's caller must not see: both empty
    unless the caller is a guest. Read once per attached access."""
    caller = current(session)
    if caller is None or caller.role != Role.guest:
        return frozenset(), frozenset()
    cached = session.info.get(_HIDDEN_KEY)
    if cached is None or cached[0] is not caller:
        with unrestricted(session):
            ids = frozenset(session.scalars(guests.workspace_agents()))
            handles = frozenset(
                session.scalars(select(_accounts.c.handle).where(_accounts.c.id.in_(ids)))
            )
        cached = (caller, ids, handles)
        session.info[_HIDDEN_KEY] = cached
    return cached[1], cached[2]


# Keys whose text is an account's handle.
_HANDLE_KEYS = frozenset({"account", "agent", "assignee", "author_handle", "by_handle", "handle"})


def _collect_share_refs(
    value: Any,
    ids: frozenset[str],
    sharer_ids: set[str],
    att_comment_ids: set[str],
) -> None:
    if isinstance(value, list):
        for item in value:
            _collect_share_refs(item, ids, sharer_ids, att_comment_ids)
    elif isinstance(value, dict):
        shared_by = value.get("shared_by_id")
        if isinstance(shared_by, str) and shared_by and shared_by not in ids:
            sharer_ids.add(shared_by)
        if (
            value.get("uploaded_by") in ids
            and isinstance(value.get("comment_id"), str)
            and value["comment_id"]
        ):
            att_comment_ids.add(value["comment_id"])
        for v in value.values():
            if isinstance(v, (dict, list)):
                _collect_share_refs(v, ids, sharer_ids, att_comment_ids)


def _scrubbed(
    value: Any,
    ids: frozenset[str],
    handles: frozenset[str],
    sharers: dict[str, tuple[str, str]] | None = None,
    shared_att_by: dict[str, str] | None = None,
) -> Any:
    if isinstance(value, str):
        return None if value in ids else value
    if isinstance(value, list):
        return [
            _scrubbed(v, ids, handles, sharers, shared_att_by)
            for v in value
            if not (isinstance(v, str) and (v in ids or v in handles))
            and not (
                isinstance(v, dict)
                and (
                    v.get("id") in ids
                    or v.get("account_id") in ids
                    # A rule or view condition on it ("assignee is @my-agent").
                    or (isinstance(v.get("value"), str) and v["value"] in handles)
                )
            )
        ]
    if isinstance(value, dict):
        # A shared workspace-agent comment appears to guests under the sharer's name with no
        # hint of which agent wrote it, that an agent did, or that it was ever hidden.
        shared_by = value.get("shared_by_id")
        is_shared_agent_comment = (
            isinstance(shared_by, str) and bool(shared_by) and value.get("author_id") in ids
        )
        att_sharer: str | None = None
        if (
            shared_att_by
            and value.get("uploaded_by") in ids
            and isinstance(value.get("comment_id"), str)
        ):
            cand = shared_att_by.get(value["comment_id"])
            if cand and cand not in ids:
                att_sharer = cand

        out: dict[str, Any] = {}
        for k, v in value.items():
            if k in ("shared_by_id", "shared_at"):
                out[k] = None
                continue
            if is_shared_agent_comment:
                if k == "author_id":
                    out[k] = None if shared_by in ids else shared_by
                    continue
                if k == "author_handle":
                    out[k] = (
                        None
                        if shared_by in ids
                        else (sharers or {}).get(shared_by, (None, "person"))[0]
                    )
                    continue
                if k == "author_kind":
                    out[k] = (
                        "person"
                        if shared_by in ids
                        else (sharers or {}).get(shared_by, (None, "person"))[1]
                    )
                    continue
                if k in ("run_steps", "ask", "ask_json", "seen_at", "seen_by_id"):
                    out[k] = None
                    continue
            if att_sharer is not None and k == "uploaded_by":
                out[k] = att_sharer
                continue
            out[k] = (
                None
                if k in _HANDLE_KEYS and isinstance(v, str) and v in handles
                else _scrubbed(v, ids, handles, sharers, shared_att_by)
            )
        return out
    return value


def _sharer_lookup(
    session: Session,
    value: Any,
    ids: frozenset[str],
) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    sharer_ids: set[str] = set()
    att_comment_ids: set[str] = set()
    _collect_share_refs(value, ids, sharer_ids, att_comment_ids)
    shared_att_by: dict[str, str] = {}
    if att_comment_ids:
        with unrestricted(session):
            for cid, sby in session.execute(
                select(_comments.c.id, _comments.c.shared_by_id).where(
                    _comments.c.id.in_(att_comment_ids),
                    _comments.c.shared_by_id.is_not(None),
                    func.json_extract(_comments.c.ask_json, "$.questions").is_(None),
                )
            ):
                if sby:
                    shared_att_by[cid] = sby
                    if sby not in ids:
                        sharer_ids.add(sby)
    sharers: dict[str, tuple[str, str]] = {}
    if sharer_ids:
        with unrestricted(session):
            acct_cols = (_accounts.c.id, _accounts.c.handle, _accounts.c.kind, _accounts.c.role)
            for aid, handle, kind, role in session.execute(
                select(*acct_cols).where(_accounts.c.id.in_(sharer_ids))
            ):
                kval = getattr(kind, "value", kind)
                sharers[aid] = (
                    handle,
                    "guest" if kval == "person" and role == Role.guest else str(kval),
                )
    return sharers, shared_att_by


def scrub(session: Session, value: Any) -> Any:
    """`value` (JSON-ready: a snapshot, a view, a list of them) as this session's caller may
    read it. For a guest, a workspace agent's id becomes null, and so does its handle under a key
    that holds one (`_HANDLE_KEYS`); in a list, its id, its handle or an entry naming it
    (`{"id": ...}`, `{"account_id": ...}`, a condition's `{"value": ...}`) drops out. A shared
    workspace-agent comment is attributed to the person who shared it (`shared_by_id`) with all
    sharing/agent metadata stripped. Anyone else gets `value` itself."""
    ids, handles = hidden_agents(session)
    if not ids:
        return value
    sharers, shared_att_by = _sharer_lookup(session, value, ids)
    return _scrubbed(value, ids, handles, sharers, shared_att_by)


def guest_visible_comment(c: Any) -> Any:
    """SQL predicate: card comment `c` (ORM model or table columns) is visible to a guest —
    either not written by a workspace agent, or explicitly shared with guests (never a question),
    and never addressed to a workspace agent."""
    ws = guests.workspace_agents()
    return and_(
        or_(
            c.author_id.not_in(ws),
            and_(
                c.shared_by_id.is_not(None),
                func.json_extract(c.ask_json, "$.questions").is_(None),
            ),
        ),
        or_(c.assignee_id.is_(None), c.assignee_id.not_in(ws)),
    )


_GUEST_CRITERIA_BY_TABLE: dict[Table, tuple[Any, ...]] | None = None


def _guest_criteria_by_table() -> dict[Table, tuple[Any, ...]]:
    global _GUEST_CRITERIA_BY_TABLE
    if _GUEST_CRITERIA_BY_TABLE is None:
        opts = _guest_criteria()
        _GUEST_CRITERIA_BY_TABLE = {
            _comments: (opts[0],),
            _doc_comments: (opts[1],),
            ItemAssignee.__table__: (opts[2],),
            Watcher.__table__: (opts[3],),
            Reminder.__table__: (opts[4],),
            DocWake.__table__: (opts[5],),
            CommentReaction.__table__: (opts[6],),
            MessageReaction.__table__: (opts[7],),
            _events: (opts[8],),
            _attachments: (opts[9],),
            AttachmentBlob.__table__: (opts[10],),
        }
    return _GUEST_CRITERIA_BY_TABLE


def _guest_criteria() -> list[Any]:
    """A project's guests see no trace of a workspace agent: not its card or page comments
    (unless explicitly shared with guests), nor comments addressed to it, nor files pasted in
    unshared agent comments, nor its place among a card's assignees, nor anything it did in
    history. The cards themselves, including those it made, stay: they are the work
    (docs/collaboration.md)."""
    return [
        with_loader_criteria(
            Comment,
            lambda c: guest_visible_comment(c),
            include_aliases=True,
        ),
        with_loader_criteria(
            DocComment,
            lambda c: and_(
                c.author_id.not_in(guests.workspace_agents()),
                or_(c.assignee_id.is_(None), c.assignee_id.not_in(guests.workspace_agents())),
            ),
            include_aliases=True,
        ),
        with_loader_criteria(
            ItemAssignee,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            Watcher,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            Reminder,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            DocWake,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            CommentReaction,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            MessageReaction,
            lambda c: c.account_id.not_in(guests.workspace_agents()),
            include_aliases=True,
        ),
        with_loader_criteria(
            Event,
            lambda c: and_(c.actor_id.not_in(guests.workspace_agents()), _shown_to_guests(c)),
            include_aliases=True,
        ),
        with_loader_criteria(
            Attachment,
            lambda c: or_(
                c.comment_id.is_(None),
                _has(_seen_comments, c.comment_id, guest_visible_comment(_seen_comments.c)),
            ),
            include_aliases=True,
        ),
        with_loader_criteria(
            AttachmentBlob,
            lambda c: _has(
                _seen_attachments,
                c.attachment_id,
                or_(
                    _seen_attachments.c.comment_id.is_(None),
                    _has(
                        _seen_comments,
                        _seen_attachments.c.comment_id,
                        guest_visible_comment(_seen_comments.c),
                    ),
                ),
            ),
            include_aliases=True,
        ),
    ]


def _shown_to_guests(c: Any) -> Any:
    """An event (`c`: `events` columns) that tells a guest nothing of a workspace agent, whoever
    did it. One rule for history (`_guest_criteria`) and for the live gate
    (`EventGate._for_guest`): two lists of it drifted apart."""
    comment_id = func.json_extract(c.after_json, "$.comment_id")
    return and_(
        c.subject_id.is_not(None),  # nothing says what it is about
        ~_hidden_comment(c.subject_id),
        or_(comment_id.is_(None), ~_hidden_comment(comment_id)),
        ~_hidden_attachment_event(c),
        # A members-only message, on the card made from it too.
        ~_has(_seen_messages, c.subject_id, _seen_messages.c.members_only.is_(True)),
        # An older version recorded an edited page comment's text without saying which comment.
        ~and_(c.type == "doc.comment_edited", comment_id.is_(None)),
        ~_assigns_only_agents(c),
        ~_hidden_agent_transition(c),
    )


def _hidden_attachment_event(c: Any) -> Any:
    """An attachment event tied to an attachment belonging to a hidden (unshared) comment."""
    return and_(
        c.type.in_(("item.attachment_added", "item.attachment_removed")),
        _has(
            _seen_attachments,
            c.subject_id,
            and_(
                _seen_attachments.c.comment_id.is_not(None),
                _hidden_comment(_seen_attachments.c.comment_id),
            ),
        ),
    )


def shown_to_guest(session: Session, event_ids: Iterable[str]) -> set[str]:
    """Those of `event_ids` a guest's open stream passes on, for events about a card in a list
    the guest sees (`EventGate._for_guest`, asked for many at once)."""
    c = _events.c
    by_agent = func.coalesce(c.actor_id, "").in_(guests.workspace_agents())
    edits = or_(*(c.type.startswith(p) for p in EventGate._AGENT_EDITS))
    shown = select(c.id).where(
        c.id.in_(list(event_ids)), or_(~by_agent, edits), _shown_to_guests(c)
    )
    with unrestricted(session):
        return set(session.scalars(shown))


def _hidden_agent_transition(c: Any) -> Any:
    """Guest-invisible agent activity recorded with someone else as the event actor."""
    hidden = guests.workspace_agents()
    hidden_handles = select(_accounts.c.handle).where(_accounts.c.id.in_(hidden))
    targets = func.json_each(c.after_json, "$.for").table_valued("value").alias("run_targets")
    targets_only_hidden = and_(
        exists(select(targets.c.value).where(targets.c.value.in_(hidden))),
        ~exists(select(targets.c.value).where(targets.c.value.not_in(hidden))),
    )
    queued = func.json_each(c.after_json, "$.queued").table_valued("value").alias("wake_queued")
    # An agent whose runner is offline is named only here.
    missed = (
        func.json_each(c.after_json, "$.capability_mismatches")
        .table_valued("value")
        .alias("wake_missed")
    )
    missed_id = func.json_extract(missed.c.value, "$.account_id")
    wake_only_hidden = and_(
        or_(
            exists(select(targets.c.value).where(targets.c.value.in_(hidden))),
            exists(select(queued.c.value).where(queued.c.value.in_(hidden))),
            exists(select(missed.c.value).where(missed_id.in_(hidden))),
        ),
        ~exists(select(targets.c.value).where(targets.c.value.not_in(hidden))),
        ~exists(select(queued.c.value).where(queued.c.value.not_in(hidden))),
        ~exists(select(missed.c.value).where(missed_id.not_in(hidden))),
    )
    mentions = (
        func.json_each(c.after_json, "$.mentions").table_valued("value").alias("doc_mentions")
    )
    reply_to = (
        func.json_each(c.after_json, "$.reply_to").table_valued("value").alias("doc_reply_to")
    )
    doc_mentions_only_hidden = and_(
        c.type == "doc.mentioned",
        exists(select(mentions.c.value).where(mentions.c.value.in_(hidden_handles))),
        ~exists(select(mentions.c.value).where(mentions.c.value.not_in(hidden_handles))),
        ~exists(select(reply_to.c.value)),
    )
    work_starts = _events.alias("work_starts")
    work_agent = func.json_extract(c.after_json, "$.agent_id")

    def about(snapshot: Any, key: str) -> Any:
        return func.coalesce(func.json_extract(snapshot, f"$.{key}"), "").in_(hidden)

    return or_(
        c.type.in_(("comment.shared", "comment.unshared")),
        and_(
            c.type.in_(("item.reminder", "item.reminder_set", "item.reminder_removed")),
            or_(about(c.after_json, "account_id"), about(c.before_json, "account_id")),
        ),
        and_(
            c.type.in_(("comment.assigned", "doc.comment_assigned")),
            about(c.after_json, "assignee_id"),
        ),
        and_(
            c.type.in_(("item.retries_paused", "item.retries_resumed")),
            about(c.after_json, "agent_id"),
        ),
        and_(
            c.type == "item.reported",
            or_(
                func.coalesce(func.json_extract(c.after_json, "$.by"), "").in_(hidden),
                and_(
                    func.coalesce(func.json_extract(c.after_json, "$.state"), "") == "idle",
                    func.coalesce(func.json_extract(c.before_json, "$.by"), "").in_(hidden),
                ),
            ),
        ),
        and_(
            c.type.in_(("item.run_requested", "item.stop_requested", "item.approval_decided")),
            targets_only_hidden,
        ),
        and_(
            c.type.in_(("doc.mentioned_agent", "message.mentioned_agent")),
            wake_only_hidden,
        ),
        and_(
            c.type.in_(("doc.agent_turn", "message.agent_turn")),
            func.coalesce(func.json_extract(c.after_json, "$.agent"), "").in_(hidden),
        ),
        doc_mentions_only_hidden,
        and_(
            c.type == "item.work_finished",
            or_(
                func.coalesce(work_agent, "").in_(hidden),
                and_(
                    work_agent.is_(None),
                    func.coalesce(func.json_extract(c.after_json, "$.reconciled"), 0) != 0,
                    ~exists(
                        select(work_starts.c.id).where(
                            work_starts.c.id == func.json_extract(c.after_json, "$.through"),
                            work_starts.c.type == "item.work_started",
                            work_starts.c.actor_id.is_not(None),
                            work_starts.c.actor_id.not_in(hidden),
                        )
                    ),
                ),
            ),
        ),
    )


def _assigns_only_agents(c: Any) -> Any:
    """An `item.assigned` event (`c`: `events` columns) whose only change is a workspace agent
    joining or leaving the card: with the agent scrubbed it says nothing, so a guest is not
    shown it."""
    handles = select(_accounts.c.handle).where(_accounts.c.id.in_(guests.workspace_agents()))
    added = func.json_each(c.after_json).table_valued("value").alias("assigned_after")
    was = func.json_each(c.before_json).table_valued("value").alias("assigned_before")
    kept = func.json_each(c.before_json).table_valued("value").alias("assigned_kept")
    now = func.json_each(c.after_json).table_valued("value").alias("assigned_now")
    return and_(
        c.type == "item.assigned",
        ~exists(
            select(added.c.value).where(
                added.c.value.not_in(select(kept.c.value)), added.c.value.not_in(handles)
            )
        ),
        ~exists(
            select(was.c.value).where(
                was.c.value.not_in(select(now.c.value)), was.c.value.not_in(handles)
            )
        ),
    )


def _hidden_comment(comment_id: Any) -> Any:
    """SQL: `comment_id` is a card or page comment by or addressed to a workspace agent (unless
    explicitly shared with guests): hidden from guests, with its events whoever they are by. A
    deleted unshared card comment stays hidden: its row is gone, so its `comment.deleted` event
    says."""
    agents = guests.workspace_agents
    gone = _events.c.before_json
    return or_(
        _has(_seen_comments, comment_id, ~guest_visible_comment(_seen_comments.c)),
        _has(
            _seen_doc_comments,
            comment_id,
            or_(
                _seen_doc_comments.c.assignee_id.in_(agents()),
                _seen_doc_comments.c.author_id.in_(agents()),
            ),
        ),
        comment_id.in_(
            select(_events.c.subject_id).where(
                _events.c.type == "comment.deleted",
                or_(
                    func.json_extract(gone, "$.assignee_id").in_(agents()),
                    and_(
                        func.json_extract(gone, "$.author_id").in_(agents()),
                        func.json_extract(gone, "$.shared_by_id").is_(None),
                    ),
                ),
            )
        ),
    )


# --- Write check -----------------------------------------------------------------------------

# Personal bookkeeping a viewer may do on what they can see.
_VIEW_MODELS = frozenset(
    {
        "Watcher",
        "ItemRead",
        "Reminder",
        "InboxState",
        "InboxMark",
        "ChannelRead",
        "Favorite",
        "PushSubscription",
    }
)
_COMMENT_MODELS = frozenset(
    {
        "Comment",
        "CommentReaction",
        "CommentRun",
        "Message",
        "MessageFile",
        "MessageReaction",
        "ChatWake",
        "DocComment",
        "DocWake",
    }
)
# Global rows a guest may still write (their own preferences, tags they put on shared items).
_GUEST_GLOBAL = frozenset(
    {
        "Account",
        "Token",
        "CalendarFeed",
        "Template",
        "Tag",
        "Favorite",
        "InboxState",
        "InboxMark",
        "PushSubscription",
        "Reminder",
        "View",
        "ChannelRead",
    }
)
_COMMENT_TYPES = (
    "item.commented",
    "comment.",
    "message.",
    "reaction.",
    "doc.commented",
    "doc.comment_",
)
_VIEW_TYPES = ("item.watched", "item.unwatched", "item.read", "reminder.", "inbox.")


def _need(obj: Any) -> int:
    name = type(obj).__name__
    if name in _VIEW_MODELS:
        return VIEW
    if name in _COMMENT_MODELS:
        return COMMENT
    return EDIT


def _need_for_type(type_: str) -> int:
    if type_.startswith(_VIEW_TYPES):
        return VIEW
    if type_.startswith(_COMMENT_TYPES):
        return COMMENT
    return EDIT


def _item_list(session: Session, item_id: str) -> str | None:
    # No autoflush: the change being checked is half made (fields set, event not recorded
    # yet), so loading the item must not flush it (a flush here raises WriteWithoutEvent).
    with session.no_autoflush:
        item = session.get(Item, item_id)
    if item is not None:
        return item.list_id
    # A row from this same change that the filter has not been told about yet, or an item
    # the caller cannot see (then it is absent and the check fails).
    return None


# The place of a page that is gone: a list nobody restricted sees. `(None, None)` would be the
# workspace itself, which every member reads.
NO_PLACE = ("", "")


def doc_place(session: Session, doc: Doc | str | None) -> tuple[str | None, str | None]:
    """The `(section_id, list_id)` of a page's top page, read past the caller's filter (a
    page being created in this change is found among the session's new objects), or `NO_PLACE`
    for one that no longer exists."""
    seen: set[str] = set()
    # No autoflush: a change mid-way (fields set, event not yet recorded) must not flush here.
    with unrestricted(session), session.no_autoflush:
        while doc is not None:
            if isinstance(doc, str):
                doc_id = doc
                doc = session.get(Doc, doc_id) or next(
                    (o for o in session.new if isinstance(o, Doc) and o.id == doc_id), None
                )
                if doc is None:
                    return NO_PLACE
                continue
            if doc.parent_id is None or doc.id in seen:
                return doc.section_id, doc.list_id
            seen.add(doc.id)
            doc = doc.parent_id
    return None, None


def _deny(need: int, where: str) -> Forbidden:
    return Forbidden(f"you need {LEVEL_NAME[need]} access to {where}")


def check_object(
    session: Session, obj: Any, *, field_name: str | None = None, value: Any = None
) -> None:
    """Raise `Forbidden` unless the session's caller may write `obj` (`field_name`/`value`
    for a `set`, so a move checks the destination too)."""
    access: Access | None = session.info.get(ACCESS_KEY)
    if access is None:
        return
    if isinstance(obj, AgentConnection):
        if obj.account_id != access.account_id and not access.is_admin:
            with session.no_autoflush:
                target = session.get(Account, obj.account_id)
            if target is None or target.owner_account_id != access.account_id:
                raise Forbidden(
                    "only this account, its owning member, or a manager can change a connection"
                )
        return  # Exact bound credential is enforced by the connection service.
    if isinstance(obj, Token):
        if obj.account_id == access.account_id:
            return  # revoking your own token is always allowed, even with a read token
        if access.is_admin:
            return
        if access.cap < _need(obj):
            raise Forbidden(f"this token can only {LEVEL_NAME[access.cap]}")
        with session.no_autoflush, unrestricted(session):
            target = session.get(Account, obj.account_id)
        if (
            target is not None
            and target.kind == AccountKind.agent
            and target.owner_account_id == access.account_id
        ):
            return
        if (
            field_name in ("revoked_at", "expires_at")
            and obj.browser_session
            and _partner_guest_in_scope(
                session,
                access,
                obj.account_id,
                require_no_other_shares=(
                    not _token_within_sections(obj, access.partner_sections())
                ),
            )
        ):
            return
        raise Forbidden("only an owner, admin, or the account itself can change tokens")
    need = _need(obj)
    if access.cap < need:
        raise Forbidden(f"this token can only {LEVEL_NAME[access.cap]}")
    if access.lists is None:
        return
    if isinstance(obj, Section):
        if field_name == "private" and not access.is_admin:
            raise Forbidden("only an owner or admin can change privacy")
        if field_name == "position" and (access.role == Role.guest or access.limited):
            raise Forbidden("guests and limited tokens cannot reorder global sections")
        if obj.id in (access.sections or {}) or field_name is not None:
            if access.section_level(obj.id) < EDIT:
                raise _deny(EDIT, "change this section")
            return
        if access.role == Role.guest or access.limited:
            raise Forbidden("guests and list-limited tokens cannot create sections")
        return
    if isinstance(obj, List):
        if field_name == "private" and not access.is_admin:
            raise Forbidden("only an owner or admin can change privacy")
        if field_name is None:
            if access.section_level(obj.section_id) < EDIT and access.list_level(obj.id) < EDIT:
                raise _deny(EDIT, "add lists to this section")
            return
        if access.list_level(obj.id) < EDIT:
            raise _deny(EDIT, "change this list")
        if field_name == "section_id":
            if access.section_level(obj.section_id) < EDIT:
                raise _deny(EDIT, "move lists out of this section")
            if access.section_level(value) < EDIT:
                raise _deny(EDIT, "move lists into that section")
        return
    if isinstance(obj, Message | MessageFile | ChannelRead | ChatWake):
        if access.channel_level(obj.channel) < need:
            raise _deny(need, "post in this channel")
        return
    if isinstance(obj, MessageReaction):
        msg = session.get(Message, obj.message_id)
        if msg is None or access.channel_level(msg.channel) < need:
            raise _deny(need, "react in this channel")
        return
    if isinstance(obj, Item):
        if access.list_level(obj.list_id) < need:
            raise _deny(need, "change items in this list")
        if field_name == "list_id" and access.list_level(value) < EDIT:
            raise _deny(EDIT, "move items into that list")
        if access.role == Role.guest and _steers(session, obj, field_name, value):
            refuse_steering(session, [obj.id])
        return
    if isinstance(obj, InboxState | InboxMark):
        return
    if isinstance(obj, Automation):
        # A rule acts on every item in its scope as the system agent, so its scope must be
        # one the caller may edit; a rule for the whole workspace would reach private lists.
        check_scope(session, obj.list_id, obj.section_id, "automations")
        if field_name in ("list_id", "section_id") and value is not None:
            check_scope(
                session,
                value if field_name == "list_id" else None,
                value if field_name == "section_id" else None,
                "automations",
            )
        return
    if isinstance(obj, CommentReaction):
        with session.no_autoflush:
            comment = session.get(Comment, obj.comment_id)
        if comment is None or access.list_level(_item_list(session, comment.item_id)) < need:
            raise _deny(need, "react in this list")
        return
    if isinstance(obj, ItemCustomFieldValue):
        if access.list_level(_item_list(session, obj.item_id)) < need:
            raise _deny(need, "change this task")
        with session.no_autoflush:
            field = session.get(ListCustomField, obj.field_id) or next(
                (o for o in session.new if isinstance(o, ListCustomField) and o.id == obj.field_id),
                None,
            )
        if field is None or access.list_level(field.list_id) < need:
            raise _deny(need, "change this list")
        return
    if isinstance(obj, Doc | DocVersion | DocFile | DocComment | DocWake | DocLink | DocTag):
        if access.doc_level(doc_place(session, obj if isinstance(obj, Doc) else obj.doc_id)) < need:
            raise _deny(need, "change this doc")
        return
    item_id = getattr(obj, "item_id", None)
    if item_id is None and isinstance(obj, ItemLink):
        item_id = obj.from_item_id
    if item_id is None and isinstance(obj, AttachmentBlob):
        # The bytes follow their attachment's task; both rows arrive in one change, so the
        # attachment may still be pending (not yet in the identity map).
        att = next(
            (a for a in session.new if isinstance(a, Attachment) and a.id == obj.attachment_id),
            None,
        )
        if att is None:
            with session.no_autoflush:
                att = session.get(Attachment, obj.attachment_id)
        item_id = att.item_id if att is not None else None
        if item_id is None:
            raise _deny(need, "change this task")
    if item_id is not None:
        if access.list_level(_item_list(session, item_id)) < need:
            raise _deny(need, "change this task")
        if access.role == Role.guest and isinstance(obj, Checklist | ChecklistItem):
            refuse_steering(session, [item_id])
        if (
            isinstance(obj, ItemLink)
            and obj.kind == LinkKind.blocks
            # The other end is the task this one holds up: that is a change to it too.
            and access.list_level(_item_list(session, obj.to_item_id)) < need
        ):
            raise _deny(need, "block or unblock that task")
        return
    list_id = getattr(obj, "list_id", None)
    if list_id is not None:
        if access.list_level(list_id) < need:
            raise _deny(need, "change this list")
        if field_name == "list_id" and access.list_level(value) < need:
            raise _deny(need, "move this into that list")  # e.g. a recurrence rule
        return
    if isinstance(obj, WorkspaceSetting):
        if not access.is_admin:
            raise Forbidden("only an owner or admin can change workspace settings")
        return
    if isinstance(obj, Share):
        if access.is_admin:
            return
        if _partner_may_write_share(session, access, obj, field_name=field_name, value=value):
            return
        raise Forbidden("only an owner or admin can share")
    if isinstance(obj, Invitation):
        if access.is_admin:
            return
        if (
            obj.account_id == access.account_id
            and obj.created_by == access.account_id
            and obj.section_id is None
        ):
            return
        if (
            obj.section_id is not None
            and access.is_partner(obj.section_id)
            and obj.role == Role.guest
            and obj.level != ShareLevel.partner
            and obj.account_id != access.account_id
            and _partner_may_write_invitation(session, access, obj, field_name=field_name)
        ):
            return
        if (
            obj.section_id is None
            and obj.role == Role.guest
            and field_name == "revoked_at"
            and _partner_guest_in_scope(
                session, access, obj.account_id, require_no_other_shares=True
            )
        ):
            return
        raise Forbidden("only an owner or admin can manage invitations")
    if isinstance(obj, Account):
        if (
            obj.id == access.account_id
            or access.is_admin
            or (obj.kind == AccountKind.agent and obj.owner_account_id == access.account_id)
        ):
            return
        if (
            access.partner_sections()
            and obj.kind == AccountKind.person
            and obj.role == Role.guest
            and (
                (field_name is None and (sa_inspect(obj).transient or obj in session.new))
                or (
                    field_name in ("email", "email_verified")
                    and _partner_guest_in_scope(session, access, obj.id, require_unjoined=True)
                )
            )
        ):
            return
        raise Forbidden("only an owner or admin can change other accounts")
    if access.role == Role.guest and type(obj).__name__ not in _GUEST_GLOBAL:
        raise Forbidden("guests can only work inside the lists shared with them")


def _token_within_sections(token: Token, allowed_sections: frozenset[str]) -> bool:
    """Whether `token` is structurally pinned via `limit_json.section_ids` strictly within
    `allowed_sections` (so modifying or revoking it cannot affect any other section)."""
    if not allowed_sections or not isinstance(token.limit_json, dict):
        return False
    sec_ids = token.limit_json.get("section_ids")
    if not isinstance(sec_ids, list | tuple) or not sec_ids:
        return False
    return all(isinstance(sid, str) and sid in allowed_sections for sid in sec_ids)


def _partner_has_other_section_shares(
    session: Session, account_id: str, allowed_sections: frozenset[str]
) -> bool:
    """Whether `account_id` holds any Share outside `allowed_sections`."""
    sec_list = list(allowed_sections)
    if (
        session.scalar(
            select(Share.id)
            .where(
                Share.account_id == account_id,
                Share.scope_kind == "section",
                Share.scope_id.notin_(sec_list),
            )
            .limit(1)
        )
        is not None
    ):
        return True
    return (
        session.scalar(
            select(Share.id)
            .join(List, List.id == Share.scope_id)
            .where(
                Share.account_id == account_id,
                Share.scope_kind == "list",
                List.section_id.notin_(sec_list),
            )
            .limit(1)
        )
        is not None
    )


def _partner_guest_in_scope(
    session: Session,
    access: Access,
    account_id: str,
    *,
    require_no_other_shares: bool = False,
    require_unjoined: bool = False,
) -> bool:
    """Whether `account_id` is a non-partner guest person belonging to at least one of the
    caller's partner sections (via a Share or non-partner guest Invitation there)."""
    partner_secs = access.partner_sections()
    if not partner_secs or account_id == access.account_id:
        return False
    sec_list = list(partner_secs)
    with session.no_autoflush, unrestricted(session):
        target = session.get(Account, account_id)
        if target is None or target.kind != AccountKind.person or target.role != Role.guest:
            return False
        is_partner_here = (
            session.scalar(
                select(Share.id)
                .where(
                    Share.account_id == account_id,
                    Share.scope_kind == "section",
                    Share.scope_id.in_(sec_list),
                    Share.level == ShareLevel.partner,
                )
                .limit(1)
            )
            is not None
        )
        if is_partner_here:
            return False
        in_section = (
            session.scalar(
                select(Share.id)
                .where(
                    Share.account_id == account_id,
                    Share.scope_kind == "section",
                    Share.scope_id.in_(sec_list),
                )
                .limit(1)
            )
            is not None
            or session.scalar(
                select(Share.id)
                .join(List, List.id == Share.scope_id)
                .where(
                    Share.account_id == account_id,
                    Share.scope_kind == "list",
                    List.section_id.in_(sec_list),
                )
                .limit(1)
            )
            is not None
            or session.scalar(
                select(Invitation.id)
                .where(
                    Invitation.account_id == account_id,
                    Invitation.section_id.in_(sec_list),
                    Invitation.role == Role.guest,
                    or_(Invitation.level.is_(None), Invitation.level != ShareLevel.partner),
                )
                .limit(1)
            )
            is not None
        )
        if not in_section:
            return False
        if require_no_other_shares and _partner_has_other_section_shares(
            session, account_id, partner_secs
        ):
            return False
        if require_unjoined:
            if target.password_hash is not None:
                return False
            if (
                session.scalar(select(Token.id).where(Token.account_id == account_id).limit(1))
                is not None
            ):
                return False
            if _partner_has_other_section_shares(session, account_id, partner_secs):
                return False
            if (
                session.scalar(
                    select(Invitation.id)
                    .where(
                        Invitation.account_id == account_id,
                        Invitation.section_id.is_not(None),
                        Invitation.section_id.notin_(sec_list),
                        Invitation.revoked_at.is_(None),
                    )
                    .limit(1)
                )
                is not None
            ):
                return False
    return True


def _partner_may_write_invitation(
    session: Session, access: Access, obj: Invitation, *, field_name: str | None = None
) -> bool:
    """For a section-scoped non-partner guest invitation in a partner section: allow revoking an
    existing guest's invitation, and allow creating a new invitation only for an unjoined guest
    with no access outside this section who has never been invited or shared by anyone else."""
    if obj.section_id is None:
        return False
    with session.no_autoflush, unrestricted(session):
        target = session.get(Account, obj.account_id)
        if target is None or target.kind != AccountKind.person or target.role != Role.guest:
            return False
        if (
            session.scalar(
                select(Share.id)
                .where(
                    Share.account_id == obj.account_id,
                    Share.scope_kind == "section",
                    Share.scope_id == obj.section_id,
                    Share.level == ShareLevel.partner,
                )
                .limit(1)
            )
            is not None
        ):
            return False
        if field_name == "revoked_at":
            return True
        if field_name is not None:
            return False
        if target.password_hash is not None:
            return False
        if (
            session.scalar(select(Token.id).where(Token.account_id == obj.account_id).limit(1))
            is not None
        ):
            return False
        allowed = frozenset({obj.section_id})
        if _partner_has_other_section_shares(session, obj.account_id, allowed):
            return False
        if (
            session.scalar(
                select(Share.id)
                .where(
                    Share.account_id == obj.account_id,
                    or_(Share.created_by.is_(None), Share.created_by != access.account_id),
                )
                .limit(1)
            )
            is not None
        ):
            return False
        if (
            session.scalar(
                select(Invitation.id)
                .where(
                    Invitation.account_id == obj.account_id,
                    or_(
                        Invitation.created_by.is_(None),
                        Invitation.created_by != access.account_id,
                    ),
                )
                .limit(1)
            )
            is not None
        ):
            return False
        if (
            session.scalar(
                select(Invitation.id)
                .where(
                    Invitation.account_id == obj.account_id,
                    Invitation.section_id.is_not(None),
                    Invitation.section_id != obj.section_id,
                    Invitation.revoked_at.is_(None),
                )
                .limit(1)
            )
            is not None
        ):
            return False
    return True


def _partner_may_write_share(
    session: Session,
    access: Access,
    obj: Share,
    *,
    field_name: str | None = None,
    value: Any = None,
) -> bool:
    """Whether a partner on a private section may change or revoke `obj`: only for an active
    guest person (never self, owner, admin, member, agent, or another partner), never granting
    or removing `partner`, and only within the partner's section."""
    if obj.account_id == access.account_id:
        return False
    if obj.level == ShareLevel.partner or value == ShareLevel.partner:
        return False
    with session.no_autoflush, unrestricted(session):
        target = session.get(Account, obj.account_id)
        if target is None or target.kind != AccountKind.person or target.role != Role.guest:
            return False
        if obj.scope_kind == "section":
            return access.is_partner(obj.scope_id)
        if (
            obj.scope_kind == "list"
            and field_name is None
            and not sa_inspect(obj).transient
            and obj not in session.new
        ):
            lst = session.get(List, obj.scope_id)
            return lst is not None and access.is_partner(lst.section_id)
    return False


# What a workspace agent's task asks and when it runs (service/guests.py): a guest changes none
# of it (`_steers` has the fields that steer only when they change a certain way).
_STEERING = (
    "title",
    "body_md",
    "acceptance_md",
    "due_at",
    "due_date_only",
    "start_at",
    "parked_until",
    "parked_note",
    "recurrence_id",
    "occurrence_at",
)
_RETURNS = ("completed_at", "archived_at", "trashed_at")  # to null: back in the agent's queue


def _steers(session: Session, item: Item, field_name: str | None, value: Any) -> bool:
    if field_name is None:
        # A body save assigns first and records after (`covers`): read the pending change.
        state = sa_inspect(item)
        return any(state.attrs[f].history.has_changes() for f in _STEERING) or any(
            state.attrs[f].history.has_changes() and getattr(item, f) is None for f in _RETURNS
        )
    if field_name in _RETURNS:
        return value is None
    if field_name == "status_id":
        return _closed(session, item.status_id) and not _closed(session, value)
    if field_name in ("parked_until", "parked_note") and value is None:
        return not _closed(session, item.status_id)  # closing a card tidies these away
    if field_name == "waiting_on_account_id" and value is None:
        # Whoever the task waits on may answer; for anyone else it takes away what holds it.
        me = session.info[ACCESS_KEY].account_id
        return item.waiting_on_account_id != me and not _closed(session, item.status_id)
    return field_name in _STEERING


def _closed(session: Session, status_id: str | None) -> bool:
    with session.no_autoflush:
        status = session.get(Status, status_id) if status_id else None
    return status is not None and status.kind in (StatusKind.done, StatusKind.cancelled)


def refuse_steering(session: Session, item_ids: Iterable[str]) -> None:
    """Refuse a guest's change when a workspace agent is assigned to any of these tasks."""
    # No autoflush: the change being checked is still pending (a body version not yet covered).
    with unrestricted(session), session.no_autoflush:
        assigned = session.scalar(
            select(ItemAssignee.item_id)
            .where(
                ItemAssignee.item_id.in_(list(item_ids)),
                ItemAssignee.account_id.in_(guests.workspace_agents()),
            )
            .limit(1)
        )
    if assigned is not None:
        # Worded without naming anyone: a guest does not see who works the task.
        raise Forbidden(
            "the workspace's members set what this task asks and when it runs; "
            "comment to suggest a change"
        )


def check_record(session: Session, type_: str, item_id: str | None) -> None:
    """A `record()` with no covered object: check the item it names, by event type."""
    access: Access | None = session.info.get(ACCESS_KEY)
    if access is None or item_id is None:
        return
    need = _need_for_type(type_)
    if access.cap < need:
        raise Forbidden(f"this token can only {LEVEL_NAME[access.cap]}")
    if access.lists is not None and access.list_level(_item_list(session, item_id)) < need:
        raise _deny(need, "change this task")


# Digest snapshots contain references outside their outer account subject. Never authorize
# these by subject alone, and never reuse historical aggregate counts for a restricted reader.
DIGEST_GROUPS = ("overdue", "today", "waiting")


def digest_snapshot(session: Session, body: Any, caller: Access | None) -> dict[str, Any]:
    if caller is None or caller.unrestricted:
        return body if isinstance(body, dict) else {}
    body = body if isinstance(body, dict) else {}
    all_groups = (*DIGEST_GROUPS, "decide")
    groups = {
        key: [r for r in body.get(key, []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
        if isinstance(body.get(key), list)
        else []
        for key in all_groups
    }
    questions = [
        row
        for row in (body.get("questions") or [])
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    ]
    ids = {r["id"] for rows in groups.values() for r in rows} | {r["id"] for r in questions}
    # Explicit SQL, not Session.get(): a previously loaded item may still be in the identity
    # map after a move or revocation. Missing/deleted references fail closed as well.
    visible = (
        set(
            session.scalars(
                select(_items.c.id).where(
                    _items.c.id.in_(ids), _items.c.list_id.in_(list(caller.lists or {}))
                )
            )
        )
        if ids
        else set()
    )
    safe = {}
    for key, rows in groups.items():
        seen = set()
        safe[key] = []
        for row in rows:
            if row["id"] in visible and row["id"] not in seen:
                seen.add(row["id"])
                safe[key].append(
                    {k: row[k] for k in ("id", "title", "due_at", "priority") if k in row}
                )
    out: dict[str, Any] = {
        "date": body.get("date"),
        "counts": {k: len(safe[k]) for k in DIGEST_GROUPS},
        **{k: safe[k] for k in DIGEST_GROUPS},
    }
    if safe["decide"]:
        out["decide"] = safe["decide"]
    raw_projects = body.get("projects_without_next_step")
    if isinstance(raw_projects, list):
        visible_secs = {
            p["id"]: p["name"]
            for p in raw_projects
            if isinstance(p, dict)
            and isinstance(p.get("id"), str)
            and isinstance(p.get("name"), str)
            and caller.section_level(p["id"]) >= EDIT
        }
        if visible_secs:
            out["projects_without_next_step"] = [
                {"id": sid, "name": name} for sid, name in visible_secs.items()
            ]
    if questions:
        comment_ids = [r["comment_id"] for r in questions if isinstance(r.get("comment_id"), str)]
        with reading_as(session, caller):
            task_asks = set(
                session.execute(
                    select(Comment.item_id, Comment.id).where(Comment.id.in_(comment_ids))
                )
            )
            doc_asks = set(
                session.execute(
                    select(DocComment.doc_id, DocComment.id).where(DocComment.id.in_(comment_ids))
                )
            )
        out["questions"] = [
            {
                k: row[k]
                for k in ("id", "comment_id", "title", "question", "at", "age_minutes", "doc_id")
                if k in row
            }
            for row in questions
            if (
                (row["id"], row.get("comment_id")) in doc_asks and row["id"] == row["doc_id"]
                if "doc_id" in row
                else row["id"] in visible and (row["id"], row.get("comment_id")) in task_asks
            )
        ]
    return out


# --- Webhook addresses in automation rules --------------------------------------------------


def webhook_host(url: str) -> str:
    """`scheme://host[:port]` of a webhook address: what a reader who may not see it gets."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"


def masked_hook_urls(value: Any) -> Any:
    """`value` with every `webhook` action's `url` cut to its host (`webhook_host`)."""
    if isinstance(value, list):
        return [masked_hook_urls(v) for v in value]
    if isinstance(value, dict):
        if value.get("type") == "webhook" and isinstance(value.get("url"), str):
            return {**value, "url": webhook_host(value["url"])}
        return {k: masked_hook_urls(v) for k, v in value.items()}
    return value


def reads_hook_urls(session: Session, author_id: str | None) -> bool:
    """Whether this session's caller reads an automation rule's webhook addresses in full. An
    address often carries a secret, so it is the rule's author's and the admins' (Slate's own
    session, with no caller, reads everything)."""
    found = caller(session)
    return found is None or found.is_admin or found.account_id == author_id


def hook_urls_for(
    session: Session, reader_id: str | None, rule_id: str | None, before: Any, after: Any
) -> tuple[Any, Any]:
    """An `automation.*` event's `before` and `after` as `reader_id` may read them (None: an
    admin or Slate's own session, which read everything)."""
    if reader_id is None:
        return before, after
    masked = masked_hook_urls(before), masked_hook_urls(after)
    if masked == (before, after):
        return before, after
    author = next(
        (s["created_by"] for s in (after, before) if isinstance(s, dict) and s.get("created_by")),
        None,
    )
    if author is None and rule_id:
        with unrestricted(session):
            author = session.scalar(select(Automation.created_by).where(Automation.id == rule_id))
    return (before, after) if author == reader_id else masked


def _escalation_source(session: Session, after: Any) -> Event | None:
    source_id = after.get("event_id") if isinstance(after, dict) else None
    if not isinstance(source_id, str):
        return None
    return session.scalar(
        select(Event).where(Event.id == source_id, Event.type != "inbox.escalated")
    )


_HANDLE_TOKEN_RE = re.compile(r"(?<![\w@])@([a-z][a-z0-9_-]{1,31})(?![\w-])", re.IGNORECASE)


def scrub_excerpt(
    session: Session,
    text: str | None,
    *,
    author_id: str | None = None,
    shared: bool = False,
    max_len: int = 140,
) -> str | None:
    """First words of a comment, question, or chat message as this session's caller may read it.

    A guest never receives an excerpt written by a hidden workspace agent (unless that answer was
    explicitly shared with guests), and hidden workspace-agent `@handles` are removed.
    """
    if not text or not text.strip():
        return None
    hidden_ids, hidden_handles = hidden_agents(session)
    if hidden_ids and author_id in hidden_ids and not shared:
        return None
    cleaned = text
    if hidden_handles:
        low_handles = {h.lower() for h in hidden_handles}
        cleaned = _HANDLE_TOKEN_RE.sub(
            lambda m: "" if m.group(1).lower() in low_handles else m.group(0), cleaned
        )
    flat = " ".join(cleaned.split())
    if not flat:
        return None
    if len(flat) <= max_len:
        return flat
    return flat[: max_len - 1].rstrip() + "…"


def _scrub_mention(type_: str, after: Any, handles: frozenset[str]) -> Any:
    """Drop hidden workspace-agent entries from the per-handle `excerpts` / `anchors` maps of
    `doc.mentioned` / `doc.mentioned_agent` events, and replace the top-level `excerpt` when it
    carried a hidden handle so a guest never sees a workspace agent. `capability_mismatches` is
    there only when an agent could not be reached, so an emptied one goes too: it would say one
    was named."""
    if not handles or not isinstance(after, dict):
        return after
    if type_.endswith(".mentioned_agent") and after.get("capability_mismatches") == []:
        after = {k: v for k, v in after.items() if k != "capability_mismatches"}
    if type_ not in ("doc.mentioned", "doc.mentioned_agent"):
        return after
    low_handles = {h.lower() for h in handles}
    out = dict(after)
    changed = False
    for key in ("excerpts", "anchors"):
        mapping = out.get(key)
        if isinstance(mapping, dict):
            filtered = {
                k: v
                for k, v in mapping.items()
                if not (isinstance(k, str) and k.lower() in low_handles)
            }
            if len(filtered) != len(mapping):
                out[key] = filtered
                changed = True
    excerpt = out.get("excerpt")
    if isinstance(excerpt, str):
        low = excerpt.lower()
        if any(f"@{h}" in low for h in low_handles):
            excerpts = out.get("excerpts")
            out["excerpt"] = next(iter(excerpts.values()), "") if isinstance(excerpts, dict) else ""
            changed = True
    return out if changed else after


# How a person signs in: never in an event, nor shown from one an older version recorded.
IDENTITY_COLUMNS = frozenset({"email", "oidc_issuer", "oidc_sub"})


_LINK_TYPES = ("item.linked", "item.unlinked", "item.blocked", "item.unblocked")
_SAID_TYPES = ("message.posted", "message.edited", "message.deleted")


def _visible_links(session: Session, reader: Access | None, value: Any) -> Any:
    """A link event's snapshot without the ids of tasks in lists `reader` cannot see."""
    if reader is None or reader.lists is None or not isinstance(value, dict):
        return value

    def shown(item_id: Any) -> bool:
        return reader.list_level(_item_list(session, item_id)) > 0

    return {
        k: [i for i in v if shown(i)]
        if isinstance(v, list)
        else (v if k != "item_id" or shown(v) else None)
        for k, v in value.items()
    }


def _message_gone(session: Session, message_id: str | None, reader: Access | None) -> bool:
    """Whether a chat message was deleted, for a reader who is no admin: deleting is how a post
    with something in it that should not be there is taken back."""
    if reader is None or reader.is_admin or message_id is None:
        return False
    with unrestricted(session):
        return (
            session.scalar(select(_messages.c.deleted_at).where(_messages.c.id == message_id))
            is not None
        )


def _unsaid(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return {k: v for k, v in value.items() if k not in ("body_md", "files", "mentions")}


def without_identity(value: Any) -> Any:
    """An account or invitation snapshot without the person's sign-in identity."""
    if not isinstance(value, dict):
        return value
    return {k: v for k, v in value.items() if k not in IDENTITY_COLUMNS}


def event_snapshots(session: Session | None, ev: Event) -> tuple[Any, Any]:
    """An event's `before` and `after` as this session's caller may read them: every reader of
    stored events goes through here (`core.event_payload`, the audit log)."""
    if ev.type.startswith(("account.", "invitation.")) and ev.type != "account.digest":
        if ev.field in IDENTITY_COLUMNS:
            return None, None
        before, after = without_identity(ev.before_json), without_identity(ev.after_json)
        if session is None:
            return before, after
        return scrub(session, before), scrub(session, after)
    if session is None:
        return ev.before_json, ev.after_json
    if (
        ev.type == "inbox.escalated"
        and current(session) is not None
        and _escalation_source(session, ev.after_json) is None
    ):
        return None, None
    if ev.type.startswith("automation."):
        found = caller(session)
        return hook_urls_for(
            session,
            None if found is None or found.is_admin else found.account_id,
            ev.subject_id,
            scrub(session, ev.before_json),
            scrub(session, ev.after_json),
        )
    if ev.type in _LINK_TYPES:
        reader = current(session)
        return (
            _visible_links(session, reader, ev.before_json),
            _visible_links(session, reader, ev.after_json),
        )
    if ev.type in _SAID_TYPES and _message_gone(session, ev.subject_id, caller(session)):
        return _unsaid(scrub(session, ev.before_json)), _unsaid(scrub(session, ev.after_json))
    if ev.type != "account.digest":
        before = ev.before_json
        if (
            ev.type == "item.reported"
            and isinstance(before, dict)
            and before.get("by") in hidden_agents(session)[0]
        ):
            before = None
        return scrub(session, before), _scrub_mention(
            ev.type, scrub(session, ev.after_json), hidden_agents(session)[1]
        )
    reader = current(session)
    return (
        digest_snapshot(session, ev.before_json, reader) if ev.before_json is not None else None,
        digest_snapshot(session, ev.after_json, reader),
    )


# --- Live events ---------------------------------------------------------------------------

# Event types after which an open stream recomputes its caller's access.
_REACH_TYPES = (
    "share.",
    "account.created",
    "account.updated",
    "account.disabled",
    "account.enabled",
    "account.role_changed",
    "list.",
    "section.",
)


class EventGate:
    """Decides, event by event, whether a live payload may go to one caller (SSE stream,
    push target). Same rules as the read filter; remembers item -> list so a
    busy stream costs one lookup per new item. Recomputes itself when shares, roles, privacy
    or the list tree change."""

    def __init__(self, account_id: str, token_id: str | None = None) -> None:
        self.account_id = account_id
        self.token_id = token_id
        self.access: Access | None = None
        # The caller's whole access, unrestricted ones included: what a read on the caller's
        # behalf binds (`attach`), so personal events and webhook addresses stay theirs.
        self.reader: Access | None = None
        self.denied = False
        self.narrowed = False
        self.expires_at: datetime | None = None  # the token's, as last loaded
        self._loaded = False
        self._connection_manager = False
        self._item_list: dict[str, str | None] = {}
        self._hidden_message: set[str] = set()
        self._agents: set[str] | None = None
        self._agent_handles: set[str] = set()
        self._doc_place: dict[str, tuple[str | None, str | None]] = {}

    def load(self, session: Session) -> Access | None:
        previous = self.access
        self._agents = None
        self._agent_handles = set()
        account = session.get(Account, self.account_id)
        token = session.get(Token, self.token_id) if self.token_id else None
        self.expires_at = (
            session_deadline(session, token, account)
            if token is not None and account is not None
            else (token.expires_at if token is not None else None)
        )
        owner_disabled = False
        if account is not None and account.owner_account_id is not None:
            owner = session.get(Account, account.owner_account_id)
            owner_disabled = owner is None or owner.disabled_at is not None
        self.denied = bool(
            account is None
            or account.disabled_at
            or owner_disabled
            or (
                self.token_id
                and (token is None or token.revoked_at or is_token_expired(session, token, account))
            )
        )
        if self.denied:
            self.access = Access(
                self.account_id, Role.guest, VIEW, lists={}, sections={}, general=False
            )
            self.reader = self.access
            self._admin = False
        else:
            with unrestricted(session):
                found = compute(session, account, token)
            self.access = None if found.unrestricted else found
            self.reader = found
            self._admin = found.is_admin
        now = self.access
        self.narrowed = bool(
            self._loaded
            and now is not None
            and (
                previous is None
                or (
                    previous is not None
                    and (
                        any(now.list_level(k) < v for k, v in (previous.lists or {}).items())
                        or any(
                            now.section_level(k) < v for k, v in (previous.sections or {}).items()
                        )
                        or (previous.general and not now.general)
                        or any(
                            now.channel_level(f"agent:{k}") < v
                            for k, v in (previous.agents or {}).items()
                        )
                    )
                )
            )
        )
        self._loaded = True
        return self.access

    def needs_reload(self, payload: dict[str, Any]) -> bool:
        return str(payload.get("type", "")).startswith(_REACH_TYPES)

    def forget_places(self) -> None:
        """Look up again where each task and page is: for a caller that was not shown every event,
        one of which may have moved something."""
        self._item_list.clear()
        self._doc_place.clear()

    def _list_of(self, session: Session, item_id: str) -> str | None:
        if item_id not in self._item_list:
            with unrestricted(session):
                self._item_list[item_id] = session.scalar(
                    select(_items.c.list_id).where(_items.c.id == item_id)
                )
        return self._item_list[item_id]

    def _members_only(self, session: Session, payload: dict[str, Any]) -> bool:
        after = payload.get("after") if isinstance(payload.get("after"), dict) else {}
        if after.get("members_only"):
            return True
        subject = payload.get("subject_id")
        if not subject or not str(payload.get("type", "")).startswith("message."):
            return False
        if subject in self._hidden_message:
            return True
        with unrestricted(session):
            hidden = bool(
                session.scalar(select(_messages.c.members_only).where(_messages.c.id == subject))
            )
        if hidden:  # an edit can hide a message, never show it again: only this is remembered
            self._hidden_message.add(subject)
        return hidden

    def _place_of(self, session: Session, doc_id: str) -> tuple[str | None, str | None]:
        if doc_id not in self._doc_place:
            place = doc_place(session, doc_id)
            if place == NO_PLACE:
                return place
            self._doc_place[doc_id] = place
        return self._doc_place[doc_id]

    def project(self, session: Session, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not self._allows_outer(session, payload):
            return None
        type_ = str(payload.get("type", ""))
        if type_ in _LINK_TYPES and self.access is not None:
            payload = {
                **payload,
                **{
                    k: _visible_links(session, self.access, payload.get(k))
                    for k in ("before", "after")
                },
            }
        if type_ in _SAID_TYPES and _message_gone(session, payload.get("subject_id"), self.reader):
            payload = {**payload, **{k: _unsaid(payload.get(k)) for k in ("before", "after")}}
        if self.access is not None and self.access.role == Role.guest:
            payload = self._for_guest(session, payload)
            if payload is None:
                return None
        if self.access is not None and payload.get("type") == "inbox.escalated":
            from slate.service.core import event_payload

            source = _escalation_source(session, payload.get("after"))
            if source is None or self.project(session, event_payload(source)) is None:
                return None
        if str(payload.get("type", "")).startswith("automation."):
            before, after = hook_urls_for(
                session,
                None if getattr(self, "_admin", False) else self.account_id,
                payload.get("subject_id"),
                payload.get("before"),
                payload.get("after"),
            )
            return {**payload, "before": before, "after": after}
        if payload.get("type") != "account.digest":
            return payload
        after = digest_snapshot(session, payload.get("after"), self.access)
        if not after.get("questions") and not any((after.get("counts") or {}).values()):
            return None
        before = payload.get("before")
        return {
            **payload,
            "after": after,
            "before": digest_snapshot(session, before, self.access) if before is not None else None,
        }

    # A workspace agent's plain edits to the work, which reach a guest anonymously so their board
    # stays right. Anything else it does (comments, reports, runs, pages, chat, whatever comes
    # next) is not shown.
    _AGENT_EDITS = (
        "item.created",
        "item.updated",
        "item.custom_field_updated",
        "item.status_changed",
        "item.assigned",
        "item.moved",
        "item.archived",
        "item.unarchived",
        "item.trashed",
        "item.restored",
        "item.deleted",
        "item.purged",
        "item.split",
        "item.linked",
        "item.unlinked",
        "item.blocked",
        "item.unblocked",
        "item.attachment_",
        "item.unparked",
        "checklist.",
        "recurrence.",
        "list.",
        "section.",
        "status.",
        "share.",
        "tag.",
        "view.",
        "account.",
    )

    def _for_guest(self, session: Session, payload: dict[str, Any]) -> dict[str, Any] | None:
        """A guest sees no trace of a workspace agent (service/guests.py)."""
        if self._agents is None:
            with unrestricted(session):
                self._agents = set(session.scalars(guests.workspace_agents()))
                self._agent_handles = set(
                    session.scalars(
                        select(_accounts.c.handle).where(_accounts.c.id.in_(self._agents))
                    )
                )
        type_ = str(payload.get("type", ""))
        # Sharing / unsharing a workspace-agent answer reaches a guest's live stream as an
        # ordinary comment appearing (under the sharer's name) or disappearing — never as a
        # `comment.shared` / `comment.unshared` event and never carrying agent metadata.
        if type_ == "comment.shared":
            subject = payload.get("subject_id")
            if not isinstance(subject, str) or not subject:
                return None
            with unrestricted(session):
                comment = session.get(Comment, subject)
                if comment is None or comment.shared_by_id is None or comment.ask_json is not None:
                    return None
                from slate.service.core import snapshot as _snap

                raw_comment = _snap(comment)
                ids = frozenset(self._agents)
                handles = frozenset(self._agent_handles)
                sharers, _ = _sharer_lookup(session, raw_comment, ids)
                clean_comment = _scrubbed(raw_comment, ids, handles, sharers, None)
            actor_out = None if comment.shared_by_id in self._agents else comment.shared_by_id
            return {
                "id": payload.get("id"),
                "at": payload.get("at"),
                "source": payload.get("source"),
                "actor_id": actor_out,
                "type": "item.commented",
                "item_id": comment.item_id,
                "subject_id": comment.id,
                "field": None,
                "before": None,
                "after": clean_comment,
                "session_ref": None,
            }
        if type_ == "comment.unshared":
            subject = payload.get("subject_id")
            if not isinstance(subject, str) or not subject:
                return None
            actor_out = None if payload.get("actor_id") in self._agents else payload.get("actor_id")
            return {
                "id": payload.get("id"),
                "at": payload.get("at"),
                "source": payload.get("source"),
                "actor_id": actor_out,
                "type": "comment.deleted",
                "item_id": payload.get("item_id"),
                "subject_id": subject,
                "field": None,
                "before": {"id": subject, "item_id": payload.get("item_id")},
                "after": None,
                "session_ref": None,
            }
        by_agent = payload.get("actor_id") in self._agents
        if by_agent and not type_.startswith(self._AGENT_EDITS):
            return None
        with unrestricted(session):
            shown = session.scalar(
                select(case((_shown_to_guests(_events.c), 1), else_=0)).where(
                    _events.c.id == str(payload.get("id"))
                )
            )
        if shown == 0:  # None: a message with no stored event; what follows judges its payload
            return None
        before, after = payload.get("before"), payload.get("after")
        subject = payload.get("subject_id")
        if shown is None and type_.startswith(
            ("item.commented", "comment.", "doc.commented", "doc.comment_")
        ):
            inner = after.get("comment_id") if isinstance(after, dict) else None
            comment_id = inner if type_.startswith("doc.") and isinstance(inner, str) else subject
            with unrestricted(session):
                if session.scalar(select(_hidden_comment(literal(comment_id)))):
                    return None
        if type_ == "item.reported":
            if isinstance(after, dict) and after.get("by") in self._agents:
                return None
            if isinstance(before, dict) and before.get("by") in self._agents:
                if isinstance(after, dict) and after.get("state") == "idle":
                    return None
                payload = {**payload, "before": None}
        if type_ in (
            "item.run_requested",
            "item.stop_requested",
            "item.approval_decided",
        ) and isinstance(after, dict):
            targets = after.get("for")
            if isinstance(targets, list) and targets and all(t in self._agents for t in targets):
                return None
        if type_ in ("doc.mentioned_agent", "message.mentioned_agent") and isinstance(after, dict):
            targets = [*(after.get("for") or []), *(after.get("queued") or [])]
            if targets and all(t in self._agents for t in targets):
                return None
        if (
            type_ in ("doc.agent_turn", "message.agent_turn")
            and isinstance(after, dict)
            and after.get("agent") in self._agents
        ):
            return None
        if type_ == "doc.mentioned" and isinstance(after, dict):
            mentions = after.get("mentions") or []
            if (
                mentions
                and all(h in self._agent_handles for h in mentions)
                and not (after.get("reply_to") or [])
            ):
                return None
        if type_ == "item.work_finished":
            agent_id = after.get("agent_id") if isinstance(after, dict) else None
            if isinstance(agent_id, str) and agent_id:
                if agent_id in self._agents:
                    return None
            elif isinstance(after, dict) and after.get("reconciled"):
                through = after.get("through")
                start_actor = None
                if isinstance(through, str) and through:
                    with unrestricted(session):
                        start_actor = session.scalar(
                            select(_events.c.actor_id).where(
                                _events.c.id == through,
                                _events.c.type == "item.work_started",
                            )
                        )
                if start_actor is None or start_actor in self._agents:
                    return None
        if (
            type_ == "comment.deleted"
            and isinstance(before, dict)
            and (
                before.get("assignee_id") in self._agents
                or (before.get("author_id") in self._agents and not before.get("shared_by_id"))
            )
        ):
            return None  # a deleted comment by it (unshared) or addressed to it
        if (
            type_.startswith(("item.commented", "comment.", "doc.commented", "doc.comment_"))
            and isinstance(after, dict)
            and after.get("assignee_id") in self._agents
        ):
            return None  # an Ask addressed to it
        ids, handles = frozenset(self._agents), frozenset(self._agent_handles)
        sharers, shared_att_by = _sharer_lookup(session, payload, ids)
        out = {
            **payload,
            **{
                k: _scrubbed(payload[k], ids, handles, sharers, shared_att_by)
                for k in ("before", "after")
                if k in payload
            },
        }
        if "after" in out:
            out["after"] = _scrub_mention(type_, out["after"], handles)
        if by_agent:
            out = {**out, "actor_id": None, "session_ref": None}
        if type_ == "item.assigned" and out.get("before") == out.get("after"):
            return None  # only a workspace agent joined or left the card
        return out

    def allows(self, session: Session, payload: dict[str, Any]) -> bool:
        # Boolean-only consumers may send the original bytes: fail closed if projection
        # would redact anything. Projection-aware push/SSE retain the authorized subset.
        return self.project(session, payload) == payload

    def _allows_outer(self, session: Session, payload: dict[str, Any]) -> bool:
        if self.denied:
            return False
        type_ = str(payload.get("type", ""))
        if type_.startswith(ADMIN_PREFIXES):
            return self._admin
        if is_personal(type_) and not self._admin:
            return self._owns(session, payload)
        if type_.startswith("view.") and not self._sees_view(session, payload.get("subject_id")):
            return False
        if type_.startswith("template."):
            tpl = payload.get("after") or payload.get("before") or {}
            return bool(tpl.get("shared")) or tpl.get("owner_id") == self.account_id
        a = self.access
        if a is None or a.lists is None:
            return True
        if payload.get("subject_id") == a.account_id:
            return True
        type_ = str(payload.get("type", ""))
        before = payload.get("before") if isinstance(payload.get("before"), dict) else {}
        after = payload.get("after") if isinstance(payload.get("after"), dict) else {}
        item_id = payload.get("item_id")
        if item_id:
            if payload.get("field") == "list_id":
                self._item_list[item_id] = payload.get("after")
                return bool(
                    a.list_level(payload.get("before")) or a.list_level(payload.get("after"))
                )
            snap = {"item.created": after, "item.deleted": before, "item.purged": before}
            # A deleted card has no row left to look up: its event says where it was.
            list_id = snap.get(type_, {}).get("list_id") or self._list_of(session, item_id)
            return a.list_level(list_id) > 0
        if type_.startswith("message.") or type_.startswith("channel."):
            channel = after.get("channel") or before.get("channel")
            if not channel or a.channel_level(channel) <= 0:
                return False
            # A project agent's chat is readable from its share on, never the history before.
            since = a.agent_chat_since(channel)
            at = _parse_at(payload.get("at"))
            if since is not None and at is not None and at < since:
                return False
            # A guest never hears about a members-only message (its post, edits, reactions,
            # the agent's turn on it): every message.* event's subject is the message.
            return a.role != Role.guest or not self._members_only(session, payload)
        subject = payload.get("subject_id")
        if type_.startswith("doc."):
            if not subject:
                return False
            if type_ == "doc.moved":
                # Seen leaving or arriving; its subpages' places are read again on demand.
                self._doc_place.clear()
                snaps = [before, after]
            elif type_ == "doc.deleted":
                cached = self._doc_place.get(subject)
                if cached is not None:
                    return a.doc_level(cached) > 0
                snaps = [before]
            else:
                return a.doc_level(self._place_of(session, subject)) > 0
            places = [doc_place_of(s) for s in snaps]
            return any(
                a.doc_level(self._place_of(session, p) if isinstance(p, str) else p) > 0
                for p in places
            )
        if type_.startswith("list."):
            return a.list_level(subject) > 0 or a.section_level(after.get("section_id")) > 0
        if type_.startswith("recurrence."):
            list_id = after.get("list_id") or before.get("list_id")
            if not list_id and subject:
                with unrestricted(session):
                    list_id = session.scalar(
                        select(Recurrence.list_id).where(Recurrence.id == subject)
                    )
            return a.list_level(list_id) > 0
        if type_.startswith(("section.", "status.")):
            return a.section_level(subject) > 0 or a.list_level(after.get("list_id")) > 0
        if type_.startswith("share."):
            if (after or before).get("account_id") == a.account_id:
                return True
            row = session.get(Share, subject) if subject else None
            return bool(row and row.account_id == a.account_id)
        if type_.startswith("tag."):
            return a.general
        if type_.startswith("account."):
            return a.general
        return False

    def _sees_view(self, session: Session, view_id: Any) -> bool:
        """A saved view that is not shared is its owner's alone."""
        if not view_id:
            return True
        t = View.__table__
        row = session.execute(select(t.c.shared, t.c.owner_id).where(t.c.id == view_id)).first()
        return row is None or bool(row.shared) or row.owner_id == self.account_id

    def _owns(self, session: Session, payload: dict[str, Any]) -> bool:
        """A personal event is this caller's: about its account, or its token, device, hook."""
        me = self.account_id
        subject = payload.get("subject_id")
        if subject == me:
            return True
        for key in ("after", "before"):
            snap = payload.get(key)
            if isinstance(snap, dict) and snap.get("account_id") == me:
                return True
        if not subject:
            return False
        return any(
            session.execute(select(t.c.account_id).where(t.c.id == subject)).scalar() == me
            for t in _owner_tables()
        )


def _parse_at(value: Any) -> datetime | None:
    """A payload's `at` as an aware UTC datetime (None when absent or unreadable)."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def doc_place_of(snapshot: dict[str, Any]) -> tuple[str | None, str | None] | str:
    """A doc event's place snapshot as a top place, or the parent's id to look up."""
    if snapshot.get("parent_id"):
        return str(snapshot["parent_id"])
    return snapshot.get("section_id"), snapshot.get("list_id")


# --- Helpers for callers ------------------------------------------------------------------


def participant_ids(session: Session, among: Iterable[str] | None = None) -> set[str] | None:
    """Directory identities visible through this caller's actual sections/lists, not telemetry.
    With `among`, only those of these accounts: every visible card is read only when a role or a
    share does not already settle them all."""
    a = current(session)
    if a is None or a.lists is None:
        return None
    from slate.models import ItemAssignee

    ids = {a.account_id}
    asked = None if among is None else set(among)
    if not a.lists and not a.sections:
        return ids if asked is None else ids & asked
    with unrestricted(session):
        ids.update(
            session.scalars(
                select(Account.id).where(
                    Account.role.in_([Role.owner, Role.admin]), Account.disabled_at.is_(None)
                )
            )
        )
        ids.update(
            session.scalars(
                select(Share.account_id).where(
                    or_(
                        and_(Share.scope_kind == "section", Share.scope_id.in_(a.doc_sections())),
                        and_(Share.scope_kind == "list", Share.scope_id.in_(list(a.lists))),
                    )
                )
            )
        )
        public = session.scalar(
            select(Section.id)
            .where(Section.id.in_(a.doc_sections()), Section.private.is_(False))
            .limit(1)
        )
        if public:
            ids.update(session.scalars(select(Account.id).where(Account.role == Role.member)))
        if asked is None or not asked <= ids:
            in_reach = Item.list_id.in_(list(a.lists))
            assigned = select(ItemAssignee.account_id).join(Item, Item.id == ItemAssignee.item_id)
            ids.update(session.scalars(assigned.where(in_reach)))
            ids.update(session.scalars(select(Item.created_by).where(in_reach)))
        # Member-owned personal agents inherit their owner's visibility for non-guest callers.
        ids.update(
            session.scalars(
                select(Account.id).where(
                    Account.owner_account_id.in_(ids), Account.disabled_at.is_(None)
                )
            )
        )
        if a.role == Role.guest:
            # A guest knows no workspace agent (service/guests.py), on any roster or plan.
            ids -= set(session.scalars(guests.workspace_agents()))
    return ids if asked is None else ids & asked


def check_scope(session: Session, list_id: str | None, section_id: str | None, what: str) -> None:
    """Raise `Forbidden` unless the caller may edit the scope `(list_id, section_id)`: the
    list, else the section, else (neither: the whole workspace) only an unrestricted caller."""
    access = current(session)
    if access is None or access.lists is None:
        return
    if list_id is not None:
        if access.list_level(list_id) < EDIT:
            raise _deny(EDIT, f"make {what} for this list")
    elif section_id is not None:
        if access.section_level(section_id) < EDIT:
            raise _deny(EDIT, f"make {what} for this section")
    else:
        raise Forbidden(f"{what} for the whole workspace need access to every list")


def require_list_level(session: Session, list_id: str | None, need: int, what: str) -> None:
    """Raise `Forbidden` unless the caller has `need` on `list_id` (no `Access`: allowed)."""
    access = current(session)
    if access is None:
        return
    if access.cap < need or access.list_level(list_id) < need:
        raise _deny(need, what)


def effective_preview(
    session: Session, account_id: str, *, token_id: str | None = None
) -> dict[str, Any]:
    """Effective-access preview for any account or specific credential: exact active projects
    (sections) and lists with levels, actions allowed/denied (workspace + owner guardrails),
    and human-sign-off rules."""
    from slate.service import agent_rules, reports
    from slate.service.errors import NotFound

    with unrestricted(session):
        account = session.get(Account, account_id)
        if account is None:
            raise NotFound(f"account {account_id} not found")
        token: Token | None = None
        if token_id is not None:
            token = session.get(Token, token_id)
            if token is None or token.account_id != account.id:
                raise NotFound(f"token {token_id} not found for account {account_id}")
        acc = compute(session, account, token)
        owner = (
            session.get(Account, account.owner_account_id)
            if account.owner_account_id is not None
            else None
        )
        section_rows = session.execute(
            select(Section.id, Section.name, Section.private)
            .where(Section.archived_at.is_(None))
            .order_by(Section.position, Section.name)
        ).all()
        list_rows = session.execute(
            select(List.id, List.section_id, List.name, List.private)
            .join(Section, Section.id == List.section_id)
            .where(List.archived_at.is_(None), Section.archived_at.is_(None))
            .order_by(Section.position, List.position, List.name)
        ).all()
        projects = []
        for sid, name, private in section_rows:
            lvl = acc.section_level(sid)
            visible_via_list = acc.sections is not None and sid in acc.sections and lvl == 0
            if lvl > 0 or visible_via_list:
                projects.append(
                    {
                        "id": sid,
                        "name": name,
                        "level": LEVEL_NAME[lvl],
                        "private": bool(private),
                    }
                )
        lists_out = []
        for lid, sid, name, private in list_rows:
            lvl = acc.list_level(lid)
            if lvl > 0:
                lists_out.append(
                    {
                        "id": lid,
                        "section_id": sid,
                        "name": name,
                        "level": LEVEL_NAME[lvl],
                        "private": bool(private),
                    }
                )
        is_agent = account.kind == AccountKind.agent and account.handle != SYSTEM_HANDLE
        ws_denied = set(agent_rules.denied(session)) if is_agent else set()
        own_denied = set(agent_rules.owner_denied(session, account.id)) if is_agent else set()
        all_denied = ws_denied | own_denied
        actions = []
        for key, rule in agent_rules.ACTIONS.items():
            denied_by = (
                "workspace" if key in ws_denied else ("owner" if key in own_denied else None)
            )
            actions.append(
                {
                    "key": key,
                    "label": rule.label,
                    "allowed": key not in all_denied,
                    "denied_by": denied_by,
                }
            )
        holds_done = reports.holds_done(session) if is_agent else False
        return {
            "account_id": account.id,
            "handle": account.handle,
            "display_name": account.display_name,
            "kind": account.kind.value,
            "role": Role(account.role or Role.member).value,
            "owner_account_id": account.owner_account_id,
            "owner_active": (owner is not None and owner.disabled_at is None)
            if account.owner_account_id is not None
            else None,
            "token_id": token.id if token is not None else None,
            "token_label": token.label if token is not None else None,
            "all_lists": acc.lists is None,
            "max_level": LEVEL_NAME[acc.cap],
            "general": acc.general,
            "limited": acc.limited,
            "projects": projects,
            "lists": lists_out,
            "actions_allowed": [a["key"] for a in actions if a["allowed"]],
            "actions_denied": [a["key"] for a in actions if not a["allowed"]],
            "actions": actions,
            "sign_off": {
                "hold_done": holds_done,
                "completion_mode": "review_required" if holds_done else "auto_close",
                "runtime_approvals": "workspace_member_only" if is_agent else "not_applicable",
            },
        }


def require_admin(session: Session, what: str = "do this") -> None:
    if not is_admin(session):
        raise Forbidden(f"only an owner or admin can {what}")


def require_section_manager(
    session: Session, section_id: str, what: str = "manage access for this section"
) -> Access | None:
    """Allow an owner/admin (unlimited admin token) or a Partner on `section_id`. Raises 404
    when the caller cannot see `section_id` at all (no existence leak), else 403."""
    found = caller(session)
    if found is None or found.is_admin:
        return found
    if found.is_partner(section_id):
        return found
    if found.section_level(section_id) == 0:
        raise NotFound(f"section {section_id} not found")
    raise Forbidden(f"only an owner, admin or project partner can {what}")


def require_admin_person(session: Session, actor: Any, what: str = "do this") -> None:
    """Require an owner or admin *person* (not an agent, even on an admin token)."""
    require_admin(session, what)
    account = session.get(Account, actor.account_id)
    if account is None or account.kind != AccountKind.person:
        raise Forbidden(f"only an owner or admin person can {what}")


__all__ = [
    "ACCESS_KEY",
    "CALLER_KEY",
    "COMMENT",
    "EDIT",
    "PARTNER",
    "VIEW",
    "Access",
    "attach",
    "check_object",
    "check_record",
    "compute",
    "current",
    "read_criteria",
]
