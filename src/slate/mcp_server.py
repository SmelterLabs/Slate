"""Slate's MCP server: one tool per resource, each with an `action` and a `params` object.

Two transports, one tool table (`slate.mcp_tools.TOOLS`):

- **Streamable HTTP at `/mcp`**, inside the FastAPI app (`install()`). Auth is the REST bearer
  token from the `Authorization` header: `BearerGate` answers 401 before MCP sees the request,
  and each call resolves the token again into an `Actor` with `source=mcp`. Tools call the
  service layer directly (`LocalBackend`), exactly as the REST routers do.
- **stdio**, the `slate-mcp` console script (`slate.mcp_stdio`): every call becomes a REST request
  with `SLATE_TOKEN` (`RestBackend`, source `api`). The bridge runs in the server (`stdio_door`,
  `/mcp/stdio`), so the script on the client's machine starts at once; it runs there
  (`serve_stdio`) when the server cannot be asked. The script never opens the SQLite file.

Each `Action` therefore carries two bindings: `local` (service functions, shaped with the REST
response models so both transports return the same JSON) and `rest` (the equivalent REST call).
Results are compact JSON text with null fields dropped; failures are `isError` results carrying
the service layer's plain-English message. See docs/mcp-server.md to add a tool.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any, Protocol, TextIO
from urllib.parse import parse_qs

import anyio
import httpx
from fastapi import FastAPI
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.memory import create_client_server_memory_streams
from mcp.shared.message import SessionMessage
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from slate import __version__, db, monitor
from slate.api import uploads
from slate.batch import BatchIn
from slate.mcp_stdio import not_from_slate
from slate.mcp_tools import (
    CORE,
    PROFILES,
    TODAY_SPEC,
    TOOLS,
    ItemRef,
    Local,
    ToolError,
    ToolSpec,
    single_action,
    tool_list,
)
from slate.models import Source
from slate.presence import presence
from slate.ratelimit import limiter
from slate.service import access, accounts
from slate.service.core import Actor, check_session_ref
from slate.service.errors import ServiceError

log = logging.getLogger(__name__)

# The longest session ref an event records, as REST's `X-Slate-Session-Ref` (api/auth.py).
SESSION_REF_MAX = 200

# --- backends -------------------------------------------------------------------------------


class Backend(Protocol):
    async def run(
        self, spec: ToolSpec, name: str, params: BaseModel, session_ref: str | None
    ) -> Any: ...


class LocalBackend:
    """In-process: resolve the bearer token and call the service layer (source `mcp`)."""

    def __init__(self, token: str, session_ref: str | None = None) -> None:
        self.token = token
        self.session_ref = session_ref

    async def run(
        self, spec: ToolSpec, name: str, params: BaseModel, session_ref: str | None
    ) -> Any:
        action = spec.actions[name]
        if action.local is None and action.local_async is None:
            raise ToolError(spec.missing or "not available")
        if action.local_async is not None:
            return await self._run_async(spec, name, params, session_ref)
        return await anyio.to_thread.run_sync(self._run, spec, name, params, session_ref)

    def _setup(
        self,
        session: Session,
        spec: ToolSpec,
        name: str,
        session_ref: str | None,
        *,
        params: BaseModel | None = None,
        release: bool = False,
    ) -> tuple[Local, str]:
        from slate import batch

        action = spec.actions[name]
        principal = accounts.authenticate(session, self.token)
        if principal is None:
            raise ToolError("invalid or revoked token")
        if not principal.has(action.scope):
            raise ToolError(f"this token lacks the '{action.scope}' scope for {spec.name} {name}")
        # Before the access computation, as for REST (api.auth.require).
        if spec.name == "slate_batch" and params is not None and hasattr(params, "ops"):
            costs = batch.op_costs(params.ops)
        else:
            costs = {"read" if action.scope == "read" else "write": 1}
        for kind, cost in costs.items():
            if cost:
                verdict = limiter.take(principal.token_id, principal.account.id, kind, cost=cost)
                if not verdict.allowed:
                    break
        route = f"{spec.name} {name}"
        if not verdict.allowed:
            msg = (
                f"rate limit: {verdict.limit} requests per minute for this token; "
                f"retry in {verdict.retry_after} s"
            )
            monitor.calls.record(
                principal.token_id, principal.account.id, route, 0, status=429, door="mcp"
            )
            raise ToolError(msg)
        access.bind(session, principal.account, principal.token_id)
        presence.seen(principal.account.id, "mcp")
        actor = Actor(
            account_id=principal.account.id,
            source=Source.mcp,
            session_ref=session_ref or self.session_ref,
        )
        if release:
            db.release(session)
        return Local(session, principal, actor), route

    async def _run_async(
        self, spec: ToolSpec, name: str, params: BaseModel, session_ref: str | None
    ) -> Any:
        action = spec.actions[name]
        assert action.local_async is not None
        session = db.SessionLocal()
        try:
            lc, route = await anyio.to_thread.run_sync(
                lambda: self._setup(session, spec, name, session_ref, release=True)
            )
            start = time.perf_counter()
            status, error = 200, None
            try:
                return await action.local_async(lc, params)
            except (ToolError, ServiceError) as exc:
                status, error = 400, str(exc)
                raise
            except Exception as exc:
                status, error = 500, f"{type(exc).__name__}: {exc}"
                raise
            finally:
                # The Health page: per-token calls, errors and slow calls (slate.monitor).
                monitor.calls.record(
                    lc.principal.token_id,
                    lc.principal.account.id,
                    route,
                    (time.perf_counter() - start) * 1000,
                    status=status,
                    door="mcp",
                    error=error,
                )
        finally:
            session.close()

    def _run(self, spec: ToolSpec, name: str, params: BaseModel, session_ref: str | None) -> Any:
        action = spec.actions[name]
        assert action.local is not None
        with db.SessionLocal() as session:
            lc, route = self._setup(session, spec, name, session_ref, params=params)
            start = time.perf_counter()
            status, error = 200, None
            try:
                return action.local(lc, params)
            except (ToolError, ServiceError) as exc:
                status, error = 400, str(exc)
                raise
            except Exception as exc:
                status, error = 500, f"{type(exc).__name__}: {exc}"
                raise
            finally:
                # The Health page: per-token calls, errors and slow calls (slate.monitor).
                monitor.calls.record(
                    lc.principal.token_id,
                    lc.principal.account.id,
                    route,
                    (time.perf_counter() - start) * 1000,
                    status=status,
                    door="mcp",
                    error=error,
                )


def _error_detail(resp: httpx.Response) -> str:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, list):  # FastAPI validation errors
        detail = "; ".join(
            f"{'.'.join(str(x) for x in e.get('loc', []) if x not in ('body', 'query'))}: "
            f"{e.get('msg')}"
            for e in detail
        )
    return str(detail) if detail else f"Slate answered HTTP {resp.status_code}"


class RestBackend:
    """stdio mode: every action is one REST call to SLATE_URL, as the token's account."""

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self.client = client
        self.client.headers["Authorization"] = f"Bearer {token}"

    async def run(
        self, spec: ToolSpec, name: str, params: BaseModel, session_ref: str | None
    ) -> Any:
        call = spec.actions[name].rest(params)
        headers = {"X-Slate-Session-Ref": session_ref} if session_ref else None
        try:
            resp = await self.client.request(
                call.method,
                "/api/v1" + call.path,
                params=call.query,
                json=call.body,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise ToolError(f"could not reach Slate at {self.client.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise ToolError(_error_detail(resp))
        if resp.status_code == 204:
            return call.empty
        try:
            if resp.is_success:
                return resp.json()
        except ValueError:
            pass
        raise ToolError(not_from_slate(str(self.client.base_url), resp.status_code))


# --- the server ------------------------------------------------------------------------------

GetBackend = Callable[[Any], Backend]


def compact(value: Any) -> Any:
    """Drop null fields everywhere: agents read fewer tokens; absent means null."""
    if isinstance(value, dict):
        return {k: compact(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def _text(value: Any) -> str:
    return json.dumps(compact(value), separators=(",", ":"), ensure_ascii=False)


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(x) for x in e['loc']) or 'params'}: {e['msg']}" for e in exc.errors()
    )


def _parse_call(spec: ToolSpec, args: Mapping[str, Any]) -> tuple[str, BaseModel, str | None]:
    extra = set(args) - {"action", "params", "session_ref"}
    if extra:
        raise ToolError(
            f"unknown argument(s) {sorted(extra)}: put the action's fields inside `params`"
        )
    if single_action(spec):
        name = next(iter(spec.actions))
    else:
        name = args.get("action")
        if not name:
            raise ToolError(f"action is required: one of {', '.join(spec.actions)}")
        if name not in spec.actions:
            raise ToolError(
                f"unknown action '{name}' for {spec.name}; use one of {', '.join(spec.actions)}"
            )
    raw = args.get("params") or {}
    if not isinstance(raw, dict):
        raise ToolError("params must be an object")
    try:
        params = spec.actions[name].params.model_validate(raw)
    except ValidationError as exc:
        raise ToolError(_validation_message(exc)) from None
    session_ref = args.get("session_ref")
    if session_ref is not None and (
        not isinstance(session_ref, str) or len(session_ref) > SESSION_REF_MAX
    ):
        raise ToolError(f"session_ref must be a string of at most {SESSION_REF_MAX} characters")
    check_session_ref(session_ref)
    return name, params, session_ref


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)], is_error=True
    )


def advertised_tools(spec: str | None = None) -> list[str]:
    """Tools to list. Empty or ``core`` is the core five; ``all`` or ``full`` is every tool.

    Named profiles (``core``, ``task-worker``, ``project-collaborator``, ``full``) and tool
    names can be combined in a comma list (e.g. ``project-collaborator,slate_batch``).
    An unknown name fails at startup. ``spec`` None reads ``SLATE_MCP_TOOLS``.
    """
    raw = spec if spec is not None else os.environ.get("SLATE_MCP_TOOLS", "")
    raw = raw.strip()
    if raw in ("", "core"):
        return list(CORE)
    if raw in ("all", "full"):
        return list(TOOLS)
    if raw in PROFILES:
        return list(PROFILES[raw])
    names: list[str] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if token == "all":
            for name in TOOLS:
                if name not in names:
                    names.append(name)
        elif token in PROFILES:
            for name in PROFILES[token]:
                if name not in names:
                    names.append(name)
        elif token in TOOLS:
            if token not in names:
                names.append(token)
        else:
            raise SystemExit(
                f"slate-mcp: unknown tool '{token}'. "
                f"Profiles: {', '.join(PROFILES)}. Tools: {', '.join(TOOLS)}"
            )
    return names or list(CORE)


def _profile_from_request(request: Any) -> str | None:
    if request is None:
        return None
    profile = request.query_params.get("profile") or request.headers.get("x-slate-mcp-profile")
    return profile.strip() if isinstance(profile, str) and profile.strip() else None


def _profile_from_scope(scope: Scope, headers: Mapping[str, str]) -> str | None:
    qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"), keep_blank_values=False)
    profile = (qs.get("profile") or [None])[0] or headers.get("x-slate-mcp-profile")
    return profile.strip() if isinstance(profile, str) and profile.strip() else None


def _origin_from_scope(scope: Scope, headers: Mapping[str, str]) -> str:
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


def build_server(get_backend: GetBackend, names: list[str] | None = None) -> Server:
    """The MCP server object. `get_backend(ctx)` picks local (HTTP) or REST (stdio) per call.

    `names` is the advertised set. None reads ``SLATE_MCP_TOOLS`` (default: the core five).
    Over HTTP, a caller may also select a named profile with ``?profile=<name>`` or
    ``X-Slate-MCP-Profile``.
    """
    advertised = list(names) if names is not None else advertised_tools()
    default_listed = set(advertised)

    def _effective(ctx: Any) -> tuple[list[str], set[str]]:
        profile = _profile_from_request(getattr(ctx, "request", None))
        if profile is not None and profile in PROFILES:
            chosen = list(PROFILES[profile])
            return chosen, set(chosen)
        return advertised, default_listed

    async def list_tools(ctx, _params) -> types.ListToolsResult:
        chosen, _ = _effective(ctx)
        return types.ListToolsResult(tools=tool_list(chosen))

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        _, listed = _effective(ctx)
        spec = TOOLS.get(params.name)
        if spec is None:
            return _error(f"unknown tool '{params.name}'; tools: {', '.join(TOOLS)}")
        if params.name not in listed:
            return _error(
                f"{params.name} is not listed; start slate-mcp with --tools all "
                "or set SLATE_MCP_TOOLS=all"
            )
        try:
            name, model, session_ref = _parse_call(spec, params.arguments or {})
            if isinstance(model, BatchIn):
                for op in model.ops:
                    nested = op.tool if op.tool.startswith("slate_") else f"slate_{op.tool}"
                    if nested in TOOLS and nested not in listed:
                        return _error(
                            f"{nested} is not listed; start slate-mcp with --tools all "
                            "or set SLATE_MCP_TOOLS=all"
                        )
            result = await get_backend(ctx).run(spec, name, model, session_ref)
        except (ToolError, ServiceError) as exc:
            return _error(str(exc))
        except Exception:
            # The SDK would answer with the error's own text, a database statement included.
            log.exception("mcp %s failed", params.name)
            return _error("internal error; the server's log has the details")
        return types.CallToolResult(content=[types.TextContent(type="text", text=_text(result))])

    async def list_resources(_ctx, _params) -> types.ListResourcesResult:
        return types.ListResourcesResult(
            resources=[
                types.Resource(
                    name="today",
                    title="Slate: today",
                    uri="slate://today",
                    description="Overdue, due today and waiting on you, as markdown",
                    mime_type="text/markdown",
                )
            ]
        )

    async def list_templates(_ctx, _params) -> types.ListResourceTemplatesResult:
        return types.ListResourceTemplatesResult(
            resource_templates=[
                types.ResourceTemplate(
                    name="item",
                    title="Slate item",
                    uri_template="slate://item/{id}",
                    description="One item with subtasks, comments and recent history, as markdown",
                    mime_type="text/markdown",
                )
            ]
        )

    async def read_resource(
        ctx, params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        uri = str(params.uri)
        backend = get_backend(ctx)
        try:
            if uri == "slate://today":
                spec, name = TODAY_SPEC, "get"
                model = spec.actions[name].params()
                render: Callable[[Any], str] = render_today
            elif uri.startswith("slate://item/") and uri.count("/") == 3:
                spec, name, model = TOOLS["slate_item"], "get", ItemRef(id=uri.rsplit("/", 1)[1])
                render = render_item
            else:
                raise ToolError(f"unknown resource {uri}")
            text = render(await backend.run(spec, name, model, None))
        except (ToolError, ServiceError) as exc:
            raise ValueError(str(exc)) from None
        except Exception:
            log.exception("mcp resource failed")
            raise ValueError("internal error; the server's log has the details") from None
        return types.ReadResourceResult(
            contents=[types.TextResourceContents(uri=uri, mime_type="text/markdown", text=text)]
        )

    return Server(
        "slate",
        version=__version__,
        title="Slate",
        instructions=(
            "Slate is the workspace's task board. Sections hold lists, lists hold items; a list's "
            "statuses are its columns. Read the list's note_md with slate_list list before filing. "
            "Assignees are account handles. Use slate_work to take a task, keep its lease and "
            "finish it. Use slate_item report to show people a live badge."
        ),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_list_resource_templates=list_templates,
        on_read_resource=read_resource,
    )


# --- markdown resources ---------------------------------------------------------------------


def _when(value: str | None) -> str:
    if not value:
        return ""
    from slate import dates

    at = datetime.fromisoformat(value).astimezone(dates.workspace_zone())
    return at.strftime("%a %b %d %Y %H:%M %Z")


def _item_line(item: dict[str, Any]) -> str:
    bits = [f"**{item['title']}**"]
    if item.get("priority"):
        bits.append(item["priority"])
    if item.get("due_at"):
        bits.append(f"due {_when(item['due_at'])}")
    if item.get("status"):
        bits.append(item["status"]["name"])
    bits.append(f"`{item['id']}`")
    return "- " + " · ".join(bits)


def render_today(view: dict[str, Any]) -> str:
    out = [f"# Today\n\n_As of {_when(view['now'])}; the day ends {_when(view['day_ends_at'])}._"]
    for key, heading in (
        ("overdue", "Overdue"),
        ("today", "Due today"),
        ("waiting", "Waiting on you"),
    ):
        rows = view.get(key) or []
        out.append(f"## {heading}\n\n" + ("\n".join(_item_line(i) for i in rows) or "_Nothing._"))
    return "\n\n".join(out) + "\n"


def render_item(item: dict[str, Any]) -> str:
    facts = []
    if item.get("status"):
        facts.append(f"**Status:** {item['status']['name']}")
    facts.append(f"**Priority:** {item.get('priority') or 'none'}")
    if item.get("due_at"):
        facts.append(f"**Due:** {_when(item['due_at'])}")
    if item.get("start_at"):
        facts.append(f"**Starts:** {_when(item['start_at'])}")
    people = ", ".join(f"@{a['handle']}" for a in item.get("assignees", [])) or "nobody"
    meta = [" · ".join(facts), f"**Assigned:** {people}"]
    if item.get("tags"):
        meta.append("**Tags:** " + ", ".join(item["tags"]))
    if item.get("waiting_on_account_id"):
        meta.append(f"**Waiting on:** `{item['waiting_on_account_id']}`")
    if item.get("blocked"):
        waits = ", ".join(f"`{i}`" for i in item.get("blocked_by") or [])
        meta.append(f"**Blocked:** waits on an open task (blocked by {waits}); do not start it yet")
    ids = f"**Id:** `{item['id']}` · list `{item['list_id']}`"
    if item.get("parent_id"):
        ids += f" · parent `{item['parent_id']}`"
    if item.get("archived_at"):
        ids += f" · archived {_when(item['archived_at'])}"
    meta.append(ids)

    out = [f"# {item['title']}", "\n".join(f"- {m}" for m in meta)]
    if item.get("body_md"):
        out.append(item["body_md"])
    if item.get("acceptance_md"):
        out.append(f"## Done means\n\n{item['acceptance_md']}")
    if item.get("subtasks"):
        lines = [
            f"- [{'x' if s.get('completed_at') else ' '}] {s['title']} (`{s['id']}`)"
            for s in item["subtasks"]
        ]
        out.append("## Subtasks\n\n" + "\n".join(lines))
    if item.get("comments"):
        lines = [
            f"- `{c['author_id']}` · {_when(c['created_at'])}: {c['body_md']}"
            for c in item["comments"]
        ]
        out.append("## Comments\n\n" + "\n".join(lines))
    if item.get("events"):
        lines = [
            f"- {_when(e['at'])} · {e['type']}"
            + (f" ({e['field']})" if e.get("field") else "")
            + f" · by `{e['actor_id']}` via {e['source']}"
            for e in item["events"]
        ]
        out.append("## Recent history\n\n" + "\n".join(lines))
    return "\n\n".join(out) + "\n"


# --- streamable HTTP inside the FastAPI app -------------------------------------------------


def _bearer(headers: Mapping[str, str]) -> str | None:
    scheme, _, token = (headers.get("authorization") or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _http_backend(ctx: Any) -> Backend:
    request = getattr(ctx, "request", None)
    token = _bearer(request.headers) if request is not None else None
    if token is None:  # BearerGate already refused these; this is belt and braces
        raise ToolError("missing bearer token")
    ref = request.headers.get("x-slate-session-ref")
    if ref is not None and len(ref) > SESSION_REF_MAX:
        # The same limit as REST's header and the `session_ref` argument: the ref rides on
        # every event the call writes (History, audit, the live stream).
        raise ToolError(f"X-Slate-Session-Ref must be at most {SESSION_REF_MAX} characters")
    check_session_ref(ref)
    return LocalBackend(token, session_ref=ref)


def _token_ok(token: str) -> bool:
    """The gate only reads: the tool call resolves the token again, and stamps its use."""
    with db.SessionLocal() as session:
        return accounts.authenticate(session, token, touch=False) is not None


class BearerGate:
    """ASGI wrapper: 401 with RFC 9728 discovery unless `Authorization: Bearer <valid token>`."""

    def __init__(self, handle: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.handle = handle

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]
            }
            profile = _profile_from_scope(scope, headers)
            if profile is not None and profile not in PROFILES:
                response = JSONResponse(
                    {
                        "detail": (
                            f"unknown MCP profile '{profile}'; use one of {', '.join(PROFILES)}"
                        )
                    },
                    status_code=400,
                )
                await response(scope, receive, send)
                return
            token = _bearer(headers)
            if token is None or not await anyio.to_thread.run_sync(_token_ok, token):
                detail = "missing bearer token" if token is None else "invalid or revoked token"
                origin = _origin_from_scope(scope, headers)
                www_auth = (
                    f'Bearer resource_metadata="{origin}/.well-known/oauth-protected-resource"'
                )
                response = JSONResponse(
                    {"detail": detail},
                    status_code=401,
                    headers={"WWW-Authenticate": www_auth},
                )
                await response(scope, receive, send)
                return
            if scope["method"] != "POST":
                # GET opens a stream for messages the server starts; Slate starts none, so it
                # would hold a connection for nothing. (MCP lets a server answer 405.)
                response = JSONResponse(
                    {"detail": "Slate's MCP endpoint answers POST only"},
                    status_code=405,
                    headers={"Allow": "POST"},
                )
                await response(scope, receive, send)
                return
        await self.handle(scope, receive, send)


# The SDK logs a client that left before its body was in as an error, with a traceback each.
logging.getLogger("mcp.server.streamable_http").addFilter(
    lambda record: not (record.exc_info and isinstance(record.exc_info[1], ClientDisconnect))
)


def install(app: FastAPI) -> None:
    """Serve MCP at `/mcp`. The app's lifespan must enter `app.state.mcp_manager.run()`.

    Stateless + JSON responses: every POST is self-contained (no server-held MCP sessions), and
    Slate never sends server-initiated requests. DNS-rebinding protection is off because every
    request must carry a bearer token, which a rebinding page cannot supply, and Slate is served
    behind a reverse proxy or VPN under a hostname the SDK's localhost allowlist would reject
    with 421.
    """
    manager = StreamableHTTPSessionManager(
        app=build_server(_http_backend),
        json_response=True,
        stateless=True,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.state.mcp_manager = manager
    app.router.routes.append(Route("/mcp", endpoint=BearerGate(manager.handle_request)))
    app.router.routes.append(Route("/mcp/stdio", endpoint=BearerGate(stdio_door)))


# --- stdio: the bridge behind the `slate-mcp` console script (slate.mcp_stdio) ----------------


async def stdio_door(scope: Scope, receive: Receive, send: Send) -> None:
    """`POST /mcp/stdio?tools=<spec>`: one request of a `slate-mcp` client, answered by the stdio
    bridge run here. The body is the client's `initialize` line, then the request's own; the
    answer is the line to print (204 when the bridge would print none).

    Its REST calls go through the app like any other, so scopes, limits, events (source `api`)
    and errors are those of the REST API.
    """
    request = Request(scope, receive)
    try:
        names = advertised_tools(request.query_params.get("tools", ""))
    except SystemExit as exc:
        await JSONResponse({"detail": str(exc)}, 400)(scope, receive, send)
        return
    messages = []
    for line in (await request.body()).split(b"\n"):
        try:
            message = types.jsonrpc_message_adapter.validate_json(line, by_name=False)
        except ValidationError:
            message = None
        if not isinstance(message, types.JSONRPCRequest):
            await Response(status_code=204)(scope, receive, send)
            return
        messages.append(message)

    async def app(inner: Scope, receive: Receive, send: Send) -> None:
        await scope["app"]({**inner, uploads.COUNTED: True}, receive, send)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url=str(request.base_url),
            headers={"Accept-Encoding": "identity"},
        ) as client,
        create_client_server_memory_streams() as ((answers, requests), streams),
        anyio.create_task_group() as tg,
    ):
        backend = RestBackend(client, _bearer(request.headers) or "")
        server = build_server(lambda _ctx: backend, names)
        tg.start_soon(server.run, *streams, server.create_initialization_options())
        for message in messages:
            await requests.send(SessionMessage(message))
            answer = await answers.receive()
        tg.cancel_scope.cancel()
    text = answer.message.model_dump_json(by_alias=True, exclude_unset=True)
    await Response(text, media_type="application/json")(scope, receive, send)


async def serve_stdio(url: str, token: str, names: list[str], stdin: TextIO, stdout: Any) -> None:
    """The bridge in the client's own process, calling the REST API at `url` with `token`."""
    async with httpx.AsyncClient(base_url=url, timeout=30) as client:
        backend = RestBackend(client, token)
        server = build_server(lambda _ctx: backend, names)
        async with stdio_server(anyio.wrap_file(stdin), anyio.wrap_file(stdout)) as streams:
            await server.run(*streams, server.create_initialization_options())
