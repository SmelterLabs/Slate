"""Members, roles, sharing and the audit log (service/permissions.py, service/audit.py).

GET  /members                      every account with role, shares, last activity (admin)
PUT  /accounts/{id}/role           owner|admin|member|guest (admin; admins only by owner)
GET  /accounts/{id}/access         what an account reaches (admin, or yourself)
GET  /shares                       ?account_id=&scope_kind=&scope_id= (admin)
PUT  /shares                       grant/change/revoke one account on a section or list
DELETE /shares/{id}
GET  /sections/{id}/access, /lists/{id}/access   who reaches it, and how (admin)
GET  /audit                        the event log, newest first, filterable
GET  /audit/facets                 types, actors and sections for the filter menus
GET  /audit.csv                    the same filters as a CSV download
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from slate.api.accounts import AccountOut
from slate.api.auth import AdminAuth, DbSession, ReadAuth, WriteAuth
from slate.dates import parse_when
from slate.ratelimit import Slots
from slate.service import access, accounts, audit, permissions, revert

router = APIRouter(tags=["permissions"])

RoleName = Literal["owner", "admin", "member", "guest"]
Level = Literal["view", "comment", "edit"]
SectionLevel = Literal["view", "comment", "edit", "partner"]
ScopeKind = Literal["section", "list"]


class MemberOut(BaseModel):
    account: AccountOut
    role: RoleName
    shares: int = Field(description="How many sections/lists are shared with this account")
    last_active_at: datetime | None
    invited_by_partner: bool = Field(
        default=False,
        description="True for a guest person whose original inviter was a non-admin Partner",
    )
    invited_by_name: str | None = Field(
        default=None,
        description="Display name of the Partner who originally invited this guest",
    )


class RoleIn(BaseModel):
    role: RoleName = Field(
        description="owner hands ownership over (you become admin); only the owner sets admins"
    )


class ShareIn(BaseModel):
    account_id: str
    scope_kind: ScopeKind
    scope_id: str
    level: SectionLevel | None = Field(
        description=(
            "`view`, `comment`, `edit`, or `partner` (private section person only); null revokes"
        )
    )


class ShareOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    account_id: str
    scope_kind: ScopeKind
    scope_id: str
    level: SectionLevel
    created_by: str
    created_at: datetime


class AccessRow(BaseModel):
    account_id: str
    handle: str | None = None
    display_name: str | None = None
    kind: Literal["person", "agent"] | None = None
    role: RoleName | None = None
    level: SectionLevel
    via: Literal["role", "section", "share"] = Field(
        description="role: owner/admin or a member's default; section: inherited; share: direct"
    )
    share_id: str | None
    invited_by_id: str | None = None
    invited_by_name: str | None = None


class SectionRemovalOut(BaseModel):
    removed_shares: int
    revoked_invitations: int
    revoked_sessions: int
    remaining_shares: int
    removed_invited_guests: int = 0


class PrivateAffectedAccount(BaseModel):
    account_id: str
    handle: str
    display_name: str
    kind: Literal["person", "agent"]
    role: RoleName
    assigned: int = 0
    asked: int = 0
    watching: int = 0


class PrivatePreviewOut(BaseModel):
    already_private: bool
    affected: list[PrivateAffectedAccount]
    other_losing_access: int = 0


class AccountAccessOut(BaseModel):
    account_id: str
    role: RoleName
    all: bool = Field(description="true: every section and list (owner, admin, or no privacy)")
    sections: dict[str, SectionLevel]
    lists: dict[str, Level]


class AuditActor(BaseModel):
    id: str
    handle: str | None
    display_name: str | None
    kind: Literal["person", "agent"] | None


class AuditItem(BaseModel):
    id: str
    title: str
    list_id: str
    list_name: str | None


class AuditEntry(BaseModel):
    id: str
    at: datetime
    type: str
    field: str | None
    before: Any
    after: Any
    source: str
    session_ref: str | None
    run_key: str | None = None
    run_label: str | None = None
    reversibility: Literal["reversible", "external_irreversible", "not_reversible"] = (
        "not_reversible"
    )
    external_effects: list[Literal["webhook", "email", "push"]] = Field(default_factory=list)
    actor: AuditActor
    item_id: str | None
    subject_id: str | None
    item: AuditItem | None
    summary: str


class RunRevertPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_key: str | None = Field(
        default=None,
        max_length=260,
        description="Run key from an audit entry (`session:<actor>:<ref>` or `work:<event_id>`)",
    )
    event_ids: list[str] | None = Field(
        default=None,
        max_length=500,
        description="Explicit event ids from the run to preview instead of a run_key",
    )


class RunRevertIn(RunRevertPreviewIn):
    skip_conflicts: bool = Field(
        default=False,
        description="When true, skip fields modified since the run instead of refusing with 409",
    )


class RunRevertStepOut(BaseModel):
    event_id: str
    at: datetime
    type: str
    field: str | None
    item_id: str | None
    item_title: str | None
    summary: str
    status: Literal["ready", "conflict", "external_irreversible", "not_reversible"]
    board_reversible: bool
    before: Any
    after: Any
    current: Any
    external_effects: list[Literal["webhook", "email", "push"]]
    reason: str | None


class RunRevertPreviewOut(BaseModel):
    run_key: str | None
    reversible_count: int
    conflict_count: int
    external_irreversible_count: int
    not_reversible_count: int
    can_revert: bool
    can_revert_partial: bool
    steps: list[RunRevertStepOut]


class RunRevertOut(BaseModel):
    reverted: int
    skipped_conflicts: int
    external_irreversible_count: int
    item_ids: list[str]


class AuditPage(BaseModel):
    entries: list[AuditEntry]
    next_before: str | None = Field(description="Pass back as `before` for older entries")
    has_more: bool


class AuditFacets(BaseModel):
    types: list[str]
    actors: list[AuditActor]
    sections: list[dict[str, str]]


@router.get("/members", response_model=list[MemberOut])
def list_members(_: AdminAuth, session: DbSession) -> list[dict]:
    """Every account (people and agents) with its role, how many shares it holds and when it
    last did anything. The Members page."""
    return permissions.members(session)


@router.put("/accounts/{account_id}/role", response_model=AccountOut)
def set_role(account_id: str, body: RoleIn, auth: AdminAuth, session: DbSession) -> Any:
    """Change an account's role. Members see everything not private; guests only what is
    shared with them. Only the owner makes or unmakes admins; `owner` hands ownership over."""
    return permissions.set_role(
        session, auth.actor, by=auth.principal, account_id=account_id, role=body.role
    )


@router.get("/accounts/{account_id}/access", response_model=AccountAccessOut)
def account_access(account_id: str, auth: ReadAuth, session: DbSession) -> dict:
    """What an account reaches: every section and list with its level. Admin, or yourself;
    a limited token sees only its own scoped access."""
    accounts.require_self_or_admin(auth.principal, account_id)
    return permissions.effective(session, account_id)


@router.get("/shares", response_model=list[ShareOut])
def list_shares(
    _: AdminAuth,
    session: DbSession,
    account_id: str | None = None,
    scope_kind: ScopeKind | None = None,
    scope_id: str | None = None,
) -> list[Any]:
    return permissions.list_shares(
        session, account_id=account_id, scope_kind=scope_kind, scope_id=scope_id
    )


@router.put("/shares", response_model=ShareOut | None)
def put_share(body: ShareIn, auth: WriteAuth, session: DbSession) -> Any:
    """Share a section or list with an account at `view`, `comment`, `edit`, or `partner`
    (private section person only; `level: null` revokes). Owners and admins manage all shares;
    a project Partner may change or revoke existing non-partner guests in their section only."""
    return permissions.share(
        session,
        auth.actor,
        by=auth.principal,
        account_id=body.account_id,
        scope_kind=body.scope_kind,
        scope_id=body.scope_id,
        level=body.level,
    )


@router.delete("/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_share(share_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Revoke a share. Owners and admins manage all shares; a project Partner may revoke
    existing non-partner guests' section shares in their section only."""
    permissions.revoke_share(session, auth.actor, by=auth.principal, share_id=share_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sections/{section_id}/access", response_model=list[AccessRow])
def section_access(section_id: str, _: ReadAuth, session: DbSession) -> list[dict]:
    """Everyone who reaches this section, at what level and why (the sharing dialog). Allowed
    to owners, admins, and Partners on this private section (workspace agents are omitted for
    partners)."""
    access.require_section_manager(session, section_id, "view access for this section")
    return permissions.who_can_see(session, "section", section_id)


@router.delete("/sections/{section_id}/access/{account_id}", response_model=SectionRemovalOut)
def remove_section_access(
    section_id: str,
    account_id: str,
    auth: WriteAuth,
    session: DbSession,
    remove_invited_guests: bool = False,
) -> dict:
    """Remove an account from this section in one change: deletes its section share (and any
    list shares inside this section), cancels its invitations for this section (plus unused
    links it issued there), and—when it is a guest with no other shared sections or lists—revokes
    every browser session on all devices. When an owner or admin removes a Partner, guests that
    Partner invited keep access unless `remove_invited_guests=true`. Partners may remove
    non-partner guests in their section only."""
    return permissions.remove_from_section(
        session,
        auth.actor,
        by=auth.principal,
        section_id=section_id,
        account_id=account_id,
        remove_invited_guests=remove_invited_guests,
    )


@router.get("/sections/{section_id}/private-preview", response_model=PrivatePreviewOut)
def section_private_preview(section_id: str, _: AdminAuth, session: DbSession) -> dict:
    """Preview which workspace members and agents would lose access and have active work here
    (assigned, asked or watching) if this section were made private."""
    return permissions.private_preview(session, "section", section_id)


@router.get("/lists/{list_id}/access", response_model=list[AccessRow])
def list_access(list_id: str, auth: ReadAuth, session: DbSession) -> list[dict]:
    """Everyone who reaches this list, at what level and why (the sharing dialog; admin only)."""
    permissions._require_manager(auth.principal)
    return permissions.who_can_see(session, "list", list_id)


@router.get("/lists/{list_id}/private-preview", response_model=PrivatePreviewOut)
def list_private_preview(list_id: str, _: AdminAuth, session: DbSession) -> dict:
    """Preview which members and agents would lose access and have active work here (assigned,
    asked or watching) if this list were made private."""
    return permissions.private_preview(session, "list", list_id)


def _filter(
    actor: str | None,
    actor_kind: str | None,
    source: str | None,
    type: str | None,
    item_id: str | None,
    list_id: str | None,
    section_id: str | None,
    since: datetime | None,
    until: datetime | None,
    q: str | None,
) -> audit.AuditFilter:
    types = tuple(t.strip() for t in (type or "").split(",") if t.strip())
    return audit.AuditFilter(
        actor=actor,
        actor_kind=actor_kind,
        source=source,
        types=types,
        item_id=item_id,
        list_id=list_id,
        section_id=section_id,
        since=parse_when(since),
        until=parse_when(until),
        q=q,
    )


ActorQ = Annotated[str | None, Query(max_length=32, description="Handle or account id")]
KindQ = Annotated[Literal["person", "agent"] | None, Query()]
SourceQ = Annotated[Literal["ui", "api", "mcp", "system"] | None, Query()]
TypeQ = Annotated[
    str | None,
    Query(description="Comma-separated types; a trailing dot is a prefix (e.g. `share.`)"),
]
IdQ = Annotated[str | None, Query(max_length=12)]
TextQ = Annotated[
    str | None,
    Query(max_length=200, description="Text in the task title, session_ref or event type"),
]


@router.get("/audit", response_model=AuditPage)
def audit_log(
    _: ReadAuth,
    session: DbSession,
    actor: ActorQ = None,
    actor_kind: KindQ = None,
    source: SourceQ = None,
    type: TypeQ = None,
    item_id: IdQ = None,
    list_id: IdQ = None,
    section_id: IdQ = None,
    since: datetime | None = None,
    until: datetime | None = None,
    q: TextQ = None,
    before: Annotated[str | None, Query(max_length=12, description="Event id cursor")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    """Who (person or agent) did what, when and through which door, newest first. Read-only.
    Owners and admins see everything; anyone else sees the lists they can read and their own
    actions."""
    f = _filter(actor, actor_kind, source, type, item_id, list_id, section_id, since, until, q)
    return audit.page(session, f, before=before, limit=limit)


@router.get("/audit/facets", response_model=AuditFacets)
def audit_facets(_: ReadAuth, session: DbSession) -> dict:
    """Event types and actors that appear in the log you can see, for filter menus."""
    return audit.facets(session)


@router.post("/audit/revert-preview", response_model=RunRevertPreviewOut)
def preview_run_revert(body: RunRevertPreviewIn, _: ReadAuth, session: DbSession) -> dict:
    """Preview reverting an agent run or session (`run_key` or `event_ids`): shows which board
    changes can be put back, which conflicted because a field changed since, and which triggered
    external deliveries (`webhook`, `email`, `push`) that Slate cannot undo."""
    return revert.preview_run(session, run_key=body.run_key, event_ids=body.event_ids)


@router.post("/audit/revert-run", response_model=RunRevertOut)
def revert_run(body: RunRevertIn, auth: WriteAuth, session: DbSession) -> dict:
    """Revert the reversible item changes of an agent run or session newest-to-oldest in one
    atomic write (`session_ref` `revert:<run>`). 409 when any field changed since unless
    `skip_conflicts` is true."""
    return revert.revert_run(
        session,
        auth.actor,
        run_key=body.run_key,
        event_ids=body.event_ids,
        skip_conflicts=body.skip_conflicts,
    )


_exporting = Slots("exports under way", each=1, total=3)


@router.get(
    "/audit.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "CSV download"}},
)
def audit_csv(
    auth: ReadAuth,
    session: DbSession,
    actor: ActorQ = None,
    actor_kind: KindQ = None,
    source: SourceQ = None,
    type: TypeQ = None,
    item_id: IdQ = None,
    list_id: IdQ = None,
    section_id: IdQ = None,
    since: datetime | None = None,
    until: datetime | None = None,
    q: TextQ = None,
) -> Response:
    """The audit log with the same filters, as CSV (newest first, up to 50,000 rows or 50 million
    characters)."""
    f = _filter(actor, actor_kind, source, type, item_id, list_id, section_id, since, until, q)
    with _exporting.hold(auth.account.id):
        text = audit.export_csv(session, f)
    return Response(
        text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="slate-audit.csv"'},
    )
