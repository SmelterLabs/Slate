"""Stopping the server while agents wait: each parked request is answered at once, with what it
would have got when its time ran out, so the process ends instead of waiting for them."""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest

from slate.api import longpoll
from slate.service import access
from slate.service.bus import EventBus, bus
from test_api_events import API, _bearer, live  # noqa: F401 (live is a fixture)

REST_WAIT, MCP_WAIT = 60, 25  # the longest each door allows
STOPPED_WITHIN = 20  # less than either, and generous: a busy machine is not a failure


def _mcp(name: str, params: dict) -> dict:
    call = {"name": name, "arguments": params}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}


async def _parked(n: int) -> None:
    for _ in range(1000):
        if longpoll.waits._held.total() == n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{longpoll.waits._held.total()} of {n} requests are waiting")


async def _stop(live) -> None:  # noqa: F811
    live.server.config.timeout_graceful_shutdown = None  # as `slate serve`: no limit
    live.server.should_exit = True
    await asyncio.to_thread(live.thread.join, STOPPED_WITHIN)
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
    assert await asyncio.wait_for(waiting, STOPPED_WITHIN) is None
    assert looks == [1]  # not one more: a task taken now would have no server to report to
    # A request that was still on its way in is answered from its first look.
    late = longpoll.wait_async(lambda: looks.append(2), 60, db)
    assert await asyncio.wait_for(late, STOPPED_WITHIN) is None
    assert looks == [1, 2]


async def test_a_wait_in_a_thread_ends_too(db):
    looks = []
    waiting = asyncio.create_task(
        asyncio.to_thread(longpoll.wait_sync, lambda: looks.append(1), 60, db)
    )
    await _parked(1)
    bus.stop()
    assert await asyncio.wait_for(waiting, STOPPED_WITHIN) is None
    assert looks == [1]


async def test_a_stop_still_refuses_a_revoked_caller(db, monkeypatch):
    def gone(session):
        raise access.Forbidden("this token no longer works")

    waiting = asyncio.create_task(longpoll.wait_async(lambda: None, 60, db))
    await _parked(1)
    monkeypatch.setattr(access, "refresh", gone)
    bus.stop()
    with pytest.raises(access.Forbidden):
        await asyncio.wait_for(waiting, STOPPED_WITHIN)


async def test_a_stop_while_an_event_is_judged_still_checks_the_caller(db, monkeypatch):
    def gone(session):
        raise access.Forbidden("this token no longer works")

    def not_theirs(*_):
        bus.stop()
        return False

    monkeypatch.setattr(access, "caller", lambda session: SimpleNamespace(account_id="someone"))
    monkeypatch.setattr(access, "refresh", gone)
    monkeypatch.setattr(longpoll, "_concerns", not_theirs)
    waiting = asyncio.create_task(longpoll.wait_async(lambda: None, 60, db))
    await _parked(1)
    bus.publish({"type": "item.updated"})
    with pytest.raises(access.Forbidden):
        await asyncio.wait_for(waiting, STOPPED_WITHIN)


def test_stopping_wakes_waiters_once():
    own = EventBus()
    seq = own.seq
    woken = []
    thread = threading.Thread(target=lambda: woken.append(own.wait_sync(seq, 60)))
    thread.start()
    own.stop()
    thread.join(STOPPED_WITHIN)
    assert woken == [True] and own.stopping
    own.stop()  # uvicorn tells every open connection
    assert own.seq == seq + 1
