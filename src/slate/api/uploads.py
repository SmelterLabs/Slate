"""Request body caps, raw uploads and the response a stored file is served with.

`BodyLimit` caps every request body in the app (a declared `Content-Length` over the cap gets
413 before any byte is read; a body with no length, or one that lies, is counted as it arrives
and refused with 413 the moment it passes the cap): `MAX_REQUEST_BYTES` where a file may come,
which fits the largest upload Slate takes, a 25 MB file sent as base64 JSON; `MAX_JSON_BYTES`
elsewhere; `MAX_ANONYMOUS_BYTES` without a valid credential. It also bounds how long a body may
take to arrive (408) and how much of them is held in memory at once (503).

Reading a body under a size cap without trusting `Content-Length`: a chunked request carries
no length, and `await request.body()` would buffer the whole thing before the service's own
check saw it. Attachments, chat files and the two doc upload routes read their bodies through
`read_body`. A route that reads its body this way is `async`, so it must then run its
(synchronous) service write with `run_in_threadpool`: on the event loop, the write's wait for
the write lock would stop every other request. `file_response` serves every
stored file: an attachment, a chat file, a doc file.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate.api import auth
from slate.service import attachments
from slate.service.errors import Invalid
from slate.settings import settings

# A 25 MB file as base64 (the JSON upload routes), and the whole request with room to spare.
BASE64_MAX_CHARS = math.ceil(attachments.MAX_BYTES / 3) * 4
MAX_REQUEST_BYTES = 36 * 1024 * 1024
# Any other request is JSON with at most one long text, a page of a million characters.
MAX_JSON_BYTES = 8 * 1024 * 1024
_CARRIES_FILES = re.compile(
    r"/mcp(/stdio)?/?$|/api/v1/batch$|/api/v1/.+/(attachments|files|revisions)(/base64)?$"
)
# A request with no verified credential (bootstrap, accepting an invitation, an agent pairing
# exchange, or a stranger) carries a few small fields; its body is refused past this before
# anything parses it, so nobody without a valid token can make the server hold a large body.
MAX_ANONYMOUS_BYTES = 64 * 1024
# How long a body may take: without a byte, and as a whole (25 MB on a slow phone line fits).
IDLE_SECONDS = 30.0
BODY_SECONDS = 600.0
ANONYMOUS_BODY_SECONDS = 15.0
UPLOAD_WAIT_SECONDS = 20.0  # for room in memory among the other uploads
# Set in the scope of a request Slate makes to itself for one whose body is held already
# (`mcp_server.stdio_door`): counted twice, one large file would leave no room for itself.
COUNTED = "slate-body-counted"


def _over(limit: int) -> str:
    if limit < 1024 * 1024:
        return f"request body is larger than {limit // 1024} KB"
    return f"request body is larger than {limit // (1024 * 1024)} MB"


class BodyRefused(HTTPException):
    """The request body will not be read (any further): too large, too slow, or no room."""


class _Budget:
    """Request bytes held in memory at once, all requests together
    (`SLATE_UPLOAD_MAX_CONCURRENT_BYTES`), and about half of that by one account, so nobody's
    uploads keep everyone else's out. A body waits its turn a while before it is refused."""

    def __init__(self) -> None:
        self._held: Counter[str] = Counter()
        self._freed = asyncio.Event()

    def _fits(self, account_id: str, size: int, cap: int) -> bool:
        share = max(cap // 2, min(cap, MAX_REQUEST_BYTES))  # always room for one whole upload
        return self._held.total() + size <= cap and self._held[account_id] + size <= share

    async def take(self, account_id: str, size: int) -> None:
        cap = settings.upload_max_concurrent_bytes
        loop = asyncio.get_running_loop()
        deadline = loop.time() + UPLOAD_WAIT_SECONDS
        while cap and not self._fits(account_id, size, cap):
            freed = self._freed
            try:
                async with asyncio.timeout_at(deadline):
                    await freed.wait()
            except TimeoutError:
                raise BodyRefused(503, "too many uploads in progress; try again shortly") from None
        self._held[account_id] += size

    def give(self, account_id: str, size: int) -> None:
        self._held[account_id] -= size
        if self._held[account_id] <= 0:
            del self._held[account_id]
        self._freed.set()  # wake whoever waits now; the next to wait gets a new event
        self._freed = asyncio.Event()


budget = _Budget()


class _Body:
    """One request's body as it arrives: counted against its cap, its share of memory and the
    clock. `receive` raises `BodyRefused` out of wherever the app is reading it (FastAPI's JSON
    parsing, `read_body`, the MCP transport)."""

    def __init__(self, scope: Scope, receive: Receive) -> None:
        self._receive = receive
        self._headers = scope.get("headers") or []
        path = scope.get("path", "")
        self._most = (
            MAX_ANONYMOUS_BYTES
            if path.startswith("/oauth/")  # a few small fields, whoever sends them
            else MAX_REQUEST_BYTES
            if _CARRIES_FILES.match(path)
            else MAX_JSON_BYTES
        )
        self._counted = COUNTED in scope
        self._account_id: str | None = None
        self._limit = MAX_ANONYMOUS_BYTES
        self._seen = self._held = 0
        self._started: float | None = None
        self._done = False

    async def allow(self, size: int) -> None:
        """Refuse a body of `size` bytes, looking at who sends it only past the anonymous cap."""
        if size > self._limit and self._account_id is None:
            cred = auth.extract_credential(self._headers)
            if cred is not None:
                token, cookie = cred
                self._account_id = await run_in_threadpool(
                    auth.verify_credential, token, cookie=cookie
                )
            if self._account_id is not None:
                self._limit = self._most
        if size > self._limit:
            raise BodyRefused(413, _over(self._limit))

    async def receive(self) -> Message:
        if self._done:
            return await self._receive()  # waiting for the client to leave: a stream may, long
        loop = asyncio.get_running_loop()
        self._started = self._started or loop.time()
        whole = BODY_SECONDS if self._account_id else ANONYMOUS_BODY_SECONDS
        until = min(loop.time() + IDLE_SECONDS, self._started + whole)
        try:
            async with asyncio.timeout_at(until):
                message = await self._receive()
        except TimeoutError:
            raise BodyRefused(408, "the request body took too long to arrive") from None
        if message["type"] != "http.request":
            return message
        self._done = not message.get("more_body", False)
        self._seen += len(message.get("body", b""))
        await self.allow(self._seen)
        if self._account_id is not None and self._seen > MAX_ANONYMOUS_BYTES and not self._counted:
            await budget.take(self._account_id, self._seen - self._held)
            self._held = self._seen
        return message

    def release(self) -> None:
        if self._held:
            budget.give(self._account_id or "", self._held)


class BodyLimit:
    """Every request body in the app, read through `_Body`. A length declared over the cap is
    refused before any byte is read; a caller that swallowed a refusal still gets it here if
    nothing was sent yet."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = _Body(scope, receive)
        started = False

        async def watched(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            for name, value in scope.get("headers") or []:
                if name == b"content-length" and value.strip().isdigit():
                    await body.allow(int(value))
            await self.app(scope, body.receive, watched)
        except BodyRefused as exc:
            if started:
                raise
            await JSONResponse({"detail": exc.detail}, exc.status_code)(scope, receive, send)
        finally:
            body.release()


def install(app: FastAPI) -> None:
    app.add_middleware(BodyLimit)


def too_large(limit: int) -> str:
    return f"file is larger than {limit // (1024 * 1024)} MB"


async def read_body(request: Request, limit: int, message: str | None = None) -> bytes:
    """The request body, at most `limit` bytes. A declared length over the cap is refused before
    any byte is read; otherwise the stream is counted as it arrives and dropped the moment it
    passes the cap."""
    message = message or too_large(limit)
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            declared_len = int(declared)
            if declared_len < 0:
                raise Invalid("content-length cannot be negative")
            if declared_len > limit:
                raise Invalid(message)
        except ValueError:
            raise Invalid("content-length is not a number") from None
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > limit:
            raise Invalid(message)
        buf += chunk
    return bytes(buf)


# Uploaded HTML or SVG must never run scripts as this origin.
CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
# Types a browser renders as a page of its own (markup, scripts aside): always a download, so
# nobody's upload opens as a page under Slate's address.
_NEVER_INLINE = {
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "text/xml",
    "application/xml",
}


def file_response(filename: str, content_type: str, data: bytes, *, download: bool) -> Response:
    """A stored file's bytes: task attachments, chat files and doc files alike. Images, PDFs
    and text show inline unless `download`; HTML, SVG and XML always download; nothing is
    sniffed, cached or allowed to run a script."""
    kind = content_type.split(";")[0].strip().lower()
    inline = (
        not download
        and kind.startswith(("image/", "application/pdf", "text/"))
        and kind not in _NEVER_INLINE
        and not kind.endswith("+xml")
    )
    disposition = "inline" if inline else "attachment"
    # The type a browser acts on is never one it would run: text shows as plain text (an
    # uploaded `.js` cannot be loaded as a script from Slate's own address), and a download
    # is just bytes.
    if inline and kind.startswith("text/"):
        media = "text/plain; charset=utf-8"
    elif inline:
        media = content_type
    else:
        media = "application/octet-stream"
    return Response(
        content=data,
        media_type=media,
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Security-Policy": CSP,
        },
    )
