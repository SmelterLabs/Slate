"""OAuth 2.1 PKCE authorization server primitives (clients, S256 auth codes, scoped tokens).

Provides the single-process SQLite foundation for Remote MCP and personal assistant clients:
- Public PKCE clients (S256 required, exact redirect_uri matching, no implicit/password grants).
- Short-lived (5 min) single-use authorization codes hashed with sha256.
- Expiring scoped bearer tokens issued on code exchange.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import Account, OAuthAuthCode, OAuthClient, Source, Token, utcnow
from slate.service import access, accounts
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Gone, Invalid, NotFound

CODE_RE = re.compile(r"^slate_code_([0-9A-Za-z]{12})_([A-Za-z0-9_-]{43})$")
CODE_TTL_MINUTES = 5
OAUTH_TOKEN_DAYS = 30
PKCE_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


def _validate_redirect_uri(uri: str) -> str:
    uri = (uri or "").strip()
    parts = urlsplit(uri)
    if not uri or len(uri) > 2048 or parts.fragment:
        raise Invalid("redirect_uri must be a valid URL without a fragment")
    if parts.scheme == "https" and parts.hostname:
        return uri
    if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"):
        return uri
    raise Invalid("redirect_uri must use https, or http on loopback (127.0.0.1 / localhost)")


def register_client(
    session: Session,
    actor: Actor,
    *,
    by: accounts.Principal,
    name: str,
    redirect_uris: list[str],
    scopes: list[str] | None = None,
) -> OAuthClient:
    """Register an OAuth 2.1 PKCE client (admin only)."""
    access.require_admin(session)
    if not by.is_admin:
        raise Forbidden("only an admin can register OAuth clients")
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) > 100:
        raise Invalid("client name must be 1-100 characters")
    if not redirect_uris:
        raise Invalid("at least one redirect_uri is required")
    clean_uris = list(dict.fromkeys(_validate_redirect_uri(u) for u in redirect_uris))
    scope_str = accounts._normalize_scopes(scopes or ["read", "write"])
    with apply_change(session, actor) as cx:
        client = cx.create(
            OAuthClient(
                name=clean_name,
                redirect_uris_json=clean_uris,
                scopes=scope_str,
                created_by=actor.account_id,
            ),
            "oauth.client_created",
        )
    return client


def list_clients(session: Session, *, include_revoked: bool = False) -> list[OAuthClient]:
    """List registered OAuth 2.1 clients (admin only)."""
    access.require_admin(session)
    q = select(OAuthClient).order_by(OAuthClient.created_at.desc())
    if not include_revoked:
        q = q.where(OAuthClient.revoked_at.is_(None))
    return list(session.scalars(q))


def revoke_client(
    session: Session, actor: Actor, *, by: accounts.Principal, client_id: str
) -> OAuthClient:
    """Revoke an OAuth 2.1 client so it can no longer authorize or exchange codes."""
    access.require_admin(session)
    if not by.is_admin:
        raise Forbidden("only an admin can revoke OAuth clients")
    client = session.get(OAuthClient, client_id)
    if client is None:
        raise NotFound(f"OAuth client {client_id} not found")
    if client.revoked_at is None:
        with apply_change(session, actor) as cx:
            cx.set(client, "revoked_at", utcnow(), "oauth.client_revoked")
    return client


def authorize(
    session: Session,
    actor: Actor,
    *,
    by: accounts.Principal,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str = "S256",
    scopes: list[str] | None = None,
) -> tuple[OAuthAuthCode, str]:
    """Approve an OAuth 2.1 PKCE authorization request and issue a 5-minute single-use code."""
    caller = session.get(Token, by.token_id)
    if caller is None or caller.limit_json:
        raise Forbidden("a limited token cannot authorize OAuth clients")
    if code_challenge_method != "S256":
        raise Invalid("OAuth 2.1 requires code_challenge_method=S256")
    if not PKCE_RE.fullmatch(code_challenge or ""):
        raise Invalid("invalid PKCE code_challenge")
    client = session.get(OAuthClient, client_id)
    if client is None or client.revoked_at is not None:
        raise NotFound("OAuth client not found or revoked")
    if redirect_uri not in (client.redirect_uris_json or []):
        raise Invalid("redirect_uri does not match a registered URI for this client")
    client_scopes = set(client.scopes.split())
    requested = set(scopes) if scopes else set(client_scopes)
    scope_str = accounts._normalize_scopes(list(requested))
    for s in scope_str.split():
        if s not in client_scopes:
            raise Forbidden(f"client is not permitted scope '{s}'")
        if not by.has(s):
            raise Forbidden(f"caller lacks '{s}' scope")
    ident = new_id()
    code = f"slate_code_{ident}_{secrets.token_urlsafe(32)}"
    with apply_change(session, actor) as cx:
        row = cx.create(
            OAuthAuthCode(
                id=ident,
                client_id=client.id,
                account_id=by.account.id,
                code_hash=accounts.hash_token(code),
                redirect_uri=redirect_uri,
                scopes=scope_str,
                code_challenge=code_challenge,
                code_challenge_method="S256",
                expires_at=utcnow() + timedelta(minutes=CODE_TTL_MINUTES),
            ),
            "oauth.code_issued",
        )
    return row, code


def exchange_code(
    session: Session,
    *,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
) -> tuple[Token, str, int]:
    """Exchange a single-use PKCE authorization code for an expiring scoped bearer token."""
    match = CODE_RE.fullmatch((code or "").strip())
    if not match or not PKCE_RE.fullmatch(code_verifier or ""):
        raise Invalid("invalid authorization code or code_verifier")
    with apply_change(session, Actor("pending", Source.api)) as cx:
        row = session.get(OAuthAuthCode, match[1], populate_existing=True)
        if (
            row is None
            or row.used_at is not None
            or row.expires_at <= utcnow()
            or row.client_id != client_id
            or row.redirect_uri != redirect_uri
            or not hmac.compare_digest(row.code_hash, accounts.hash_token(code.strip()))
        ):
            raise Gone("authorization code is invalid, expired, or already used")
        client = session.get(OAuthClient, row.client_id)
        if client is None or client.revoked_at is not None:
            raise Gone("OAuth client has been revoked")
        account = session.get(Account, row.account_id)
        if account is None or account.disabled_at is not None:
            raise Gone("account is disabled")
        computed = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        if not hmac.compare_digest(computed, row.code_challenge):
            raise Forbidden("PKCE code_verifier mismatch")
        cx.actor = Actor(account.id, Source.api)
        cx.set(row, "used_at", utcnow(), "oauth.code_used")
        expires_at = utcnow() + timedelta(days=OAUTH_TOKEN_DAYS)
        token, plaintext = accounts.create_token(
            session,
            cx.actor,
            account_id=account.id,
            scopes=row.scopes.split(),
            label=f"OAuth: {client.name}",
            expires_at=expires_at,
        )
    return token, plaintext, OAUTH_TOKEN_DAYS * 86400
