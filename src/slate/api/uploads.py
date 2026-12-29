"""Request body caps, raw uploads and the response a stored file is served with.

`BodyLimit` caps every request body in the app (a declared `Content-Length` over the cap gets
413 before any byte is read; a body with no length, or one that lies, is counted as it arrives
and refused with 413 the moment it passes the cap): `MAX_REQUEST_BYTES` where a file may come,
which fits the largest upload Slate takes, a 25 MB file sent as base64 JSON; `MAX_JSON_BYTES`
elsewhere; `MAX_ANONYMOUS_BYTES` without a valid credential. It also bounds how long a body may
take to arrive (408) and how much of them is held in memory at once (503): a body takes room for
its declared length before its first byte is read, and for whatever arrives beyond that as it comes.
One that goes quiet gives back the room it has not used, so a client that vanished keeps nobody out.

Reading a body under a size cap without trusting `Content-Length`: a chunked request carries
no length, and `await request.body()` would buffer the whole thing before the service's own
check saw it. Attachments, chat files and the two doc upload routes read their bodies through
`read_body`. A route that reads its body this way is `async`, so it must then run its
(synchronous) service write with `run_in_threadpool`: on the event loop, the write's wait for
the write lock would stop every other request.

`file_response` serves every stored file: an attachment, a chat file, a doc file. A large one is
read and sent a piece at a time, so a slow client costs a piece of memory, not a file.
"""

from __future__ import annotations

import asyncio
import itertools
import math
import re
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from slate import db
from slate.api import auth
from slate.models import Attachment, DocFile, MessageFile
from slate.service import attachments, doc_files
from slate.service.errors import Invalid, NotFound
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
# After this long without a byte a body keeps room only for what came: well before the next
# upload stops waiting for it, and before the body is given up, as its client may only be slow.
QUIET_SECONDS = 5.0
# Up to this a body, or a piece of one with no declared length, does not queue for that room.
SMALL_BYTES = 1024 * 1024
SMALL_ROOM = 8 * 1024 * 1024  # and this much of it is not for larger ones
# Set in the scope of a request Slate makes to itself for one whose body is held already
# (`mcp_server.stdio_door`): counted twice, one large file would leave no room for itself.
COUNTED = "slate-body-counted"


def _over(limit: int) -> str:
    if limit < 1024 * 1024:
        return f"request body is larger than {limit // 1024} KB"
    return f"request body is larger than {limit // (1024 * 1024)} MB"


class BodyRefused(HTTPException):
    """The request body will not be read (any further): too large, too slow, or no room."""


@dataclass(eq=False)
class _Waiting:
    account_id: str
    size: int
    look: asyncio.Event = field(default_factory=asyncio.Event)  # the room or the line changed


class _Budget:
    """Request bytes held in memory at once, all requests together
    (`SLATE_UPLOAD_MAX_CONCURRENT_BYTES`), and about half of that by one account, so nobody's
    uploads keep everyone else's out. A body waits its turn a while before it is refused.

    Large ones go in the order they came, or a stream of smaller ones would keep the largest
    out. A small one goes as soon as it fits, and `SMALL_ROOM` is kept for them: a page save
    does not wait for a video, and a body read piece by piece, which others may be waiting for,
    can finish."""

    def __init__(self) -> None:
        self._held: Counter[str] = Counter()
        self._line: list[_Waiting] = []

    def _may_go(self, me: _Waiting, cap: int) -> bool:
        whole = min(cap, MAX_REQUEST_BYTES)  # always room for one whole upload
        share = max(cap // 2, whole)
        held, total = self._held[me.account_id] + me.size, self._held.total() + me.size
        if me.size <= SMALL_BYTES:
            return held <= share + SMALL_ROOM and total <= cap
        if held > share or total > max(cap - SMALL_ROOM, whole):
            return False
        # One that waits for its own account's share is in nobody else's way.
        return not any(
            body.account_id == me.account_id or self._held[body.account_id] + body.size <= share
            for body in itertools.takewhile(lambda body: body is not me, self._line)
        )

    async def take(self, account_id: str, size: int) -> None:
        cap = settings.upload_max_concurrent_bytes
        me = _Waiting(account_id, size)
        self._line.append(me)
        try:
            async with asyncio.timeout(UPLOAD_WAIT_SECONDS):
                while cap and not self._may_go(me, cap):
                    me.look.clear()
                    await me.look.wait()
            self._held[account_id] += size
        except TimeoutError:
            raise BodyRefused(503, "too many uploads in progress; try again shortly") from None
        finally:
            self._line.remove(me)
            self._wake()  # whoever stood behind this one

    def take_now(self, account_id: str, size: int) -> bool:
        """Take room if there is some, behind everyone who waits for it."""
        cap = settings.upload_max_concurrent_bytes
        if cap and not self._may_go(_Waiting(account_id, size), cap):
            return False
        self._held[account_id] += size
        return True

    def give(self, account_id: str, size: int) -> None:
        self._held[account_id] -= size
        if self._held[account_id] <= 0:
            del self._held[account_id]
        self._wake()

    def _wake(self) -> None:
        for body in self._line:
            body.look.set()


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
        self.declared = 0
        self._seen = self._held = 0
        self._started: float | None = None
        self._done = False
        self._gave_back = False  # room for the part that has not come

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

    async def _hold(self, size: int) -> None:
        """Take room for `size` bytes of this body in all, less what it has already."""
        if self._account_id is None or self._counted or size <= MAX_ANONYMOUS_BYTES:
            return
        if size > self._held:
            await budget.take(self._account_id, size - self._held)
            self._held = size

    def _went_quiet(self) -> None:
        if self._held > self._seen:
            budget.give(self._account_id or "", self._held - self._seen)
            self._held = self._seen
            self._gave_back = True

    async def receive(self) -> Message:
        if self._done:
            return await self._receive()  # waiting for the client to leave: a stream may, long
        if self._gave_back:
            # Heard from again: room for all the rest if nobody took it, else a piece at a time.
            rest = max(self.declared - self._held, 0)
            if budget.take_now(self._account_id or "", rest):
                self._held += rest
                self._gave_back = False
        else:
            # The whole of it before the first byte: uploads that each held a part would wait for
            # one another. Not sooner, so a request refused without its body waits for nothing.
            await self._hold(self.declared)
        loop = asyncio.get_running_loop()
        self._started = self._started or loop.time()
        whole = BODY_SECONDS if self._account_id else ANONYMOUS_BODY_SECONDS
        until = min(loop.time() + IDLE_SECONDS, self._started + whole)
        quiet = loop.call_later(QUIET_SECONDS, self._went_quiet)
        try:
            async with asyncio.timeout_at(until):
                message = await self._receive()
        except TimeoutError:
            raise BodyRefused(408, "the request body took too long to arrive") from None
        finally:
            quiet.cancel()
        if message["type"] != "http.request":
            return message
        self._done = not message.get("more_body", False)
        self._seen += len(message.get("body", b""))
        await self.allow(self._seen)
        await self._hold(self._seen)  # no length declared, more came than it said, or gave back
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
                    body.declared = int(value)
                    await body.allow(body.declared)
            await self.app(scope, body.receive, watched)
        except BodyRefused as exc:
            if started:
                raise
            await JSONResponse({"detail": exc.detail}, exc.status_code)(scope, receive, send)
        except ClientDisconnect:
            pass  # the client left before its body was in: nobody to answer, nothing went wrong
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


# How much of a file is read and held at a time. SQLite finds a place in a blob by walking to it
# from the start, so smaller pieces cost more CPU: 1 MB is a fair trade at 25 MB.
PIECE_BYTES = 1024 * 1024
_RANGE = re.compile(r"\s*bytes\s*=\s*([0-9]{0,18})\s*-\s*([0-9]{0,18})\s*", re.IGNORECASE)


def _part(request: Request, size: int) -> tuple[int, int] | None:
    """The one `Range` asked for as (start, end), end not included; None for the whole file.
    Several ranges, or one that makes no sense, get the whole file, as HTTP allows; so does
    `If-Range`, because no answer carries a tag it could name. 416 for one past the end."""
    asked = _RANGE.fullmatch(request.headers.get("range", ""))
    if asked is None or "if-range" in request.headers:
        return None
    first, last = asked.groups()
    if not (first or last) or (first and last and int(last) < int(first)):
        return None
    start = int(first) if first else max(size - int(last), 0)
    if start >= size:
        raise HTTPException(
            416, f"the file has {size} bytes", headers={"Content-Range": f"bytes */{size}"}
        )
    return start, min(int(last) + 1, size) if first and last else size


def file_response(
    request: Request,
    session: Session,
    file: Attachment | MessageFile | DocFile,
    data: InstrumentedAttribute[bytes],
    *,
    download: bool,
) -> Response:
    """A stored file's bytes: task attachments, chat files and doc files alike. `data` is the
    column that holds them, under the file's id. Whether the caller may read `file` is the
    route's to check first. Images, PDFs and text show inline unless `download`; HTML, SVG and
    XML always download; nothing is sniffed, cached or allowed to run a script.

    The bytes are read after `session` gives its connection back, a piece at a time, each in a
    read of its own: a slow client holds no connection and no snapshot. A file deleted before
    its last piece is sent ends the connection, so what arrived never passes for the whole."""
    kind = file.content_type.split(";")[0].strip().lower()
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
        media = file.content_type
    else:
        media = "application/octet-stream"
    # Text shrinks; a picture, a PDF or an Office file is compressed already (slate.fastlane).
    text = doc_files.text_kind(file.filename, file.content_type) in ("text", "table")
    request.state.send_as_is = not text

    key = file.id
    owner = data.class_.__table__.primary_key.columns[0]
    size = session.scalar(select(func.length(data)).where(owner == key))
    db.release(session)
    if size is None:
        raise NotFound(f"file {key} has no stored content")
    part = _part(request, size)
    start, end = part or (0, size)
    headers = {
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(file.filename)}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
        "Content-Security-Policy": CSP,
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start),
    }
    if part:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
    status = 206 if part else 200
    if end - start <= PIECE_BYTES:
        return Response(db.read_blob(data, key, start, end - start), status, headers, media)

    async def pieces() -> AsyncIterator[bytes]:
        for at in range(start, end, PIECE_BYTES):
            yield await run_in_threadpool(db.read_blob, data, key, at, min(PIECE_BYTES, end - at))

    return StreamingResponse(pieces(), status, headers, media)
