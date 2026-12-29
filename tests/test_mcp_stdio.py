"""`slate-mcp` as a client runs it: a process of its own, spoken to over stdin and stdout, against
a real server. What it answers is compared with the full bridge (`mcp_server.serve_stdio`), which
makes the REST calls itself."""

from __future__ import annotations

import json
import os
import queue
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from slate import db as slate_db
from slate import mcp_stdio, mcp_tools
from slate.api import uploads
from slate.app import create_app
from slate.db import Base, make_engine
from slate.models import Event
from slate.service import accounts
from slate.settings import settings

FULL_BRIDGE = """
import asyncio, os, sys
from slate import mcp_server
names = mcp_server.advertised_tools(os.environ.get("SLATE_MCP_TOOLS", ""))
url, token = os.environ["SLATE_URL"], os.environ["SLATE_TOKEN"]
sys.stdin.reconfigure(encoding="utf-8"), sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(mcp_server.serve_stdio(url, token, names, sys.stdin, sys.stdout))
"""
SMALL_BRIDGE = "from slate.mcp_stdio import main; main()"
# The same with all the time in the world for the first answer. By default a server that takes over
# a second, as a busy test machine can, makes it load the full bridge: right, but not the subject.
PATIENT_BRIDGE = """
from slate import mcp_stdio
mcp_stdio.LATE_SECONDS = mcp_stdio.FIRST_TIMEOUT = 60
mcp_stdio.main()
"""
# None of these may load before an agent sees its tools: they are the seconds and the memory.
HEAVY = {"fastapi", "starlette", "sqlalchemy", "pydantic", "mcp", "httpx", "anyio", "asyncio"}


class Live:
    def __init__(self, url: str, token: str, session: sessionmaker) -> None:
        self.url, self.token, self.session = url, token, session


@pytest.fixture
def live(tmp_path, monkeypatch) -> Iterator[Live]:
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'live.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(slate_db, "SessionLocal", session)
    with session() as s:
        _, _, token = accounts.bootstrap(s, handle="alex", display_name="Alex")
    server = uvicorn.Server(
        uvicorn.Config(create_app(), port=0, log_config=None, timeout_graceful_shutdown=1)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield Live(f"http://127.0.0.1:{port}", token, session)
    server.should_exit = True
    thread.join(timeout=10)
    engine.dispose()


class Stdio:
    """A bridge process. `ask` sends a request and returns its answer."""

    def __init__(self, url: str, token: str, *args: str, code: str = SMALL_BRIDGE, **env) -> None:
        clean = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        self.process = subprocess.Popen(
            [sys.executable, "-X", "importtime", "-c", code, *args],
            env={**clean, "SLATE_URL": url, "SLATE_TOKEN": token, **env},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.errors: list[str] = []
        self.readers = [
            threading.Thread(target=self._read_answers, daemon=True),
            threading.Thread(target=self._read_errors, daemon=True),
        ]
        for reader in self.readers:
            reader.start()

    def _read_answers(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line)

    def _read_errors(self) -> None:
        for line in self.process.stderr:
            self.errors.append(line.decode("utf-8", "replace"))

    def __enter__(self) -> Stdio:
        return self

    def __exit__(self, *_exc) -> None:
        self.process.kill()
        self.process.wait(10)
        for reader in self.readers:
            reader.join(10)

    def send(self, line: str | dict) -> None:
        text = line if isinstance(line, str) else json.dumps(line)
        self.process.stdin.write(text.encode() + b"\n")
        self.process.stdin.flush()

    def read(self, timeout: float = 60) -> dict:
        return json.loads(self.lines.get(timeout=timeout))

    def ask(self, method: str, params: dict | None = None, ident: object = 1) -> dict:
        body = {"jsonrpc": "2.0", "id": ident, "method": method}
        self.send(body if params is None else {**body, "params": params})
        return self.read()

    def initialize(self, version: str = "2025-06-18") -> dict:
        info = {"name": "test", "version": "1"}
        params = {"protocolVersion": version, "capabilities": {}, "clientInfo": info}
        answer = self.ask("initialize", params, 0)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return answer

    def call(self, tool: str, action: str | None = None, ident: object = 1, **params) -> dict:
        arguments = {"params": params, **({"action": action} if action else {})}
        return self.ask("tools/call", {"name": tool, "arguments": arguments}, ident)

    def loaded(self) -> set[str]:
        """The top-level packages it had imported when it ended."""
        self.process.stdin.close()
        self.process.wait(20)
        for reader in self.readers:
            reader.join(10)
        names = (e.rsplit("|", 1)[1].strip() for e in self.errors if e.startswith("import time:"))
        return {name.split(".")[0] for name in names}


def result(answer: dict) -> object:
    assert not answer["result"].get("isError"), answer
    return json.loads(answer["result"]["content"][0]["text"])


def failure(answer: dict) -> str:
    assert answer["result"]["isError"] is True, answer
    return answer["result"]["content"][0]["text"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def seed_list(bridge: Stdio) -> dict:
    section = result(bridge.call("slate_section", "create", name="Home", audience="personal"))
    return result(bridge.call("slate_list", "create", section_id=section["id"], name="Todo"))


def test_a_session_loads_no_server_code_and_writes_as_api(live):
    with Stdio(live.url, live.token, "--tools", "all", code=PATIENT_BRIDGE) as bridge:
        assert bridge.initialize()["result"]["serverInfo"]["name"] == "slate"
        listed = bridge.ask("tools/list")["result"]["tools"]
        assert [tool["name"] for tool in listed] == list(mcp_tools.TOOLS)
        todo = seed_list(bridge)
        arguments = {
            "action": "create",
            "params": {"list_id": todo["id"], "title": "Zażółć 🌱"},
            "session_ref": "run-42",
        }
        item = result(bridge.ask("tools/call", {"name": "slate_item", "arguments": arguments}))
        assert item["title"] == "Zażółć 🌱"
        assert not bridge.loaded() & HEAVY
        assert bridge.process.returncode == 0
    with live.session() as s:
        event = s.scalars(select(Event).where(Event.item_id == item["id"])).first()
        assert (event.source, event.session_ref) == ("api", "run-42")


MODERN = {
    "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
    }
}


def conversation(bridge: Stdio, item_id: str) -> list[dict]:
    """Requests that change nothing, good and bad, and what each was answered."""
    call = "tools/call"
    out = [bridge.ask("tools/list", {}, "before-hello"), bridge.ask("ping", None, "early")]
    out.append(bridge.initialize("2025-11-25"))
    # None of these is a request: no answer, and the next line is read as usual.
    for line in ("not json", "[]", '{"jsonrpc":"2.0","id":1.5,"method":"ping"}', '{"id":9}'):
        bridge.send(line)
    for ident, (method, params) in enumerate(
        [
            ("ping", None),
            ("tools/list", {}),
            ("resources/list", {}),
            ("resources/templates/list", {}),
            ("resources/read", {"uri": f"slate://item/{item_id}"}),
            ("resources/read", {"uri": "slate://nothing"}),
            ("prompts/list", {}),
            ("made/up", {}),
            (call, {}),
            (call, {"name": "slate_list", "arguments": {"action": "list"}}),
            (call, {"name": "slate_item", "arguments": {"action": "nope"}}),
            (call, {"name": "slate_item", "arguments": {"action": "get", "params": {"x": 1}}}),
            (
                call,
                {"name": "slate_item", "arguments": {"action": "get", "params": {"id": item_id}}},
            ),
            (call, {"name": "slate_item", "arguments": {"action": "get", "params": {"id": "no"}}}),
            (call, {"name": "slate_health", "arguments": {}}),
            (call, {"name": "slate_nope", "arguments": {}}),
            (
                call,
                {
                    "name": "slate_batch",
                    "arguments": {"params": {"ops": [{"tool": "health", "params": {}}]}},
                },
            ),
            ("tools/list", MODERN),
        ],
        start=1,
    ):
        out.append(bridge.ask(method, params, ident))
    return out


def test_every_answer_is_the_full_bridge_s(live):
    with Stdio(live.url, live.token, SLATE_MCP_TOOLS="all") as bridge:
        bridge.initialize()
        item = result(
            bridge.call("slate_item", "create", list_id=seed_list(bridge)["id"], title="Plants")
        )
    env = {"SLATE_MCP_TOOLS": "core,slate_batch", "SLATE_TIMEZONE": settings.timezone}
    with (
        Stdio(live.url, live.token, **env) as small,
        Stdio(live.url, live.token, code=FULL_BRIDGE, **env) as full,
    ):
        for ours, theirs in zip(
            conversation(small, item["id"]), conversation(full, item["id"]), strict=True
        ):
            assert ours == theirs
        assert "sqlalchemy" not in small.loaded()


def test_a_client_that_skips_the_handshake_gets_the_same_answers(live):
    """The 2026-07-28 protocol: every request carries its own envelope."""
    asks = [
        ("server/discover", MODERN),
        ("tools/list", MODERN),
        ("tools/call", {**MODERN, "name": "slate_list", "arguments": {"action": "list"}}),
        ("tools/call", {**MODERN, "name": "slate_nope", "arguments": {}}),
    ]
    with (
        Stdio(live.url, live.token, code=PATIENT_BRIDGE) as small,
        Stdio(live.url, live.token, code=FULL_BRIDGE) as full,
    ):
        for method, params in asks:
            assert small.ask(method, params) == full.ask(method, params)
        assert not small.loaded() & HEAVY


def test_without_a_server_it_still_starts_and_says_what_is_wrong():
    url = f"http://127.0.0.1:{free_port()}"
    with Stdio(url, "slate_x_y") as bridge:
        assert bridge.initialize()["result"]["serverInfo"]["name"] == "slate"
        names = [tool["name"] for tool in bridge.ask("tools/list")["result"]["tools"]]
        assert names == list(mcp_tools.CORE)
        assert failure(bridge.call("slate_list", "list")).startswith(
            f"could not reach Slate at {url}: "
        )


def test_a_bad_token_is_named_by_the_call_not_by_the_start(live):
    with Stdio(live.url, "slate_x_y") as bridge:
        assert "result" in bridge.initialize()
        assert len(bridge.ask("tools/list")["result"]["tools"]) == len(mcp_tools.CORE)
        assert failure(bridge.call("slate_list", "list")) == "invalid or revoked token"


def test_an_unknown_tool_name_ends_it_with_the_names_to_use(live):
    with Stdio(live.url, live.token, "--tools", "slate_nope") as bridge:
        bridge.send({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
        assert bridge.process.wait(60) == 1
        for reader in bridge.readers:
            reader.join(10)
        assert "slate-mcp: unknown tool 'slate_nope'. Profiles: core" in "".join(bridge.errors)


class Between(BaseHTTPRequestHandler):
    """A server in front of nothing: `answers(path, body)` says what each request gets."""

    protocol_version = "HTTP/1.1"
    answers = None

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        status, text = type(self).answers(self.path, body)
        if status is None:
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    do_GET = do_POST

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def between() -> Iterator[tuple[str, type[Between]]]:
    handler = type("Handler", (Between,), {})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", handler
    server.shutdown()
    server.server_close()


HELLO = b'{"jsonrpc":"2.0","id":0,"result":{}}'


def test_an_older_server_is_called_over_rest(between):
    url, handler = between
    asked = []

    def answers(path: str, _body: bytes) -> tuple[int, bytes]:
        asked.append(path)
        return (405, b"") if path.startswith("/mcp") else (200, b"[]")

    handler.answers = staticmethod(answers)
    with Stdio(url, "t") as bridge:
        assert bridge.initialize()["result"]["serverInfo"]["name"] == "slate"
        assert result(bridge.call("slate_list", "list")) == []
    assert [path.split("?")[0] for path in asked] == ["/mcp/stdio", "/api/v1/lists"]


def test_a_call_that_fails_on_the_way_is_reported_and_never_sent_again(between):
    url, handler = between
    calls = []

    def answers(_path: str, body: bytes) -> tuple[int | None, bytes]:
        if b"tools/call" not in body:
            return 200, HELLO
        calls.append(body)
        replies = [(None, b""), (502, b"<html>"), (429, b'{"detail": "slow down"}'), (500, b"")]
        return replies[len(calls) - 1]

    handler.answers = staticmethod(answers)
    with Stdio(url, "t", code=PATIENT_BRIDGE) as bridge:
        bridge.initialize()
        assert failure(bridge.call("slate_list", "list")).startswith("could not reach Slate at ")
        assert failure(bridge.call("slate_list", "list")) == "Slate answered HTTP 502"
        assert failure(bridge.call("slate_list", "list")) == "slow down"
        params = {**MODERN, "name": "slate_list", "arguments": {"action": "list"}}
        assert bridge.ask("tools/call", params)["result"]["resultType"] == "complete"
        assert not bridge.loaded() & HEAVY
    assert len(calls) == 4


SIGN_IN = b"<html>\n<body>Please sign in</body>\n</html>"


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, SIGN_IN),
        (200, "<html>Zażółć".encode("utf-16")),
        (200, b""),
        (200, b"[]"),
        (200, b'{"error": "sign in first"}'),
        (200, HELLO),  # an answer, to another request
        (200, b'{"jsonrpc":"2.0","id":1}'),
        (202, b""),
        (204, b""),
        (302, b""),
    ],
)
def test_a_reply_that_is_not_slate_s_fails_the_call_and_not_the_session(between, status, body):
    """A proxy or a network's sign-in page answers in Slate's place, then lets requests through."""
    url, handler = between
    asked = []

    def answers(_path: str, sent: bytes) -> tuple[int, bytes]:
        message = json.loads(sent.split(b"\n")[-1])
        asked.append(message["method"])
        if message["method"] == "tools/call":
            return status, body
        return 200, json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}}).encode()

    handler.answers = staticmethod(answers)
    with Stdio(url, "t", code=PATIENT_BRIDGE) as bridge:
        bridge.initialize()
        answer = bridge.call("slate_list", "list")
        assert answer["id"] == 1
        assert failure(answer) == mcp_stdio.not_from_slate(url, status)
        assert bridge.ask("ping", ident=2) == {"jsonrpc": "2.0", "id": 2, "result": {}}
        assert not bridge.loaded() & HEAVY
        assert bridge.lines.empty()
    # The call went once, and the client's notification stayed here.
    assert asked == ["initialize", "tools/call", "ping"]


@pytest.mark.parametrize(("status", "body"), [(200, SIGN_IN), (202, b""), (204, b""), (302, b"")])
def test_a_sign_in_page_at_the_start_leaves_the_tools_listed(between, status, body):
    url, handler = between
    handler.answers = staticmethod(lambda _path, _body: (status, body))
    with Stdio(url, "t") as bridge:
        assert bridge.initialize()["result"]["serverInfo"]["name"] == "slate"
        names = [tool["name"] for tool in bridge.ask("tools/list")["result"]["tools"]]
        assert names == list(mcp_tools.CORE)
        if status != 204:  # over REST that is an answer Slate gives
            why = mcp_stdio.not_from_slate(url, status)
            assert failure(bridge.call("slate_list", "list")) == why


def test_a_sign_in_page_after_the_start_leaves_the_tools_listed(between):
    url, handler = between
    handler.answers = staticmethod(lambda _path, _body: (200, HELLO))
    with Stdio(url, "t") as bridge:
        bridge.initialize()
        handler.answers = staticmethod(lambda _path, _body: (200, SIGN_IN))
        listed = bridge.ask("tools/list", ident=7)
        assert listed["id"] == 7 and len(listed["result"]["tools"]) == len(mcp_tools.CORE)


def test_malformed_params_are_answered_and_do_not_end_the_session(between):
    url, handler = between
    handler.answers = staticmethod(
        lambda _path, body: (502, b"") if b"tools/call" in body else (200, HELLO)
    )
    with Stdio(url, "t") as bridge:
        bridge.initialize()
        for params in ({}, {"params": None}, {"params": []}, {"params": {"_meta": 1}}):
            bridge.send({"jsonrpc": "2.0", "id": 1, "method": "tools/call", **params})
            assert failure(bridge.read(10)) == "Slate answered HTTP 502"
        for params in ({}, {"params": None}, {"params": [1]}):
            bridge.send({"jsonrpc": "2.0", "method": "notifications/cancelled", **params})
        assert failure(bridge.call("slate_list", "list")) == "Slate answered HTTP 502"


# Holds the full bridge's start open just as it opens the pipe it will read from.
SLOW_HAND_OVER = """
import os, sys, time
from slate import mcp_stdio
real = os.fdopen
def slow(fd, mode="r", *args, **kwargs):
    if mode == "w":
        print("handing over", file=sys.stderr, flush=True)
        time.sleep(1)
    return real(fd, mode, *args, **kwargs)
os.fdopen = slow
mcp_stdio.main()
"""


def test_a_client_that_leaves_during_the_hand_over_ends_it_cleanly(between):
    url, handler = between
    handler.answers = staticmethod(
        lambda _path, body: (503, b"") if b"tools/list" in body else (200, HELLO)
    )
    with Stdio(url, "t", code=SLOW_HAND_OVER) as bridge:
        bridge.initialize()
        bridge.send({"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
        deadline = time.monotonic() + 60
        while not any("handing over" in line for line in bridge.errors):
            assert time.monotonic() < deadline, "the full bridge never started"
            time.sleep(0.01)
        bridge.process.stdin.close()
        assert bridge.process.wait(20) == 0
        for reader in bridge.readers:
            reader.join(10)
        assert "Traceback" not in "".join(bridge.errors)
        # The MCP SDK may drop a request it was still reading when its input ended.
        answered = [json.loads(line)["id"] for line in bridge.lines.queue]
        assert answered in ([], [7])


@contextmanager
def https_server(handler: type[Between], folder: Path, address: str) -> Iterator[tuple[str, str]]:
    """`handler` on 127.0.0.1 behind a self-signed certificate for `address`: the URL, and the
    file that makes a client trust it."""
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "slate test")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address(address))]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = folder / "server.pem"
    trusted = certificate.public_bytes(serialization.Encoding.PEM)
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + trusted
    )
    (folder / "trusted.pem").write_bytes(trusted)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"https://127.0.0.1:{server.server_address[1]}", str(folder / "trusted.pem")
    finally:
        server.shutdown()
        server.server_close()


def test_https_is_spoken_to_a_server_whose_certificate_is_trusted(between, tmp_path):
    _url, handler = between
    handler.answers = staticmethod(lambda _path, _body: (200, HELLO))
    with (
        https_server(handler, tmp_path, "127.0.0.1") as (url, trusted),
        Stdio(url, "t", SSL_CERT_FILE=trusted, code=PATIENT_BRIDGE) as bridge,
    ):
        assert bridge.initialize() == json.loads(HELLO)
        assert bridge.ask("ping", ident=0) == json.loads(HELLO)
        assert not bridge.loaded() & HEAVY


@pytest.mark.parametrize(
    ("address", "trust", "why"),
    [
        ("127.0.0.1", False, "self-signed certificate"),
        ("127.0.0.2", True, "not valid for '127.0.0.1'"),
    ],
)
def test_a_server_with_a_bad_certificate_is_never_sent_the_token(
    between, tmp_path, monkeypatch, address, trust, why
):
    _url, handler = between
    asked = []
    handler.answers = staticmethod(lambda path, _body: (asked.append(path), (200, HELLO))[1])
    monkeypatch.setattr(mcp_stdio, "getproxies", dict)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    with https_server(handler, tmp_path, address) as (url, trusted):
        if trust:
            monkeypatch.setenv("SSL_CERT_FILE", trusted)
        door = mcp_stdio.Door(url, "secret", "")
        assert door.usable  # refused by the light path itself, not left to the full bridge
        with pytest.raises(ssl.SSLCertVerificationError, match=why):
            door.post(b"{}", 5)
    assert asked == []  # the headers, token included, only follow a finished handshake


def test_a_server_that_goes_away_leaves_the_tools_listed(between):
    url, handler = between
    handler.answers = staticmethod(lambda _path, _body: (200, HELLO))
    with Stdio(url, "t") as bridge:
        bridge.initialize()
        handler.answers = staticmethod(lambda _path, _body: (503, b"restarting"))
        listed = bridge.ask("tools/list", ident=7)
        assert listed["id"] == 7 and len(listed["result"]["tools"]) == len(mcp_tools.CORE)
        assert bridge.ask("ping", ident=8) == {"jsonrpc": "2.0", "id": 8, "result": {}}


def test_requests_overlap_a_cancelled_one_is_not_answered_and_the_end_is_prompt(between):
    url, handler = between
    parked = threading.Event()

    def answers(_path: str, body: bytes) -> tuple[int, bytes]:
        message = json.loads(body.split(b"\n")[-1])
        if message["method"] == "tools/call":
            parked.wait(30)
        return 200, json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}}).encode()

    handler.answers = staticmethod(answers)
    call = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "slate_work"}}
    try:
        with Stdio(url, "t") as bridge:
            bridge.initialize()
            for ident in ("a", "b"):
                bridge.send({**call, "id": ident})
            assert bridge.ask("ping", ident="c")["id"] == "c"  # not held up by the two
            bridge.send(
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/cancelled",
                    "params": {"requestId": "a"},
                }
            )
            bridge.process.stdin.close()
            assert bridge.process.wait(10) == 0
            assert bridge.read(10) == {
                "jsonrpc": "2.0",
                "id": "b",
                "error": {"code": -32000, "message": "Connection closed"},
            }
            bridge.readers[0].join(10)
            assert bridge.lines.empty()
    finally:
        parked.set()


def test_the_largest_file_fits_through_the_door(client, alex, todo, monkeypatch):
    """Its bytes are held once, not once for the door and again for the REST call behind it."""
    monkeypatch.setattr(settings, "upload_max_concurrent_bytes", uploads.MAX_REQUEST_BYTES)
    monkeypatch.setattr(uploads, "UPLOAD_WAIT_SECONDS", 0.1)
    headers = {**alex, "Content-Type": "application/json"}
    item = client.post("/api/v1/items", json={"list_id": todo["id"], "title": "x"}, headers=alex)
    params = {
        "id": item.json()["id"],
        "filename": "a.bin",
        "content_base64": "A" * (20 * 1024 * 1024),
    }
    hello = {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "slate_item", "arguments": {"action": "attach", "params": params}},
    }
    r = client.post(
        "/mcp/stdio", content=json.dumps(hello) + "\n" + json.dumps(call), headers=headers
    )
    assert r.status_code == 200, r.text
    assert result(r.json())["filename"] == "a.bin"


def test_the_door_needs_a_token_and_answers_requests_only(client, alex):
    assert client.post("/mcp/stdio", content=b"{}").status_code == 401
    assert client.get("/mcp/stdio", headers=alex).status_code == 405
    note = b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
    for body in (b"", b"nonsense", note):
        assert client.post("/mcp/stdio", content=body, headers=alex).status_code == 204
    bad = client.post("/mcp/stdio?tools=slate_nope", content=b"", headers=alex)
    assert bad.status_code == 400 and "unknown tool 'slate_nope'" in bad.json()["detail"]


def test_needs_url_and_token(monkeypatch):
    monkeypatch.delenv("SLATE_TOKEN", raising=False)
    monkeypatch.setenv("SLATE_URL", "http://slate.example.com")
    monkeypatch.setattr(sys, "argv", ["slate-mcp"])
    with pytest.raises(SystemExit, match="SLATE_TOKEN"):
        mcp_stdio.main()


def test_a_proxy_is_left_to_the_full_bridge(monkeypatch):
    monkeypatch.setattr(mcp_stdio, "getproxies", lambda: {"https": "http://proxy.example.com"})
    assert not mcp_stdio.Door("https://slate.example.com", "t", "").usable
    assert mcp_stdio.Door("http://slate.example.com", "t", "").usable
    assert not mcp_stdio.Door("slate.example.com", "t", "").usable
