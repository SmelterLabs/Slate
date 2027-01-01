"""Private section invitations. Possession proves access to a link, NOT an email identity.

Seven-day, 256-bit single-use credentials become thirty-day, section-limited browser sessions.
Re-entry after logout/expiry needs a fresh admin-issued link. No email or password service.
"""

from __future__ import annotations

import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate import mailer
from slate.ids import new_id
from slate.models import (
    Account,
    AccountKind,
    Invitation,
    Role,
    Section,
    Share,
    ShareLevel,
    Source,
    Token,
    utcnow,
)
from slate.service import (
    access,
    accounts,
    agent_rules,
    guests,
    human_auth,
    permissions,
    sections,
)
from slate.service.core import Actor, apply_change, one_change, snapshot
from slate.service.errors import Conflict, Forbidden, Gone, Invalid, NotFound
from slate.settings import settings

log = logging.getLogger(__name__)

INVITE_RE = re.compile(r"^invite_([0-9A-Za-z]{12})_([A-Za-z0-9_-]{43})$")
SESSION_DAYS = 30
DEVICE_LINK_MINUTES = 60
_INVALID_INVITE = "This invitation is invalid, expired, or already used. Ask for a new link."


def whiteboard_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        url = urlsplit(value)
        valid = url.scheme == "https" and url.hostname and not url.username and not url.password
        valid = valid and not any(c.isspace() or ord(c) < 32 for c in value) and "\\" not in value
        _ = url.port
    except ValueError:
        valid = False
    if not valid or len(value) > 2048:
        raise Invalid("whiteboard_url must be an HTTPS URL without credentials")
    return value


def send_invite_email(to_email: str, secret: str, *, role: str) -> bool:
    """Deliver an invitation link via SMTP when configured. False when it could not be sent."""
    base = settings.public_url.rstrip("/")
    link = f"{base}/#/invite/{secret}" if base else secret
    body = (
        f"You have been invited to join Slate as a {role}.\n\n"
        f"Open this single-use link (valid for 7 days):\n\n{link}\n"
    )
    error = mailer.send(to_email, "You are invited to Slate", body, sign_in=True)
    if error:
        log.warning("an invitation could not be emailed: %s", error)
    return error is None


def _require_vouch(session: Session, by: Account, account: Account) -> None:
    """A link signs its holder in as `account`, with its role's full power. An admin hands a new
    person their first way in; once that person has any, only the owner issues another (the
    rule `accounts.create_token` keeps for tokens). A guest is re-invited by any admin: that
    is how one gets back in, and a guest reaches only the sections admins share."""
    if by.role == Role.owner or account.role == Role.guest:
        return
    if accounts.has_joined(session, account):
        raise Forbidden(
            "only the workspace owner can issue another sign-in link for a person who has joined"
        )


def _require_may_issue(session: Session, actor: Actor, by: accounts.Principal) -> None:
    """An invitation link signs its holder in, so it is a credential as well as a share: an
    agent needs both to be open to it (`invitation.created` is checked as sharing)."""
    permissions._require_manager(by)
    agent_rules.check(session, actor, "token.created")


@one_change
def issue(
    session: Session,
    actor: Actor,
    *,
    by: accounts.Principal,
    section_id: str | None = None,
    handle: str,
    display_name: str,
    role: str = "guest",
    email: str | None = None,
) -> tuple[Invitation, str]:
    """Unified invite-link issuer for guest, member, or admin person accounts."""
    _require_may_issue(session, actor, by)
    try:
        invite_role = Role(role)
    except ValueError:
        raise Invalid("role must be guest, member, or admin") from None
    if invite_role == Role.owner:
        raise Invalid("cannot invite as owner; transfer ownership from Members instead")
    if invite_role == Role.admin and by.account.role != Role.owner:
        raise Forbidden("only the workspace owner can invite admins")
    section: Section | None = None
    if invite_role == Role.guest:
        if not section_id:
            raise Invalid("choose an active private section before inviting a guest")
        section = sections.get_section(session, section_id)
        if not section.private or section.archived_at:
            raise Invalid("choose an active private section before inviting a guest")
    elif section_id:
        section = sections.get_section(session, section_id)
        if section.archived_at:
            raise Invalid("section is archived")
    email_norm = human_auth.normalize_email(email)
    account = session.scalar(select(Account).where(Account.handle == handle))
    if account:
        if account.kind != AccountKind.person or account.disabled_at:
            raise Invalid("invitations are only for active person accounts")
        if invite_role == Role.guest and account.role != Role.guest:
            raise Invalid("invitations are only for active guest person accounts")
        if invite_role != Role.guest and account.role != invite_role:
            raise Invalid(f"account '{handle}' already exists with role '{account.role.value}'")
        if email_norm and account.email and account.email != email_norm:
            raise Conflict("email does not match existing account email")
        _require_vouch(session, by.account, account)
    if email_norm:
        taken = session.scalar(
            select(Account.id).where(
                Account.email == email_norm,
                *([] if account is None else [Account.id != account.id]),
            )
        )
        if taken is not None:
            raise Conflict("email address is already in use")
    # An address on an invitation becomes the person's sign-in address only before they join.
    # Written to an account in use, it would let whoever holds the mailbox sign in as them.
    joined = account is not None and accounts.has_joined(session, account)
    with apply_change(session, actor) as cx:
        if account is None:
            account = accounts.create_account(
                session,
                actor,
                handle=handle,
                display_name=display_name,
                kind="person",
                role=invite_role.value,
            )
        if email_norm and not account.email and not joined:
            cx.set(account, "email", email_norm, "account.updated")
            cx.set(account, "email_verified", True, "account.updated")
        ident = new_id()
        secret = f"invite_{ident}_{secrets.token_urlsafe(32)}"
        row = cx.create(
            Invitation(
                id=ident,
                account_id=account.id,
                section_id=section.id if section else None,
                secret_hash=accounts.hash_token(secret),
                created_by=actor.account_id,
                expires_at=utcnow() + timedelta(days=7),
                role=invite_role,
                email=email_norm or account.email,
            ),
            "invitation.created",
        )
    return row, secret


def _validate_invitation(
    session: Session, secret: str, *, fresh: bool = False
) -> tuple[Invitation, Account, Section | None, Account | None, Token | None]:
    """Validate an unused invite or second-device link without revealing names on failure."""
    match = INVITE_RE.fullmatch(secret)
    if not match:
        raise Gone(_INVALID_INVITE)
    row = session.get(Invitation, match[1], populate_existing=fresh)
    now = utcnow()
    if (
        row is None
        or row.revoked_at
        or row.accepted_at
        or row.expires_at <= now
        or not hmac.compare_digest(row.secret_hash, accounts.hash_token(secret))
    ):
        raise Gone(_INVALID_INVITE)
    account = session.get(Account, row.account_id, populate_existing=fresh)
    if (
        account is None
        or account.disabled_at
        or account.kind != AccountKind.person
        or account.role != row.role  # promoted or demoted since: the link was for that role
    ):
        raise Gone(_INVALID_INVITE)

    is_self_device = row.created_by == row.account_id
    if is_self_device:
        if row.source_token_id is None:
            raise Gone(_INVALID_INVITE)
        source_token = session.get(Token, row.source_token_id, populate_existing=fresh)
        if (
            source_token is None
            or source_token.account_id != account.id
            or source_token.revoked_at is not None
            or (source_token.expires_at is not None and source_token.expires_at <= now)
        ):
            raise Gone(_INVALID_INVITE)
        if row.session_expires_at is not None and row.session_expires_at <= now:
            raise Gone(_INVALID_INVITE)
        if account.role == Role.guest:
            has_share = session.scalar(
                select(Share.id).where(Share.account_id == account.id).limit(1)
            )
            if has_share is None:
                raise Gone(_INVALID_INVITE)
        return row, account, None, None, source_token

    section = (
        session.get(Section, row.section_id, populate_existing=fresh) if row.section_id else None
    )
    is_guest_invite = row.role == Role.guest
    if is_guest_invite and (section is None or section.archived_at or not section.private):
        raise Gone(_INVALID_INVITE)
    inviter = session.get(Account, row.created_by, populate_existing=fresh)
    if inviter is None or inviter.disabled_at or inviter.role not in (Role.owner, Role.admin):
        # Only a current owner or admin vouches for a guest or member.
        raise Gone(_INVALID_INVITE)
    try:
        _require_vouch(session, inviter, account)  # they may have joined by another link
    except Forbidden:
        raise Gone(_INVALID_INVITE) from None
    return row, account, section, inviter, None


def _capped_session_end(row: Invitation, source_token: Token) -> datetime | None:
    ends = [dt for dt in (row.session_expires_at, source_token.expires_at) if dt is not None]
    return min(ends) if ends else None


def preview(session: Session, secret: str) -> dict:
    """Return who invited the holder and to which project, ONLY for a valid unused link."""
    row, account, section, inviter, source_token = _validate_invitation(session, secret)
    is_self_device = row.created_by == row.account_id
    session_end = (
        _capped_session_end(row, source_token) if is_self_device and source_token else None
    )
    return {
        "inviter_name": None if is_self_device else (inviter.display_name if inviter else None),
        "section_name": section.name if section else None,
        "role": row.role.value,
        "handle": account.handle,
        "display_name": account.display_name,
        "self_device": is_self_device,
        "has_password": bool(account.password_hash),
        "session_days": SESSION_DAYS,
        "session_expires_at": session_end,
    }


@one_change
def issue_device_link(
    session: Session, actor: Actor, *, by: accounts.Principal
) -> tuple[Invitation, str]:
    """Let a signed-in person mint a single-use link to sign in another device of their own.
    Never exceeds or outlives the caller's current browser session or account shares."""
    account = by.account
    if account.kind != AccountKind.person or account.disabled_at:
        raise Forbidden("only active person accounts can create a second-device link")
    accounts.require_account_power(session, "create a second-device link", token_id=by.token_id)
    source_token = session.get(Token, by.token_id, populate_existing=True)
    now = utcnow()
    if (
        source_token is None
        or source_token.revoked_at is not None
        or not source_token.browser_session
    ):
        raise Forbidden("sign in with a browser session to create a link for another device")
    if source_token.expires_at is not None and source_token.expires_at <= now:
        raise Gone("your browser session has expired")
    if account.role == Role.guest:
        has_share = session.scalar(
            select(Share.id).where(Share.account_id == account.id).limit(1)
        )
        if has_share is None:
            raise Forbidden("You no longer have access to any shared project.")
    session_end = source_token.expires_at
    link_end = now + timedelta(minutes=DEVICE_LINK_MINUTES)
    if session_end is not None and session_end < link_end:
        link_end = session_end
    with apply_change(session, actor) as cx:
        ident = new_id()
        secret = f"invite_{ident}_{secrets.token_urlsafe(32)}"
        row = cx.create(
            Invitation(
                id=ident,
                account_id=account.id,
                section_id=None,
                secret_hash=accounts.hash_token(secret),
                created_by=account.id,
                expires_at=link_end,
                session_expires_at=session_end,
                source_token_id=source_token.id,
                role=account.role,
                email=account.email,
            ),
            "invitation.created",
        )
    return row, secret


def accept(
    session: Session,
    secret: str,
    *,
    password: str | None = None,
    user_agent: str | None = None,
) -> tuple[Invitation, str, Token, str | None]:
    # Pre-check before costly password hashing so made-up links do no work.
    row_pre, _, _, _, _ = _validate_invitation(session, secret)
    if row_pre.created_by == row_pre.account_id and password is not None:
        raise Invalid("set or change your password in Settings instead")
    pw_hash = human_auth.hash_password(password) if password is not None else None
    # apply_change's process-wide writer lock spans validation, consumption, grant, and session.
    # Refresh under that lock: concurrent requests cannot both consume a cached pending row.
    with apply_change(session, Actor("pending", Source.ui)) as cx:
        row, account, section, _, source_token = _validate_invitation(session, secret, fresh=True)
        is_self_device = row.created_by == row.account_id
        is_guest_invite = row.role == Role.guest
        cx.actor = Actor(account.id, Source.ui)
        if is_self_device:
            assert source_token is not None
            cap = _capped_session_end(row, source_token)
            if cap is not None and cap <= utcnow():
                raise Gone(_INVALID_INVITE)
            token, plaintext = accounts.create_browser_session(
                session,
                cx.actor,
                account_id=account.id,
                label="Additional device session",
                expires_at=cap,
                scopes=source_token.scopes.split(),
                limit=source_token.limit_json,
                user_agent=user_agent,
            )
            landing_section: str | None = None
            if account.role == Role.guest:
                shared_sections = list(
                    session.scalars(
                        select(Share.scope_id).where(
                            Share.account_id == account.id, Share.scope_kind == "section"
                        )
                    )
                )
                if len(shared_sections) == 1:
                    landing_section = shared_sections[0]
        else:
            if pw_hash is not None:
                cx.set(account, "password_hash", pw_hash, "account.password_changed")
            if is_guest_invite and section is not None:
                grant = session.scalar(
                    select(Share).where(
                        Share.account_id == account.id,
                        Share.scope_kind == "section",
                        Share.scope_id == section.id,
                    )
                )
                if grant is None:
                    cx.create(
                        Share(
                            account_id=account.id,
                            scope_kind="section",
                            scope_id=section.id,
                            level=ShareLevel.edit,
                            created_by=row.created_by,
                        ),
                        "share.granted",
                    )
                # An existing share stays as the admin set it: a link neither raises nor lowers it.
            token, plaintext = accounts.create_browser_session(
                session,
                cx.actor,
                account_id=account.id,
                label="Project browser session" if is_guest_invite else "Browser session",
                days=SESSION_DAYS,
                user_agent=user_agent,
            )
            if section is not None:
                cx.record("section.participants_changed", subject_id=section.id)
            landing_section = row.section_id
        cx.set(row, "accepted_at", utcnow(), "invitation.accepted")
        cx.set(row, "token_id", token.id, "invitation.accepted")
        if pw_hash is not None:
            human_auth.close_other_ways_in(cx, account, keep_token_id=token.id)
    return row, plaintext, token, landing_section


def _invitation(session: Session, invitation_id: str) -> Invitation:
    row = session.get(Invitation, invitation_id, populate_existing=True)
    if row is None:
        raise NotFound("invitation not found")
    return row


def extend(
    session: Session, actor: Actor, *, by: accounts.Principal, invitation_id: str
) -> tuple[Invitation, Token]:
    """Push the accepted invitation's browser session out to thirty days from now."""
    permissions._require_manager(by)
    with apply_change(session, actor) as cx:
        row = _invitation(session, invitation_id)
        if row.revoked_at:
            raise Gone("this invitation was cancelled; issue a new link instead")
        if row.token_id is None:
            raise Invalid("the invitation has not been accepted yet, so there is no session")
        token = session.get(Token, row.token_id, populate_existing=True)
        if token is None or token.revoked_at:
            raise Gone("that session was signed out or revoked; issue a new link instead")
        account = accounts.get_account(session, token.account_id)
        accounts._require_outranks(by, account, "extend a session of")
        if account.disabled_at:
            raise Invalid("account is disabled")
        cx.set(token, "expires_at", utcnow() + timedelta(days=SESSION_DAYS), "session.extended")
    return row, token


def reissue(
    session: Session, actor: Actor, *, by: accounts.Principal, invitation_id: str
) -> tuple[Invitation, str]:
    """A fresh single-use link for the same person (and section, for guest invites). The original
    stays valid until used, cancelled or expired."""
    _require_may_issue(session, actor, by)
    with apply_change(session, actor) as cx:
        old = _invitation(session, invitation_id)
        if old.revoked_at:
            raise Gone("this invitation was cancelled; invite the person again instead")
        account = session.get(Account, old.account_id)
        section = session.get(Section, old.section_id) if old.section_id else None
        if account is None or account.disabled_at or account.kind != AccountKind.person:
            raise Invalid("invitations are only for active person accounts")
        if account.role != old.role:
            raise Invalid(f"this person is now '{account.role.value}'; invite them again as that")
        if old.role == Role.guest:
            if section is None or section.archived_at or not section.private:
                raise Invalid("choose an active private section before inviting a guest")
        elif old.role == Role.admin and by.account.role != Role.owner:
            raise Forbidden("only the workspace owner can reissue admin invitations")
        _require_vouch(session, by.account, account)
        ident = new_id()
        secret = f"invite_{ident}_{secrets.token_urlsafe(32)}"
        row = Invitation(
            id=ident,
            account_id=account.id,
            section_id=section.id if section else None,
            secret_hash=accounts.hash_token(secret),
            created_by=actor.account_id,
            created_at=utcnow(),
            expires_at=utcnow() + timedelta(days=7),
            role=old.role,
            email=old.email or account.email,
        )
        cx.create(row, "invitation.created", after={**snapshot(row), "reissued_from": old.id})
    return row, secret


def revoke(session: Session, actor: Actor, *, by: accounts.Principal, invitation_id: str) -> None:
    permissions._require_manager(by)
    with apply_change(session, actor) as cx:
        row = session.get(Invitation, invitation_id, populate_existing=True)
        if row is None:
            raise NotFound("invitation not found")
        cx.set(row, "revoked_at", utcnow(), "invitation.revoked")
        if row.token_id:
            accounts.revoke_token(session, actor, token_id=row.token_id, by=by)
        if row.section_id:
            permissions.retire_links(cx, row.account_id, row.section_id)


def project(session: Session, section_id: str) -> dict:
    section = sections.get_section(session, section_id)
    caller = access.current(session)
    if caller and caller.section_level(section_id) == 0:
        raise NotFound("section project not found")
    participants = []
    entries = permissions.who_can_see(session, "section", section_id)
    ids = [entry["account_id"] for entry in entries]
    by_id = {a.id: a for a in session.scalars(select(Account).where(Account.id.in_(ids)))}
    for entry in entries:
        # No preferences, presence, token metadata, or shares elsewhere.
        account = by_id[entry["account_id"]]
        # A guest is not shown the workspace's own agents: what they say on a project
        # is members-only (service/chat.py `members_only_post`).
        if caller and caller.role == Role.guest and guests.workspace_agent(account):
            continue
        participants.append(
            {
                "id": account.id,
                "handle": account.handle,
                "display_name": account.display_name,
                "kind": account.kind,
                # guest: an account that sees only what is shared with it. A guest agent on a
                # project is that project's own agent (the board's Ask picker starts on it).
                "role": account.role,
                "level": entry["level"],
            }
        )
    invited_by_name: str | None = None
    if caller and caller.role == Role.guest:
        with access.unrestricted(session):
            inviter_id = session.scalar(
                select(Invitation.created_by)
                .where(
                    Invitation.account_id == caller.account_id,
                    Invitation.section_id == section_id,
                    Invitation.created_by != caller.account_id,
                )
                .order_by(Invitation.accepted_at.desc(), Invitation.created_at.desc())
                .limit(1)
            )
            if inviter_id is None:
                inviter_id = session.scalar(
                    select(Share.created_by)
                    .where(
                        Share.account_id == caller.account_id,
                        Share.scope_kind == "section",
                        Share.scope_id == section_id,
                    )
                    .limit(1)
                )
            inviter = session.get(Account, inviter_id) if inviter_id else None
            if inviter is not None and inviter.kind == AccountKind.person:
                invited_by_name = inviter.display_name
    return {
        "section": snapshot(section),
        "participants": participants,
        "invited_by_name": invited_by_name,
    }
