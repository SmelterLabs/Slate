"""OAuth 2.1 PKCE routes: root-mounted MCP discovery/consent/token endpoints (`install(app)`)
and `/api/v1/oauth/*` client management and authorization routes (`router`).
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from slate.api.accounts import Scope
from slate.api.auth import AdminAuth, DbSession, ReadAuth, parse_bearer, public_origin
from slate.api.collaboration import Attempts, client_key
from slate.models import OAuthClient
from slate.service import accounts, oauth, oauth_server
from slate.service.accounts import Principal
from slate.service.errors import Forbidden, Invalid, ServiceError

root_router = APIRouter(tags=["oauth"])
router = APIRouter(tags=["oauth"])
_register_attempts = Attempts()
_authorize_attempts = Attempts()
_token_attempts = Attempts()
token_attempts = Attempts()

_CONSENT_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
    ),
}
_TOKEN_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}
CONSENT_COOKIE = "slate_oauth_consent"


def _origin(request: Request) -> str:
    return public_origin(request)


def _set_consent_cookie(response: Response, request: Request, secret: str) -> None:
    response.set_cookie(
        key=CONSENT_COOKIE,
        value=secret,
        max_age=int(oauth.PENDING_TTL_SECONDS),
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/oauth/authorize",
    )


def _clear_consent_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=CONSENT_COOKIE,
        path="/oauth/authorize",
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )


def _consent_page(
    ctx: dict[str, Any],
    *,
    error: str | None = None,
    picked: dict[str, Any] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """The consent page. Its form answers with a redirect to the assistant, which a browser holds
    to `form-action` as well, so that one address is allowed beside this page's own."""
    back = urlsplit(ctx["pending"].redirect_uri)
    policy = _CONSENT_HEADERS["Content-Security-Policy"].replace(
        "form-action 'self'", f"form-action 'self' {back.scheme}://{back.netloc}"
    )
    return HTMLResponse(
        _render_consent_page(ctx, error=error, picked=picked),
        status_code=status_code,
        headers={**_CONSENT_HEADERS, "Content-Security-Policy": policy},
    )


def _authenticate_person(
    request: Request, session: Any, *, form_token: str | None = None
) -> Principal | None:
    """Authenticate the consenting person via `Authorization: Bearer` or the sign-in form token.

    Browser session cookies (`slate_session`) are scoped to `/api/v1` with `SameSite=Strict` and
    are intentionally not sent to root `/oauth/authorize`, so interactive consent always uses
    explicit token authentication.
    """
    bearer = parse_bearer(request.headers.get("authorization"))
    if bearer:
        return accounts.authenticate(session, bearer, cookie=False, touch=False)
    if form_token:
        return accounts.authenticate(session, form_token.strip(), cookie=False, touch=False)
    return None


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client_name: str = Field(default="MCP Client", min_length=1, max_length=100)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str | None = None
    scope: str | None = None


@root_router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@root_router.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
def protected_resource_metadata(request: Request) -> JSONResponse:
    """RFC 9728 protected resource metadata for Slate's Streamable HTTP MCP endpoint."""
    origin = _origin(request)
    return JSONResponse(
        {
            "resource": f"{origin}/mcp",
            "authorization_servers": [origin],
            "scopes_supported": list(oauth.ALLOWED_SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": "Slate MCP",
        }
    )


@root_router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
def authorization_server_metadata(request: Request) -> JSONResponse:
    """RFC 8414 OAuth 2.1 authorization server metadata."""
    origin = _origin(request)
    return JSONResponse(
        {
            "issuer": origin,
            "authorization_endpoint": f"{origin}/oauth/authorize",
            "token_endpoint": f"{origin}/oauth/token",
            "registration_endpoint": f"{origin}/oauth/register",
            "revocation_endpoint": f"{origin}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(oauth.ALLOWED_SCOPES),
        }
    )


@root_router.post("/oauth/register", status_code=201, include_in_schema=False)
def register(body: RegisterIn, request: Request) -> JSONResponse:
    """RFC 7591 dynamic registration for public OAuth 2.1 PKCE MCP clients."""
    _register_attempts.take(client_key(request))
    client = oauth.register_client(
        client_name=body.client_name,
        redirect_uris=body.redirect_uris,
        grant_types=body.grant_types,
        response_types=body.response_types,
        token_endpoint_auth_method=body.token_endpoint_auth_method,
        scope=body.scope,
        address=client_key(request),
    )
    return JSONResponse(
        {
            "client_id": client.client_id,
            "client_id_issued_at": client.issued_at,
            "client_name": client.client_name,
            "redirect_uris": list(client.redirect_uris),
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": " ".join(client.scopes),
        },
        status_code=201,
        headers=_TOKEN_HEADERS,
    )


def _render_signin_page(pending: oauth.PendingConsent, error: str | None = None) -> str:
    esc = html.escape
    err_html = f'<p class="err">{esc(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Sign in to authorize — Slate</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:520px;margin:40px auto;
padding:0 16px;color:#111}}
.card{{border:1px solid #d4d4d8;border-radius:10px;padding:20px}}
label{{display:block;font-weight:600;margin:12px 0 4px}}
input{{width:100%;box-sizing:border-box;padding:8px;border:1px solid #a1a1aa;border-radius:6px}}
button{{margin-top:14px;padding:8px 16px;border-radius:6px;border:0;
background:#111;color:#fff;cursor:pointer}}
.err{{color:#b91c1c;font-weight:600}}
</style></head><body><div class="card">
<h1>Authorize {esc(pending.client_name)}</h1>
<p>Sign in with your Slate personal token to review the exact project/list scope
and action guardrails.</p>
{err_html}
<form method="post" action="/oauth/authorize">
<input type="hidden" name="pending_id" value="{esc(pending.pending_id)}">
<input type="hidden" name="csrf_token" value="{esc(pending.csrf_token)}">
<input type="hidden" name="step" value="signin">
<label for="session_token">Slate personal token</label>
<input id="session_token" name="session_token" type="password" required autocomplete="off">
<button type="submit">Continue to consent</button>
</form></div></body></html>"""


SCOPE_MEANING = {
    "read": "read (see tasks, comments and documents)",
    "write": "write (add and change them)",
}


def _render_consent_page(
    ctx: dict[str, Any],
    *,
    error: str | None = None,
    picked: dict[str, Any] | None = None,
) -> str:
    """`picked` is what a refused form held, shown again as it was: a page that forgot the lists
    someone chose would grant all of them on the next press."""
    esc = html.escape
    picked = picked or {"scopes": ctx["pending"].scopes}
    held = {str(v) for key in ("scopes", "section_ids", "list_ids") for v in picked.get(key) or ()}

    def tick(value: str) -> str:
        return " checked" if value in held else ""

    def chosen(key: str, value: str) -> str:
        return " selected" if picked.get(key) == value else ""

    err_html = f'<p class="err" role="alert">{esc(error)}</p>' if error else ""
    pending: oauth.PendingConsent = ctx["pending"]
    account = ctx["account"]
    sections = ctx["sections"]
    lists = ctx["lists"]
    agents = ctx["agents"]
    guardrails = ctx["guardrails"]

    scope_boxes = "\n".join(
        f'<label class="row"><input type="checkbox" name="scope" value="{esc(s)}"{tick(s)}> '
        f"{esc(SCOPE_MEANING[s])}</label>"
        for s in pending.scopes
    )
    section_boxes = (
        "\n".join(
            f'<label class="row"><input type="checkbox" name="section_ids" '
            f'value="{esc(s["id"])}"{tick(s["id"])}> '
            f"{esc(s['name'])}{' (Project)' if s['project'] else ''}</label>"
            for s in sections
        )
        or '<p class="muted">No active sections.</p>'
    )
    list_boxes = (
        "\n".join(
            f'<label class="row"><input type="checkbox" name="list_ids" '
            f'value="{esc(lst["id"])}"{tick(lst["id"])}> '
            f"{esc(lst['name'])}</label>"
            for lst in lists
        )
        or '<p class="muted">No active lists.</p>'
    )
    agent_options = [
        f'<option value="{esc(account["id"])}">@{esc(account["handle"])} '
        f"({esc(account['display_name'])}, you)</option>"
    ]
    for agent in agents:
        agent_options.append(
            f'<option value="{esc(agent["id"])}"{chosen("account_id", agent["id"])}>'
            f"@{esc(agent['handle'])} "
            f"({esc(agent['display_name'])}, agent)</option>"
        )
    guardrail_items = (
        "".join(f"<li>It may not {esc(g)}</li>" for g in guardrails)
        or "<li>No workspace agent restrictions configured.</li>"
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Authorize {esc(pending.client_name)} — Slate</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:620px;margin:32px auto;
padding:0 16px;color:#111}}
.card{{border:1px solid #d4d4d8;border-radius:10px;padding:22px}}
h1{{margin-top:0;font-size:1.35rem}}
h2{{font-size:1rem;margin:18px 0 6px}}
.row{{display:block;margin:4px 0}}
.muted{{color:#52525b;font-size:.9rem}}
.box{{background:#f4f4f5;border-radius:8px;padding:12px;margin:10px 0}}
.actions{{display:flex;gap:10px;margin-top:18px}}
button{{padding:9px 16px;border-radius:6px;border:0;cursor:pointer;font-weight:600}}
.approve{{background:#111;color:#fff}}
.deny{{background:#e4e4e7;color:#111}}
.err{{color:#b91c1c;font-weight:600}}
</style></head><body><div class="card">
<h1>Authorize {esc(pending.client_name)}</h1>
<p class="muted">Redirect host: <strong>{esc(ctx["redirect_host"])}</strong>
 · Signed in as <strong>@{esc(account["handle"])}</strong></p>
{err_html}
<form method="post" action="/oauth/authorize">
<input type="hidden" name="pending_id" value="{esc(pending.pending_id)}">
<input type="hidden" name="csrf_token" value="{esc(pending.csrf_token)}">
<h2>Act as</h2>
<select name="account_id">{"".join(agent_options)}</select>
<h2>Scopes</h2>
{scope_boxes}
<h2>Access level cap</h2>
<select name="level">
<option value="">Account / scope default</option>
<option value="view"{chosen("level", "view")}>view (read only)</option>
<option value="comment"{chosen("level", "comment")}>comment (read + comment)</option>
<option value="edit"{chosen("level", "edit")}>edit (full list edits)</option>
</select>
<h2>Exact project / section scope</h2>
<p class="muted">Leave unchecked to allow all projects and lists you can reach,
or pick specific ones.</p>
{section_boxes}
<h2>Exact list scope</h2>
{list_boxes}
<div class="box">
<h2>Action guardrails</h2>
<p class="muted">This access never carries admin scope, ends within 30 days,
and can be revoked anytime. It cannot change how you sign in, where your notifications go or
your other tokens. The workspace's agent rules apply whichever account it acts as:</p>
<ul>{guardrail_items}</ul>
</div>
<div class="actions">
<button class="approve" type="submit" name="decision" value="approve">Approve access</button>
<button class="deny" type="submit" name="decision" value="deny">Deny</button>
</div>
</form></div></body></html>"""


@root_router.get("/oauth/authorize", include_in_schema=False)
def authorize_get(
    request: Request,
    session: DbSession,
    response_type: str = "",
    client_id: str = "",
    redirect_uri: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "",
    state: str | None = None,
    scope: str | None = None,
    resource: str | None = None,
) -> HTMLResponse:
    """OAuth 2.1 authorization endpoint: renders the human consent screen."""
    _authorize_attempts.take(client_key(request))
    try:
        pending = oauth.start_authorize(
            client_id=client_id,
            redirect_uri=redirect_uri,
            response_type=response_type,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            state=state,
            scope=scope,
            resource=resource,
            expected_resource=f"{_origin(request)}/mcp",
        )
    except Invalid as exc:
        return HTMLResponse(
            f"<h1>Invalid authorization request</h1><p>{html.escape(str(exc))}</p>",
            status_code=400,
            headers=_CONSENT_HEADERS,
        )
    principal = _authenticate_person(request, session)
    if principal is None:
        return HTMLResponse(_render_signin_page(pending), headers=_CONSENT_HEADERS)
    try:
        ctx = oauth.consent_context(session, principal, pending)
    except Forbidden as exc:
        return HTMLResponse(
            f"<h1>Forbidden</h1><p>{html.escape(str(exc))}</p>",
            status_code=403,
            headers=_CONSENT_HEADERS,
        )
    return _consent_page(ctx)


async def _read_form_or_json(request: Request) -> tuple[dict[str, Any], bool]:
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        data = await request.json()
        return (data if isinstance(data, dict) else {}), True
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        return parse_qs(raw, keep_blank_values=False, max_num_fields=1000), False
    except ValueError:
        raise Invalid("the form has too many fields") from None


def _one(data: dict[str, Any], is_json: bool, key: str, default: str = "") -> str:
    val = data.get(key)
    if val is None:
        return default
    if is_json:
        return str(val)
    return str(val[0]) if val else default


def _many(data: dict[str, Any], is_json: bool, key: str) -> list[str]:
    val = data.get(key)
    if not val:
        return []
    if is_json:
        return [str(v) for v in val] if isinstance(val, list) else [str(val)]
    return [str(v) for v in val]


@root_router.post("/oauth/authorize", include_in_schema=False)
async def authorize_post(request: Request, session: DbSession) -> Any:
    """Process human consent approval or denial and redirect to `redirect_uri`."""
    _authorize_attempts.take(client_key(request))
    data, is_json = await _read_form_or_json(request)
    return await run_in_threadpool(_decide, request, session, data, is_json)


def _decide(request: Request, session: DbSession, data: dict[str, Any], is_json: bool) -> Any:
    pending_id = _one(data, is_json, "pending_id")
    csrf_token = _one(data, is_json, "csrf_token")
    decision = _one(data, is_json, "decision", "approve")
    step = _one(data, is_json, "step")
    form_token = _one(data, is_json, "session_token") or None
    scopes = _many(data, is_json, "scopes") or _many(data, is_json, "scope") or None
    account_id = _one(data, is_json, "account_id") or None
    section_ids = _many(data, is_json, "section_ids")
    list_ids = _many(data, is_json, "list_ids")
    level = _one(data, is_json, "level") or None

    if step == "signin":
        pending = oauth.get_pending(pending_id, csrf_token)
        principal = _authenticate_person(request, session, form_token=form_token)
        if principal is None:
            return HTMLResponse(
                _render_signin_page(pending, error="Invalid or revoked token."),
                status_code=401,
                headers=_CONSENT_HEADERS,
            )
        ctx = oauth.consent_context(session, principal, pending)
        bound, cookie_secret = oauth.bind_consent_session(pending_id, csrf_token, principal)
        ctx["pending"] = bound
        resp = _consent_page(ctx)
        _set_consent_cookie(resp, request, cookie_secret)
        return resp

    if decision == "deny":
        redirect_url = oauth.deny_consent(pending_id=pending_id, csrf_token=csrf_token)
        resp = RedirectResponse(redirect_url, status_code=302, headers=_TOKEN_HEADERS)
        _clear_consent_cookie(resp, request)
        return resp

    principal = _authenticate_person(request, session)
    if principal is None:
        cookie_val = request.cookies.get(CONSENT_COOKIE)
        if cookie_val:
            pending = oauth.get_pending(pending_id, csrf_token)
            principal = oauth.authenticate_consent_cookie(session, pending, cookie_val)
    if principal is None:
        return JSONResponse({"detail": "authentication required"}, status_code=401)
    if scopes is None and not is_json:  # a browser sends nothing for boxes left empty
        ctx = oauth.consent_context(session, principal, oauth.get_pending(pending_id, csrf_token))
        return _consent_page(
            ctx,
            error="Nothing was approved: tick at least one scope, or choose Deny.",
            picked={
                "account_id": account_id,
                "section_ids": section_ids,
                "list_ids": list_ids,
                "level": level,
            },
            status_code=422,
        )
    _code, redirect_url = oauth.approve_consent(
        session,
        principal,
        pending_id=pending_id,
        csrf_token=csrf_token,
        scopes=scopes,
        account_id=account_id,
        section_ids=section_ids,
        list_ids=list_ids,
        level=level,
    )
    resp = RedirectResponse(redirect_url, status_code=302, headers=_TOKEN_HEADERS)
    _clear_consent_cookie(resp, request)
    return resp


@root_router.post("/oauth/token", include_in_schema=False)
async def token_endpoint(request: Request, session: DbSession) -> JSONResponse:
    """OAuth 2.1 token endpoint (`authorization_code` + PKCE S256)."""
    _token_attempts.take(client_key(request))
    data, is_json = await _read_form_or_json(request)
    try:
        payload = await run_in_threadpool(
            oauth.exchange_code,
            session,
            grant_type=_one(data, is_json, "grant_type"),
            code=_one(data, is_json, "code"),
            redirect_uri=_one(data, is_json, "redirect_uri"),
            client_id=_one(data, is_json, "client_id"),
            code_verifier=_one(data, is_json, "code_verifier"),
            resource=_one(data, is_json, "resource") or None,
        )
    except ServiceError as exc:
        return JSONResponse(
            {"error": "invalid_grant", "error_description": str(exc)},
            status_code=400,
            headers=_TOKEN_HEADERS,
        )
    return JSONResponse(payload, status_code=200, headers=_TOKEN_HEADERS)


@root_router.post("/oauth/revoke", include_in_schema=False)
async def revoke_endpoint(request: Request, session: DbSession) -> JSONResponse:
    """RFC 7009 token revocation."""
    _token_attempts.take(client_key(request))
    data, is_json = await _read_form_or_json(request)
    token = _one(data, is_json, "token")
    if token:
        await run_in_threadpool(oauth.revoke_token, session, token)
    return JSONResponse({"revoked": True}, status_code=200, headers=_TOKEN_HEADERS)


def install(app: FastAPI) -> None:
    app.include_router(root_router)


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
    """Revoke an OAuth 2.1 PKCE client and every token it was issued (admin only)."""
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
    token_attempts.take(client_key(request))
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
    # Off the event loop: the exchange waits for the write lock.
    token, plaintext, expires_in = await run_in_threadpool(
        oauth_server.exchange_code,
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
