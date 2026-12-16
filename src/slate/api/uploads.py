"""Request body caps, raw uploads and the response a stored file is served with.

`BodyLimit` caps every request body in the app at `MAX_REQUEST_BYTES` (a declared
`Content-Length` over it gets 413 before any byte is read; a body with no length, or one
that lies, is counted as it arrives and refused with 413 the moment it passes the cap). The
cap fits the largest upload Slate takes, a 25 MB file sent as base64 JSON.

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
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate.api import auth
from slate.service import attachments
from slate.service.errors import Invalid, Unavailable
from slate.settings import settings

# A 25 MB file as base64 (the JSON upload routes), and the whole request with room to spare.
BASE64_MAX_CHARS = math.ceil(attachments.MAX_BYTES / 3) * 4
MAX_REQUEST_BYTES = 36 * 1024 * 1024
# A request with no verified credential (bootstrap, accepting an invitation, an agent pairing
# exchange, or a stranger) carries a few small fields; its body is refused past this before
# anything parses it, so nobody without a valid token can make the server hold a large body.
MAX_ANONYMOUS_BYTES = 64 * 1024


def _over(limit: int) -> str:
    if limit < 1024 * 1024:
        return f"request body is larger than {limit // 1024} KB"
    return f"request body is larger than {limit // (1024 * 1024)} MB"


async def _authenticated(headers: list[tuple[bytes, bytes]]) -> bool:
    cred = auth.extract_credential(headers)
    if cred is None:
        return False
    token, cookie_auth = cred
    return await run_in_threadpool(auth.verify_credential, token, cookie=cookie_auth)


class BodyTooLarge(HTTPException):
    def __init__(self, limit: int) -> None:
        super().__init__(status_code=413, detail=_over(limit))


class BodyLimit:
    """Refuse a request body over `MAX_REQUEST_BYTES` with 413, declared or streamed.

    Unauthenticated requests are capped at `MAX_ANONYMOUS_BYTES`; credentials are verified
    lazily only once a declared or streamed body exceeds that cap. A streamed body raises
    `BodyTooLarge` out of `receive`, wherever the app is reading it (FastAPI's JSON parsing,
    `read_body`, the MCP transport); FastAPI renders it as 413, and a caller that swallowed
    it still gets the 413 here if nothing was sent yet."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers") or []
        limit = MAX_ANONYMOUS_BYTES
        checked = False

        async def lift_if_authenticated() -> None:
            nonlocal limit, checked
            if checked:
                return
            checked = True
            if await _authenticated(headers):
                limit = MAX_REQUEST_BYTES

        for name, value in headers:
            if name == b"content-length":
                stripped = value.strip()
                if stripped.isdigit():
                    declared = int(stripped)
                    if declared > limit:
                        await lift_if_authenticated()
                        if declared > limit:
                            await JSONResponse({"detail": _over(limit)}, 413)(scope, receive, send)
                            return
        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    await lift_if_authenticated()
                    if seen > limit:
                        raise BodyTooLarge(limit)
            return message

        async def watched(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except BodyTooLarge:
            if started:
                raise
            await JSONResponse({"detail": _over(limit)}, 413)(scope, receive, send)


def install(app: FastAPI) -> None:
    app.add_middleware(BodyLimit)


def too_large(limit: int) -> str:
    return f"file is larger than {limit // (1024 * 1024)} MB"


UPLOAD_BUDGET_WAIT_SECONDS = 5.0


class _UploadMemoryBudget:
    """Process-wide in-flight upload byte budget across concurrent `read_body()` calls."""

    def __init__(self) -> None:
        self._used = 0
        self._cond: asyncio.Condition | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _condition(self) -> asyncio.Condition:
        loop = asyncio.get_running_loop()
        if self._cond is None or self._loop is not loop:
            self._cond = asyncio.Condition()
            self._loop = loop
            self._used = 0
        return self._cond

    async def reserve(self, nbytes: int) -> int:
        cap = settings.upload_max_concurrent_bytes
        if not cap or nbytes <= 0:
            return 0
        if nbytes > cap:
            raise Unavailable("upload exceeds concurrent upload memory budget; try again shortly")
        cond = self._condition()
        deadline = asyncio.get_running_loop().time() + UPLOAD_BUDGET_WAIT_SECONDS
        async with cond:
            while self._used + nbytes > cap:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise Unavailable("too many uploads in progress; try again shortly")
                try:
                    await asyncio.wait_for(cond.wait(), timeout=remaining)
                except TimeoutError:
                    raise Unavailable("too many uploads in progress; try again shortly") from None
            self._used += nbytes
        return nbytes

    async def release(self, nbytes: int) -> None:
        if nbytes <= 0:
            return
        cond = self._condition()
        async with cond:
            self._used = max(0, self._used - nbytes)
            cond.notify_all()


_upload_budget = _UploadMemoryBudget()


async def read_body(request: Request, limit: int, message: str | None = None) -> bytes:
    """The request body, at most `limit` bytes, bounded by the process-wide concurrent upload
    memory budget (`SLATE_UPLOAD_MAX_CONCURRENT_BYTES`). A declared length over the cap is
    refused before any byte is read; otherwise the stream is counted and budgeted as it arrives
    and dropped the moment it passes the cap."""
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
    reserved = 0
    try:
        async for chunk in request.stream():
            if len(buf) + len(chunk) > limit:
                raise Invalid(message)
            reserved += await _upload_budget.reserve(len(chunk))
            buf += chunk
        return bytes(buf)
    finally:
        await _upload_budget.release(reserved)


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
