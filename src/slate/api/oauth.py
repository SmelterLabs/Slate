"""OAuth 2.1 PKCE authorization server routes (clients, authorize, token exchange)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from slate.api.accounts import Scope
from slate.api.auth import AdminAuth, DbSession, ReadAuth
from slate.api.collaboration import Attempts
from slate.models import OAuthClient
from slate.service import oauth_server

router = APIRouter(tags=["oauth"])
token_attempts = Attempts()


class OAuthClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    scopes: list[Scope] = Field(default_factory=lambda: ["read", "write"])


class OAuthClientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    redirect_uris: list[str]
    scopes: list[Scope]
    created_at: datetime
    revoked_at: datetime | None


class OAuthAuthorizeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=12, max_length=12)
    redirect_uri: str = Field(min_length=1, max_length=2048)
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: Literal["S256"] = "S256"
    scopes: list[Scope] | None = None
    state: str | None = Field(default=None, max_length=200)


class OAuthAuthorizeOut(BaseModel):
    code: str
    redirect_uri: str
    state: str | None = None


class OAuthTokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    scope: str


def _client_out(c: OAuthClient) -> OAuthClientOut:
    return OAuthClientOut(
        id=c.id,
        name=c.name,
        redirect_uris=list(c.redirect_uris_json or []),
        scopes=c.scopes.split(),
        created_at=c.created_at,
        revoked_at=c.revoked_at,
    )


@router.post("/oauth/clients", status_code=status.HTTP_201_CREATED, response_model=OAuthClientOut)
def register_oauth_client(
    body: OAuthClientIn, auth: AdminAuth, session: DbSession
) -> OAuthClientOut:
    """Register an OAuth 2.1 PKCE client (admin only)."""
    client = oauth_server.register_client(
        session,
        auth.actor,
        by=auth.principal,
        name=body.name,
        redirect_uris=body.redirect_uris,
        scopes=list(body.scopes),
    )
    return _client_out(client)


@router.get("/oauth/clients", response_model=list[OAuthClientOut])
def list_oauth_clients(
    _: AdminAuth, session: DbSession, include_revoked: bool = False
) -> list[OAuthClientOut]:
    """List registered OAuth 2.1 PKCE clients (admin only)."""
    return [
        _client_out(c) for c in oauth_server.list_clients(session, include_revoked=include_revoked)
    ]


@router.delete("/oauth/clients/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_oauth_client(client_id: str, auth: AdminAuth, session: DbSession) -> Response:
    """Revoke an OAuth 2.1 PKCE client (admin only)."""
    oauth_server.revoke_client(session, auth.actor, by=auth.principal, client_id=client_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/oauth/authorize", response_model=OAuthAuthorizeOut)
def oauth_authorize(
    body: OAuthAuthorizeIn, auth: ReadAuth, session: DbSession, response: Response
) -> OAuthAuthorizeOut:
    """Approve an OAuth 2.1 PKCE authorization request and issue a 5-minute single-use code."""
    _, code = oauth_server.authorize(
        session,
        auth.actor,
        by=auth.principal,
        client_id=body.client_id,
        redirect_uri=body.redirect_uri,
        code_challenge=body.code_challenge,
        code_challenge_method=body.code_challenge_method,
        scopes=list(body.scopes) if body.scopes else None,
    )
    response.headers["Cache-Control"] = "no-store"
    return OAuthAuthorizeOut(code=code, redirect_uri=body.redirect_uri, state=body.state)


@router.post("/oauth/token", response_model=OAuthTokenOut)
async def oauth_token(request: Request, session: DbSession, response: Response) -> OAuthTokenOut:
    """Exchange an OAuth 2.1 PKCE authorization code for an expiring scoped bearer token.

    Accepts `application/x-www-form-urlencoded` (RFC 6749) or `application/json`.
    """
    token_attempts.take(request.client.host if request.client else "unknown")
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type == "application/json":
        data = await request.json()
    else:
        form = await request.form()
        data = dict(form)
    if data.get("grant_type") != "authorization_code":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="unsupported_grant_type: only authorization_code"
        )
    token, plaintext, expires_in = oauth_server.exchange_code(
        session,
        client_id=str(data.get("client_id") or ""),
        code=str(data.get("code") or ""),
        redirect_uri=str(data.get("redirect_uri") or ""),
        code_verifier=str(data.get("code_verifier") or ""),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return OAuthTokenOut(
        access_token=plaintext,
        token_type="Bearer",
        expires_in=expires_in,
        scope=token.scopes,
    )
