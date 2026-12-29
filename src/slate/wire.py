"""The HTTP connection itself, below the app: how `slate serve` treats a client that opens one
and sends nothing, and how open requests hear that the server is stopping. uvicorn waits for a
request's first line and headers for as long as the client likes, and no app code runs until
they are in, so this is the only place to stop it. On a stop it waits for every open request
before it tells the app, so a parked long-poll has to hear of it here, and a download to a slow or
vanished client has to be cut off (`STOP_SECONDS`). On Windows it also keeps the server listening
when a client is gone before it was let in (`new_loop`)."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from slate.service.bus import bus

HEAD_SECONDS = 15.0  # from opening the connection, or a request's first byte, to its headers
# Connections open at once, live streams and long-polls included; past it a request gets 503.
MAX_CONNECTIONS = 2000
# How long a stopping server waits for the requests it has. The engines stop after that, and a
# container is killed at its `stop_grace_period` (20 s in both Compose files), so half of it.
STOP_SECONDS = 10


class Protocol(HttpToolsProtocol):
    _waiting: asyncio.TimerHandle | None = None

    def _wait_for_headers(self) -> None:
        self._headers_came()
        self._waiting = self.loop.call_later(HEAD_SECONDS, self.transport.close)

    def _headers_came(self) -> None:
        if self._waiting is not None:
            self._waiting.cancel()
            self._waiting = None

    def connection_made(self, transport: asyncio.Transport) -> None:
        super().connection_made(transport)
        self._wait_for_headers()

    def on_message_begin(self) -> None:
        super().on_message_begin()
        self._wait_for_headers()

    def on_headers_complete(self) -> None:
        self._headers_came()
        super().on_headers_complete()

    def shutdown(self) -> None:  # uvicorn calls it on every open connection when it stops
        bus.stop()
        super().shutdown()

    def connection_lost(self, exc: Exception | None) -> None:
        self._headers_came()
        super().connection_lost(exc)


if sys.platform == "win32":
    # The client reset its connection before it was accepted (ERROR_NETNAME_DELETED, WSAECONNRESET).
    _LEFT = (64, 10054)

    class _Proactor(asyncio.IocpProactor):
        """Accepts the next client when one has left already. asyncio's own takes that for a
        broken listener and closes it: the process runs on and refuses everyone."""

        def accept(self, listener):  # noqa: ANN001, ANN202 - as asyncio calls it
            async def first() -> tuple:
                while True:
                    try:
                        return await super(_Proactor, self).accept(listener)
                    except OSError as exc:
                        if exc.winerror not in _LEFT:
                            raise

            return self._loop.create_task(first())

    def _report(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        # asyncio also has a task of its own on each accept, which would log every such client.
        if getattr(context.get("exception"), "winerror", None) not in _LEFT:
            loop.default_exception_handler(context)

    def new_loop() -> asyncio.AbstractEventLoop:
        loop = asyncio.ProactorEventLoop(_Proactor())
        loop.set_exception_handler(_report)
        return loop
