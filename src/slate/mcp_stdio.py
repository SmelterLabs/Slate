"""`slate-mcp`: MCP over stdio, for clients that can only start a local command.

Each message goes to the server's `/mcp/stdio` (`slate.mcp_server.stdio_door`), which runs the
stdio bridge there and sends back the line to print. This process therefore needs no tool table:
it imports the standard library only, because a client starts one per session and waits for it.
`tests/test_mcp_stdio.py` fails when it loads more.

When the server cannot answer that way (it is down, older than this command, refuses the token,
or sits behind a proxy), or a sign-in page answers in its place, `Bridge.hand_over` loads the full
bridge (`mcp_server.serve_stdio`), which lists its tools without a server and makes the REST calls
itself. A tool call is never sent twice: one that failed on the way is answered with the error
instead. Only the JSON-RPC answer to the request that was sent is printed.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import socket
import sys
import threading
import time
import zlib
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any
from urllib.parse import quote, urlsplit
from urllib.request import getproxies

TIMEOUT = 30.0
# Until the server has answered once: a client waits for its first answer, and the full bridge
# can give it without a server.
FIRST_TIMEOUT = 3.0
LATE_SECONDS = 1.0  # with no first answer by then, the full bridge starts loading beside the wait
IDLE_SECONDS = 4.0  # below the 5 s after which the server closes an unused connection
CONNECTION_CLOSED = -32000


def tools_from_args(argv: list[str]) -> str | None:
    """``--tools`` from argv, or None when the flag is absent. Unknown args are ignored."""
    parser = argparse.ArgumentParser(prog="slate-mcp", add_help=False)
    parser.add_argument("--tools", default=None)
    args, _rest = parser.parse_known_args(argv)
    return args.tools


class Door:
    """POSTs to the server's `/mcp/stdio`, over connections kept open between messages."""

    def __init__(self, url: str, token: str, tools: str) -> None:
        parts = urlsplit(url)
        proxies = getproxies()
        self.usable = (
            parts.scheme in ("http", "https")
            and parts.hostname is not None
            and not (parts.scheme in proxies or "all" in proxies)
        )
        self.host = parts.hostname or ""
        self.port = parts.port or (443 if parts.scheme == "https" else 80)
        self.path = f"{parts.path.rstrip('/')}/mcp/stdio?tools={quote(tools)}"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept-Encoding": "gzip",
        }
        self.tls = _tls() if self.usable and parts.scheme == "https" else None
        self._idle: list[tuple[HTTPConnection, float]] = []

    def post(self, body: bytes, timeout: float) -> tuple[int, bytes]:
        conn = self._kept() or self._connect(timeout)
        try:
            conn.sock.settimeout(timeout)
            conn.request("POST", self.path, body, self.headers)
            resp = conn.getresponse()
            data = resp.read()
        except BaseException:
            conn.close()
            raise
        if conn.sock is not None:  # http.client closes it when the server asked for that
            self._idle.append((conn, time.monotonic()))
        if resp.headers.get("Content-Encoding") == "gzip":
            data = zlib.decompress(data, wbits=31)
        return resp.status, data

    def _kept(self) -> HTTPConnection | None:
        while True:
            try:
                conn, since = self._idle.pop()
            except IndexError:  # several requests take from it at once
                return None
            # Readable with nothing asked: the server has closed it.
            if (
                time.monotonic() - since < IDLE_SECONDS
                and not select.select([conn.sock], [], [], 0)[0]
            ):
                return conn
            conn.close()

    def _connect(self, timeout: float) -> HTTPConnection:
        found = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        # IPv4 first: Windows takes 2 s to refuse `localhost` on ::1 when Slate listens on
        # 127.0.0.1 only.
        found.sort(key=lambda info: info[0] != socket.AF_INET)
        failure = OSError(f"no address for {self.host}")
        for family, kind, proto, _name, address in found:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(address)
                if self.tls is not None:
                    sock = self.tls.wrap_socket(sock, server_hostname=self.host)
            except OSError as exc:
                sock.close()
                failure = exc
                continue
            conn = (
                HTTPConnection(self.host, self.port)
                if self.tls is None
                # The rule is about Python before 3.4.3; `_tls` checks certificate and host name.
                else HTTPSConnection(  # nosemgrep: python.lang.security.audit.httpsconnection-detected.httpsconnection-detected  # noqa: E501
                    self.host, self.port, context=self.tls
                )
            )
            conn.sock = sock
            return conn
        raise failure


def _tls() -> Any:
    """The certificates httpx trusts, so the full bridge and this one accept the same servers."""
    import ssl

    import certifi

    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
    if os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context(capath=os.environ["SSL_CERT_DIR"])
    return ssl.create_default_context(cafile=certifi.where())


class Bridge:
    """One client's connection: lines in on stdin, answers out on stdout."""

    def __init__(self, url: str, token: str, tools: str) -> None:
        self.url, self.token, self.tools = url, token, tools
        self.door = Door(url, token, tools)
        self.met = False  # the server has answered once
        self.hello = b""  # the client's `initialize`, sent again with each later message
        self.waiting: list[str] = []  # ids of the requests not answered yet
        self._out = threading.Lock()
        self._full: Any = None  # the full bridge's stdin, once it has taken over
        self._full_thread: threading.Thread | None = None
        self._handing = threading.Lock()

    def run(self) -> None:
        for line in sys.stdin.buffer:
            text = line.decode("utf-8", "replace").strip()
            if self._full is not None:
                self._pass_on(text)
            else:
                self.take(text)
        # Held to the end: a hand-over under way finishes first, and none starts after this.
        with self._handing:
            if self._full_thread is not None:
                self._full.close()
                self._full_thread.join()
            with self._out:
                for ident in self.waiting:
                    error = {"code": CONNECTION_CLOSED, "message": "Connection closed"}
                    _print(json.dumps({"jsonrpc": "2.0", "id": json.loads(ident), "error": error}))
                # A request still under way must not hold the process open: the client is gone.
                os._exit(0)

    def take(self, text: str) -> None:
        """One line from the client. One that is not a request gets no answer."""
        try:
            message = json.loads(text)
        except (ValueError, RecursionError):
            return
        if not isinstance(message, dict) or "method" not in message:
            return
        if message["method"] == "notifications/cancelled":
            self._settle(_object(message.get("params")).get("requestId"))
        if message.get("id") is None:
            return
        self.waiting.append(json.dumps(message["id"]))
        if message["method"] == "initialize" or not self.met:
            self.forward(text, message)  # in order: nothing overtakes the opening
        else:
            threading.Thread(target=self.forward, args=(text, message), daemon=True).start()

    def forward(self, text: str, message: dict[str, Any]) -> None:
        opening, call = message["method"] == "initialize", message["method"] == "tools/call"
        line = text.encode()
        if not self.door.usable:
            return self.hand_over(text, message)
        late = threading.Timer(LATE_SECONDS, _full_bridge)
        late.daemon = True
        if not self.met:
            late.start()
        try:
            status, body = self.door.post(
                line if opening or not self.hello else self.hello + b"\n" + line,
                TIMEOUT if self.met or call else FIRST_TIMEOUT,
            )
        except (OSError, HTTPException, ValueError, zlib.error) as exc:
            status, body = 0, f"could not reach Slate at {self.url}: {exc}".encode()
        late.cancel()
        if status == 200 and _is_answer(body, message["id"]):
            if opening:
                self.hello = line
            self.met = True
            self.answer(message, body.decode())
        elif status == 204 and not _is_request(message):  # no answer, as for a line not JSON
            self._settle(message["id"])
        elif not call or status in (404, 405):  # 404, 405: the server has no such door
            self.hand_over(text, message)
        else:
            if 0 < status < 400:
                status, body = 0, not_from_slate(self.url, status).encode()
            self.answer(message, json.dumps(_failed(message, status, body)))

    def answer(self, message: dict[str, Any], text: str) -> None:
        with self._out:
            if self._settle(message["id"]):
                _print(text)

    def _settle(self, ident: Any) -> bool:
        """Whether the request was still waiting: the client may have cancelled it."""
        try:
            self.waiting.remove(json.dumps(ident))
        except ValueError:
            return False
        return True

    # --- the full bridge ----------------------------------------------------------------------

    def hand_over(self, text: str, message: dict[str, Any]) -> None:
        """Give this request, and every line after it, to the full bridge in this process."""
        with self._handing:
            if self._full is None:
                replay = bool(self.hello) and message["method"] != "initialize"
                self._start_full(skip_first=replay)
                if replay:
                    self._write_full(self.hello.decode())
            if self._settle(message["id"]):
                self._write_full(text)

    def _pass_on(self, text: str) -> None:
        with self._handing:
            self._write_full(text)

    def _write_full(self, text: str) -> None:
        self._full.write(text + "\n")
        self._full.flush()

    def _start_full(self, *, skip_first: bool) -> None:
        import anyio

        mcp_server = _full_bridge()
        names = mcp_server.advertised_tools(self.tools)
        read_fd, write_fd = os.pipe()
        self._full = os.fdopen(write_fd, "w", encoding="utf-8", newline="\n")
        self._full_thread = threading.Thread(
            target=anyio.run,
            args=(
                mcp_server.serve_stdio,
                self.url,
                self.token,
                names,
                os.fdopen(read_fd, encoding="utf-8"),
                _Printer(self._out, skip_first),
            ),
            daemon=True,
        )
        self._full_thread.start()


def _full_bridge() -> Any:
    from slate import mcp_server

    return mcp_server


class _Printer:
    """The full bridge's stdout. Its first line answers the `initialize` that was sent again."""

    def __init__(self, lock: threading.Lock, skip_first: bool) -> None:
        self._lock, self._skip = lock, skip_first

    def write(self, text: str) -> None:
        if self._skip:
            self._skip = False
            return
        with self._lock:
            _print(text)

    def flush(self) -> None:
        pass


def _print(line: str) -> None:
    sys.stdout.buffer.write(line.strip().encode() + b"\n")
    sys.stdout.buffer.flush()


def _object(value: Any) -> dict[str, Any]:
    """A client's `params` or `_meta`, which may be missing or not an object."""
    return value if isinstance(value, dict) else {}


def _is_request(message: dict[str, Any]) -> bool:
    """Whether the server takes this for a request, and so owes it an answer."""
    return (
        message.get("jsonrpc") == "2.0"
        and type(message["id"]) in (int, str)
        and isinstance(message["method"], str)
        and isinstance(message.get("params"), dict | None)
    )


def _is_answer(body: bytes, ident: Any) -> bool:
    """Whether a 200 is Slate's answer to request `ident`: a sign-in page is a 200 as well, and
    only JSON-RPC may reach stdout."""
    try:
        answer = _object(json.loads(body.decode()))
    except (ValueError, RecursionError):
        return False
    return (
        answer.get("jsonrpc") == "2.0"
        and answer.get("id") == ident
        and ("result" in answer or "error" in answer)
    )


def not_from_slate(url: str, status: int) -> str:
    """What a call says when something on the way answered it in Slate's place."""
    return (
        f"the reply from {url} (HTTP {status}) did not come from Slate: a proxy or a network's "
        "sign-in page probably answered instead. Open that address in a browser on this "
        "computer to see what answers. The call may have gone through, so check before "
        "sending it again."
    )


def _failed(message: dict[str, Any], status: int, body: bytes) -> dict[str, Any]:
    """The tool result for a call that did not get through, worded as the full bridge does."""
    text = body.decode("utf-8", "replace")
    if status:
        try:
            detail = json.loads(text).get("detail")
        except (ValueError, AttributeError):
            detail = None
        text = str(detail) if detail else f"Slate answered HTTP {status}"
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": True}
    meta = _object(_object(message.get("params")).get("_meta"))
    if "io.modelcontextprotocol/protocolVersion" in meta:
        result["resultType"] = "complete"  # required since the 2026-07-28 protocol
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def main() -> None:
    """`slate-mcp`: MCP over stdio for the Slate at SLATE_URL, as SLATE_TOKEN's account."""
    tools = tools_from_args(sys.argv[1:])
    if tools is None:
        tools = os.environ.get("SLATE_MCP_TOOLS", "")
    url = os.environ.get("SLATE_URL", "").strip()
    token = os.environ.get("SLATE_TOKEN", "").strip()
    missing = [n for n, v in (("SLATE_URL", url), ("SLATE_TOKEN", token)) if not v]
    if missing:
        raise SystemExit(
            f"slate-mcp: set {' and '.join(missing)} (e.g. "
            "SLATE_URL=https://slate.example.com and a token from an admin)"
        )
    try:
        Bridge(url, token, tools).run()
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(0)
