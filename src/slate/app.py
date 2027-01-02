"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import base64
import gc
import hashlib
import logging
import re
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import anyio
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate import (
    __version__,
    api,
    crypto,
    fastlane,
    mcp_server,
    monitor,
    runner_compat,
    scheduler,
)
from slate.api import events as events_api
from slate.api import oauth as oauth_api
from slate.api import recurrences as recurrences_api
from slate.api import uploads
from slate.build import build_info
from slate.db import SessionLocal, engine
from slate.models import utcnow
from slate.service import accounts, health
from slate.settings import settings

log = logging.getLogger(__name__)


# The board shell's policy: only its own bundles run, nothing frames it, images and media may
# come from anywhere (markdown and attachments), styles may be inline (Svelte's `style=`).
# Frames may show only blob: URLs the board made itself (the PDF viewers of attachments and
# file docs hand the browser's own PDF renderer a fetched blob); no outside page is framed.
BOARD_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob: https: http:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "object-src 'none'",
        "frame-src blob:",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
HSTS_VALUE = "max-age=31536000; includeSubDomains"
BOARD_HEADERS = {
    "Content-Security-Policy": BOARD_CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    # The board needs none of these; a page that tried to use them gets nothing.
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}


class HstsMiddleware:
    """Attach Strict-Transport-Security to every response served over HTTPS."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("scheme") != "https":
            await self.app(scope, receive, send)
            return

        async def send_with_hsts(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(k.lower() == b"strict-transport-security" for k, _ in headers):
                    headers.append((b"strict-transport-security", HSTS_VALUE.encode("ascii")))
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_hsts)


class BoardFiles(StaticFiles):
    """The built board. Everything except the hashed bundles under /assets/ is revalidated on every
    load (`no-cache`), so no browser or installed app can keep showing a build older than the
    one deployed; the hashed bundles never change under the same name and are cached for good."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.replace("\\", "/").startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
            response.headers.update(BOARD_HEADERS)
        return response


_BOARD_ENTRY = re.compile(r"/assets/index-[^\"'\s]+\.js")
_board_seen: tuple[float, str | None] | None = None


def board_bundle() -> str | None:
    """The entry bundle the served index.html loads (`/assets/index-<hash>.js`), None when no
    board is served. Open boards compare it with their own to reload after a deploy
    (web/src/lib/freshness.ts). Re-read only when the file changes."""
    global _board_seen
    if not settings.static_dir:
        return None
    index = settings.static_dir / "index.html"
    try:
        mtime = index.stat().st_mtime
    except OSError:
        return None
    if _board_seen is None or _board_seen[0] != mtime:
        m = _BOARD_ENTRY.search(index.read_text(errors="replace"))
        _board_seen = (mtime, m.group(0) if m else None)
    return _board_seen[1]


def _warm_items() -> None:
    from slate.api.items import ITEM_ADAPTER
    from slate.service import item_cache, items

    try:
        with SessionLocal() as session:
            n = item_cache.warm(
                session, lambda s: items.query_items(s, only_ids=True), items.views, ITEM_ADAPTER
            )
        log.info("item cache warm: %d items", n)
    except Exception:  # a cold cache is only slower
        log.exception("item cache warm-up failed")


# Seconds between the freezes after the one at start. Routes and statements are built at their first
# use: a busy server has used most of them in the first seconds, a quiet one within the hour.
FREEZE_AGAIN = (15, 300, 3600)
QUIET_WITHIN = 30.0  # how long a freeze waits for a moment without a request


async def _freeze_again() -> None:
    """Take what the server has built since start out of garbage collection. A full collection
    stops every request while it walks each object it knows, and these stay for good. A request
    under way could have its own objects frozen with them, so it waits for a quiet moment."""
    workers = anyio.to_thread.current_default_thread_limiter()
    for wait in FREEZE_AGAIN:
        await asyncio.sleep(wait)
        latest = time.monotonic() + QUIET_WITHIN
        while workers.borrowed_tokens and time.monotonic() < latest:
            await asyncio.sleep(0.01)
        gc.collect()  # what is garbage now would be kept for good
        gc.freeze()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    crypto.ensure_secret_key()
    try:
        with SessionLocal() as session:
            from slate.service import workspace_settings

            workspace_settings.sync_from_db(session)
            setup_secret = accounts.init_bootstrap_secret(session)
        if setup_secret:
            log.warning(
                "Slate is not bootstrapped yet. First-run setup secret (use once to claim): %s",
                setup_secret,
            )
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 (e.g. unmigrated DB during tests)
        log.debug("bootstrap secret check skipped at startup", exc_info=True)
    # Start the MCP task group, scheduler and event-log engines. Stop them in reverse.
    async with app.state.mcp_manager.run():  # MCP at /mcp needs its task group running
        if settings.scheduler_enabled:
            monitor.track("scheduler", scheduler.start())
        else:
            monitor.track("scheduler", None, "SLATE_SCHEDULER_ENABLED=false")
        tasks = scheduler.start_engines()
        if engine.url.database != ":memory:":  # not in tests: a frozen app is never freed
            gc.freeze()  # nothing is served yet, and importing leaves next to no garbage
            tasks.append(asyncio.create_task(_freeze_again(), name="slate-freeze"))
        # The first board to open after a restart finds its items built (docs/PERFORMANCE.md).
        threading.Thread(target=_warm_items, name="slate-warm", daemon=True).start()
        try:
            yield
        finally:
            for task in reversed(tasks):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await scheduler.stop()


# The interactive API page (`/docs`) loads Swagger UI from a CDN, pinned to one release and
# checked by Subresource Integrity, under its own policy: a changed or hijacked file does not
# run, and nothing else may load, so the page can never read the board's stored token.
SWAGGER_VERSION = "5.34.1"
_SWAGGER = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_VERSION}"
SWAGGER_FILES = {
    f"{_SWAGGER}/swagger-ui-bundle.js": (
        "sha384-XFYN47VzPiDY6qPtxYKg0nqUeW/upo20xf1j2SUE7gT/i35FJB4cuS/71Iegzk8Z"
    ),
    f"{_SWAGGER}/swagger-ui.css": (
        "sha384-4c3vsE5f+trhFyHrFrLM1fFGUn531NIaC7dcqEWIJdoRQJ5CkJbSuSCwXLpaS1KF"
    ),
}
_INLINE_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)


def api_docs_page(openapi_url: str) -> HTMLResponse:
    html = get_swagger_ui_html(
        openapi_url=openapi_url,
        title="Slate API",
        swagger_js_url=f"{_SWAGGER}/swagger-ui-bundle.js",
        swagger_css_url=f"{_SWAGGER}/swagger-ui.css",
        swagger_favicon_url="/icons/icon.svg",
    ).body.decode()
    for url, digest in SWAGGER_FILES.items():
        html = html.replace(f'"{url}"', f'"{url}" integrity="{digest}" crossorigin="anonymous"', 1)
    inline = [
        "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
        for body in _INLINE_SCRIPT.findall(html)
    ]
    csp = "; ".join(
        [
            "default-src 'none'",
            f"script-src {' '.join(inline)} {_SWAGGER}/",
            f"style-src {_SWAGGER}/ 'unsafe-inline'",
            "img-src 'self' data:",
            "connect-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        ]
    )
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": csp,
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        },
    )


# `/health` has no token and builds the whole report (counts and sums over big tables), so
# its answer is kept for a few seconds: a status page, not a load generator.
HEALTH_CACHE_SECONDS = 10.0
_health_lock = threading.Lock()
_health_cached: tuple[float, dict] | None = None


def _health_body() -> dict:
    global _health_cached
    with _health_lock:
        now = time.monotonic()
        if _health_cached is None or now - _health_cached[0] >= HEALTH_CACHE_SECONDS:
            with SessionLocal() as session:
                _health_cached = (now, jsonable_encoder(health.summary(session)))
        return _health_cached[1]


def create_app() -> FastAPI:
    global _health_cached
    _health_cached = None
    app = FastAPI(
        title="Slate",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,  # served below, pinned; the ReDoc page is not served
        redoc_url=None,
    )

    @app.get("/docs", include_in_schema=False)
    def api_docs(request: Request) -> HTMLResponse:
        # `request.app`, not the enclosing `app`: FastAPI caches route functions for the life of
        # the process, so one that held its app would keep every app a test run builds.
        return api_docs_page(request.app.openapi_url or "/openapi.json")

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        last = scheduler.last_tick_at
        age = None
        if settings.scheduler_enabled and last is not None:
            age = round((utcnow() - last).total_seconds(), 1)
        # Deploy checks read these (deploy/server/RUNBOOK.md); the board shows `rev` top-left.
        build = build_info()
        return {
            "ok": True,
            "version": __version__,
            "rev": build["rev"],
            "commit": build["commit"],
            "commits_ahead": build.get("commits_ahead"),
            "db": "ok",
            "scheduler_last_tick_age_s": age,
            "board": board_bundle(),
            "min_runner_protocol": runner_compat.MIN_RUNNER_PROTOCOL,
        }

    @app.get("/health", include_in_schema=False)
    def health_summary() -> JSONResponse:
        # The Health page's verdict without details, for agents and uptime checks: 503 on fail.
        body = _health_body()
        return JSONResponse(body, status_code=503 if body["status"] == "fail" else 200)

    api.install(app)
    events_api.install(app)
    recurrences_api.install(app)
    oauth_api.install(app)
    mcp_server.install(app)
    fastlane.install(app)
    runner_compat.install(app)
    app.add_middleware(HstsMiddleware)
    uploads.install(app)  # outermost: the body cap sees every request first

    if settings.static_dir and settings.static_dir.is_dir():
        app.mount("/", BoardFiles(directory=settings.static_dir, html=True), name="board")

    return app


app = create_app()
