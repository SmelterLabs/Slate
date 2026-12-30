"""The fast lane: request timing, latency stats, conditional GETs and the event cursor header.

Three pure-ASGI middlewares, installed by `install()` (outermost first):

- `Timing` measures every `/api/v1` and `/mcp` request to its first response byte, adds
  `Server-Timing: app;dur=<ms>` (and `X-RateLimit-Limit`/`-Remaining` for the token bucket
  the request spent from, which `api.auth` leaves in the request state), and keeps the last
  `SAMPLES` durations per route template in memory for `GET /api/v1/stats` (`latency()`).
  Authenticated requests are also counted per token for the Health page (`slate.monitor`).
- `GZip` (Starlette's, level 1) compresses responses over 1 KB; it leaves alone
  `text/event-stream`, a part of a file (206) and a file whose route set
  `request.state.send_as_is`, because it is compressed already (`api.uploads.file_response`).
- `Conditional` gives the cacheable reads (`CACHEABLE`) a weak `ETag` and answers a matching
  `If-None-Match` with `304` before the route runs (after verifying the bearer token). Every
  authenticated successful API response also carries `X-Slate-Cursor`: the newest event id in
  the database snapshot that produced the response.

Why an ETag can be this cheap: every change to anything a read shows is an event (AGENTS.md
rule 3), and event ids are time-ordered, so `max(events.id)` names the state of the whole
database. The tag is a hash of that cursor, the URL and the caller's token (some reads are per
account). Reads that also depend on the clock (`/today`, `stale=true`, recurrence previews) or
on bookkeeping rows written without an event (token `last_used_at`, notification deliveries) are not
in `CACHEABLE`, and a long-poll (`wait=`) is never tagged.

The cursor is bound directly to the route's SQLite WAL read transaction (`db.SNAPSHOT_STATE_KEY`),
so a snapshot read with cursor C plus `GET /events?since=C` (or the SSE stream with `since=C`)
neither misses changes committed during the read nor regresses behind a later read.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import time
from collections import defaultdict, deque
from typing import Any

from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate import db, monitor
from slate.api import auth
from slate.models import Event
from slate.settings import settings

SAMPLES = 1000  # per route template
GZIP_MIN_BYTES = 1024
# Level 1: a 1.1 MB item list shrinks ~8x in ~5 ms; level 9 (Starlette's default) took ~30 ms
# for a few percent more.
GZIP_LEVEL = 1
CURSOR_HEADER = "X-Slate-Cursor"

# GET paths (under /api/v1) whose answer depends only on stored state, the URL and the caller.
# Item reads and check-in include the clock-dependent `later` flag. Sections include a
# next step computed from it. Those reads keep their cursor and run the route each time.
CACHEABLE = re.compile(
    r"^/api/v1/(items/[0-9A-Za-z]{12}"
    r"/(events|versions|activity|watchers|comments|checklists|attachments|links)"
    r"|lists(/[0-9A-Za-z]{12}(/custom-fields)?)?"
    r"|tags|views(/[0-9A-Za-z]{12})?|accounts|favorites|me"
    r"|docs(/[0-9A-Za-z]{12}(/versions)?)?)$"
)


def _measured(path: str) -> bool:
    # Not `/mcp/stdio`: the REST calls it makes are measured themselves.
    return path.startswith("/api/v1/") or path in ("/mcp", "/mcp/")


# --- latency ---------------------------------------------------------------------------------


class _Stats:
    def __init__(self) -> None:
        self.started = time.time()
        self._lock = threading.Lock()
        self._samples: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=SAMPLES))
        self._counts: dict[str, int] = defaultdict(int)

    def add(self, key: str, ms: float) -> None:
        with self._lock:
            self._samples[key].append(ms)
            self._counts[key] += 1

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._counts.clear()
            self.started = time.time()

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = [(k, list(v), self._counts[k]) for k, v in self._samples.items()]
        out = []
        for key, xs, count in rows:
            if not xs:
                continue
            xs.sort()
            method, _, route = key.partition(" ")
            out.append(
                {
                    "method": method,
                    "route": route,
                    "count": count,
                    "p50_ms": round(_pct(xs, 0.50), 2),
                    "p95_ms": round(_pct(xs, 0.95), 2),
                    "p99_ms": round(_pct(xs, 0.99), 2),
                    "max_ms": round(xs[-1], 2),
                }
            )
        out.sort(key=lambda r: -r["count"])
        return out

    def overall(self) -> dict[str, Any]:
        """Percentiles over every kept sample of every route together (the Health page)."""
        with self._lock:
            xs = [v for d in self._samples.values() for v in d]
        xs.sort()  # after letting go: `add` takes the lock on the event loop
        if not xs:
            return {"samples": 0}
        return {
            "samples": len(xs),
            "p50_ms": round(_pct(xs, 0.50), 2),
            "p95_ms": round(_pct(xs, 0.95), 2),
            "p99_ms": round(_pct(xs, 0.99), 2),
            "max_ms": round(xs[-1], 2),
        }


def _pct(xs: list[float], q: float) -> float:
    return xs[min(len(xs) - 1, int(q * len(xs)))]


stats = _Stats()


def latency() -> dict[str, Any]:
    """Per-route latency over the last `SAMPLES` requests of each route, busiest first."""
    return {"since": stats.started, "samples_per_route": SAMPLES, "routes": stats.snapshot()}


def _route_key(scope: Scope) -> str:
    route = scope.get("route")
    served = getattr(route, "methods", None) or {"GET", "POST"}
    # A method the route does not serve (405) is one line for them all, not one line each.
    method = scope["method"] if scope["method"] in served else "OTHER"
    path = getattr(route, "path", None) or ("/mcp" if scope["path"].startswith("/mcp") else "?")
    if scope["path"].startswith("/api/v1/") and not path.startswith("/api/v1/"):
        path = "/api/v1" + path  # FastAPI leaves the router prefix off nested routes
    return f"{method} {path}"


class Timing:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _measured(scope["path"]):
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        recorded = False

        async def timed_send(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                recorded = True
                ms = (time.perf_counter() - start) * 1000
                headers = MutableHeaders(scope=message)
                headers.append("Server-Timing", f"app;dur={ms:.1f}")
                verdict = scope.get("state", {}).get("ratelimit")
                if (
                    verdict is not None
                    and verdict.remaining is not None
                    and "x-ratelimit-limit" not in headers
                ):
                    headers["X-RateLimit-Limit"] = str(verdict.limit)
                    headers["X-RateLimit-Remaining"] = str(verdict.remaining)
                if scope.get("route") is not None or scope["path"].startswith("/mcp"):
                    stats.add(_route_key(scope), ms)  # unknown paths (404s) are not routes
                caller = scope.get("state", {}).get("caller")
                if caller is not None:  # authenticated REST (MCP tool calls record themselves)
                    monitor.calls.record(
                        caller[0], caller[1], _route_key(scope), ms, status=message["status"]
                    )
            await send(message)

        await self.app(scope, receive, timed_send)


# --- conditional GET ---------------------------------------------------------------------------


_MAX_EVENT_ID = select(func.max(Event.id))


class _CursorReader:
    """One thread's connection for `current_cursor`, closed when the thread ends. sqlite3 ties a
    connection to itself: one only dropped keeps its file and page cache until a garbage
    collection, and for good when the heap was frozen meanwhile (`app._freeze_again`)."""

    def __init__(self, path: str, conn: sqlite3.Connection) -> None:
        self.path = path
        self.conn = conn

    def __del__(self) -> None:
        self.conn.close()


_cursor_local = threading.local()


def current_cursor() -> str:
    """The newest event id, or `0` on an empty log.

    Runs in a worker thread via `run_in_threadpool` from ASGI middleware so sync SQLite I/O
    never blocks the asyncio event loop. Each worker thread reuses its own lightweight
    autocommit connection, outside `db`'s statement lock.
    """
    db_path = str(settings.database_path)
    if db_path == ":memory:":  # tests: one shared connection
        with db.engine.connect() as conn:
            return conn.scalar(_MAX_EVENT_ID) or "0"
    reader: _CursorReader | None = getattr(_cursor_local, "reader", None)
    if reader is None or reader.path != db_path:
        conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=5000")
        reader = _cursor_local.reader = _CursorReader(db_path, conn)
    row = reader.conn.execute("SELECT max(id) FROM events").fetchone()
    return (row[0] if row else None) or "0"


def etag_for(cursor: str, scope: Scope, authorization: str) -> str:
    h = hashlib.blake2b(digest_size=12)
    for part in (cursor, scope["path"], scope.get("query_string", b"").decode(), authorization):
        h.update(part.encode())
        h.update(b"\0")
    return f'W/"{h.hexdigest()}"'


def _valid_bearer(authorization: str) -> bool:
    token = auth.parse_bearer(authorization)
    if not token:
        return False
    return auth.verify_credential(token, cookie=False) is not None


def _matches(if_none_match: str, etag: str) -> bool:
    # Only the exact tag: `*` matched any tag, so a made-up token learned the newest event id.
    return any(tag.strip() == etag for tag in if_none_match.split(","))


class Conditional:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        is_get = scope["method"] == "GET"
        cacheable = is_get and bool(CACHEABLE.match(scope["path"]))
        headers = Headers(scope=scope)
        authorization = headers.get("authorization", "") if cacheable else ""
        if cacheable:
            inm = headers.get("if-none-match")
            # Only an active bearer token can short-circuit with 304: validate before answering so
            # expired, revoked, or disabled credentials fall through to api.auth.require for 401.
            if inm and authorization:
                pre_cursor = await run_in_threadpool(current_cursor)
                pre_etag = etag_for(pre_cursor, scope, authorization)
                if _matches(inm, pre_etag) and await run_in_threadpool(
                    _valid_bearer, authorization
                ):
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 304,
                            "headers": [
                                (b"etag", pre_etag.encode()),
                                (CURSOR_HEADER.lower().encode(), pre_cursor.encode()),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": b""})
                    return

        async def tagged_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                state = scope.get("state") or {}
                is_sse = h.get("content-type", "").startswith("text/event-stream")
                if message["status"] < 400 and state.get("caller") is not None and not is_sse:
                    snap_cursor = state.get("snapshot_cursor")
                    if snap_cursor is None:
                        snap_cursor = await run_in_threadpool(current_cursor)
                    if CURSOR_HEADER not in h:
                        h[CURSOR_HEADER] = snap_cursor
                    if cacheable and message["status"] == 200:
                        h["ETag"] = etag_for(snap_cursor, scope, authorization)
            await send(message)

        await self.app(scope, receive, tagged_send)


class GZip:
    """Starlette's gzip, passed by when the route set `send_as_is` in the request state. The
    response's own type cannot say it: every download is `application/octet-stream`."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def inner(scope: Scope, receive: Receive, gzip_send: Send) -> None:
            async def either(message: Message) -> None:
                as_is = scope.get("state", {}).get("send_as_is")
                await (send if as_is else gzip_send)(message)

            await self.app(scope, receive, either)

        gzip = GZipMiddleware(inner, minimum_size=GZIP_MIN_BYTES, compresslevel=GZIP_LEVEL)
        await gzip(scope, receive, send)


def install(app: Any) -> None:
    """Order matters: Starlette wraps the last-added middleware outermost."""
    app.add_middleware(Conditional)
    app.add_middleware(GZip)
    app.add_middleware(Timing)
