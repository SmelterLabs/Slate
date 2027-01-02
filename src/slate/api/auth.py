"""Bearer-token auth for the REST API.

    @router.get("/thing")
    def thing(auth: ReadAuth): ...   # or WriteAuth, AdminAuth, or Depends(require(...))

`require(scope)` reads `Authorization: Bearer slate_<id>_<secret>` or the `slate_session`
browser cookie, resolves it through the service layer, and returns an `Auth`: the acting
account, the token's scopes, and the `Actor` to pass to service writes (`session_ref` from the
optional `X-Slate-Session-Ref` header). The source is `ui` only when the request authenticates
via the `slate_session` cookie for an unrestricted human browser session carrying full scopes
for its role and sends both `X-Slate-Source: ui` and `X-Slate-Client: browser` (the board
sends both); anything else is `api`. A caller can never claim `mcp` or `system`.
401 when the token is missing or invalid; 403 when its scopes rank below `scope`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import cookie_parser

from slate import db
from slate.db import get_session, release
from slate.models import Account, AccountKind, Role, Source
from slate.presence import presence
from slate.ratelimit import limiter
from slate.service import access, accounts
from slate.service.accounts import Principal
from slate.service.core import Actor, check_session_ref
from slate.settings import settings

DbSession = Annotated[Session, Depends(get_session)]


@dataclass(frozen=True)
class Auth:
    principal: Principal
    actor: Actor

    @property
    def account(self) -> Account:
        return self.principal.account


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def _configured_public_origin() -> str | None:
    """Configured `SLATE_PUBLIC_URL` normalized to an `http://` or `https://` origin, or None."""
    raw = (settings.public_url or "").strip().rstrip("/")
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return raw
    return None


def public_origin(request: Request) -> str:
    """Canonical external origin for callbacks, discovery metadata, and feed URLs: prefers
    configured `SLATE_PUBLIC_URL` over the caller's `Host` header (`request.base_url`)."""
    return _configured_public_origin() or str(request.base_url).rstrip("/")


def public_origin_from_scope(scope: Mapping[str, Any], headers: Mapping[str, str]) -> str:
    """ASGI-scope equivalent of `public_origin(request)` (used by MCP `WWW-Authenticate`)."""
    configured = _configured_public_origin()
    if configured:
        return configured
    scheme = scope.get("scheme") or "http"
    host = headers.get("host")
    if not host:
        server = scope.get("server")
        if server:
            name, port = server
            default_port = 443 if scheme == "https" else 80
            host = name if port in (None, default_port) else f"{name}:{port}"
        else:
            host = "localhost"
    return f"{scheme}://{host}"


def check_browser_write(request: Request) -> None:
    """Custom header plus exact same-origin check; never trust forwarded host headers here."""
    origin = request.headers.get("origin")
    expected = str(request.base_url).rstrip("/")
    if request.headers.get("x-slate-client") != "browser" or (origin and origin != expected):
        raise HTTPException(403, "Same-origin browser request required")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Same-origin browser request required")


def parse_bearer(authorization: str | None) -> str | None:
    """Extract the token from an `Authorization: Bearer ...` header, or `None`."""
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = token.strip()
    return token or None


def extract_credential(headers: list[tuple[bytes, bytes]]) -> tuple[str, bool] | None:
    """Return `(token, cookie_auth)` when ASGI headers carry a syntactically valid credential."""
    has_auth = False
    authorization = ""
    cookies: list[str] = []
    for name, value in headers:
        if name == b"authorization" and not has_auth:
            has_auth = True
            authorization = value.decode("latin-1")
        elif name == b"cookie":
            cookies.append(value.decode("latin-1"))
    if has_auth:
        token = parse_bearer(authorization) or ""
        cookie_auth = False
    else:
        if not cookies:
            return None
        token = cookie_parser("; ".join(cookies)).get("slate_session", "").strip()
        cookie_auth = True
    if not accounts.TOKEN_RE.match(token):
        return None
    return token, cookie_auth


def verify_credential(token: str, *, cookie: bool = False) -> str | None:
    """The account a token is good for, or None, without updating `last_used_at`."""
    if not accounts.TOKEN_RE.match(token):
        return None
    with db.SessionLocal() as session:
        principal = accounts.authenticate(session, token, cookie=cookie, touch=False)
        return principal.account.id if principal is not None else None


def request_source(
    request: Request,
    claimed: str | None,
    *,
    principal: Principal | None = None,
    cookie_auth: bool = False,
) -> Source:
    """`ui` only for an interactive human browser cookie session sending both board headers;
    every other REST caller (API bearer tokens, OAuth tokens, scoped/limited tokens, agent tokens)
    is `api`."""
    if claimed != "ui" or request.headers.get("x-slate-client") != "browser":
        return Source.api
    if not cookie_auth or principal is None:
        return Source.api
    if (
        not principal.browser_session
        or principal.account.kind != AccountKind.person
        or principal.limited
        or principal.oauth_client is not None
    ):
        return Source.api
    required_scope = "admin" if principal.account.role in (Role.owner, Role.admin) else "write"
    if not principal.has(required_scope):
        return Source.api
    return Source.ui


def _authenticate_and_bind(
    session: Session, token: str, *, cookie: bool
) -> tuple[accounts.Principal | None, bool]:
    """Run token lookup and optional `last_used_at` touch in a worker thread, off the event loop."""
    principal = accounts.authenticate(session, token, cookie=cookie, touch=False)
    if principal is None:
        release(session)
        return None, False
    touched = False
    if accounts.needs_touch(session, principal.token_id):
        accounts.touch_token(session, principal.token_id)
        touched = True
    return principal, touched


def _bind_and_release(session: Session, principal: accounts.Principal, state: Any = None) -> None:
    access.bind(session, principal.account, principal.token_id)
    if state is not None:
        row = session.connection().exec_driver_sql("SELECT max(id) FROM events").fetchone()
        state.snapshot_cursor = (row[0] if row else None) or "0"
    # Hand the connection back before the route runs: a route that then waits (for its
    # upload body, a long-poll, a threadpool slot) must not hold one (slate.db.POOL_SIZE).
    release(session)
    if state is not None:
        session.info[db.SNAPSHOT_STATE_KEY] = state


def require(scope: str) -> Callable[..., Auth]:
    if scope not in accounts.SCOPE_RANK:
        raise ValueError(f"unknown scope {scope!r}")

    async def dependency(
        request: Request,
        session: DbSession,
        authorization: Annotated[str | None, Header()] = None,
        x_slate_session_ref: Annotated[str | None, Header(max_length=200)] = None,
        x_slate_source: Annotated[str | None, Header(max_length=20)] = None,
    ) -> Auth:
        check_session_ref(x_slate_session_ref)
        # All synchronous SQLite reads/writes are offloaded via run_in_threadpool so a busy
        # database or disk I/O never stalls the asyncio event loop.
        scheme, _, token = (authorization or "").partition(" ")
        cookie_auth = not authorization
        if cookie_auth:
            token = request.cookies.get("slate_session", "")
            if token and request.method not in ("GET", "HEAD", "OPTIONS"):
                check_browser_write(request)
        elif scheme.lower() != "bearer":
            raise unauthorized("missing bearer token")
        principal, _ = await run_in_threadpool(
            _authenticate_and_bind, session, token, cookie=cookie_auth
        )
        if principal is None:
            raise unauthorized("invalid or revoked token")
        # slate.fastlane.Timing counts the call for this token on the Health page.
        request.state.caller = (principal.token_id, principal.account.id)
        if not principal.has(scope):
            await run_in_threadpool(release, session)
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"token lacks '{scope}' scope")
        # The limiter answers before the access computation below: a runaway loop that is
        # being refused must stay cheap.
        verdict = limiter.take(
            principal.token_id, principal.account.id, "read" if scope == "read" else "write"
        )
        # slate.fastlane.Timing copies these onto the response as X-RateLimit-* headers.
        request.state.ratelimit = verdict
        if not verdict.allowed:
            await run_in_threadpool(release, session)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"rate limit: {verdict.limit} {'reads' if scope == 'read' else 'writes'} "
                f"per minute for this token; retry in {verdict.retry_after} s",
                headers={
                    "Retry-After": str(verdict.retry_after),
                    "X-RateLimit-Limit": str(verdict.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
        snap_state = request.state if request.method in ("GET", "HEAD") else None
        await run_in_threadpool(_bind_and_release, session, principal, snap_state)
        presence.seen(principal.account.id, "api")
        actor = Actor(
            account_id=principal.account.id,
            source=request_source(
                request, x_slate_source, principal=principal, cookie_auth=cookie_auth
            ),
            session_ref=x_slate_session_ref,
        )
        return Auth(principal=principal, actor=actor)

    dependency.scope = scope  # type: ignore[attr-defined]  # read by slate.mcp_tools.bind
    return dependency


ReadAuth = Annotated[Auth, Depends(require("read"))]
WriteAuth = Annotated[Auth, Depends(require("write"))]
AdminAuth = Annotated[Auth, Depends(require("admin"))]
