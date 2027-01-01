"""Roles, shares and privacy: the writes behind service/access.py, plus the reads the Members
page needs. Every change here is an event (`account.role_changed`, `share.granted`,
`share.changed`, `share.revoked`, `section.updated`/`list.updated` on `private`).

Who may do what:

- Only an owner or admin changes roles, shares or privacy.
- Only the owner makes someone an admin or owner, or demotes an admin. Making someone else
  owner hands ownership over: the old owner becomes an admin. There is always one owner.
- Nobody changes their own role (except by handing ownership over).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    Comment,
    Doc,
    DocComment,
    Event,
    Invitation,
    Item,
    ItemAssignee,
    List,
    Role,
    Section,
    Share,
    ShareLevel,
    Status,
    StatusKind,
    Watcher,
    utcnow,
)
from slate.service import access, accounts
from slate.service.accounts import Principal, get_account
from slate.service.core import Actor, apply_change, one_change
from slate.service.errors import Forbidden, Invalid, NotFound

SCOPE_KINDS = ("section", "list")


def _role(account: Account) -> Role:
    return Role(account.role or Role.member)


def _require_manager(by: Principal) -> None:
    if not by.is_admin:
        raise Forbidden("only an owner or admin can manage members and sharing")


def retire_links(cx: Any, account_id: str, section_id: str) -> None:
    """Cancel the unused invitation links for one guest and section (`invitation.revoked`):
    a link must never give back a section share that was taken away."""
    pending = cx.session.scalars(
        select(Invitation).where(
            Invitation.account_id == account_id,
            Invitation.section_id == section_id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    )
    for row in list(pending):
        cx.set(row, "revoked_at", utcnow(), "invitation.revoked")


def _scope(session: Session, scope_kind: str, scope_id: str) -> Section | List:
    if scope_kind not in SCOPE_KINDS:
        raise Invalid("scope_kind must be 'section' or 'list'")
    model = Section if scope_kind == "section" else List
    obj = session.get(model, scope_id)
    if obj is None:
        raise NotFound(f"{scope_kind} {scope_id} not found")
    return obj


# --- Roles ---------------------------------------------------------------------------------


@one_change
def set_role(
    session: Session, actor: Actor, *, by: Principal, account_id: str, role: str
) -> Account:
    _require_manager(by)
    try:
        new = Role(role)
    except ValueError:
        raise Invalid("role must be owner, admin, member or guest") from None
    account = get_account(session, account_id)
    old = _role(account)
    mine = _role(by.account)
    if old == new:
        return account
    if account.id == by.account.id:
        raise Invalid("you cannot change your own role")
    if mine != Role.owner and (new in (Role.owner, Role.admin) or old in (Role.owner, Role.admin)):
        raise Forbidden("only the owner can make or unmake admins")
    if new == Role.guest and account.kind == AccountKind.agent:
        _one_project_for_guest_role(session, account)
    with apply_change(session, actor) as cx:
        cx.set(account, "role", new, "account.role_changed")
        if new == Role.guest and account.kind == AccountKind.person:
            # A guest has no agent of their own (accounts.create_personal_agent); an admin can
            # turn one back on, and it then sees what its person sees.
            owned = session.scalars(
                select(Account).where(
                    Account.owner_account_id == account.id, Account.disabled_at.is_(None)
                )
            ).all()
            for agent in owned:
                cx.set(agent, "disabled_at", utcnow(), "account.disabled")
        if new == Role.owner:
            me = get_account(session, by.account.id)
            cx.set(me, "role", Role.admin, "account.role_changed")
    return account


# --- Shares --------------------------------------------------------------------------------


def list_shares(
    session: Session,
    *,
    account_id: str | None = None,
    scope_kind: str | None = None,
    scope_id: str | None = None,
) -> list[Share]:
    q = select(Share)
    if account_id:
        q = q.where(Share.account_id == account_id)
    if scope_kind:
        q = q.where(Share.scope_kind == scope_kind)
    if scope_id:
        q = q.where(Share.scope_id == scope_id)
    return list(session.scalars(q.order_by(Share.created_at, Share.id)))


@one_change
def share(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    account_id: str,
    scope_kind: str,
    scope_id: str,
    level: str | None,
) -> Share | None:
    """Grant (or change, or with `level=None` revoke) one account's access to a section or
    list. Returns the share, or None when revoked."""
    _require_manager(by)
    _scope(session, scope_kind, scope_id)
    account = get_account(session, account_id)
    if level is not None:
        try:
            level = ShareLevel(level)
        except ValueError:
            raise Invalid("level must be view, comment or edit") from None
    existing = session.scalar(
        select(Share).where(
            Share.account_id == account.id,
            Share.scope_kind == scope_kind,
            Share.scope_id == scope_id,
        )
    )
    if level is not None and existing is None:
        _one_project(session, account, scope_kind, scope_id)
    with apply_change(session, actor) as cx:
        changed = (
            existing is not None if level is None else existing is None or existing.level != level
        )
        if changed and scope_kind == "section":
            cx.record("section.participants_changed", subject_id=scope_id)
        if level is None:
            if existing is not None:
                cx.delete(existing, "share.revoked")
            if scope_kind == "section":
                retire_links(cx, account.id, scope_id)
            return None
        if existing is None:
            return cx.create(
                Share(
                    account_id=account.id,
                    scope_kind=scope_kind,
                    scope_id=scope_id,
                    level=level,
                    created_by=actor.account_id,
                ),
                "share.granted",
            )
        cx.set(existing, "level", level, "share.changed")
        return existing


def _one_project(session: Session, account: Account, scope_kind: str, scope_id: str) -> None:
    """A project's agent (a guest-role agent) works in one project: its own chat is that
    project's conversation with it, so a second project would read the first one's."""
    if account.kind != AccountKind.agent or _role(account) != Role.guest:
        return
    target = (
        scope_id
        if scope_kind == "section"
        else session.scalar(select(List.section_id).where(List.id == scope_id))
    )
    others = access.agent_projects(session, account.id) - {target}
    if others:
        raise Invalid(
            f"{account.display_name} is already the agent of another project; a project agent "
            "works in one project only (its chat is that project's). Remove it there first, or "
            "add another agent for this project"
        )


def _validate_initial_list_shares(
    session: Session,
    *,
    display_name: str,
    kind: AccountKind,
    role: Role,
    list_ids: list[str],
    level: str = "edit",
) -> tuple[list[str], ShareLevel]:
    """Validate optional initial list shares before creating an account and its shares in one
    transaction. Enforces the one-project guest rule across all requested lists."""
    try:
        share_level = ShareLevel(level)
    except ValueError:
        raise Invalid("level must be view, comment or edit") from None
    deduped = list(dict.fromkeys(list_ids))
    if not deduped:
        return [], share_level
    resolved: list[List] = []
    for list_id in deduped:
        lst = session.get(List, list_id)
        if lst is None:
            raise NotFound(f"list {list_id} not found")
        resolved.append(lst)
    if kind == AccountKind.agent and role == Role.guest:
        projects = {lst.section_id for lst in resolved}
        if len(projects) > 1:
            names = sorted(
                session.scalars(select(Section.name).where(Section.id.in_(projects))),
                key=str.lower,
            )
            raise Invalid(
                f"{display_name.strip()} cannot be shared into {len(projects)} projects "
                f"({', '.join(names)}); a guest agent works in one project only (its chat is that "
                "project's). Pick lists from one project only"
            )
    return deduped, share_level


def _one_project_for_guest_role(session: Session, account: Account) -> None:
    """An agent made a guest becomes a project's agent, so it may hold shares in one project
    only (`_one_project`)."""
    projects = access.agent_projects(session, account.id)
    if len(projects) < 2:
        return
    names = sorted(
        session.scalars(select(Section.name).where(Section.id.in_(projects))), key=str.lower
    )
    raise Invalid(
        f"{account.display_name} is shared into {len(projects)} projects "
        f"({', '.join(names)}); a guest agent works in one project only (its chat is that "
        "project's). Remove its shares in the other projects first"
    )


@one_change
def revoke_share(session: Session, actor: Actor, *, by: Principal, share_id: str) -> None:
    _require_manager(by)
    row = session.get(Share, share_id)
    if row is None:
        raise NotFound(f"share {share_id} not found")
    with apply_change(session, actor) as cx:
        if row.scope_kind == "section":
            cx.record("section.participants_changed", subject_id=row.scope_id)
            retire_links(cx, row.account_id, row.scope_id)
        cx.delete(row, "share.revoked")


@one_change
def remove_from_section(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    section_id: str,
    account_id: str,
) -> dict[str, int]:
    """Remove an account's access to a section in one change: deletes its section share (and any
    direct list shares inside that section), cancels all unrevoked invitations for that section,
    and—when it is a guest with no remaining shares elsewhere—revokes every browser session on
    every device."""
    _require_manager(by)
    _scope(session, "section", section_id)
    account = get_account(session, account_id)
    if _role(account) in (Role.owner, Role.admin):
        raise Invalid(
            "owners and admins cannot be removed from a section; change their role in Members"
        )
    section_list_ids = list(session.scalars(select(List.id).where(List.section_id == section_id)))
    all_shares = list(session.scalars(select(Share).where(Share.account_id == account.id)))
    removed_shares = [
        s
        for s in all_shares
        if (s.scope_kind == "section" and s.scope_id == section_id)
        or (s.scope_kind == "list" and s.scope_id in section_list_ids)
    ]
    removed_ids = {s.id for s in removed_shares}
    remaining_shares = [s for s in all_shares if s.id not in removed_ids]
    invitations_to_revoke = list(
        session.scalars(
            select(Invitation).where(
                Invitation.account_id == account.id,
                Invitation.revoked_at.is_(None),
                (
                    (Invitation.section_id == section_id)
                    | (
                        Invitation.section_id.is_(None)
                        if _role(account) == Role.guest and not remaining_shares
                        else False
                    )
                ),
            )
        )
    )
    sessions_to_revoke = (
        accounts.unrevoked_sessions(session, account.id)
        if _role(account) == Role.guest and not remaining_shares
        else []
    )
    now = utcnow()
    with apply_change(session, actor) as cx:
        if removed_shares:
            cx.record("section.participants_changed", subject_id=section_id)
            for row in removed_shares:
                cx.delete(row, "share.revoked")
        for inv in invitations_to_revoke:
            cx.set(inv, "revoked_at", now, "invitation.revoked")
        for tok in sessions_to_revoke:
            cx.set(tok, "revoked_at", now, "token.revoked")
    return {
        "removed_shares": len(removed_shares),
        "revoked_invitations": len(invitations_to_revoke),
        "revoked_sessions": len(sessions_to_revoke),
        "remaining_shares": len(remaining_shares),
    }


@one_change
def set_private(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    scope_kind: str,
    scope_id: str,
    private: bool,
    keep_account_ids: Sequence[str] | None = None,
) -> Section | List:
    _require_manager(by)
    obj = _scope(session, scope_kind, scope_id)
    keep_ids = list(dict.fromkeys(keep_account_ids or []))
    if keep_ids and not private:
        raise Invalid("keep_account_ids only applies when turning private on")
    to_share: list[Account] = []
    if keep_ids:
        existing_ids = set(
            session.scalars(
                select(Share.account_id).where(
                    Share.scope_kind == scope_kind,
                    Share.scope_id == scope_id,
                    Share.account_id.in_(keep_ids),
                )
            )
        )
        for aid in keep_ids:
            acct = get_account(session, aid)
            if _role(acct) in (Role.owner, Role.admin) or acct.id in existing_ids:
                continue
            if acct.owner_account_id is not None:
                raise Invalid(
                    f"share with {acct.display_name}'s owner instead of the personal agent directly"
                )
            _one_project(session, acct, scope_kind, scope_id)
            to_share.append(acct)
    with apply_change(session, actor) as cx:
        if to_share:
            for acct in to_share:
                cx.create(
                    Share(
                        account_id=acct.id,
                        scope_kind=scope_kind,
                        scope_id=scope_id,
                        level=ShareLevel.edit,
                        created_by=actor.account_id,
                    ),
                    "share.granted",
                )
            if scope_kind == "section":
                cx.record("section.participants_changed", subject_id=scope_id)
        cx.set(obj, "private", bool(private), f"{scope_kind}.updated")
    return obj


def private_preview(session: Session, scope_kind: str, scope_id: str) -> dict[str, Any]:
    """Who would lose access when turning Private on for this section or list, highlighting
    people and agents with active work there (assigned, asked or watching)."""
    obj = _scope(session, scope_kind, scope_id)
    if obj.private:
        return {"already_private": True, "affected": [], "other_losing_access": 0}
    with access.unrestricted(session):
        before = access.levels_on(session, scope_kind, obj.id)
        after = access.levels_on(session, scope_kind, obj.id, assume_private=True)
        losing_ids = set(before) - set(after)
        if not losing_ids:
            return {"already_private": False, "affected": [], "other_losing_access": 0}
        losing_accounts = list(
            session.scalars(
                select(Account).where(
                    Account.id.in_(losing_ids),
                    Account.handle != SYSTEM_HANDLE,
                    Account.disabled_at.is_(None),
                )
            )
        )
        # Personal agents inherit their owning member's access: keeping the owner keeps them.
        candidates = {a.id: a for a in losing_accounts if a.owner_account_id is None}
        resolve: dict[str, str] = {aid: aid for aid in candidates}
        for a in losing_accounts:
            if a.owner_account_id is not None and a.owner_account_id in candidates:
                resolve[a.id] = a.owner_account_id
        tracked = set(resolve)
        if not tracked:
            return {"already_private": False, "affected": [], "other_losing_access": 0}

        if scope_kind == "section":
            list_ids = list(
                session.scalars(
                    select(List.id).where(
                        List.section_id == obj.id,
                        List.archived_at.is_(None),
                        List.private.is_(False),
                    )
                )
            )
        else:
            list_ids = [obj.id] if obj.archived_at is None else []

        assigned_items: dict[str, set[str]] = {aid: set() for aid in candidates}
        asked_refs: dict[str, set[str]] = {aid: set() for aid in candidates}
        watching_items: dict[str, set[str]] = {aid: set() for aid in candidates}

        if list_ids:
            open_item_ids = list(
                session.scalars(
                    select(Item.id)
                    .outerjoin(Status, Status.id == Item.status_id)
                    .where(
                        Item.list_id.in_(list_ids),
                        Item.archived_at.is_(None),
                        or_(
                            Status.kind.is_(None),
                            Status.kind.not_in([StatusKind.done, StatusKind.cancelled]),
                        ),
                    )
                )
            )
            if open_item_ids:
                for aid, iid in session.execute(
                    select(ItemAssignee.account_id, ItemAssignee.item_id).where(
                        ItemAssignee.item_id.in_(open_item_ids),
                        ItemAssignee.account_id.in_(tracked),
                    )
                ):
                    assigned_items[resolve[aid]].add(iid)
                for aid, iid in session.execute(
                    select(Watcher.account_id, Watcher.item_id).where(
                        Watcher.item_id.in_(open_item_ids),
                        Watcher.account_id.in_(tracked),
                    )
                ):
                    watching_items[resolve[aid]].add(iid)
                for aid, iid in session.execute(
                    select(Item.waiting_on_account_id, Item.id).where(
                        Item.id.in_(open_item_ids),
                        Item.waiting_on_account_id.in_(tracked),
                    )
                ):
                    asked_refs[resolve[aid]].add(f"item:{iid}")

            for aid, iid in session.execute(
                select(Comment.assignee_id, Comment.item_id)
                .join(Item, Item.id == Comment.item_id)
                .where(
                    Item.list_id.in_(list_ids),
                    Item.archived_at.is_(None),
                    Comment.resolved_at.is_(None),
                    Comment.assignee_id.in_(tracked),
                )
            ):
                asked_refs[resolve[aid]].add(f"item:{iid}")

        doc_clause = (
            or_(Doc.section_id == obj.id, Doc.list_id.in_(list_ids))
            if scope_kind == "section" and list_ids
            else (Doc.section_id == obj.id if scope_kind == "section" else Doc.list_id == obj.id)
        )
        for aid, did in session.execute(
            select(DocComment.assignee_id, DocComment.doc_id)
            .join(Doc, Doc.id == DocComment.doc_id)
            .where(
                doc_clause,
                Doc.archived_at.is_(None),
                DocComment.resolved_at.is_(None),
                DocComment.assignee_id.in_(tracked),
            )
        ):
            asked_refs[resolve[aid]].add(f"doc:{did}")

        affected = []
        other = 0
        for acct in sorted(
            candidates.values(),
            key=lambda a: (a.kind != AccountKind.person, a.display_name.lower(), a.handle),
        ):
            n_assigned = len(assigned_items[acct.id])
            n_asked = len(asked_refs[acct.id])
            n_watching = len(watching_items[acct.id])
            if n_assigned or n_asked or n_watching:
                affected.append(
                    {
                        "account_id": acct.id,
                        "handle": acct.handle,
                        "display_name": acct.display_name,
                        "kind": acct.kind.value,
                        "role": _role(acct).value,
                        "assigned": n_assigned,
                        "asked": n_asked,
                        "watching": n_watching,
                    }
                )
            else:
                other += 1
        return {
            "already_private": False,
            "affected": affected,
            "other_losing_access": other,
        }


# --- Reads for the Members page ------------------------------------------------------------


def effective(session: Session, account_id: str) -> dict[str, Any]:
    """What `account_id` can reach: its role, and every section and list with the level
    (`all: True` = everything). A limited token sees only its own scoped access."""
    account = get_account(session, account_id)
    caller = access.caller(session)
    if caller is not None and caller.limited:
        if caller.account_id != account.id:
            raise Forbidden("only an admin or the account itself can see this")
        found = caller
    else:
        with access.unrestricted(session):
            found = access.compute(session, account)
    if found.lists is None:
        return {
            "account_id": account.id,
            "role": _role(account),
            "all": True,
            "sections": {},
            "lists": {},
        }
    return {
        "account_id": account.id,
        "role": _role(account),
        "all": False,
        "sections": {
            sid: access.LEVEL_NAME[lvl] for sid, lvl in (found.sections or {}).items() if lvl
        },
        "lists": {lid: access.LEVEL_NAME[lvl] for lid, lvl in found.lists.items()},
    }


def who_can_see(session: Session, scope_kind: str, scope_id: str) -> list[dict[str, Any]]:
    """Everyone who reaches a section or list, and how: the sharing dialog's list. Each row is
    `{account_id, level, via}` where `via` is `role`, `section`, `list` or `share`."""
    obj = _scope(session, scope_kind, scope_id)
    out: list[dict[str, Any]] = []
    with access.unrestricted(session):
        levels = access.levels_on(session, scope_kind, obj.id)
        shares = {
            s.account_id: s
            for s in session.scalars(
                select(Share).where(Share.scope_kind == scope_kind, Share.scope_id == obj.id)
            )
        }
        for account in session.scalars(
            select(Account).where(Account.id.in_(list(levels))).order_by(Account.handle)
        ):
            level = levels[account.id]
            row = shares.get(account.id)
            if _role(account) in (Role.owner, Role.admin):
                via = "role"
            elif row is not None and access.level_rank(row.level) == level:
                via = "share"
            else:
                via = "section" if scope_kind == "list" else "role"
            out.append(
                {
                    "account_id": account.id,
                    "level": access.LEVEL_NAME[level],
                    "via": via,
                    "share_id": row.id if row is not None else None,
                }
            )
    return out


def members(session: Session) -> list[dict[str, Any]]:
    """Every account with role, kind, share count and last activity, for the Members page."""
    counts = dict(
        session.execute(select(Share.account_id, func.count()).group_by(Share.account_id)).all()
    )
    last_active = (
        select(Event.at)
        .where(Event.actor_id == Account.id)
        .order_by(Event.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return [
        {
            "account": a,
            "role": _role(a),
            "shares": counts.get(a.id, 0),
            "last_active_at": last,
        }
        for a, last in session.execute(select(Account, last_active).order_by(Account.handle))
    ]
