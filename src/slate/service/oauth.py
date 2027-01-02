"""OAuth 2.1 PKCE service for remote Streamable HTTP MCP clients.

Keeps single-process, single-SQLite-file simplicity: dynamic client registrations, pending
consent forms and single-use authorization codes live in bounded in-memory stores, while
issued access tokens are real Slate `Token` rows minted through `accounts.create_token()`
inside `apply_change()`. Every MCP call made with an OAuth access token therefore enforces
the exact effective access (role, shares, `Token.limit_json`, workspace agent deny-list)
and per-token rate limits of the authorized person or BYO agent account.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    List,
    Role,
    Section,
    Source,
    Token,
    utcnow,
)
from slate.service import access, accounts, agent_rules
from slate.service.accounts import Principal
from slate.service.core import Actor
from slate.service.errors import Forbidden, Invalid

ALLOWED_SCOPES = ("read", "write")
CLIENT_TTL_SECONDS = 86_400
PENDING_TTL_SECONDS = 600
CODE_TTL_SECONDS = 300
TOKEN_TTL_SECONDS = 30 * 86_400
MAX_CLIENTS = 512
MAX_CLIENTS_PER_ADDRESS = 20  # its next one replaces its own oldest, never someone else's
MAX_PENDING = 1024
MAX_CODES = 1024

_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class RegisteredClient:
    client_id: str
    client_name: str
    redirect_uris: tuple[str, ...]
    scopes: tuple[str, ...]
    issued_at: int
    expires_at: float
    address: str = ""


@dataclass(frozen=True)
class PendingConsent:
    pending_id: str
    csrf_token: str
    client_id: str
    client_name: str
    redirect_uri: str
    code_challenge: str
    scopes: tuple[str, ...]
    state: str | None
    resource: str | None
    expires_at: float
    account_id: str | None = None
    token_id: str | None = None
    cookie_hash: str | None = None


@dataclass(frozen=True)
class AuthCode:
    code: str
    client_id: str
    client_name: str
    redirect_uri: str
    code_challenge: str
    account_id: str
    approved_by_id: str
    scopes: tuple[str, ...]
    limit: dict[str, Any] | None
    resource: str | None
    expires_at: float
    token_ends_at: datetime | None = None  # the approving token's own end, if it has one


_lock = threading.Lock()
_clients: OrderedDict[str, RegisteredClient] = OrderedDict()
_pending: OrderedDict[str, PendingConsent] = OrderedDict()
_codes: OrderedDict[str, AuthCode] = OrderedDict()


def reset() -> None:
    """Clear in-memory OAuth state (used by tests)."""
    with _lock:
        _clients.clear()
        _pending.clear()
        _codes.clear()


def _prune(store: OrderedDict[str, Any], now: float, cap: int) -> None:
    expired = [key for key, item in store.items() if item.expires_at <= now]
    for key in expired:
        store.pop(key, None)
    while len(store) > cap:
        store.popitem(last=False)


def validate_redirect_uri(uri: str) -> str:
    """Allow https:// URLs or loopback http:// URLs; never fragments or arbitrary http, nor
    anything that lets the shown address differ from where the browser goes."""
    raw = (uri or "").strip()
    if not raw or len(raw) > 2000:
        raise Invalid("redirect_uri must be a non-empty URL of at most 2000 characters")
    if "\\" in raw or any(c.isspace() or not c.isprintable() for c in raw):
        raise Invalid("redirect_uri must not contain spaces, control characters or backslashes")
    parsed = urlsplit(raw)
    if parsed.fragment:
        raise Invalid("redirect_uri must not contain a fragment")
    if "@" in parsed.netloc:
        raise Invalid("redirect_uri must not contain a user name or password")
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return raw
    if parsed.scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw
    raise Invalid("redirect_uri must use https:// or a loopback http:// address")


def normalize_scopes(raw: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """Parse OAuth scopes into an ordered subset of (`read`, `write`). Never `admin`."""
    if raw is None:
        return ("read", "write")
    if isinstance(raw, str):
        parts = [part.strip() for part in raw.replace(",", " ").split() if part.strip()]
    else:
        parts = [str(part).strip() for part in raw if str(part).strip()]
    if not parts:
        return ("read", "write")
    unknown = set(parts) - set(ALLOWED_SCOPES)
    if unknown:
        raise Invalid(
            f"unsupported OAuth scope(s): {', '.join(sorted(unknown))}; "
            f"allowed: {', '.join(ALLOWED_SCOPES)}"
        )
    ordered = tuple(scope for scope in ALLOWED_SCOPES if scope in parts)
    return ordered


def validate_code_challenge(challenge: str, method: str) -> None:
    if method != "S256":
        raise Invalid("code_challenge_method must be 'S256' (OAuth 2.1 requires PKCE S256)")
    if not _PKCE_CHALLENGE_RE.match(challenge or ""):
        raise Invalid("code_challenge must be a 43-128 character base64url string")


def verify_pkce(code_verifier: str, code_challenge: str) -> bool:
    if not _PKCE_VERIFIER_RE.match(code_verifier or ""):
        return False
    digest = (
        base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return hmac.compare_digest(digest, code_challenge)


def _with_query(redirect_uri: str, extra: dict[str, str]) -> str:
    parsed = urlsplit(redirect_uri)
    existing = parsed.query
    added = urlencode(extra)
    query = f"{existing}&{added}" if existing else added
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))


def register_client(
    *,
    client_name: str,
    redirect_uris: list[str],
    grant_types: list[str] | None = None,
    response_types: list[str] | None = None,
    token_endpoint_auth_method: str | None = None,
    scope: str | None = None,
    address: str = "",
) -> RegisteredClient:
    """RFC 7591 dynamic registration for public PKCE clients."""
    name = (client_name or "").strip()
    if not name or len(name) > 100:
        raise Invalid("client_name must be 1 to 100 characters")
    if not redirect_uris or len(redirect_uris) > 10:
        raise Invalid("redirect_uris must contain 1 to 10 URLs")
    clean_uris = tuple(dict.fromkeys(validate_redirect_uri(u) for u in redirect_uris))
    if grant_types is not None and set(grant_types) != {"authorization_code"}:
        raise Invalid("grant_types must be ['authorization_code']")
    if response_types is not None and set(response_types) != {"code"}:
        raise Invalid("response_types must be ['code']")
    if token_endpoint_auth_method not in (None, "none"):
        raise Invalid("token_endpoint_auth_method must be 'none' (public PKCE client)")
    scopes = normalize_scopes(scope)
    now = time.monotonic()
    client = RegisteredClient(
        client_id=f"oauth_{new_id()}",
        client_name=name,
        redirect_uris=clean_uris,
        scopes=scopes,
        issued_at=int(time.time()),
        expires_at=now + CLIENT_TTL_SECONDS,
        address=address,
    )
    with _lock:
        own = [cid for cid, c in _clients.items() if c.address == address]
        for cid in own[: max(0, len(own) - MAX_CLIENTS_PER_ADDRESS + 1)]:
            del _clients[cid]
        _prune(_clients, now, MAX_CLIENTS - 1)
        _clients[client.client_id] = client
    return client


def get_client(client_id: str) -> RegisteredClient | None:
    now = time.monotonic()
    with _lock:
        client = _clients.get(client_id)
        if client is None or client.expires_at <= now:
            _clients.pop(client_id, None)
            return None
        _clients.move_to_end(client_id)
        return client


def _validate_resource(resource: str | None, expected_resource: str | None) -> str | None:
    if not resource:
        return None
    raw = resource.strip()
    if expected_resource:
        exp = urlsplit(expected_resource)
        got = urlsplit(raw)
        if (got.scheme, got.netloc, got.path.rstrip("/")) != (
            exp.scheme,
            exp.netloc,
            exp.path.rstrip("/"),
        ):
            raise Invalid(f"resource must match {expected_resource}")
    return raw


def start_authorize(
    *,
    client_id: str,
    redirect_uri: str,
    response_type: str,
    code_challenge: str,
    code_challenge_method: str,
    state: str | None = None,
    scope: str | None = None,
    resource: str | None = None,
    expected_resource: str | None = None,
) -> PendingConsent:
    """Validate an OAuth 2.1 authorization request and stage a CSRF-bound consent screen."""
    client = get_client(client_id)
    if client is None:
        raise Invalid("unknown or expired client_id")
    if redirect_uri not in client.redirect_uris:
        raise Invalid("redirect_uri does not match a registered URI for this client")
    if response_type != "code":
        raise Invalid("response_type must be 'code'")
    validate_code_challenge(code_challenge, code_challenge_method)
    if state is not None and len(state) > 512:
        raise Invalid("state must be at most 512 characters")
    requested = normalize_scopes(scope)
    if not set(requested).issubset(set(client.scopes)):
        raise Invalid("requested scope exceeds this client's registered scopes")
    clean_resource = _validate_resource(resource, expected_resource)
    now = time.monotonic()
    pending = PendingConsent(
        pending_id=secrets.token_urlsafe(24),
        csrf_token=secrets.token_urlsafe(24),
        client_id=client.client_id,
        client_name=client.client_name,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        scopes=requested,
        state=state,
        resource=clean_resource,
        expires_at=now + PENDING_TTL_SECONDS,
    )
    with _lock:
        _prune(_pending, now, MAX_PENDING - 1)
        _pending[pending.pending_id] = pending
    return pending


def _require_person(principal: Principal) -> None:
    if principal.account.kind != AccountKind.person:
        raise Forbidden("only a person can approve OAuth consent")


def consent_context(
    session: Session, principal: Principal, pending: PendingConsent
) -> dict[str, Any]:
    """Exact projects, lists, BYO agents and action guardrails shown on the consent screen."""
    _require_person(principal)
    acc = access.bind(session, principal.account, principal.token_id)
    sections = list(
        session.scalars(
            select(Section)
            .where(Section.archived_at.is_(None))
            .order_by(Section.position, Section.name)
        )
    )
    lists = list(
        session.scalars(
            select(List).where(List.archived_at.is_(None)).order_by(List.position, List.name)
        )
    )
    agents: list[dict[str, str]] = []
    if principal.is_admin:
        rows = session.scalars(
            select(Account)
            .where(
                Account.kind == AccountKind.agent,
                Account.disabled_at.is_(None),
                Account.handle != SYSTEM_HANDLE,
            )
            .order_by(Account.handle)
        )
        agents = [{"id": a.id, "handle": a.handle, "display_name": a.display_name} for a in rows]
    rules = agent_rules.view(session)
    denied_keys = set(rules["denied"])
    guardrails = [a["label"] for a in rules["actions"] if a["key"] in denied_keys]
    return {
        "pending": pending,
        "account": {
            "id": principal.account.id,
            "handle": principal.account.handle,
            "display_name": principal.account.display_name,
            "is_admin": principal.is_admin,
        },
        "sections": [
            {
                "id": s.id,
                "name": s.name,
                "project": bool(s.project),
                "level": access.LEVEL_NAME[acc.section_level(s.id)],
            }
            for s in sections
        ],
        "lists": [
            {
                "id": lst.id,
                "section_id": lst.section_id,
                "name": lst.name,
                "level": access.LEVEL_NAME[acc.list_level(lst.id)],
            }
            for lst in lists
        ],
        "agents": agents,
        "guardrails": guardrails,
        "redirect_host": urlsplit(pending.redirect_uri).netloc,
    }


def get_pending(pending_id: str, csrf_token: str) -> PendingConsent:
    now = time.monotonic()
    with _lock:
        pending = _pending.get(pending_id)
        if pending is None or pending.expires_at <= now:
            _pending.pop(pending_id, None)
            raise Invalid("authorization request expired or unknown")
        if not hmac.compare_digest(pending.csrf_token, csrf_token or ""):
            raise Forbidden("invalid CSRF token for consent submission")
        return pending


def bind_consent_session(
    pending_id: str, csrf_token: str, principal: Principal
) -> tuple[PendingConsent, str]:
    """Bind an authenticated person's `(account_id, token_id)` and a fresh random cookie hash to a
    pending consent entry so the consent page never echoes the plaintext personal token in HTML."""
    _require_person(principal)
    secret = secrets.token_urlsafe(32)
    cookie_hash = accounts.hash_token(secret)
    now = time.monotonic()
    with _lock:
        pending = _pending.get(pending_id)
        if pending is None or pending.expires_at <= now:
            _pending.pop(pending_id, None)
            raise Invalid("authorization request expired or unknown")
        if not hmac.compare_digest(pending.csrf_token, csrf_token or ""):
            raise Forbidden("invalid CSRF token for consent submission")
        bound = replace(
            pending,
            account_id=principal.account.id,
            token_id=principal.token_id,
            cookie_hash=cookie_hash,
        )
        _pending[pending_id] = bound
        return bound, secret


def authenticate_consent_cookie(
    session: Session, pending: PendingConsent, cookie_value: str | None
) -> Principal | None:
    """Verify the HttpOnly consent cookie against `pending` and re-validate the backing Token row
    in SQLite so a revoked, expired, or disabled credential cannot approve consent."""
    raw = (cookie_value or "").strip()
    if not raw or not pending.cookie_hash or not pending.token_id or not pending.account_id:
        return None
    if not hmac.compare_digest(pending.cookie_hash, accounts.hash_token(raw)):
        return None
    principal = accounts.principal_for_token_id(session, pending.token_id)
    if principal is None or principal.account.id != pending.account_id:
        return None
    return principal


def _pop_pending(pending_id: str, csrf_token: str) -> PendingConsent:
    now = time.monotonic()
    with _lock:
        pending = _pending.get(pending_id)
        if pending is None or pending.expires_at <= now:
            _pending.pop(pending_id, None)
            raise Invalid("authorization request expired or unknown")
        if not hmac.compare_digest(pending.csrf_token, csrf_token or ""):
            raise Forbidden("invalid CSRF token for consent submission")
        _pending.pop(pending_id, None)
        return pending


def deny_consent(*, pending_id: str, csrf_token: str) -> str:
    pending = _pop_pending(pending_id, csrf_token)
    params = {"error": "access_denied"}
    if pending.state is not None:
        params["state"] = pending.state
    return _with_query(pending.redirect_uri, params)


def _merge_limit(
    session: Session,
    principal: Principal,
    *,
    section_ids: list[str] | None,
    list_ids: list[str] | None,
    level: str | None,
) -> dict[str, Any] | None:
    acc = access.bind(session, principal.account, principal.token_id)
    chosen_sections = [s for s in (section_ids or []) if s]
    chosen_lists = [lid for lid in (list_ids or []) if lid]
    for sid in chosen_sections:
        if acc.section_level(sid) <= 0:
            raise Forbidden(f"you do not have access to section {sid}")
    for lid in chosen_lists:
        if acc.list_level(lid) <= 0:
            raise Forbidden(f"you do not have access to list {lid}")
    if level is not None and level not in ("view", "comment", "edit"):
        raise Invalid("level must be view, comment or edit")
    limit: dict[str, Any] = {}
    if chosen_sections:
        limit["section_ids"] = sorted(set(chosen_sections))
    if chosen_lists:
        limit["list_ids"] = sorted(set(chosen_lists))
    if level is not None:
        limit["level"] = level
    caller_token = session.get(Token, principal.token_id)
    caller_limit = (caller_token.limit_json if caller_token else None) or None
    if caller_limit:
        # Never widen a consent approval beyond the session token's own limit. Every place
        # picked above is already within it; only a consent that picked none takes it whole.
        if not chosen_sections and not chosen_lists:
            limit.update(
                {k: v for k, v in caller_limit.items() if k in ("section_ids", "list_ids")}
            )
        caller_level = caller_limit.get("level")
        if caller_level and (
            not limit.get("level")
            or access.level_rank(limit["level"]) > access.level_rank(caller_level)
        ):
            limit["level"] = caller_level
    return limit or None


def _require_may_grant(
    session: Session, approver: Account, target_id: str, *, is_admin: bool
) -> None:
    """Who an approver may let an assistant act as: themselves, or, for an admin, an agent that
    does not outrank them. Checked on approval and again when the code is exchanged."""
    if target_id == approver.id:
        return
    if not is_admin:
        raise Forbidden("only an admin can authorize a remote assistant as an agent account")
    target = accounts.get_account(session, target_id)
    if target.kind != AccountKind.agent or target.handle == SYSTEM_HANDLE:
        raise Forbidden("you can authorize only your own account or an agent account")
    if target.disabled_at is not None:
        raise Invalid("agent account is disabled")
    if target.role in (Role.owner, Role.admin) and approver.role != Role.owner:
        raise Forbidden("only the owner can authorize an assistant as an admin agent")


def approve_consent(
    session: Session,
    principal: Principal,
    *,
    pending_id: str,
    csrf_token: str,
    scopes: list[str] | str | None = None,
    account_id: str | None = None,
    section_ids: list[str] | None = None,
    list_ids: list[str] | None = None,
    level: str | None = None,
) -> tuple[AuthCode, str]:
    """Approve an OAuth consent request and issue a single-use PKCE authorization code."""
    _require_person(principal)
    caller = session.get(Token, principal.token_id)
    if caller is not None and caller.oauth_client:
        raise Forbidden("a connected assistant cannot approve another one")
    pending = _pop_pending(pending_id, csrf_token)
    chosen_scopes = normalize_scopes(scopes) if scopes else pending.scopes
    if not set(chosen_scopes).issubset(set(pending.scopes)):
        raise Invalid("approved scopes must be a subset of the requested scopes")
    for needed in chosen_scopes:
        if not principal.has(needed):
            raise Forbidden(f"your session lacks the '{needed}' scope")

    target_id = (account_id or "").strip() or principal.account.id
    _require_may_grant(session, principal.account, target_id, is_admin=principal.is_admin)

    limit = _merge_limit(
        session,
        principal,
        section_ids=section_ids,
        list_ids=list_ids,
        level=level,
    )
    now = time.monotonic()
    code_obj = AuthCode(
        code=secrets.token_urlsafe(32),
        client_id=pending.client_id,
        client_name=pending.client_name,
        redirect_uri=pending.redirect_uri,
        code_challenge=pending.code_challenge,
        account_id=target_id,
        approved_by_id=principal.account.id,
        scopes=chosen_scopes,
        limit=limit,
        resource=pending.resource,
        expires_at=now + CODE_TTL_SECONDS,
        token_ends_at=accounts.ends_at(session, principal),
    )
    with _lock:
        _prune(_codes, now, MAX_CODES - 1)
        _codes[code_obj.code] = code_obj
    params = {"code": code_obj.code}
    if pending.state is not None:
        params["state"] = pending.state
    return code_obj, _with_query(pending.redirect_uri, params)


def exchange_code(
    session: Session,
    *,
    grant_type: str,
    code: str,
    redirect_uri: str,
    client_id: str,
    code_verifier: str,
    resource: str | None = None,
) -> dict[str, Any]:
    """Exchange a single-use authorization code + PKCE verifier for a Slate Bearer token."""
    if grant_type != "authorization_code":
        raise Invalid("grant_type must be 'authorization_code'")
    now = time.monotonic()
    with _lock:
        auth_code = _codes.pop(code or "", None)
    if auth_code is None or auth_code.expires_at <= now:
        raise Invalid("invalid or expired authorization code")
    if not hmac.compare_digest(auth_code.client_id, client_id or ""):
        raise Invalid("client_id does not match the authorization code")
    if not hmac.compare_digest(auth_code.redirect_uri, redirect_uri or ""):
        raise Invalid("redirect_uri does not match the authorization code")
    if not verify_pkce(code_verifier, auth_code.code_challenge):
        raise Invalid("invalid PKCE code_verifier")
    if resource and auth_code.resource and resource.strip() != auth_code.resource:
        raise Invalid("resource does not match the authorization request")

    approver = accounts.get_account(session, auth_code.approved_by_id)
    if approver.disabled_at is not None:
        raise Invalid("the person who approved this no longer has access")
    _require_may_grant(
        session,
        approver,
        auth_code.account_id,
        is_admin=approver.role in (Role.owner, Role.admin),
    )
    expires_at = utcnow() + timedelta(seconds=TOKEN_TTL_SECONDS)
    if auth_code.token_ends_at is not None:
        expires_at = min(expires_at, auth_code.token_ends_at)
    actor = Actor(account_id=approver.id, source=Source.api)
    label = f"OAuth MCP: {auth_code.client_name}"[:100]
    _row, plaintext = accounts.create_token(
        session,
        actor,
        account_id=auth_code.account_id,
        scopes=list(auth_code.scopes),
        label=label,
        limit=auth_code.limit,
        expires_at=expires_at,
        oauth_client=auth_code.client_id,
    )
    return {
        "access_token": plaintext,
        "token_type": "Bearer",
        "expires_in": int((expires_at - utcnow()).total_seconds()),
        "scope": " ".join(auth_code.scopes),
    }


def revoke_token(session: Session, token: str) -> None:
    """RFC 7009 token revocation. Silent success when the token is already invalid/revoked."""
    principal = accounts.authenticate(session, token, touch=False)
    if principal is None:
        return
    actor = Actor(account_id=principal.account.id, source=Source.api)
    accounts.revoke_token(session, actor, token_id=principal.token_id, by=principal)
