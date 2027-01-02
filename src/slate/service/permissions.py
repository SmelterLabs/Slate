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
from datetime import datetime, timedelta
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
    Token,
    Watcher,
    utcnow,
)
from slate.service import access, accounts, guests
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
        upgraded: list[Token] = []
        if account.kind == AccountKind.person and (
            (old == Role.guest and new in (Role.member, Role.admin, Role.owner))
            or (old == Role.member and new in (Role.admin, Role.owner))
        ):
            for tok in accounts.unrevoked_sessions(session, account.id):
                if tok.oauth_client or tok.source_token_id:
                    continue
                is_guest_default = old == Role.guest and tok.limit_json == {"level": "edit"}
                if tok.limit_json and not is_guest_default:
                    continue
                changed = False
                if is_guest_default:
                    tok.limit_json = None
                    changed = True
                if (
                    new in (Role.owner, Role.admin)
                    and "write" in tok.scopes.split()
                    and "admin" not in tok.scopes.split()
                ):
                    tok.scopes = "read write admin"
                    changed = True
                if changed:
                    upgraded.append(tok)
        account.role = new
        cx.record(
            "account.role_changed",
            subject_id=account.id,
            field="role",
            before=old,
            after=new,
            covers=[account, *upgraded],
        )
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


def _other_partner_share(
    session: Session, account_id: str, *, exclude_section_id: str | None = None
) -> bool:
    """Whether `account_id` holds a Partner share on any private section other than
    `exclude_section_id`."""
    q = (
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
    if exclude_section_id is not None:
        q = q.where(Share.scope_id != exclude_section_id)
    with access.unrestricted(session):
        return session.scalar(q) is not None


def _sync_partner_sessions(
    cx: Any,
    account: Account,
    *,
    was_partner: bool,
    now_partner: bool,
    now: datetime,
) -> None:
    """Keep active browser sessions aligned when an account gains or loses its Partner status:
    promoting gives active sessions a full 30-day inactivity buffer; demoting from Partner back
    to guest sets active (within sliding window) sessions to expire 30 days from now."""
    if was_partner == now_partner or account.kind != AccountKind.person:
        return
    with access.unrestricted(cx.session):
        sessions_list = accounts.unrevoked_sessions(cx.session, account.id)
    target_exp = now + timedelta(days=access.PARTNER_SESSION_DAYS)
    for tok in sessions_list:
        if tok.expires_at is None or tok.source_token_id:
            continue
        if was_partner:
            anchor = tok.last_used_at or tok.created_at
            sliding = anchor + timedelta(days=access.PARTNER_SESSION_DAYS)
            old_deadline = sliding if sliding > tok.expires_at else tok.expires_at
        else:
            old_deadline = tok.expires_at
        if old_deadline <= now:
            # Never revive an already-expired session (for example, a guest whose 30-day
            # session ended before they were promoted to Partner): revoke it cleanly so
            # sliding partner renewal cannot bring it back to life.
            cx.derive(
                tok,
                "token.revoked",
                field="revoked_at",
                before=None,
                after=now,
                revoked_at=now,
            )
            continue
        if tok.expires_at < target_exp:
            old_exp = tok.expires_at
            cx.derive(
                tok,
                "session.extended",
                field="expires_at",
                before=old_exp,
                after=target_exp,
                expires_at=target_exp,
                expiry_notified_at=None,
            )


def _invited_by_map(session: Session, section_id: str) -> dict[str, str]:
    """Map each account shared on `section_id` to the account id that originally invited or
    shared them (preferring the share's original `created_by`, falling back to the first
    accepted, non-revoked invitation). Later reissues, revoked links, and unaccepted links
    never overwrite attribution."""
    out: dict[str, str] = {}
    with access.unrestricted(session):
        for acct_id, created_by in session.execute(
            select(Share.account_id, Share.created_by).where(
                Share.scope_kind == "section", Share.scope_id == section_id
            )
        ):
            if created_by and created_by != acct_id:
                out[acct_id] = created_by
        inv_rows = session.execute(
            select(Invitation.account_id, Invitation.created_by)
            .where(
                Invitation.section_id == section_id,
                Invitation.created_by != Invitation.account_id,
                Invitation.accepted_at.is_not(None),
                Invitation.revoked_at.is_(None),
            )
            .order_by(
                Invitation.accepted_at.asc(), Invitation.created_at.asc(), Invitation.id.asc()
            )
        ).all()
        for acct_id, created_by in inv_rows:
            if created_by:
                out.setdefault(acct_id, created_by)
    return out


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
    list. Owners/admins manage all shares (including `partner` on private sections for person
    accounts); a project Partner may change or revoke an existing non-partner guest person's
    share (`view`, `comment`, `edit` or null) in that section only."""
    if not by.is_admin:
        if scope_kind != "section":
            raise Forbidden("only an owner or admin can manage list shares")
        access.require_section_manager(session, scope_id, "change access in this section")
    scope_obj = _scope(session, scope_kind, scope_id)
    account = get_account(session, account_id)
    parsed_level: ShareLevel | None = None
    if level is not None:
        try:
            parsed_level = ShareLevel(level)
        except ValueError:
            raise Invalid("level must be view, comment, edit or partner") from None
    if not by.is_admin:
        if parsed_level == ShareLevel.partner:
            raise Forbidden("only an owner or admin can grant partner access")
        if (
            account.id == by.account.id
            or account.kind != AccountKind.person
            or _role(account) != Role.guest
        ):
            raise Forbidden("partners can only change guests in this project")
    elif parsed_level == ShareLevel.partner:
        if scope_kind != "section" or not scope_obj.private:
            raise Invalid("partner access is only for a private section")
        if account.kind != AccountKind.person:
            raise Invalid("only person accounts can be a project partner")
        if _role(account) in (Role.owner, Role.admin):
            raise Invalid("owners and admins already have full access")
    with access.unrestricted(session):
        existing = session.scalar(
            select(Share).where(
                Share.account_id == account.id,
                Share.scope_kind == scope_kind,
                Share.scope_id == scope_id,
            )
        )
    if not by.is_admin:
        if existing is None:
            raise Forbidden(
                "partners can only change guests already in this project; invite them first"
            )
        if existing.level == ShareLevel.partner:
            raise Forbidden("only an owner or admin can change or remove a partner")
    if parsed_level is not None and existing is None:
        _one_project(session, account, scope_kind, scope_id)
    was_partner = access.has_partner_share(session, account.id)
    now_partner = (
        parsed_level == ShareLevel.partner and scope_kind == "section" and bool(scope_obj.private)
    ) or _other_partner_share(
        session, account.id, exclude_section_id=scope_id if scope_kind == "section" else None
    )
    now = utcnow()
    with apply_change(session, actor) as cx:
        changed = (
            existing is not None
            if parsed_level is None
            else existing is None or existing.level != parsed_level
        )
        if changed and scope_kind == "section":
            cx.record("section.participants_changed", subject_id=scope_id)
        if parsed_level is None:
            if existing is not None:
                cx.delete(existing, "share.revoked")
            if scope_kind == "section":
                retire_links(cx, account.id, scope_id)
            _sync_partner_sessions(
                cx, account, was_partner=was_partner, now_partner=now_partner, now=now
            )
            return None
        if existing is None:
            created = cx.create(
                Share(
                    account_id=account.id,
                    scope_kind=scope_kind,
                    scope_id=scope_id,
                    level=parsed_level,
                    created_by=actor.account_id,
                ),
                "share.granted",
            )
            _sync_partner_sessions(
                cx, account, was_partner=was_partner, now_partner=now_partner, now=now
            )
            return created
        cx.set(existing, "level", parsed_level, "share.changed")
        _sync_partner_sessions(
            cx, account, was_partner=was_partner, now_partner=now_partner, now=now
        )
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
    with access.unrestricted(session):
        row = session.get(Share, share_id)
    if row is None:
        raise NotFound(f"share {share_id} not found")
    account = get_account(session, row.account_id)
    if not by.is_admin:
        if row.scope_kind != "section":
            raise Forbidden("only an owner or admin can revoke list shares")
        access.require_section_manager(session, row.scope_id, "revoke shares in this section")
        if (
            row.level == ShareLevel.partner
            or account.id == by.account.id
            or account.kind != AccountKind.person
            or _role(account) != Role.guest
        ):
            raise Forbidden("only an owner or admin can change or remove this person")
    was_partner = access.has_partner_share(session, account.id)
    now_partner = _other_partner_share(
        session,
        account.id,
        exclude_section_id=row.scope_id if row.scope_kind == "section" else None,
    )
    now = utcnow()
    with apply_change(session, actor) as cx:
        if row.scope_kind == "section":
            cx.record("section.participants_changed", subject_id=row.scope_id)
            retire_links(cx, row.account_id, row.scope_id)
        cx.delete(row, "share.revoked")
        _sync_partner_sessions(
            cx, account, was_partner=was_partner, now_partner=now_partner, now=now
        )


def _remove_account_from_section_in_change(
    cx: Any,
    session: Session,
    *,
    section_id: str,
    section_list_ids: list[str],
    account: Account,
    now: datetime,
) -> tuple[int, int, int, int]:
    """Revoke one account's section/list shares in `section_id`, its invitations for `section_id`,
    and—when it is a guest with no remaining shares elsewhere—every browser session and unused
    second-device link. Returns `(removed_shares, revoked_invitations, revoked_sessions,
    remaining_shares)`."""
    with access.unrestricted(session):
        all_shares = list(session.scalars(select(Share).where(Share.account_id == account.id)))
    removed_shares = [
        s
        for s in all_shares
        if (s.scope_kind == "section" and s.scope_id == section_id)
        or (s.scope_kind == "list" and s.scope_id in section_list_ids)
    ]
    removed_ids = {s.id for s in removed_shares}
    remaining_shares = [s for s in all_shares if s.id not in removed_ids]
    was_partner = access.has_partner_share(session, account.id)
    now_partner = _other_partner_share(session, account.id, exclude_section_id=section_id)
    with access.unrestricted(session):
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
        # Also cancel any unused pending invitations this account issued for this section
        # (for example, a Partner removed before their invited guest accepted).
        pending_issued = list(
            session.scalars(
                select(Invitation).where(
                    Invitation.created_by == account.id,
                    Invitation.account_id != account.id,
                    Invitation.section_id == section_id,
                    Invitation.accepted_at.is_(None),
                    Invitation.revoked_at.is_(None),
                )
            )
        )
        sessions_to_revoke = (
            accounts.unrevoked_sessions(session, account.id)
            if _role(account) == Role.guest and not remaining_shares
            else []
        )
    revoked_inv_ids: set[str] = set()
    if removed_shares:
        for row in removed_shares:
            cx.delete(row, "share.revoked")
    for inv in [*invitations_to_revoke, *pending_issued]:
        if inv.id in revoked_inv_ids:
            continue
        revoked_inv_ids.add(inv.id)
        cx.set(inv, "revoked_at", now, "invitation.revoked")
    for tok in sessions_to_revoke:
        cx.set(tok, "revoked_at", now, "token.revoked")
    if not sessions_to_revoke:
        _sync_partner_sessions(
            cx, account, was_partner=was_partner, now_partner=now_partner, now=now
        )
    return (
        len(removed_shares),
        len(revoked_inv_ids),
        len(sessions_to_revoke),
        len(remaining_shares),
    )


@one_change
def remove_from_section(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    section_id: str,
    account_id: str,
    remove_invited_guests: bool = False,
) -> dict[str, int]:
    """Remove an account's access to a section in one change: deletes its section share (and any
    direct list shares inside that section), cancels all unrevoked invitations for that section
    (plus any unused links it issued there), and—when it is a guest with no remaining shares
    elsewhere—revokes every browser session on every device.

    When an owner or admin removes a Partner, guests that Partner invited keep their access by
    default (`remove_invited_guests=False`); pass `remove_invited_guests=True` to remove those
    guests in the same change."""
    if not by.is_admin:
        access.require_section_manager(session, section_id, "remove people from this section")
        if remove_invited_guests:
            raise Forbidden("only an owner or admin can remove guests invited by someone else")
    _scope(session, "section", section_id)
    account = get_account(session, account_id)
    if _role(account) in (Role.owner, Role.admin):
        if not by.is_admin:
            raise Forbidden("only an owner or admin can change owners or admins")
        raise Invalid(
            "owners and admins cannot be removed from a section; change their role in Members"
        )
    with access.unrestricted(session):
        section_list_ids = list(
            session.scalars(select(List.id).where(List.section_id == section_id))
        )
        target_shares = list(
            session.scalars(
                select(Share).where(
                    Share.account_id == account.id,
                    or_(
                        (Share.scope_kind == "section") & (Share.scope_id == section_id),
                        (Share.scope_kind == "list") & Share.scope_id.in_(section_list_ids),
                    ),
                )
            )
        )
        target_inv = session.scalar(
            select(Invitation.id)
            .where(
                Invitation.account_id == account.id,
                Invitation.section_id == section_id,
                Invitation.revoked_at.is_(None),
            )
            .limit(1)
        )
    is_target_partner = any(
        s.scope_kind == "section" and s.scope_id == section_id and s.level == ShareLevel.partner
        for s in target_shares
    )
    if not by.is_admin:
        if (
            account.id == by.account.id
            or account.kind != AccountKind.person
            or _role(account) != Role.guest
            or is_target_partner
        ):
            raise Forbidden("only an owner or admin can remove this person")
        if not target_shares and target_inv is None:
            raise NotFound("this person does not have access to this section")

    guest_accounts_to_remove: list[Account] = []
    if by.is_admin and remove_invited_guests:
        invited_by = _invited_by_map(session, section_id)
        with access.unrestricted(session):
            candidate_shares = list(
                session.scalars(
                    select(Share).where(
                        Share.scope_kind == "section",
                        Share.scope_id == section_id,
                        Share.level != ShareLevel.partner,
                        Share.account_id != account.id,
                    )
                )
            )
            for s in candidate_shares:
                if invited_by.get(s.account_id) != account.id:
                    continue
                guest_acct = session.get(Account, s.account_id)
                if (
                    guest_acct is not None
                    and guest_acct.kind == AccountKind.person
                    and _role(guest_acct) == Role.guest
                ):
                    guest_accounts_to_remove.append(guest_acct)

    now = utcnow()
    with apply_change(session, actor) as cx:
        rem_shares, rev_invs, rev_sessions, remaining = _remove_account_from_section_in_change(
            cx,
            session,
            section_id=section_id,
            section_list_ids=section_list_ids,
            account=account,
            now=now,
        )
        removed_guests = 0
        for guest_acct in guest_accounts_to_remove:
            g_shares, g_invs, g_sess, _ = _remove_account_from_section_in_change(
                cx,
                session,
                section_id=section_id,
                section_list_ids=section_list_ids,
                account=guest_acct,
                now=now,
            )
            rem_shares += g_shares
            rev_invs += g_invs
            rev_sessions += g_sess
            if g_shares or g_invs:
                removed_guests += 1
        if rem_shares:
            cx.record("section.participants_changed", subject_id=section_id)
    return {
        "removed_shares": rem_shares,
        "revoked_invitations": rev_invs,
        "revoked_sessions": rev_sessions,
        "remaining_shares": remaining,
        "removed_invited_guests": removed_guests,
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
    partner_shares_to_downgrade: list[Share] = []
    if not private and scope_kind == "section":
        partner_shares_to_downgrade = list(
            session.scalars(
                select(Share).where(
                    Share.scope_kind == "section",
                    Share.scope_id == scope_id,
                    Share.level == ShareLevel.partner,
                )
            )
        )
    now = utcnow()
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
        if partner_shares_to_downgrade:
            for s in partner_shares_to_downgrade:
                acct = get_account(session, s.account_id)
                now_partner = _other_partner_share(session, acct.id, exclude_section_id=scope_id)
                cx.set(s, "level", ShareLevel.edit, "share.changed")
                _sync_partner_sessions(cx, acct, was_partner=True, now_partner=now_partner, now=now)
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
    `{account_id, handle, display_name, kind, role, level, via, share_id, invited_by_id,
    invited_by_name}` where `via` is `role`, `section` or `share`. Workspace agents are omitted
    when the caller is a guest (including a project partner)."""
    obj = _scope(session, scope_kind, scope_id)
    caller = access.current(session)
    is_guest_caller = caller is not None and caller.role == Role.guest
    invited_by = _invited_by_map(session, obj.id) if scope_kind == "section" else {}
    out: list[dict[str, Any]] = []
    with access.unrestricted(session):
        levels = access.levels_on(session, scope_kind, obj.id)
        shares = {
            s.account_id: s
            for s in session.scalars(
                select(Share).where(Share.scope_kind == scope_kind, Share.scope_id == obj.id)
            )
        }
        inviter_ids = {iid for iid in invited_by.values() if iid}
        acct_ids = list(set(levels) | inviter_ids)
        accounts_by_id = {
            a.id: a
            for a in session.scalars(
                select(Account).where(Account.id.in_(acct_ids)).order_by(Account.handle)
            )
        }
        visible_accounts = sorted(
            (accounts_by_id[aid] for aid in levels if aid in accounts_by_id),
            key=lambda a: a.handle,
        )
        for account in visible_accounts:
            if is_guest_caller and guests.workspace_agent(account):
                continue
            level = levels[account.id]
            row = shares.get(account.id)
            if _role(account) in (Role.owner, Role.admin):
                via = "role"
            elif row is not None and access.level_rank(row.level) == level:
                via = "share"
            else:
                via = "section" if scope_kind == "list" else "role"
            inv_id = invited_by.get(account.id) if via == "share" else None
            inv_acct = accounts_by_id.get(inv_id) if inv_id else None
            if is_guest_caller and guests.workspace_agent(inv_acct):
                inv_id, inv_acct = None, None
            out.append(
                {
                    "account_id": account.id,
                    "handle": account.handle,
                    "display_name": account.display_name,
                    "kind": account.kind.value,
                    "role": _role(account).value,
                    "level": access.LEVEL_NAME[level],
                    "via": via,
                    "share_id": row.id if row is not None else None,
                    "invited_by_id": inv_id if inv_acct is not None else None,
                    "invited_by_name": inv_acct.display_name if inv_acct is not None else None,
                }
            )
    return out


def members(session: Session) -> list[dict[str, Any]]:
    """Every account with role, kind, share count, last activity, and (for guest people) whether
    their original inviter was a non-admin Partner, for the Members page and Share dialog."""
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
    rows = list(session.execute(select(Account, last_active).order_by(Account.handle)))
    accounts_by_id = {a.id: a for a, _ in rows}
    guest_ids = [a.id for a, _ in rows if a.kind == AccountKind.person and _role(a) == Role.guest]
    inviter_by_guest: dict[str, str] = {}
    if guest_ids:
        inv_rows = session.execute(
            select(Invitation.account_id, Invitation.created_by)
            .where(
                Invitation.account_id.in_(guest_ids),
                Invitation.created_by != Invitation.account_id,
                Invitation.revoked_at.is_(None),
            )
            .order_by(
                Invitation.accepted_at.is_(None).asc(),
                Invitation.accepted_at.asc(),
                Invitation.created_at.asc(),
                Invitation.id.asc(),
            )
        ).all()
        for acct_id, created_by in inv_rows:
            if created_by:
                inviter_by_guest.setdefault(acct_id, created_by)
        missing = [gid for gid in guest_ids if gid not in inviter_by_guest]
        if missing:
            share_rows = session.execute(
                select(Share.account_id, Share.created_by)
                .where(
                    Share.account_id.in_(missing),
                    Share.created_by != Share.account_id,
                )
                .order_by(Share.created_at.asc(), Share.id.asc())
            ).all()
            for acct_id, created_by in share_rows:
                if created_by:
                    inviter_by_guest.setdefault(acct_id, created_by)

    out: list[dict[str, Any]] = []
    for a, last in rows:
        inviter_id = inviter_by_guest.get(a.id)
        inviter = accounts_by_id.get(inviter_id) if inviter_id else None
        by_partner = bool(
            inviter is not None
            and inviter.kind == AccountKind.person
            and _role(inviter) not in (Role.owner, Role.admin)
        )
        out.append(
            {
                "account": a,
                "role": _role(a),
                "shares": counts.get(a.id, 0),
                "last_active_at": last,
                "invited_by_partner": by_partner,
                "invited_by_name": inviter.display_name
                if by_partner and inviter is not None
                else None,
            }
        )
    return out
