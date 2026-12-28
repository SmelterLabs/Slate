"""The HTTP connection itself, below the app: how `slate serve` treats a client that opens one
and sends nothing, and how open requests hear that the server is stopping. uvicorn waits for a
request's first line and headers for as long as the client likes, and no app code runs until
they are in, so this is the only place to stop it. On a stop it waits for every open request
before it tells the app, so a parked long-poll has to hear of it here."""

from __future__ import annotations

import asyncio

from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from slate.service.bus import bus

HEAD_SECONDS = 15.0  # from opening the connection, or a request's first byte, to its headers
# Connections open at once, live streams and long-polls included; past it a request gets 503.
MAX_CONNECTIONS = 2000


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
