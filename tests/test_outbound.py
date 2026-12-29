"""Outbound POSTs (automation webhooks and Web Push): the address that was checked is
the address connected to, a failed lookup is refused, one deadline covers the whole exchange,
and deliveries carry a timestamped signature.

Receivers are local listeners on 127.0.0.1 or mock transports; name lookups and connections
to anything but 127.0.0.1 are faked, so nothing leaves the machine.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import socket
import threading
import time

import httpx
import pytest

from measure import ARRIVES
from slate import outbound, webpush
from slate.service import accounts, automations, push
from slate.service.core import Actor
from slate.service.errors import Invalid
from slate.settings import settings

REAL_LOOKUP = outbound._lookup
REAL_GETADDRINFO = socket.getaddrinfo
REAL_CREATE_CONNECTION = socket.create_connection
PUBLIC = "93.184.215.14"


def test_guard_refuses_private_resolution_at_its_new_home(monkeypatch):
    monkeypatch.setattr(outbound, "_lookup", REAL_LOOKUP)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 0))
        ],
    )
    with pytest.raises(Invalid, match="resolves to a private address"):
        outbound.check_target("https://example.com/")


class Listener:
    """A TCP listener on 127.0.0.1 that counts connections; `drip` answers one header byte
    at a time, otherwise it answers 204 at once."""

    def __init__(self, *, drip: float | None = None) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self.requests: list[bytes] = []
        self.drip = drip
        self.stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        self.sock.settimeout(0.1)
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            self.connections += 1
            threading.Thread(target=self._answer, args=(conn,), daemon=True).start()

    def _answer(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(5)
            data = b""
            try:
                while b"\r\n\r\n" not in data:
                    data += conn.recv(4096)
                head, _, rest = data.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                while len(rest) < length:  # read the body, or closing would reset the socket
                    rest += conn.recv(4096)
                self.requests.append(data)
                if self.drip is None:
                    conn.sendall(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
                    return
                for byte in b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 200:
                    if self.stop.is_set():
                        return
                    conn.sendall(bytes([byte]))
                    time.sleep(self.drip)
            except OSError:
                return

    def close(self) -> None:
        self.stop.set()
        self.sock.close()


@pytest.fixture
def listener():
    made: list[Listener] = []

    def make(**kw) -> Listener:
        made.append(Listener(**kw))
        return made[-1]

    yield make
    for x in made:
        x.close()


class Net:
    """A fake resolver and a guard on outgoing connections: only 127.0.0.1 is reachable."""

    def __init__(self) -> None:
        self.answers: dict[str, list] = {}
        self.lookups: list[str] = []
        self.dialled: list[tuple[str, int]] = []

    def getaddrinfo(self, host, port, *args, **kwargs):
        try:
            socket.inet_pton(socket.AF_INET, host)
            return REAL_GETADDRINFO(host, port, *args, **kwargs)
        except (OSError, TypeError):
            pass
        self.lookups.append(host)
        queue = self.answers.get(host) or [PUBLIC]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answer, port or 0))]

    def create_connection(self, address, timeout=None, source_address=None, **kwargs):
        host, port = address
        resolved = self.getaddrinfo(host, port)[0][4][0]
        self.dialled.append((resolved, port))
        if resolved != "127.0.0.1":
            raise ConnectionRefusedError("tests reach 127.0.0.1 only")
        return REAL_CREATE_CONNECTION(("127.0.0.1", port), timeout, source_address)


@pytest.fixture
def net(monkeypatch) -> Net:
    fake = Net()
    monkeypatch.setattr(outbound, "_lookup", REAL_LOOKUP)
    monkeypatch.setattr(socket, "getaddrinfo", fake.getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", fake.create_connection)
    return fake


# --- the address that was checked is the one connected to -----------------------------------


def test_a_name_that_rebinds_to_loopback_after_the_check_is_never_reached(net, listener):
    rx = listener()
    url = f"https://rebind.example.com:{rx.port}/hook"
    net.answers["rebind.example.com"] = [PUBLIC, "127.0.0.1"]
    ok, _ = automations.send(url, {"automation": {"id": "a"}}, "s")
    assert ok is False and rx.connections == 0
    assert net.lookups.count("rebind.example.com") == 1
    assert net.dialled == [(PUBLIC, rx.port)]


def test_a_failed_lookup_is_refused_not_passed(net, listener):
    rx = listener()
    url = f"https://flaky.example.com:{rx.port}/hook"
    net.answers["flaky.example.com"] = [socket.gaierror("SERVFAIL"), "127.0.0.1"]
    ok, detail = automations.send(url, {"automation": {"id": "a"}}, "s")
    assert ok is False and "resolve" in detail and rx.connections == 0
    assert net.dialled == []


def test_the_checked_address_keeps_the_url_name_as_host(net, listener, monkeypatch):
    monkeypatch.setattr(settings, "outbound_private_targets", True)
    rx = listener()
    net.answers["rx.example.com"] = ["127.0.0.1", "10.9.9.9"]
    ok, detail = automations.send(
        f"http://rx.example.com:{rx.port}/hook", {"automation": {"id": "a"}}, "s"
    )
    assert ok is True, detail
    assert net.lookups == ["rx.example.com"]
    assert f"host: rx.example.com:{rx.port}" in rx.requests[0].decode().lower()


# --- one deadline for the whole exchange -----------------------------------------------------


def test_a_receiver_that_drips_its_headers_is_cut_off_at_the_deadline(net, listener, monkeypatch):
    monkeypatch.setattr(settings, "outbound_private_targets", True)
    monkeypatch.setattr(automations, "TIMEOUT_SECONDS", 1.0)
    rx = listener(drip=0.2)
    url = f"http://127.0.0.1:{rx.port}/hook"
    started = time.monotonic()
    ok, detail = automations.send(url, {"automation": {"id": "a"}}, "s")
    assert ok is False and "Timeout" in detail
    assert time.monotonic() - started < ARRIVES  # the headers take over 40 s


# --- signatures carry a timestamp ------------------------------------------------------------


def _check_signatures(request: httpx.Request, secret: str) -> None:
    body = request.read()
    stamp = request.headers["X-Slate-Timestamp"]
    assert abs(int(stamp) - time.time()) < 60
    v2 = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert request.headers["X-Slate-Signature-V2"] == f"sha256={v2}"
    v1 = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert request.headers["X-Slate-Signature"] == f"sha256={v1}"  # still sent


def test_automation_deliveries_sign_a_timestamp(monkeypatch):
    seen: list[httpx.Request] = []

    def rx(request):
        seen.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(automations, "transport", httpx.MockTransport(rx))
    ok, _ = automations.send("https://rx.example.com/a", {"automation": {"id": "a"}}, "whsec_x")
    assert ok
    _check_signatures(seen[0], "whsec_x")
    assert json.loads(seen[0].read()) == {"automation": {"id": "a"}}


# --- Web Push: private endpoints and bounded answers -----------------------------------------


def _browser_keys() -> dict[str, str]:
    from cryptography.hazmat.primitives.asymmetric import ec

    browser = ec.generate_private_key(ec.SECP256R1())
    return {
        "p256dh": webpush.b64url(webpush._raw_public(browser.public_key())),
        "auth": webpush.b64url(b"0123456789abcdef"),
    }


def test_a_wildcard_push_allowlist_still_refuses_private_endpoints(monkeypatch, db, net):
    monkeypatch.setattr(settings, "push_endpoint_hosts", ["*"])
    alex, _, _ = accounts.bootstrap(db, handle="alex", display_name="Alex")
    actor = Actor(account_id=alex.id, source="api")
    keys = _browser_keys()
    with pytest.raises(Invalid, match="private address"):
        push.subscribe(db, actor, endpoint="https://10.0.0.5/push/x", **keys)
    net.answers["inside.example.com"] = ["10.0.0.5"]
    with pytest.raises(Invalid, match="private address"):
        push.subscribe(db, actor, endpoint="https://inside.example.com/push/x", **keys)
    sent: list = []
    monkeypatch.setattr(webpush, "transport", httpx.MockTransport(sent.append))
    status, error, _ = webpush.send(
        "https://inside.example.com/push/x", keys["p256dh"], keys["auth"], {"title": "x"}
    )
    assert sent == [] and status == 0 and "private" in error


def test_a_push_answer_is_read_up_to_a_cap(monkeypatch):
    keys = _browser_keys()
    pulled = {"chunks": 0}

    def endless():
        while True:
            pulled["chunks"] += 1
            yield b"x" * 4096

    monkeypatch.setattr(
        webpush,
        "transport",
        httpx.MockTransport(lambda r: httpx.Response(201, content=endless())),
    )
    status, error, _ = webpush.send("https://push.example.com/s/1", **keys, payload={"t": 1})
    assert status == 201 and error == ""
    assert pulled["chunks"] <= outbound.RESPONSE_CAP_BYTES // 4096 + 1


def test_a_nat64_address_is_judged_by_the_address_it_carries(net):
    assert outbound.is_private_host("64:ff9b::7f00:1")  # 127.0.0.1
    assert outbound.is_private_host("64:ff9b::a9fe:a9fe")  # 169.254.169.254
    assert not outbound.is_private_host("64:ff9b::5db8:d70e")  # 93.184.215.14
    net.answers["nat64.example.com"] = ["64:ff9b::7f00:1"]
    with pytest.raises(Invalid, match="private address"):
        outbound.check_target("https://nat64.example.com/hook")


def test_a_compressed_answer_is_counted_as_sent_never_inflated(net):
    pulled = {"chunks": 0}
    seen: list[httpx.Headers] = []

    def endless():
        while True:
            pulled["chunks"] += 1
            yield b"\x1f\x8b" + b"z" * 4094  # labelled gzip, not inflatable

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers)
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=endless())

    reply = outbound.post(
        "https://hooks.example.com/x",
        b"{}",
        {"Content-Type": "application/json"},
        timeout=ARRIVES,
        transport=httpx.MockTransport(answer),
    )
    assert reply.status == 200
    assert pulled["chunks"] <= outbound.RESPONSE_CAP_BYTES // 4096 + 1
    assert seen[0]["accept-encoding"] == "identity"


def test_pinned_client_validates_pins_dns_and_disables_redirects_and_env(net, listener):
    rx = listener()
    with pytest.raises(Invalid, match="private address"):
        outbound.pinned_client(f"http://127.0.0.1:{rx.port}/v1/models", timeout=ARRIVES)
    with pytest.raises(Invalid, match="plain http"):
        outbound.pinned_client("http://public.example.com/v1/models", timeout=ARRIVES)

    net.answers["rebind.example.com"] = [PUBLIC, "127.0.0.1"]
    with outbound.pinned_client(
        f"https://rebind.example.com:{rx.port}/v1/models", timeout=ARRIVES
    ) as c:
        assert c.follow_redirects is False
        assert c._trust_env is False
        with pytest.raises(httpx.HTTPError):
            c.get(f"https://rebind.example.com:{rx.port}/v1/models")
    assert rx.connections == 0
    assert net.lookups.count("rebind.example.com") == 1
    assert net.dialled == [(PUBLIC, rx.port)]
