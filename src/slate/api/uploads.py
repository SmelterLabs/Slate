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

import math
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate import db
from slate.service import accounts, attachments
from slate.service.errors import Invalid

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


def _extract_credential(headers: list[tuple[bytes, bytes]]) -> tuple[str, bool] | None:
    """Return `(token, cookie_auth)` when headers carry a syntactically valid credential."""
    authorization = ""
    cookies: list[str] = []
    for name, value in headers:
        if name == b"authorization" and not authorization:
            authorization = value.decode("latin-1").strip()
        elif name == b"cookie":
            cookies.append(value.decode("latin-1"))
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer":
            return None
        token = token.strip()
        cookie_auth = False
    else:
        if not cookies:
            return None
        token = cookie_parser("; ".join(cookies)).get("slate_session", "").strip()
        cookie_auth = True
    if not accounts.TOKEN_RE.match(token):
        return None
    return token, cookie_auth


def _verify_credential(token: str, *, cookie: bool) -> bool:
    with db.SessionLocal() as session:
        return accounts.authenticate(session, token, cookie=cookie, touch=False) is not None


async def _authenticated(headers: list[tuple[bytes, bytes]]) -> bool:
    cred = _extract_credential(headers)
    if cred is None:
        return False
    token, cookie_auth = cred
    return await run_in_threadpool(_verify_credential, token, cookie=cookie_auth)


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
        limit = min(MAX_ANONYMOUS_BYTES, MAX_REQUEST_BYTES)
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


async def read_body(request: Request, limit: int, message: str | None = None) -> bytes:
    """The request body, at most `limit` bytes. A declared length over the cap is refused
    before any byte is read; otherwise the stream is counted as it arrives and dropped the
    moment it passes the cap, with the same 422 the service gives an oversized file."""
    message = message or too_large(limit)
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                raise Invalid(message)
        except ValueError:
            raise Invalid("content-length is not a number") from None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise Invalid(message)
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
