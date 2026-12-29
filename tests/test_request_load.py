"""What one caller can make the server hold, read or wait for: connections, threads, memory and
seconds. Slate is one process, so what one request costs everyone pays."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import threading
import time

import httpx
import pytest

from conftest import API
from measure import ARRIVES, HELD, assert_reads_once, until, wait_until
from slate import db as slate_db
from slate import fastlane, mcp_tools, monitor, outbound, wire
from slate.api import longpoll, uploads
from slate.service import (
    aiadd,
    automations,
    chat,
    comments,
    doc_pages,
    doc_threads,
    human_auth,
)
from slate.settings import settings


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json()


@pytest.fixture
def item(client, alex, todo) -> dict:
    return _ok(
        client.post(f"{API}/items", json={"list_id": todo["id"], "title": "x"}, headers=alex)
    )


# --- request bodies ------------------------------------------------------------------------------


def _through(path: str, headers: dict, messages: list, *, app=None) -> tuple[int, str]:
    """Send ASGI `messages` (a dict, or seconds to stall) through `BodyLimit`; the answer."""
    sent: list[dict] = []
    todo = list(messages)

    async def read_all(scope, receive, send):
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        while not isinstance(todo[0], dict):
            await asyncio.sleep(todo.pop(0))
        return todo.pop(0)

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "path": path,
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    asyncio.run(uploads.BodyLimit(app or read_all)(scope, receive, send))
    return sent[0]["status"], sent[1].get("body", b"").decode()


def _part(size: int, more: bool = False) -> dict:
    return {"type": "http.request", "body": b"x" * size, "more_body": more}


def test_only_a_route_that_takes_files_takes_a_large_body(client, alex):
    size = uploads.MAX_JSON_BYTES + 1
    for path in (
        "/mcp",
        f"{API}/batch",
        f"{API}/items/abc/attachments",
        f"{API}/docs/a/revisions/base64",
    ):
        assert _through(path, alex, [_part(size)])[0] == 200, path
    for path in (f"{API}/items", f"{API}/comments/files-of-mine", f"{API}/work/next"):
        assert _through(path, alex, [_part(size)])[0] == 413, path
    # The consent forms carry a few fields, whoever sends them.
    assert _through("/oauth/revoke", alex, [_part(uploads.MAX_ANONYMOUS_BYTES + 1)])[0] == 413


def test_a_form_of_a_million_fields_is_refused(client):
    r = client.post(
        "/oauth/revoke",
        content="a=1&" * 5_000,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 422 and "too many fields" in r.json()["detail"]


def test_a_body_that_stops_coming_is_given_up(client, alex, monkeypatch):
    monkeypatch.setattr(uploads, "IDLE_SECONDS", 0.05)
    status, body = _through(f"{API}/items", alex, [_part(10, more=True), 5, _part(10)])
    assert status == 408 and "too long to arrive" in body
    monkeypatch.setattr(uploads, "ANONYMOUS_BODY_SECONDS", 0.1)
    drip = [m for _ in range(20) for m in (_part(1, more=True), 0.03)]
    assert _through(f"{API}/items", {}, drip)[0] == 408


def test_one_accounts_uploads_leave_room_for_everyone_elses(
    client, alex, make_account, monkeypatch
):
    monkeypatch.setattr(uploads, "MAX_REQUEST_BYTES", 200_000)
    monkeypatch.setattr(uploads, "SMALL_ROOM", 0)
    monkeypatch.setattr(settings, "upload_max_concurrent_bytes", 400_000)
    monkeypatch.setattr(uploads, "UPLOAD_WAIT_SECONDS", 0.05)
    _, other = make_account("sam", ("write",), kind="person")
    path = f"{API}/items/abc/attachments"
    got = {}

    async def holding(scope, receive, send):
        await receive()
        got["same account"] = await asyncio.to_thread(_through, path, alex, [_part(150_000)])
        got["another"] = await asyncio.to_thread(_through, path, other, [_part(150_000)])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    assert _through(path, alex, [_part(150_000)], app=holding)[0] == 200
    assert got["same account"][0] == 503 and got["another"][0] == 200
    assert _through(path, alex, [_part(150_000)])[0] == 200  # given back at the end


PIECE = 40_000


class _Uploads:
    """Many request bodies on their way at once, a piece each in turn. `most` is the most bytes
    the apps behind `BodyLimit` ever held together, bodies of up to 64 KB aside, which are not
    counted: a body is held until its request ends."""

    def __init__(self) -> None:
        self.now = self.most = 0

    async def holds(self, size: int) -> None:
        await until(lambda: self.now == size, f"{size} bytes to be held")

    async def send(
        self,
        headers: dict,
        size: int,
        *,
        declared: int | None = None,
        then: str = "end",
        gate: asyncio.Event | None = None,
        quiet: tuple[int, asyncio.Event | float] | None = None,
    ) -> tuple[int, int]:
        """Upload `size` bytes; the status and how many were read. `then` is what comes after
        the last piece: "end", "leave" (the client is gone) or "stall". `gate` keeps the
        request open after its body is in. `quiet` stops sending after so many bytes, until the
        event is set or for so many seconds."""
        held = sent = 0
        status = []

        async def app(scope, receive, send):
            nonlocal held
            while True:
                message = await receive()
                size = held + len(message.get("body", b""))
                if size > uploads.MAX_ANONYMOUS_BYTES:
                    self.now += size - (held if held > uploads.MAX_ANONYMOUS_BYTES else 0)
                held = size
                self.most = max(self.most, self.now)
                assert uploads.budget._held.total() >= self.now  # nothing is held uncounted
                if not message.get("more_body"):
                    break
            if gate:
                await gate.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})

        async def receive():
            nonlocal sent, quiet
            await asyncio.sleep(0)
            if quiet and sent >= quiet[0]:
                until, quiet = quiet[1], None
                await (until.wait() if isinstance(until, asyncio.Event) else asyncio.sleep(until))
            if sent == size and then == "leave":
                return {"type": "http.disconnect"}
            if sent == size and then == "stall":
                await asyncio.sleep(3600)
            piece = min(PIECE, size - sent)
            sent += piece
            return _part(piece, more=sent < size or then != "end")

        async def send(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])

        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        if declared is not None:
            raw.append((b"content-length", str(declared).encode()))
        scope = {"type": "http", "path": f"{API}/items/abc/attachments", "headers": raw}
        try:
            await uploads.BodyLimit(app)(scope, receive, send)
        finally:
            self.now -= held if held > uploads.MAX_ANONYMOUS_BYTES else 0
        return status[0], sent


@pytest.fixture
def small_budget(monkeypatch):
    """Room for 1.6 MB in all and 800 KB an account, and nobody waits for long."""
    monkeypatch.setattr(uploads, "MAX_REQUEST_BYTES", 800_000)
    monkeypatch.setattr(settings, "upload_max_concurrent_bytes", 1_600_000)
    monkeypatch.setattr(uploads, "UPLOAD_WAIT_SECONDS", 1.0)
    monkeypatch.setattr(uploads, "SMALL_BYTES", 2 * PIECE)
    monkeypatch.setattr(uploads, "SMALL_ROOM", 4 * PIECE)
    monkeypatch.setattr(uploads, "budget", uploads._Budget())
    yield
    assert not uploads.budget._held  # everything was given back


@pytest.fixture
def patient(small_budget, monkeypatch):
    """The small budget, and an upload waits for its turn as long as a slow machine needs."""
    monkeypatch.setattr(uploads, "UPLOAD_WAIT_SECONDS", ARRIVES)


async def _in_line(n: int) -> None:
    await until(lambda: len(uploads.budget._line) == n, f"{n} uploads in line")


def test_uploads_that_do_not_fit_together_take_turns(client, alex, patient):
    """Three at once, larger together than the account's share: none waits for the others with
    part of the room in its hands, so all of them are stored."""
    up = _Uploads()

    async def run():
        return await asyncio.gather(*(up.send(alex, 600_000, declared=600_000) for _ in range(3)))

    assert asyncio.run(run()) == [(200, 600_000)] * 3
    assert up.most <= 800_000


def test_an_upload_with_no_room_is_refused_before_it_is_read(client, alex, small_budget):
    up = _Uploads()

    async def run():
        gate = asyncio.Event()
        first = asyncio.create_task(up.send(alex, 600_000, declared=600_000, gate=gate))
        await up.holds(600_000)
        assert await up.send(alex, 600_000, declared=600_000) == (503, 0)
        gate.set()
        assert await first == (200, 600_000)

    asyncio.run(run())


def test_a_request_answered_without_its_body_waits_for_no_room(client, alex, small_budget):
    """A 403 or a 404 comes at once, however many uploads are on their way."""
    up = _Uploads()

    async def refuse(scope, receive, send):
        await send({"type": "http.response.start", "status": 403, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def run():
        gate = asyncio.Event()
        first = asyncio.create_task(up.send(alex, 800_000, declared=800_000, gate=gate))
        await up.holds(800_000)
        headers = {**alex, "Content-Length": "150000"}
        path = f"{API}/items/abc/attachments"
        status, _ = await asyncio.to_thread(_through, path, headers, [], app=refuse)
        gate.set()
        await first
        return status

    assert asyncio.run(run()) == 403


def test_whatever_length_a_body_claims_the_memory_limit_holds(
    client, alex, make_account, small_budget, monkeypatch
):
    monkeypatch.setattr(uploads, "IDLE_SECONDS", 0.3)
    who = [alex, *(make_account(f"p{n}", ("write",), kind="person")[1] for n in range(3))]
    up = _Uploads()

    async def run():
        jobs = {}
        for n, headers in enumerate(who):
            jobs |= {
                ("true", n): up.send(headers, 480_000, declared=480_000),
                ("none", n): up.send(headers, 480_000),
                ("less", n): up.send(headers, 480_000, declared=280_000),
                ("tiny", n): up.send(headers, 480_000, declared=10),
                ("more", n): up.send(headers, 360_000, declared=760_000),
                ("over", n): up.send(headers, 480_000, declared=800_001),
                ("past", n): up.send(headers, 1_200_000, declared=280_000),
                ("left", n): up.send(headers, 360_000, declared=720_000, then="leave"),
                ("stall", n): up.send(headers, 360_000, declared=720_000, then="stall"),
            }
        return dict(zip(jobs, await asyncio.gather(*jobs.values()), strict=True))

    got = asyncio.run(run())
    assert 800_000 < up.most <= 1_600_000
    assert {got["over", n] for n in range(4)} == {(413, 0)}
    assert {got["past", n][0] for n in range(4)} <= {413, 503}
    assert {got["stall", n][0] for n in range(4)} <= {408, 503}
    assert 200 in {status for (kind, _), (status, _) in got.items() if kind == "true"}


def test_smaller_uploads_do_not_keep_a_large_one_out(client, alex, patient):
    """The account's share stays full: as each file ends, the next one is there already. A
    large one that came before them gets the room first."""
    up = _Uploads()

    async def run():
        def smaller():
            gate = asyncio.Event()
            return gate, asyncio.create_task(up.send(alex, 200_000, declared=200_000, gate=gate))

        running = [smaller() for _ in range(4)]
        await up.holds(800_000)
        large = asyncio.create_task(up.send(alex, 760_000, declared=760_000))
        await _in_line(1)
        after = []
        for gate, task in running:
            after.append(smaller())
            await _in_line(1 + len(after))
            gate.set()
            await task
        assert await large == (200, 760_000)
        for gate, task in after:
            gate.set()
            assert await task == (200, 200_000)

    asyncio.run(run())


def test_a_small_body_does_not_stand_in_line_behind_a_large_one(client, alex, patient):
    up = _Uploads()

    async def run():
        gate = asyncio.Event()
        first = asyncio.create_task(up.send(alex, 440_000, declared=440_000, gate=gate))
        await up.holds(440_000)
        waiting = asyncio.create_task(up.send(alex, 760_000, declared=760_000))
        await _in_line(1)
        assert await up.send(alex, 320_000) == (200, 320_000)  # counted a piece at a time
        assert not waiting.done()
        gate.set()
        assert [await first, await waiting] == [(200, 440_000), (200, 760_000)]

    asyncio.run(run())


def test_a_small_body_goes_while_large_ones_take_all_they_may(
    client, alex, make_account, small_budget
):
    """A page can be saved while large files are on their way, one's own or everyone's."""
    sam, kim = (make_account(n, ("write",), kind="person")[1] for n in ("sam", "kim"))
    up = _Uploads()

    async def run():
        gate = asyncio.Event()
        going = []
        for who, size, held in (
            (alex, 800_000, 800_000),
            (sam, 640_000, 1_440_000),
            (sam, 120_000, 1_440_000),  # within the share, but the rest is for small ones
            (alex, 70_000, 1_510_000),
            (kim, 70_000, 1_580_000),
        ):
            going.append(asyncio.create_task(up.send(who, size, declared=size, gate=gate)))
            await up.holds(held)
        assert await up.send(kim, 70_000, declared=70_000) == (503, 0)  # the limit still holds
        gate.set()
        got = [status for status, _ in await asyncio.gather(*going)]
        assert got == [200, 200, 503, 200, 200]

    asyncio.run(run())


def _uploaded(app, headers: dict, url: str, kind: str, data: bytes, went: asyncio.Event | None):
    """Send `data` to the attachment route of `kind`; with `went`, a tenth of it and then
    nothing more, like a client whose link is gone."""
    if kind == "raw":
        params, body, extra = {"filename": "a.bin"}, data, {}
    else:
        text = {"filename": "a.bin", "content_base64": base64.b64encode(data).decode()}
        url, params, body = f"{url}/base64", {}, json.dumps(text).encode()
        extra = {"Content-Type": "application/json"}

    async def pieces():
        yield body[: len(body) // 10]
        if went:
            went.set()
            await asyncio.Event().wait()
        yield body[len(body) // 10 :]

    async def post():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://slate.example.com"
        ) as http:
            length = {"Content-Length": str(len(body))}
            return await http.post(
                url, params=params, content=pieces(), headers={**headers, **extra, **length}
            )

    return asyncio.create_task(post())


@pytest.mark.parametrize("whose", ["same account", "another account"])
@pytest.mark.parametrize("kind", ["raw", "base64"])
def test_a_client_that_vanished_does_not_keep_the_next_upload_out(
    client, alex, make_account, item, patient, monkeypatch, kind, whose
):
    """What it declared and never sent is free again long before it is given up."""
    monkeypatch.setattr(uploads, "QUIET_SECONDS", 0.05)
    gone = [alex]
    if whose == "another account":  # two of them, or the third would have had room anyway
        gone = [make_account(n, ("read", "write"), kind="person")[1] for n in ("sam", "kim")]
    url, data = f"{API}/items/{item['id']}/attachments", bytes(range(256)) * 2_100

    async def run():
        lost = []
        for headers in gone:
            went = asyncio.Event()
            lost.append(_uploaded(client.app, headers, url, kind, data, went))
            await went.wait()
        stored = await _uploaded(client.app, alex, url, kind, data, None)
        assert not any(task.done() for task in lost)  # not given up: their room was given back
        for task in lost:
            task.cancel()
        await asyncio.gather(*lost, return_exceptions=True)
        return stored

    stored = _ok(asyncio.run(run()))
    assert client.get(f"{API}/attachments/{stored['id']}", headers=alex).content == data


def test_a_client_that_was_only_slow_still_finishes(client, alex, patient, monkeypatch):
    """Another upload takes the room it gave back, whole. Heard from again, it goes on in what
    is left, a piece at a time, and gets the rest when the other one is done."""
    monkeypatch.setattr(uploads, "QUIET_SECONDS", 0.05)
    up = _Uploads()

    async def run():
        back, gate = asyncio.Event(), asyncio.Event()
        slow = up.send(alex, 720_000, declared=720_000, quiet=(2 * PIECE, back))
        slow = asyncio.create_task(slow)
        await up.holds(2 * PIECE)
        other = asyncio.create_task(up.send(alex, 680_000, declared=680_000, gate=gate))
        await up.holds(680_000 + 2 * PIECE)
        back.set()
        # All an account may hold, small pieces included.
        await until(lambda: up.now > 800_000 + 3 * PIECE, "the slow one to go on")
        assert not slow.done()
        gate.set()
        assert [await slow, await other] == [(200, 720_000), (200, 680_000)]

    asyncio.run(run())
    assert up.most <= 800_000 + 4 * PIECE


def test_a_client_heard_from_again_gets_its_room_back(client, alex, patient, monkeypatch):
    """The whole rest of it when nobody took it, so the next upload waits for it as before and
    the two do not stop each other half way."""
    monkeypatch.setattr(uploads, "QUIET_SECONDS", 0.05)
    up = _Uploads()

    async def run():
        back, gate = asyncio.Event(), asyncio.Event()
        slow = up.send(alex, 720_000, declared=720_000, quiet=(2 * PIECE, back), gate=gate)
        slow = asyncio.create_task(slow)
        room = uploads.budget._held
        await until(lambda: room.total() == 2 * PIECE, "the unused room to be free")
        back.set()
        await until(lambda: room.total() == 720_000, "the room to be taken back")
        gate.set()
        assert await slow == (200, 720_000)

    asyncio.run(run())


def test_the_memory_limit_holds_with_many_quiet_and_slow_clients(
    client, alex, make_account, small_budget, monkeypatch
):
    monkeypatch.setattr(uploads, "QUIET_SECONDS", 0.02)
    monkeypatch.setattr(uploads, "IDLE_SECONDS", 0.6)
    who = [alex, *(make_account(f"p{n}", ("write",), kind="person")[1] for n in range(4))]
    up = _Uploads()

    async def run():
        jobs = []
        for headers in who:
            for n in range(10):
                size = 200_000 + 60_000 * n
                pause = (PIECE * (1 + n), 0.05 * (1 + n % 4))
                jobs += [
                    up.send(headers, size, declared=size, quiet=pause),
                    up.send(headers, size, quiet=pause),
                    up.send(headers, size // 2, declared=size, then="stall"),
                    up.send(headers, size // 2, declared=size, then="leave"),
                    up.send(headers, size, declared=size // 2, quiet=pause),
                ]
        return await asyncio.gather(*jobs)

    got = asyncio.run(run())
    assert 800_000 < up.most <= 1_600_000
    assert {status for status, _ in got} <= {200, 408, 503}


def test_a_body_its_client_abandons_ends_quietly(client, alex, item, caplog):
    """No error to log and no failed call on the Health page: nobody is there to answer."""
    monitor.calls.reset()

    async def abandon(path: str) -> list[dict]:
        sent = []
        parts = [_part(70_000, more=True), {"type": "http.disconnect"}]

        async def receive():
            return parts.pop(0) if len(parts) > 1 else parts[0]

        async def send(message):
            sent.append(message)

        kinds = {"Content-Type": "application/json", "Accept": "application/json"}
        headers = {**alex, **kinds, "Content-Length": "90000"}
        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "query_string": b"filename=a.bin",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }
        await client.app(scope, receive, send)
        return sent

    async def run():
        async with client.app.state.mcp_manager.run():
            for path in (f"{API}/items/{item['id']}/attachments", "/mcp/stdio"):
                assert await abandon(path) == [], path
            await abandon("/mcp")  # the SDK answers, though nobody hears it

    asyncio.run(run())
    assert [r.message for r in caplog.records if r.levelname == "ERROR"] == []
    assert not uploads.budget._held
    checks = {c["key"]: c for c in _ok(client.get(f"{API}/health", headers=alex))["checks"]}
    assert checks["agents:errors"]["status"] == "ok"
    assert _ok(client.get(f"{API}/items/{item['id']}/attachments", headers=alex)) == []


# --- connections, waits and threads --------------------------------------------------------------


def test_a_connection_that_never_sends_a_request_is_closed(monkeypatch):
    import socket

    import uvicorn

    monkeypatch.setattr(wire, "HEAD_SECONDS", 0.5)

    async def app(scope, receive, send):
        await asyncio.sleep(0.8)  # longer than the headers may take: the answer may take longer
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    # No log_level either: both change uvicorn's loggers for every later test in this process.
    config = uvicorn.Config(app, port=0, http=wire.Protocol, lifespan="off", log_config=None)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        wait_until(lambda: server.started, "uvicorn")
        address = server.servers[0].sockets[0].getsockname()[:2]
        for opening in (b"", b"GET / HTTP/1.1\r\nHost: x\r\n"):
            with socket.create_connection(address, timeout=ARRIVES) as s:
                s.sendall(opening)
                assert s.recv(100) == b""  # closed, with nothing said
        # A machine that stands still between connecting and asking is cut off too, rightly: one
        # request of several has to get through.
        for _ in range(8):
            with contextlib.suppress(httpx.RemoteProtocolError, httpx.ReadError):
                assert httpx.get("http://{}:{}/".format(*address), timeout=ARRIVES).text == "ok"
                break
        else:
            pytest.fail("every answer was cut off")
    finally:
        server.should_exit = True
        thread.join()


def test_an_account_holds_a_bounded_number_of_waits(client, alex, monkeypatch):
    monkeypatch.setattr(longpoll.waits, "each", 0)
    since = _ok(client.get(f"{API}/checkin", headers=alex))["next_since"]
    r = client.get(f"{API}/checkin", params={"since": since, "wait": 5}, headers=alex)
    assert r.status_code == 429 and "waiting for news" in r.json()["detail"]
    _ok(client.get(f"{API}/checkin", params={"since": since}, headers=alex))  # not waiting


def test_password_checks_take_turns(client, alex, monkeypatch):
    monkeypatch.setattr(human_auth, "_deriving", threading.BoundedSemaphore(1))
    monkeypatch.setattr(human_auth, "_DERIVE_WAIT_SECONDS", 0.05)
    body = {"identifier": "nobody", "password": "not a real password"}
    headers = {"X-Slate-Client": "browser"}
    with human_auth._deriving:
        r = client.post(f"{API}/auth/login", json=body, headers=headers)
    assert r.status_code == 429, r.text
    assert client.post(f"{API}/auth/login", json=body, headers=headers).status_code != 429


def test_a_made_up_invitation_costs_no_password_hash(client, monkeypatch):
    monkeypatch.setattr(human_auth, "hash_password", lambda _: pytest.fail("hashed"))
    body = {"secret": f"invite_{'a' * 12}_{'b' * 43}", "password": "not a real password"}
    r = client.post(f"{API}/invitations/accept", json=body, headers={"X-Slate-Client": "browser"})
    assert r.status_code == 410, r.text


def test_a_made_up_code_never_waits_for_the_write_lock(client):
    from slate.service import core

    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with core.write_lock:
            held.set()
            release.wait(HELD)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(ARRIVES)
    try:
        body = {
            "grant_type": "authorization_code",
            "client_id": "a" * 12,
            "code": f"slate_code_{'a' * 12}_{'b' * 43}",
            "redirect_uri": "https://example.com/cb",
            "code_verifier": "c" * 43,
        }
        assert client.post(f"{API}/oauth/token", json=body).status_code == 410
        assert t.is_alive(), "it waited for the lock"
    finally:
        release.set()
        t.join()


def test_mcp_answers_post_only_and_lists_its_tools_from_memory(client, alex):
    headers = {**alex, "Accept": "text/event-stream"}
    r = client.get("/mcp", headers=headers)
    assert r.status_code == 405 and r.headers["allow"] == "POST"
    assert client.get("/mcp").status_code == 401
    first, again = mcp_tools.tool_list(), mcp_tools.tool_list(["slate_item"])
    assert next(t for t in first if t.name == "slate_item") is again[0]


# --- long texts and long histories ---------------------------------------------------------------


def test_a_page_of_events_ends_where_its_text_gets_too_long(client, alex, item, monkeypatch):
    url = f"{API}/items/{item['id']}"
    for n in range(5):
        _ok(client.patch(url, json={"body_md": f"{n}" * 2_000}, headers=alex))
    monkeypatch.setattr(slate_db, "PAGE_CHARS", 9_000)
    since, seen, pages = "0", [], 0
    while True:
        page = _ok(client.get(f"{API}/events", params={"since": since}, headers=alex))
        seen += [e["id"] for e in page["events"]]
        since, pages = page["next_since"], pages + 1
        if not page["has_more"]:
            break
    monkeypatch.undo()
    everything = _ok(client.get(f"{API}/events", params={"limit": 1000}, headers=alex))["events"]
    assert pages > 1 and seen == [e["id"] for e in everything]


def test_history_keeps_its_newest_entries_when_it_is_too_long(client, alex, item, monkeypatch):
    url = f"{API}/items/{item['id']}"
    for n in range(5):
        _ok(client.patch(url, json={"body_md": f"{n}" * 2_000}, headers=alex))
    monkeypatch.setattr(slate_db, "PAGE_CHARS", 5_000)
    versions = _ok(client.get(f"{url}/versions", headers=alex))
    assert [v["body_md"][0] for v in versions] == ["3", "4"]
    events = _ok(client.get(f"{url}/events", headers=alex))
    assert events[-1]["after"][0] == "4" and len(events) < 5
    shown = _ok(client.get(f"{url}/activity", headers=alex))
    assert [e["event"]["id"] for e in shown if e["kind"] == "event"][-1] == events[-1]["id"]


def test_page_history_is_listed_without_its_texts(client, alex, monkeypatch):
    page = _ok(client.post(f"{API}/docs", json={"title": "N", "body_md": "one"}, headers=alex))
    url = f"{API}/docs/{page['id']}"
    _ok(client.patch(url, json={"body_md": "three", "new_version": True}, headers=alex))
    _ok(client.patch(url, json={"body_md": "sixteen"}, headers=alex))
    rows = _ok(client.get(f"{url}/versions", headers=alex))
    assert [(r["version_no"], r["chars"]) for r in rows] == [(2, 7), (1, 5)]
    monkeypatch.setattr(doc_pages, "MAX_VERSIONS_LISTED", 1)
    assert [r["version_no"] for r in _ok(client.get(f"{url}/versions", headers=alex))] == [2]


def test_a_diff_that_takes_too_long_is_given_up(monkeypatch):
    # Backwards, with every line coming back 31 times: each match is one line long, and difflib
    # looks through all of it again after each.
    old = [str(n % 97) for n in range(3000)]
    monkeypatch.setattr(doc_pages, "DIFF_SECONDS", 0.02)
    text, added, removed = doc_pages.unified("\n".join(old), "\n".join(old[::-1]), "v1", "v2")
    assert "Too long to compare" in text and (added, removed) == (0, 0)
    monkeypatch.undo()
    text, added, removed = doc_pages.unified("a\nb", "a\nc", "v1", "v2")
    assert (added, removed) == (1, 1) and "+c" in text


def test_a_page_of_thousands_of_links_opens_quickly(client, alex):
    def body(n: int) -> str:
        return " ".join(f"[[doc:{k:012d}]]" for k in range(n))

    assert_reads_once(doc_pages.embeds_in, body, 25_000)
    found = doc_pages.embeds_in(body(25_000))
    assert len(found["docs"]) == doc_pages.MAX_EMBEDS and found["docs"][0] == "0" * 12


def test_sheets_that_share_a_name_are_compared_once_each(monkeypatch):
    tables = [["S", [["a"]]], ["S", [["b"]]], ["T", [["c"]]]]
    assert doc_threads._by_name(tables) == {"S": [["a"]], "S (2)": [["b"]], "T": [["c"]]}


def test_a_compare_lists_a_bounded_number_of_cells(client, alex, monkeypatch):
    doc = _ok(client.post(f"{API}/docs", json={"title": "F", "kind": "file"}, headers=alex))
    url = f"{API}/docs/{doc['id']}"
    for cell in ("1", "2"):
        rows = "\n".join([f"{cell},{cell}"] * 10)
        params = {"filename": "a.csv", "note": "n"}
        _ok(client.post(f"{url}/revisions", params=params, content=rows.encode(), headers=alex))
    monkeypatch.setattr(doc_threads, "MAX_CHANGED_CELLS", 5)
    out = _ok(client.get(f"{url}/revisions/compare", params={"from": 1}, headers=alex))
    assert len(out["sheets"][0]["changed"]) == 5 and out["added"] == 20
    assert "first 5" in out["message"]


def test_the_people_in_a_discussion_are_looked_up_once(client, alex, item, monkeypatch):
    url = f"{API}/items/{item['id']}/comments"
    for n in range(4):
        _ok(client.post(url, json={"body_md": f"{n} @alex and @nobody"}, headers=alex))
    calls = []
    real = comments.access.participant_ids

    def counted(session):
        calls.append(1)
        return real(session)

    monkeypatch.setattr(comments.access, "participant_ids", counted)
    rows = _ok(client.get(url, headers=alex))
    assert [r["mentions"] for r in rows] == [["alex"]] * 4
    assert len(calls) == 1


def test_a_search_scans_for_a_bounded_number_of_words():
    assert slate_db._terms("Red red RED blue") == ["red", "blue"]
    words = [f"w{'o' * n}" for n in range(30)]
    kept = slate_db._terms(" ".join(words))
    assert kept == words[-slate_db.MAX_TERMS :]


def test_a_message_links_a_bounded_number_of_tasks_and_a_thread_reads_its_end(
    client, alex, monkeypatch
):
    body = " ".join(f"#{n:012d}" for n in range(200))
    assert len(chat.item_refs(body)) == chat.MAX_REFS
    monkeypatch.setattr(chat, "MAX_REPLIES", 2)
    url = f"{API}/channels/general/messages"
    root = _ok(client.post(url, json={"body_md": "root"}, headers=alex))
    for n in range(4):
        _ok(client.post(url, json={"body_md": f"{n}", "parent_id": root["id"]}, headers=alex))
    rows = _ok(client.get(f"{API}/messages/{root['id']}/thread", headers=alex))
    assert [m["body_md"] for m in rows] == ["root", "2", "3"]


# --- exports, feeds, counters --------------------------------------------------------------------


def test_one_audit_export_at_a_time_and_only_so_long(client, alex, item, monkeypatch):
    from slate.api import permissions
    from slate.service import audit

    whole = client.get(f"{API}/audit.csv", headers=alex).text
    monkeypatch.setattr(audit, "EXPORT_CHARS", 200)
    monkeypatch.setattr(audit, "MAX_PAGE", 2)
    part = client.get(f"{API}/audit.csv", headers=alex).text
    assert part.count("\n") == 3 < whole.count("\n")  # the header and one page
    monkeypatch.setattr(permissions._exporting, "each", 0)
    assert client.get(f"{API}/audit.csv", headers=alex).status_code == 429


def test_a_calendar_feed_answers_a_few_times_a_minute(client, alex, todo):
    task = {
        "list_id": todo["id"],
        "title": "Pay é" * 40,
        "due_at": "2026-12-01",
        "body_md": "ü" * 5000,
    }
    _ok(client.post(f"{API}/items", json={**task, "assignees": ["alex"]}, headers=alex))
    feed = _ok(client.post(f"{API}/me/calendar-feed", headers=alex))
    path = httpx.URL(feed["url"]).path
    answers = [client.get(path) for _ in range(11)]
    assert [a.status_code for a in answers] == [200] * 10 + [429]
    text = answers[0].text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    unfolded = text.replace("\r\n ", "")
    assert (
        "SUMMARY:" + "Pay é" * 40 in unfolded and "DESCRIPTION:" + "ü" * 1000 + "\r\n" in unfolded
    )


def test_a_number_no_column_holds_is_a_bad_request(client, alex):
    r = client.get(f"{API}/items", params={"offset": 2**70}, headers=alex)
    assert r.status_code == 422, r.text


def test_one_callers_errors_do_not_turn_the_public_verdict(client, alex):
    monitor.calls.reset()
    try:
        monitor.calls.record("t1", "a1", "GET /x", 1.0, status=500)
        monitor.calls.record("t2", "a1", "GET /x", 1.0, status=503)
        checks = {c["key"]: c for c in _ok(client.get(f"{API}/health", headers=alex))["checks"]}
        assert checks["agents:errors"]["status"] == "warn"
        assert checks["agents:errors"]["detail"].startswith("1 server")
        monitor.calls.record("t3", "a2", "GET /x", 1.0, status=500)
        checks = {c["key"]: c for c in _ok(client.get(f"{API}/health", headers=alex))["checks"]}
        assert checks["agents:errors"]["status"] == "fail"
    finally:
        monitor.calls.reset()


def test_made_up_methods_share_one_latency_line(client):
    fastlane.stats.reset()
    for method in ("PROPFIND", "SEARCH", "LOCK"):
        assert client.request(method, f"{API}/items").status_code == 405
    lines = [k for k in fastlane.stats._samples if k.endswith("/items")]
    assert lines == [f"OTHER {API}/items"]


# --- what goes out -------------------------------------------------------------------------------


def test_slow_webhooks_of_one_author_stop_being_waited_for(monkeypatch):
    monkeypatch.setattr(automations, "_sending", {})
    automations._sending["a"] = automations.deque([(time.monotonic(), 61.0)])
    assert automations._spent("a") >= automations.AUTHOR_SECONDS
    assert automations._spent("b") == 0
    monkeypatch.setattr(automations, "AUTHOR_WINDOW", -1.0)
    assert automations._spent("a") == 0


def test_a_push_address_uses_the_usual_port(client, alex):
    from test_push import Browser

    for host, status in (
        ("push.example.com:8443", 422),
        ("u:p@push.example.com", 422),
        ("push.example.com:443", 201),
        ("Push.example.com", 201),
    ):
        body = Browser(f"https://{host}/send/abc").body()
        r = client.post(f"{API}/push/subscriptions", json=body, headers=alex)
        assert r.status_code == status, (host, r.text)


def test_an_answer_is_read_as_sent_and_only_so_far(monkeypatch):
    import gzip

    asked = []

    def answer(request):
        asked.append(request.headers["accept-encoding"])
        body = gzip.compress(b"0" * 50_000_000)
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(body)
        )

    with outbound.local_client(timeout=ARRIVES, transport=httpx.MockTransport(answer)) as client:
        assert len(client.get("http://127.0.0.1:1/").content) < 100_000  # never inflated
    assert asked == ["identity"]
    huge = httpx.MockTransport(
        lambda _: httpx.Response(200, stream=httpx.ByteStream(b"0" * 2_000_000))
    )
    with (
        outbound.local_client(timeout=ARRIVES, transport=huge) as client,
        pytest.raises(httpx.ReadError, match="too long"),
    ):
        client.get("http://127.0.0.1:1/")


def test_a_model_answer_is_read_in_one_pass():
    def read(raw: str) -> None:
        with pytest.raises(ValueError):
            aiadd._extract_json(raw)

    assert_reads_once(read, lambda n: "<think>" * n, 16_000)
    assert_reads_once(read, lambda n: "```" + " " * n, 60_000)
    assert_reads_once(read, lambda n: "{" * n, 60_000)
    want = {"title": "t"}
    text = json.dumps(want)
    for raw in (
        text,
        f"<think>a {{ b</think>{text}",
        f"<THINK>x</THINK><think>y</think> Sure:\n```json\n{text}\n```\nDone",
        f"Here you go: {text}. Bye",
        f"```\n{text}\n```",
    ):
        assert aiadd._extract_json(raw) == want, raw


def test_a_push_pass_takes_turns_between_accounts(client, alex, db, make_account):
    from datetime import timedelta

    from sqlalchemy import select

    from slate.models import Event, PushDelivery, utcnow
    from slate.service import push

    now = utcnow()
    ids = {}
    for name in ("busy", "quiet"):
        ids[name] = make_account(name, ("write",), kind="person")[0]["id"]
    events = list(db.scalars(select(Event.id).limit(6)))
    wanted = [("busy", n) for n in range(5)] + [("quiet", 9)]
    for name, n in wanted:
        db.add(
            PushDelivery(
                subscription_id=f"{name}{n}",
                event_id=events[min(n, 5)],
                account_id=ids[name],
                kind="notification",
                state="pending",
                next_attempt_at=now - timedelta(minutes=10 - n),
                expires_at=now + timedelta(hours=1),
            )
        )
    db.commit()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(push, "DELIVERY_BATCH", 2)
        push._drain(db, lambda *_: (201, "", None), now)
    taken = db.scalars(select(PushDelivery).where(PushDelivery.state != "pending")).all()
    assert {r.account_id for r in taken} == set(ids.values())


def test_no_credential_in_an_address_reaches_the_access_log():
    import logging

    from slate.api.events import RedactTokens

    for path, kept in (
        (f"{API}/events/stream?token=slate_abc_def&since=0", "stream?token=REDACTED&since=0"),
        (f"{API}/feeds/ics/feed_abc_def?scope=all", "/feeds/ics/REDACTED?scope=all"),
        (f"{API}/items?limit=5", "/items?limit=5"),
    ):
        record = logging.LogRecord("x", 20, "", 0, "%s %s", ("GET", path), None)
        RedactTokens().filter(record)
        assert record.getMessage().endswith(kept) and "abc" not in record.getMessage()
