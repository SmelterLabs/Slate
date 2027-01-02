"""Human browser authentication: password login, magic links, and optional OIDC sign-in."""

from __future__ import annotations

import hmac
from collections import OrderedDict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from slate import mailer
from slate.api.accounts import AccountOut
from slate.api.auth import (
    DbSession,
    WriteAuth,
    check_browser_write,
    parse_bearer,
    public_origin,
    unauthorized,
)
from slate.api.collaboration import Attempts, client_key, set_session_cookie
from slate.models import utcnow
from slate.service import access, accounts, human_auth
from slate.service.errors import Forbidden

router = APIRouter(tags=["auth"])
login_attempts = Attempts()
# Wrong passwords per name, from any address: what one address may try does not bound a guesser
# with many. Whoever has signed in from a resolved address before is not held up there by
# failures from other addresses, but repeated wrong passwords from that address still hit
# `known_login_failures`.
login_failures = Attempts(limit=100, window=3600)
known_login_failures = Attempts(limit=20, window=3600)
signed_in_from: OrderedDict[tuple[str, str], None] = OrderedDict()
magic_attempts = Attempts()
oidc_attempts = Attempts()
password_attempts = Attempts()  # per account: guesses at its current password
exchange_attempts = Attempts()  # per client address: failed token-to-cookie exchange attempts
exchange_burst = Attempts(limit=60, window=60)  # per client address: total exchanges per minute
OIDC_STATE_COOKIE = "slate_oidc_state"
OIDC_CALLBACK_PATH = "/api/v1/auth/oidc/callback"


def _set_oidc_state_cookie(response: Response, request: Request, state: str) -> None:
    """Bind an OIDC flow to the initiating browser (prevents login CSRF)."""
    response.set_cookie(
        OIDC_STATE_COOKIE,
        accounts.hash_token(state),
        max_age=int(human_auth._OIDC_STATE_TTL),
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path=OIDC_CALLBACK_PATH,
    )


class AuthMethodsOut(BaseModel):
    bootstrapped: bool
    password: bool = True
    magic_link: bool = False
    oidc: bool = False
    oidc_provider_name: str | None = None
    setup_secret_required: bool = False


class PasswordLoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(
        min_length=1, max_length=254, description="Account handle or email address"
    )
    password: str = Field(min_length=1, max_length=128)
    label: str | None = Field(default=None, max_length=100)


class AuthSessionOut(BaseModel):
    account: AccountOut
    session_id: str
    session_expires_at: datetime | None


class SessionExchangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str | None = Field(default=None, min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=100)


class PasswordChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str | None = Field(default=None, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)
    revoke_api_tokens: bool = Field(
        default=False,
        description="When true, also revoke this account's non-session API and assistant tokens",
    )


class EmailUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(default=None, max_length=254)


class MagicLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)


class MagicLinkVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=10, max_length=120)


class OidcStartOut(BaseModel):
    authorize_url: str
    state: str


@router.get("/auth/methods", response_model=AuthMethodsOut)
def auth_methods(request: Request, session: DbSession) -> AuthMethodsOut:
    """Public sign-in capabilities for the login screen (no secrets or account data)."""
    from slate.api.accounts import bootstrap_requires_secret

    bootstrapped = accounts._bootstrapped(session)
    oidc = human_auth.oidc_enabled()
    return AuthMethodsOut(
        bootstrapped=bootstrapped,
        password=True,
        magic_link=mailer.enabled(),
        oidc=oidc,
        oidc_provider_name=human_auth.oidc_provider_label() if oidc else None,
        setup_secret_required=False if bootstrapped else bootstrap_requires_secret(request),
    )


@router.post("/auth/login", response_model=AuthSessionOut)
def login_password(
    body: PasswordLoginIn, request: Request, response: Response, session: DbSession
) -> AuthSessionOut:
    """Sign in with handle or email + password; sets the HttpOnly `slate_session` cookie."""
    check_browser_write(request)
    address, name = client_key(request), body.identifier.strip().lower()
    login_attempts.take(address)
    known = address != "unknown" and (name, address) in signed_in_from
    known_key = f"{name}\0{address}"
    if known:
        known_login_failures.take(known_key, spend=False)
    else:
        login_failures.take(name, spend=False)
    try:
        account, token, plaintext = human_auth.login_with_password(
            session,
            identifier=body.identifier,
            password=body.password,
            label=body.label,
            user_agent=request.headers.get("user-agent"),
        )
    except Forbidden:
        if known:
            known_login_failures.take(known_key)
        else:
            login_failures.take(name)
        raise
    if address != "unknown":
        signed_in_from[name, address] = None
        signed_in_from.move_to_end((name, address))
        while len(signed_in_from) > 1024:
            signed_in_from.popitem(last=False)
    set_session_cookie(response, request, plaintext)
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionOut(
        account=AccountOut.model_validate(account),
        session_id=token.id,
        session_expires_at=access.visible_session_expires_at(session, token, account),
    )


@router.post("/session/exchange", response_model=AuthSessionOut)
def exchange_session(
    request: Request,
    response: Response,
    session: DbSession,
    body: SessionExchangeIn | None = None,
    authorization: Annotated[str | None, Header()] = None,
) -> AuthSessionOut:
    """Exchange a valid existing Slate token (in JSON `{"token": ...}` or `Authorization: Bearer`)
    for an HttpOnly `slate_session` browser cookie. The minted session inherits the source token's
    exact scopes, limits, and OAuth client and never outlives it (capped at 30 days)."""
    check_browser_write(request)
    key = client_key(request)
    exchange_attempts.take(key, spend=False)
    exchange_burst.take(key)
    raw_token = (body.token or "").strip() if body and body.token else parse_bearer(authorization)
    if not raw_token:
        exchange_attempts.take(key, spend=True)
        raise unauthorized("missing token")
    exchanged = accounts.exchange_session(
        session,
        raw_token,
        label=body.label if body else None,
        user_agent=request.headers.get("user-agent"),
    )
    if exchanged is None:
        exchange_attempts.take(key, spend=True)
        raise unauthorized("invalid or revoked token")
    account, token, plaintext = exchanged
    max_age = (
        int((token.expires_at - utcnow()).total_seconds())
        if token.expires_at is not None
        else 30 * 86400
    )
    set_session_cookie(response, request, plaintext, max_age=max_age)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return AuthSessionOut(
        account=AccountOut.model_validate(account),
        session_id=token.id,
        session_expires_at=access.visible_session_expires_at(session, token, account),
    )


@router.put("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def set_my_password(
    body: PasswordChangeIn,
    request: Request,
    response: Response,
    auth: WriteAuth,
    session: DbSession,
) -> None:
    """Set or change the signed-in person's local password. Needs a browser session, or a token
    with its person's full power (`admin` for an owner or admin, and no limit). When called from
    an exchanged browser cookie with `revoke_api_tokens=true`, mints a fresh direct browser
    session cookie so the current browser stays signed in after its source API token is revoked."""
    if auth.account.password_hash:
        password_attempts.take(auth.account.id)
    human_auth.set_password(
        session,
        auth.actor,
        account_id=auth.account.id,
        new_password=body.new_password,
        current_password=body.current_password,
        by=auth.principal,
        revoke_api_tokens=body.revoke_api_tokens,
    )
    if (
        body.revoke_api_tokens
        and auth.principal.browser_session
        and auth.principal.exchanged
        and not request.headers.get("authorization")
    ):
        _, plaintext = accounts.create_browser_session(
            session,
            auth.actor,
            account_id=auth.account.id,
            label="Browser session",
            user_agent=request.headers.get("user-agent"),
        )
        accounts.revoke_token(
            session, auth.actor, token_id=auth.principal.token_id, by=auth.principal
        )
        set_session_cookie(response, request, plaintext)
        response.headers["Cache-Control"] = "no-store"


@router.put("/auth/email", status_code=status.HTTP_204_NO_CONTENT)
def set_my_email(body: EmailUpdateIn, auth: WriteAuth, session: DbSession) -> Response:
    """Set or clear the signed-in person's sign-in email address. Needs the same credential as
    `PUT /auth/password`."""
    human_auth.set_email(
        session,
        auth.actor,
        account_id=auth.account.id,
        email=body.email,
        by=auth.principal,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/auth/magic-link", status_code=status.HTTP_202_ACCEPTED)
def request_magic_link(
    body: MagicLinkIn, request: Request, session: DbSession, background: BackgroundTasks
) -> dict[Literal["sent"], bool]:
    """Email a 15-minute single-use sign-in link when SMTP is configured. The answer never says
    whether the address has an account, not by its time either: the mail goes out after it. One
    mailbox gets at most one a minute and five an hour."""
    check_browser_write(request)
    magic_attempts.take(client_key(request))
    issued = human_auth.request_magic_link(session, email=body.email)
    if issued is not None:
        _, secret, to_email = issued
        background.add_task(human_auth.send_magic_link_email, to_email, secret)
    return {"sent": True}


@router.post("/auth/magic-link/verify", response_model=AuthSessionOut)
def verify_magic_link(
    body: MagicLinkVerifyIn, request: Request, response: Response, session: DbSession
) -> AuthSessionOut:
    """Consume a single-use magic link and set the HttpOnly `slate_session` cookie."""
    check_browser_write(request)
    magic_attempts.take(client_key(request))
    account, token, plaintext = human_auth.verify_magic_link(
        session,
        token=body.token,
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookie(response, request, plaintext)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return AuthSessionOut(
        account=AccountOut.model_validate(account),
        session_id=token.id,
        session_expires_at=access.visible_session_expires_at(session, token, account),
    )


@router.get("/auth/oidc/start", response_model=OidcStartOut)
async def oidc_start(
    request: Request, response: Response, redirect: bool = False
) -> Response | OidcStartOut:
    """Start OIDC + PKCE sign-in. Returns `{authorize_url, state}` or redirects when asked."""
    oidc_attempts.take(client_key(request))
    callback_url = public_origin(request) + OIDC_CALLBACK_PATH
    data = await run_in_threadpool(human_auth.oidc_start, redirect_uri=callback_url)
    target: Response = (
        RedirectResponse(data["authorize_url"], status_code=status.HTTP_302_FOUND)
        if redirect
        else response
    )
    _set_oidc_state_cookie(target, request, data["state"])
    target.headers["Cache-Control"] = "no-store"
    if redirect:
        return target
    return OidcStartOut(**data)


@router.get("/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    session: DbSession,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    """Complete OIDC callback, set the HttpOnly `slate_session` cookie, and redirect to `/`."""
    if error or not code or not state:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=error or "missing code or state")
    cookie_hash = request.cookies.get(OIDC_STATE_COOKIE, "")
    if not cookie_hash or not hmac.compare_digest(cookie_hash, accounts.hash_token(state)):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="OIDC sign-in must finish in the browser that started it",
        )
    ua = request.headers.get("user-agent")
    _, _, plaintext = await run_in_threadpool(
        human_auth.oidc_complete, session, code=code, state=state, user_agent=ua
    )
    resp = RedirectResponse("/", status_code=status.HTTP_302_FOUND)
    set_session_cookie(resp, request, plaintext)
    resp.delete_cookie(
        OIDC_STATE_COOKIE,
        path=OIDC_CALLBACK_PATH,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp
