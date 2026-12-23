"""Human browser authentication: password login, magic links, and optional OIDC sign-in."""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from slate import mailer
from slate.api.accounts import AccountOut
from slate.api.auth import DbSession, WriteAuth, check_browser_write
from slate.api.collaboration import Attempts, set_session_cookie
from slate.db import release
from slate.service import accounts, human_auth

router = APIRouter(tags=["auth"])
login_attempts = Attempts()
magic_attempts = Attempts()
password_attempts = Attempts()  # per account: guesses at its current password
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


class PasswordChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str | None = Field(default=None, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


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
    login_attempts.take(request.client.host if request.client else "unknown")
    account, token, plaintext = human_auth.login_with_password(
        session,
        identifier=body.identifier,
        password=body.password,
        label=body.label,
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookie(response, request, plaintext)
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionOut(
        account=AccountOut.model_validate(account),
        session_id=token.id,
        session_expires_at=token.expires_at,
    )


@router.put("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def set_my_password(body: PasswordChangeIn, auth: WriteAuth, session: DbSession) -> Response:
    """Set or change the signed-in person's local password. Needs a browser session, or a token
    with its person's full power (`admin` for an owner or admin, and no limit)."""
    if auth.account.password_hash:
        password_attempts.take(auth.account.id)
    human_auth.set_password(
        session,
        auth.actor,
        account_id=auth.account.id,
        new_password=body.new_password,
        current_password=body.current_password,
        by=auth.principal,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
async def request_magic_link(
    body: MagicLinkIn, request: Request, session: DbSession
) -> dict[Literal["sent"], bool]:
    """Email a 15-minute single-use sign-in link when SMTP is configured (no account enum)."""
    check_browser_write(request)
    magic_attempts.take(request.client.host if request.client else "unknown")
    issued = human_auth.request_magic_link(session, email=body.email)
    release(session)
    if issued is not None:
        _, secret, to_email = issued
        await run_in_threadpool(human_auth.send_magic_link_email, to_email, secret)
    return {"sent": True}


@router.post("/auth/magic-link/verify", response_model=AuthSessionOut)
def verify_magic_link(
    body: MagicLinkVerifyIn, request: Request, response: Response, session: DbSession
) -> AuthSessionOut:
    """Consume a single-use magic link and set the HttpOnly `slate_session` cookie."""
    check_browser_write(request)
    magic_attempts.take(request.client.host if request.client else "unknown")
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
        session_expires_at=token.expires_at,
    )


@router.get("/auth/oidc/start", response_model=OidcStartOut)
async def oidc_start(
    request: Request, response: Response, redirect: bool = False
) -> Response | OidcStartOut:
    """Start OIDC + PKCE sign-in. Returns `{authorize_url, state}` or redirects when asked."""
    callback_url = str(request.base_url).rstrip("/") + OIDC_CALLBACK_PATH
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
