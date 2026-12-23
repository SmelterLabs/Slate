"""The HTTP connection itself, below the app: how `slate serve` treats a client that opens one
and sends nothing. uvicorn waits for a request's first line and headers for as long as the
client likes, and no app code runs until they are in, so this is the only place to stop it."""

from __future__ import annotations

import asyncio

from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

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

    def connection_lost(self, exc: Exception | None) -> None:
        self._headers_came()
        super().connection_lost(exc)
