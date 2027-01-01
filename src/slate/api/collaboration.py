"""Copyable invitations and cookie-backed browser sign-in; no outbound mail."""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import OrderedDict, deque
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from slate import mailer
from slate.api.auth import DbSession, ReadAuth, WriteAuth, check_browser_write
from slate.models import Account, Invitation, Role, ShareLevel, Token, utcnow
from slate.service import access, accounts, collaboration
from slate.service.core import snapshot
from slate.service.errors import Gone

router = APIRouter(tags=["collaboration"])
COOKIE = "slate_session"


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    section_id: str | None = Field(default=None, min_length=12, max_length=12)
    handle: str = Field(pattern=accounts.HANDLE_RE.pattern)
    display_name: str = Field(min_length=1, max_length=100)
    role: Literal["guest", "member", "admin"] = Field(
        default="guest", description="`guest` (requires a private section), `member`, or `admin`"
    )
    level: Literal["edit", "partner"] = Field(
        default="edit",
        description="`edit` (guest) or `partner` (owner/admin only, on a private section)",
    )
    email: str | None = Field(
        default=None, max_length=254, description="Optional email address to associate and email"
    )
    send_email: bool = Field(
        default=False, description="When true and SMTP is configured, email the invite link"
    )


class PreviewIn(BaseModel):
    secret: str = Field(max_length=100)


class AcceptIn(BaseModel):
    secret: str = Field(max_length=100)
    password: str | None = Field(
        default=None,
        min_length=10,
        max_length=128,
        description="Optional local password to set while accepting the invitation",
    )


class Attempts:
    """Single-process bounded limiter, independent of optional authenticated API limits: `limit`
    attempts per `window` seconds and key (ten a minute), at most 1,024 keys. There is no shared
    bucket on purpose: the secrets are 256-bit, so a workspace-wide cap, or one per invitation,
    would only let anyone lock everyone out. A password is guessable, so it has a second limiter
    keyed on the name (`auth_human.login_failures`)."""

    def __init__(self, limit: int = 10, window: float = 60):
        self.limit, self.window = limit, window
        self.lock = threading.Lock()
        self.clients = OrderedDict()

    def take(self, key: str, *, spend: bool = True):
        """Refuse the key when it is over its limit, else count this attempt. `spend=False` only
        asks."""
        now = time.monotonic()
        with self.lock:
            own = self.clients.setdefault(key, deque())
            while own and own[0] <= now - self.window:
                own.popleft()
            self.clients.move_to_end(key)
            while len(self.clients) > 1024:
                self.clients.popitem(last=False)
            if len(own) >= self.limit:
                wait = "an hour" if self.window >= 3600 else "a minute"
                raise HTTPException(
                    429,
                    f"Too many attempts. Try again in {wait}.",
                    headers={"Retry-After": str(int(self.window))},
                )
            if spend:
                own.append(now)


attempts = Attempts()  # per client address (accept)
preview_attempts = Attempts()  # per client address (failed preview probes)


def client_key(request: Request) -> str:
    """Who an anonymous caller is to a limiter: their address, or for IPv6 their /64 network
    (one subscriber holds a whole one, so a full address would be no limit)."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 4:
        return host
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def set_session_cookie(
    response: Response, request: Request, plaintext: str, *, max_age: int = 30 * 86400
) -> None:
    """The browser-session cookie: HttpOnly, SameSite=Strict, Secure on HTTPS, scoped to the
    API. Its `max_age` is only the browser's ceiling; the token's `expires_at` is what signs a
    guest out. `GET /me` re-sets it on every board load, so an extended session
    (`collaboration.extend`) is not lost to a cookie that aged out on day 31."""
    response.set_cookie(
        COOKIE,
        plaintext,
        max_age=max(60, min(30 * 86400, max_age)),
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/api/v1",
    )


@router.post("/invitations", status_code=201)
def issue(body: InviteIn, auth: WriteAuth, session: DbSession, response: Response) -> dict:
    """Invite a person (guest or partner on a private section, member, or admin); secret returned
    once. Owners and admins may invite any allowed role/level; project Partners may invite new
    or not-yet-joined guests (`role='guest'`, `level='edit'`) to their private section only."""
    row, secret = collaboration.issue(
        session,
        auth.actor,
        by=auth.principal,
        section_id=body.section_id,
        handle=body.handle,
        display_name=body.display_name,
        role=body.role,
        level=body.level,
        email=body.email,
    )
    emailed = False
    if body.send_email and row.email and mailer.enabled():
        emailed = collaboration.send_invite_email(row.email, secret, role=row.role.value)
    response.headers["Cache-Control"] = "no-store"
    return {
        **snapshot(row),
        "secret": secret,
        "role": row.role.value,
        "level": (row.level or ShareLevel.edit).value if row.role == Role.guest else None,
        "emailed": emailed,
    }


def _row(session, row: Invitation) -> dict:
    """The invitation plus the guest's name, inviter, and browser session details (no secret)."""
    with access.unrestricted(session):
        account = session.get(Account, row.account_id)
        inviter = session.get(Account, row.created_by) if row.created_by else None
        token = session.get(Token, row.token_id) if row.token_id else None
    visible_exp = (
        access.visible_session_expires_at(session, token, account)
        if token is not None and account is not None
        else None
    )
    expired = bool(
        token is not None
        and account is not None
        and token.revoked_at is None
        and access.is_token_expired(session, token, account)
    )
    renews = bool(account is not None and access.has_partner_share(session, account.id))
    return {
        **snapshot(row),
        "level": (row.level or ShareLevel.edit).value if row.role == Role.guest else None,
        "display_name": account.display_name if account else None,
        "handle": account.handle if account else None,
        "invited_by_id": row.created_by,
        "invited_by_name": inviter.display_name if inviter else None,
        "session_expires_at": visible_exp,
        "session_expired": expired,
        "session_renews": renews,
        "session_revoked_at": token.revoked_at if token else None,
        "session_user_agent": token.user_agent if token else None,
    }


@router.get("/invitations")
def invitations(auth: ReadAuth, session: DbSession, section_id: str | None = None) -> list[dict]:
    """Invitation lifecycle: all (or one section) for owners and admins; only non-partner guest
    invitations in their own partner section for a project Partner."""
    rows = collaboration.list_invitations(session, by=auth.principal, section_id=section_id)
    return [_row(session, row) for row in rows]


@router.post("/invitations/{invitation_id}/extend")
def extend(invitation_id: str, auth: WriteAuth, session: DbSession) -> dict:
    """Push the accepted invitation's browser session out to thirty days from now
    (`session.extended`). 422 before acceptance; 410 once cancelled or signed out. Allowed to
    owners/admins, and to project Partners for guests in their section."""
    row, _ = collaboration.extend(
        session, auth.actor, by=auth.principal, invitation_id=invitation_id
    )
    return _row(session, row)


@router.post("/invitations/{invitation_id}/reissue", status_code=201)
def reissue(
    invitation_id: str,
    auth: WriteAuth,
    session: DbSession,
    response: Response,
    send_email: bool = False,
) -> dict:
    """A fresh single-use link for the same person; optionally re-emails when SMTP is set.
    Allowed to owners/admins, and to project Partners only for unjoined guests they invited
    in their section who have no access elsewhere."""
    row, secret = collaboration.reissue(
        session, auth.actor, by=auth.principal, invitation_id=invitation_id
    )
    emailed = False
    if send_email and row.email and mailer.enabled():
        emailed = collaboration.send_invite_email(row.email, secret, role=row.role.value)
    response.headers["Cache-Control"] = "no-store"
    return {
        **snapshot(row),
        "secret": secret,
        "role": row.role.value,
        "level": (row.level or ShareLevel.edit).value if row.role == Role.guest else None,
        "reissued_from": invitation_id,
        "emailed": emailed,
    }


@router.delete("/invitations/{invitation_id}", status_code=204)
def revoke(invitation_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Cancel an invitation and its issued session; remove shares separately to end all access.
    Allowed to owners/admins, and to project Partners for guests in their section."""
    collaboration.revoke(session, auth.actor, by=auth.principal, invitation_id=invitation_id)
    return Response(status_code=204)


@router.post("/invitations/preview")
def preview(body: PreviewIn, request: Request, response: Response, session: DbSession) -> dict:
    """Reveal who invited the holder and to which project, ONLY for a valid unused link.
    Invalid, used or expired links return 410 and reveal nothing; attempt limits apply."""
    check_browser_write(request)
    key = client_key(request)
    preview_attempts.take(key, spend=False)
    try:
        data = collaboration.preview(session, body.secret)
    except Gone:
        preview_attempts.take(key, spend=True)
        raise
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return data


@router.post("/me/device-link", status_code=201)
def device_link(request: Request, response: Response, auth: WriteAuth, session: DbSession) -> dict:
    """Create a short-lived single-use link so the signed-in person can add another device
    without asking an owner; same account, same access and end date, never more."""
    check_browser_write(request)
    row, secret = collaboration.issue_device_link(session, auth.actor, by=auth.principal)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return {
        "id": row.id,
        "secret": secret,
        "expires_at": row.expires_at,
        "session_expires_at": row.session_expires_at,
    }


@router.post("/invitations/accept")
def accept(body: AcceptIn, request: Request, response: Response, session: DbSession) -> dict:
    """Consume a single-use invite link; sign in this browser with an HttpOnly cookie."""
    check_browser_write(request)
    attempts.take(client_key(request))
    row, plaintext, token, landing_section = collaboration.accept(
        session,
        body.secret,
        password=body.password,
        user_agent=request.headers.get("user-agent"),
    )
    max_age = (
        int((token.expires_at - utcnow()).total_seconds())
        if token.expires_at is not None
        else 30 * 86400
    )
    set_session_cookie(response, request, plaintext, max_age=max_age)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return {"section_id": landing_section, "account_id": row.account_id, "role": row.role.value}


@router.post("/session/logout", status_code=204)
def logout(request: Request, auth: ReadAuth, session: DbSession) -> Response:
    """Revoke the current credential and remove this browser's session cookie."""
    check_browser_write(request)
    accounts.revoke_token(session, auth.actor, token_id=auth.principal.token_id, by=auth.principal)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path="/api/v1", httponly=True, samesite="strict")
    return response


@router.get("/sections/{section_id}/project")
def project(section_id: str, _: ReadAuth, session: DbSession) -> dict:
    """Section project home metadata and scoped participant identities (no workspace presence)."""
    return collaboration.project(session, section_id)
