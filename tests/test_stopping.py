"""Stopping the server. While agents wait, each parked request is answered at once, with what it
would have got when its time ran out, so the process ends instead of waiting for them. A request
under way may finish; a client that does not take its answer cannot hold the process up."""

from __future__ import annotations

import asyncio
import json
import re
import socket
import struct
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from measure import ARRIVES, until, wait_until
from slate import cli, wire
from slate.api import longpoll
from slate.service import access
from slate.service.bus import EventBus, bus
from test_api_events import API, _bearer, live  # noqa: F401 (live is a fixture)

REST_WAIT, MCP_WAIT = 60, 25  # the longest each door allows


def _mcp(name: str, params: dict) -> dict:
    call = {"name": name, "arguments": params}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}


async def _parked(n: int) -> None:
    await until(lambda: longpoll.waits._held.total() == n, f"{n} requests to wait")


async def _stop(live) -> None:  # noqa: F811
    live.server.config.timeout_graceful_shutdown = None  # no limit: they end by themselves
    live.server.should_exit = True
    await asyncio.to_thread(live.thread.join, ARRIVES)
    assert not live.thread.is_alive(), "the server is still waiting for a parked request"


async def test_a_stop_answers_every_parked_wait(live):  # noqa: F811
    agent = _bearer(live.token("my-agent", scopes=("read", "write")))
    mcp = {**agent, "Accept": "application/json, text/event-stream"}
    async with live.client() as client:
        since = (await client.get(f"{API}/checkin", headers=agent)).json()["next_since"]
        checkin = {"action": "get", "params": {"since": since, "wait": MCP_WAIT}}
        parked = [
            asyncio.create_task(request)
            for request in (
                client.get(
                    f"{API}/checkin", params={"since": since, "wait": REST_WAIT}, headers=agent
                ),
                client.post(f"{API}/work/next", json={"wait": REST_WAIT}, headers=agent),
                client.post("/mcp?profile=full", json=_mcp("slate_checkin", checkin), headers=mcp),
                client.post(
                    "/mcp?profile=full",
                    json=_mcp("slate_work", {"action": "next", "params": {"wait": MCP_WAIT}}),
                    headers=mcp,
                ),
            )
        ]
        await _parked(len(parked))
        await _stop(live)
        answers = [r.json() for r in await asyncio.gather(*parked)]
    assert [r.result().status_code for r in parked] == [200] * 4
    # The two "nothing yet" answers every client already handles: ask again.
    tools = [json.loads(a["result"]["content"][0]["text"]) for a in answers[2:]]
    assert not any(a["result"].get("isError") for a in answers[2:])
    for news in (answers[0], tools[0]):
        assert news["news"] == [] and news["next_since"] >= since and "queue" in news
    for work in (answers[1], tools[1]):
        assert work.get("item") is None and work.get("lease") is None


async def test_a_stop_takes_no_work_and_starts_no_wait(db):
    looks = []
    waiting = asyncio.create_task(longpoll.wait_async(lambda: looks.append(1), 60, db))
    await _parked(1)
    bus.stop()
    assert await asyncio.wait_for(waiting, ARRIVES) is None
    assert looks == [1]  # not one more: a task taken now would have no server to report to
    # A request that was still on its way in is answered from its first look.
    late = longpoll.wait_async(lambda: looks.append(2), 60, db)
    assert await asyncio.wait_for(late, ARRIVES) is None
    assert looks == [1, 2]


async def test_a_wait_in_a_thread_ends_too(db):
    looks = []
    waiting = asyncio.create_task(
        asyncio.to_thread(longpoll.wait_sync, lambda: looks.append(1), 60, db)
    )
    await _parked(1)
    bus.stop()
    assert await asyncio.wait_for(waiting, ARRIVES) is None
    assert looks == [1]


async def test_a_stop_still_refuses_a_revoked_caller(db, monkeypatch):
    def gone(session):
        raise access.Forbidden("this token no longer works")

    waiting = asyncio.create_task(longpoll.wait_async(lambda: None, 60, db))
    await _parked(1)
    monkeypatch.setattr(access, "refresh", gone)
    bus.stop()
    with pytest.raises(access.Forbidden):
        await asyncio.wait_for(waiting, ARRIVES)


async def test_a_stop_while_an_event_is_judged_still_checks_the_caller(db, monkeypatch):
    def gone(session):
        raise access.Forbidden("this token no longer works")

    async def not_theirs(*_):
        bus.stop()
        return False

    monkeypatch.setattr(access, "caller", lambda session: SimpleNamespace(account_id="someone"))
    monkeypatch.setattr(access, "refresh", gone)
    monkeypatch.setattr(longpoll, "_concerns", not_theirs)
    waiting = asyncio.create_task(longpoll.wait_async(lambda: None, 60, db))
    await _parked(1)
    bus.publish({"type": "item.updated"})
    with pytest.raises(access.Forbidden):
        await asyncio.wait_for(waiting, ARRIVES)


def test_stopping_wakes_waiters_once():
    own = EventBus()
    seq = own.seq
    woken = []
    thread = threading.Thread(target=lambda: woken.append(own.wait_sync(seq, 60)))
    thread.start()
    own.stop()
    thread.join(ARRIVES)
    assert woken == [True] and own.stopping
    own.stop()  # uvicorn tells every open connection
    assert own.seq == seq + 1


def test_a_client_that_takes_nothing_does_not_hold_up_a_stop(live):  # noqa: F811
    """Two downloads are under way when the server stops: one client reads on and gets the whole
    file, the other never reads. Without a limit the second would keep the process for good."""
    auth = _bearer(live.admin_token)
    size = 24 * 1024 * 1024  # more than the sockets on the way can hold
    with httpx.Client(base_url=live.url, headers=auth, timeout=ARRIVES) as client:
        section = client.post(f"{API}/sections", json={"name": "S", "audience": "work"}).json()
        board = client.post(f"{API}/lists", json={"section_id": section["id"], "name": "L"}).json()
        item = client.post(f"{API}/items", json={"list_id": board["id"], "title": "T"}).json()
        file = client.post(
            f"{API}/items/{item['id']}/attachments",
            params={"filename": "big.bin"},
            content=bytes(size),
        ).json()
        path = f"{API}/attachments/{file['id']}"
        host, port = live.url.removeprefix("http://").split(":")
        with socket.create_connection((host, int(port))) as stuck:
            stuck.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nAuthorization: ".encode())
            stuck.sendall(f"{auth['Authorization']}\r\n\r\n".encode())
            assert stuck.recv(12) == b"HTTP/1.1 200"
            live.server.config.timeout_graceful_shutdown = 5
            with client.stream("GET", path) as reading:
                pieces = reading.iter_raw()
                got = len(next(pieces))
                live.server.should_exit = True
                wait_until(lambda: not live.server.servers[0].is_serving(), "the stop to begin")
                got += sum(len(piece) for piece in pieces)
            assert got == size
            live.thread.join(ARRIVES)
            assert not live.thread.is_alive(), "the server still waits for a client that is stuck"


def test_a_stop_ends_before_a_container_is_killed(monkeypatch):
    """`slate serve` sets the limit, and leaves as long again for the engines to finish."""
    ran = {}
    monkeypatch.setattr(uvicorn, "run", lambda *_, **options: ran.update(options))
    assert cli.main(["serve"]) == 0
    assert ran["timeout_graceful_shutdown"] == wire.STOP_SECONDS
    root = Path(__file__).parents[1]
    for name in ("compose.yaml", "deploy/server/compose.yml"):
        grace = re.search(r"stop_grace_period: (\d+)s", (root / name).read_text(encoding="utf-8"))
        assert int(grace[1]) >= 2 * wire.STOP_SECONDS, name


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows fails to accept such a client")
def test_clients_that_leave_at_once_do_not_stop_the_server_listening():
    """asyncio closes the listener on Windows when a client is gone before it is accepted."""
    refused = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body"})

    config = uvicorn.Config(
        app,
        port=0,
        http=wire.Protocol,
        loop="slate.wire:new_loop",
        lifespan="off",
        log_config=None,
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_until(lambda: server.started, "uvicorn")
    port = server.servers[0].sockets[0].getsockname()[1]

    def leave(times: int) -> None:
        for _ in range(times):
            with socket.socket() as client:
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
                try:
                    client.connect(("127.0.0.1", port))
                except OSError as exc:
                    refused.append(exc)

    leaving = [threading.Thread(target=leave, args=(100,)) for _ in range(12)]
    for one in leaving:
        one.start()
    for one in leaving:
        one.join(ARRIVES)
    try:
        assert not refused, f"{len(refused)} refused, first: {refused[0]!r}"
        assert httpx.get(f"http://127.0.0.1:{port}/", timeout=ARRIVES).status_code == 204
    finally:
        server.should_exit = True
        thread.join(ARRIVES)
    assert not thread.is_alive()
