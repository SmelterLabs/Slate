"""GET /api/v1/events/stream (SSE) and GET /api/v1/events (polling fallback).

SSE tests run against a real uvicorn server in a thread: httpx's ASGITransport and Starlette's
TestClient both wait for the whole response body, which never ends for a stream. The server
uses a file database (the shared in-memory one would put the test's and the server's sessions
on one connection, so one side's rollback would undo the other's writes).
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import pytest
import uvicorn
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from measure import ARRIVES, quickest, until, wait_until
from slate import db as slate_db
from slate import wire
from slate.api import events as events_api
from slate.app import create_app
from slate.db import Base, make_engine
from slate.models import Event, Source
from slate.service import accounts
from slate.service.bus import bus
from slate.service.core import Actor, apply_change

API = "/api/v1"


# --- fixtures ------------------------------------------------------------------------------


@dataclass
class Live:
    url: str
    Session: sessionmaker
    actor: Actor  # alex (admin)
    admin_token: str
    server: uvicorn.Server
    thread: threading.Thread

    def client(self) -> httpx.AsyncClient:
        """A client that waits out a busy machine; httpx gives up after 5 s by default. What a
        stream must do in time is checked per message (`Stream.next`)."""
        return httpx.AsyncClient(base_url=self.url, timeout=60)

    def token(self, handle: str, scopes=("read",)) -> str:
        with self.Session() as s:
            acct = accounts.create_account(
                s, self.actor, handle=handle, display_name=handle.title(), kind="agent"
            )
            _, plaintext = accounts.create_token(s, self.actor, account_id=acct.id, scopes=scopes)
        return plaintext

    def ping(self, n: int = 1, item_id: str | None = None, type_: str = "test.pinged") -> list:
        """Write `n` event-only changes through the service layer; return their ids."""
        ids = []
        with self.Session() as s:
            for i in range(n):
                with apply_change(s, self.actor) as cx:
                    ev = cx.record(type_, item_id=item_id, after={"n": i})
                ids.append(ev.id)
        return ids


@pytest.fixture
def live(tmp_path, monkeypatch) -> Live:
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'live.db').as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(slate_db, "SessionLocal", Session)

    with Session() as s:
        account, _, admin_token = accounts.bootstrap(s, handle="alex", display_name="Alex")
    actor = Actor(account_id=account.id, source=Source.api)

    config = uvicorn.Config(
        create_app(),
        host="127.0.0.1",
        port=0,
        http=wire.Protocol,  # as `slate serve` runs it
        log_config=None,
        timeout_graceful_shutdown=1,
        # uvicorn drops an idle connection after 5 s, which can race a slow test's next request.
        timeout_keep_alive=60,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_until(lambda: server.started, "uvicorn")
    port = server.servers[0].sockets[0].getsockname()[1]

    yield Live(f"http://127.0.0.1:{port}", Session, actor, admin_token, server, thread)

    server.should_exit = True
    thread.join(ARRIVES)
    engine.dispose()


@dataclass
class Msg:
    id: str | None
    event: str | None
    data: dict | None
    comment: str | None
    retry: str | None = None


async def _messages(resp: httpx.Response) -> AsyncIterator[Msg]:
    fields: dict[str, str] = {}
    comment = None
    async for line in resp.aiter_lines():
        if line == "":
            if fields or comment is not None:
                data = json.loads(fields["data"]) if "data" in fields else None
                yield Msg(
                    fields.get("id"),
                    fields.get("event"),
                    data,
                    comment,
                    fields.get("retry"),
                )
            fields, comment = {}, None
        elif line.startswith(":"):
            comment = line[1:].strip()
        else:
            key, _, value = line.partition(":")
            fields[key] = value.removeprefix(" ")


class Stream:
    """An open SSE connection. `event()` skips control frames; `ready()` waits for live mode."""

    def __init__(self, resp: httpx.Response) -> None:
        self.resp = resp
        self._it = _messages(resp)
        self.last_ready: Msg | None = None

    async def next(self, timeout: float = ARRIVES) -> Msg:
        return await asyncio.wait_for(anext(self._it), timeout)

    async def ready(self, timeout: float = ARRIVES) -> list[Msg]:
        """Read until the `ready` event; return the replayed events before it."""
        replayed = []
        while True:
            m = await self.next(timeout)
            if m.event == "ready" or m.comment == "ready":
                self.last_ready = m
                return replayed
            if m.event and m.event != "heartbeat":
                replayed.append(m)

    async def event(self, timeout: float = ARRIVES) -> Msg:
        while True:
            m = await self.next(timeout)
            if m.event and m.event not in ("ready", "heartbeat"):
                return m


async def _open(client: httpx.AsyncClient, stack, url: str, **kw) -> Stream:
    resp = await stack.enter_async_context(client.stream("GET", url, **kw))
    assert resp.status_code == 200, await resp.aread()
    assert resp.headers["content-type"].startswith("text/event-stream")
    return Stream(resp)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- stream: live delivery -----------------------------------------------------------------


async def test_a_change_reaches_an_open_board_within_a_second(live):
    """The write and its way to the board together: AGENTS.md, "Live or nothing"."""
    async with live.client() as client, AsyncExitStack() as stack:
        reader = live.token("reader")
        stream = await _open(client, stack, f"{API}/events/stream", headers=_bearer(reader))
        await stream.ready()

        async def change() -> None:
            (sent,) = live.ping()
            assert (await stream.event()).id == sent

        await quickest(change, within=1)


async def test_a_service_change_reaches_the_stream(live):
    reader = live.token("reader")
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(client, stack, f"{API}/events/stream", headers=_bearer(reader))
        assert await stream.ready() == []

        with live.Session() as s:
            acct = accounts.create_account(
                s, live.actor, handle="agent", display_name="Agent", kind="agent"
            )
        msg = await stream.event()

        with live.Session() as s:
            ev = s.scalar(select(Event).where(Event.subject_id == acct.id))
        assert msg.event == "account.created"
        assert msg.id == ev.id
        assert msg.data["id"] == ev.id
        assert msg.data["type"] == "account.created"
        assert msg.data["subject_id"] == acct.id
        assert msg.data["actor_id"] == live.actor.account_id


async def test_two_streams_both_see_a_third_partys_change(live):
    a, b = live.token("alpha"), live.token("bravo")
    async with live.client() as client, AsyncExitStack() as stack:
        sa = await _open(client, stack, f"{API}/events/stream", headers=_bearer(a))
        sb = await _open(client, stack, f"{API}/events/stream", headers=_bearer(b))
        await sa.ready()
        await sb.ready()

        # The third party writes through the REST API.
        r = await client.post(
            f"{API}/accounts",
            json={"handle": "agent2", "display_name": "Agent 2", "kind": "agent"},
            headers=_bearer(live.admin_token),
        )
        assert r.status_code == 201
        ma, mb = await asyncio.gather(sa.event(), sb.event())
        assert ma.event == mb.event == "account.created"
        assert ma.id == mb.id
        assert ma.data["subject_id"] == r.json()["id"]


async def test_type_and_item_id_filters(live):
    reader = live.token("reader")
    async with live.client() as client, AsyncExitStack() as stack:
        by_type = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"type": "test.b,test.c"},
            headers=_bearer(reader),
        )
        by_item = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"item_id": "item0000001"},
            headers=_bearer(reader),
        )
        await by_type.ready()
        await by_item.ready()

        live.ping(type_="test.a", item_id="item0000001")
        b = live.ping(type_="test.b")[0]
        c = live.ping(type_="test.c", item_id="item0000002")[0]

        assert [(await by_type.event()).id for _ in range(2)] == [b, c]
        assert (await by_item.event()).event == "test.a"
        with pytest.raises(TimeoutError):
            await by_item.event(timeout=0.3)


# --- stream: catch-up ----------------------------------------------------------------------


async def test_since_replays_missed_events_once_then_continues_live(live):
    reader = live.token("reader")
    first, *missed = live.ping(4)
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(
            client, stack, f"{API}/events/stream", params={"since": first}, headers=_bearer(reader)
        )
        replayed = await stream.ready()
        assert [m.id for m in replayed] == missed

        new = live.ping(2)
        assert [(await stream.event()).id for _ in range(2)] == new
        with pytest.raises(TimeoutError):
            await stream.event(timeout=0.3)


async def test_last_event_id_header_wins_over_since(live):
    """EventSource reconnects to the same URL (old `since`) plus the newer Last-Event-ID."""
    reader = live.token("reader")
    ids = live.ping(4)
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"since": ids[0]},
            headers={**_bearer(reader), "Last-Event-ID": ids[2]},
        )
        assert [m.id for m in await stream.ready()] == [ids[3]]


async def test_catch_up_has_no_gap_or_duplicate_across_the_subscribe_replay_seam(live, monkeypatch):
    """Writes land after the stream subscribed but before its replay query (so they are in
    both the replay and the bus queue), and after the query (bus only). Each arrives once."""
    reader = live.token("reader")
    (start,) = live.ping(1)
    original = events_api._read_page
    calls = []

    def racing_read_page(since, filters, gate=None):
        calls.append(since)
        if len(calls) > 1:
            return original(since, filters, gate)
        live.ping(3)  # committed and published after subscribe, before the query
        page = original(since, filters, gate)
        live.ping(3)  # after the query: only the bus has these
        return page

    monkeypatch.setattr(events_api, "_read_page", racing_read_page)
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(
            client, stack, f"{API}/events/stream", params={"since": start}, headers=_bearer(reader)
        )
        got = [m.id for m in await stream.ready()]
        assert len(got) == 3
        while len(got) < 6:
            got.append((await stream.event()).id)
        with pytest.raises(TimeoutError):
            await stream.event(timeout=0.3)

    with live.Session() as s:
        expected = list(s.scalars(select(Event.id).where(Event.id > start).order_by(Event.id)))
    assert got == expected
    assert len(expected) == 6


async def test_subscriber_that_overflows_resyncs_from_the_database(live, monkeypatch):
    monkeypatch.setattr(bus, "_max_queue", 2)
    reader = live.token("reader")
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(client, stack, f"{API}/events/stream", headers=_bearer(reader))
        await stream.ready()
        # One change, 30 events: all 30 publishes land on the server loop before the stream
        # coroutine runs again, so its 2-slot queue overflows.
        with live.Session() as s, apply_change(s, live.actor) as cx:
            ids = [cx.record("test.pinged", after={"n": n}) for n in range(30)]
        ids = [e.id for e in ids]
        got = [(await stream.event()).id for _ in range(30)]
        assert got == ids
        with pytest.raises(TimeoutError):
            await stream.event(timeout=0.3)


async def test_since_zero_replays_everything_the_reader_may_see(live):
    """The replay is the event list: other accounts' personal events stay out of both."""
    reader = live.token("reader")
    async with live.client() as client, AsyncExitStack() as stack:
        listed = await client.get(
            f"{API}/events",
            params={"since": "0", "limit": 1000},
            headers={"Authorization": f"Bearer {reader}"},
        )
        all_ids = [e["id"] for e in listed.json()["events"]]
        assert all_ids
        stream = await _open(
            client, stack, f"{API}/events/stream", params={"since": "0"}, headers=_bearer(reader)
        )
        assert [m.id for m in await stream.ready()] == all_ids


# --- stream: connection lifecycle and auth -------------------------------------------------


async def test_disconnect_unsubscribes(live):
    reader = live.token("reader")
    base = bus.subscriber_count
    async with (
        live.client() as client,
        client.stream("GET", f"{API}/events/stream", headers=_bearer(reader)) as resp,
    ):
        await Stream(resp).ready()
        assert bus.subscriber_count == base + 1
    await until(lambda: bus.subscriber_count == base, "the stream to let go")


@pytest.mark.parametrize(
    ("params", "headers"),
    [
        ({}, {}),
        ({"token": "nope"}, {}),
        ({"token": "slate_AAAAAAAAAAAA_" + "x" * 43}, {}),
        ({}, {"Authorization": "Bearer nope"}),
        ({}, {"Authorization": "Basic abc"}),
    ],
)
async def test_stream_auth_failure_is_401_before_any_stream(live, params, headers):
    async with (
        live.client() as client,
        client.stream("GET", f"{API}/events/stream", params=params, headers=headers) as resp,
    ):
        assert resp.status_code == 401
        assert not resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers["WWW-Authenticate"] == "Bearer"


async def test_revoked_token_cannot_open_a_stream(live):
    reader = live.token("reader")
    token_id = reader.split("_")[1]
    async with live.client() as client:
        r = await client.delete(f"{API}/tokens/{token_id}", headers=_bearer(reader))
        assert r.status_code == 204
        async with client.stream("GET", f"{API}/events/stream", headers=_bearer(reader)) as resp:
            assert resp.status_code == 401


async def test_query_token_is_refused_and_never_logged(live, caplog):
    reader = live.token("reader")
    caplog.set_level(logging.DEBUG)
    async with live.client() as client:
        async with client.stream("GET", f"{API}/events/stream", params={"token": reader}) as r:
            assert r.status_code == 401
        async with client.stream("GET", f"{API}/checkin/stream", params={"token": reader}) as r:
            assert r.status_code == 401
        async with client.stream("GET", f"{API}/events/stream", params={"token": "bad"}) as r:
            assert r.status_code == 401
    await asyncio.sleep(0.1)
    access = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert any("/events/stream" in line for line in access)
    # httpx/httpcore are this test's own client logging the URL it sent; skip them.
    server = " ".join(
        r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))
    )
    assert reader not in server
    assert "token=bad" not in server


def test_invalid_since_is_422(client):
    tok = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    r = client.get(
        f"{API}/events/stream",
        params={"since": "not an id!"},
        headers=_bearer(tok.json()["token"]),
    )
    assert r.status_code == 422


# --- polling -------------------------------------------------------------------------------


@pytest.fixture
def admin(client) -> dict[str, str]:
    r = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    return _bearer(r.json()["token"])


def _ping(db, n: int, type_: str = "test.pinged", item_id: str | None = None) -> list[str]:
    account = db.scalar(select(Event.actor_id).limit(1))
    actor = Actor(account_id=account, source=Source.api)
    out = []
    for i in range(n):
        with apply_change(db, actor) as cx:
            ev = cx.record(type_, item_id=item_id, after={"n": i})
        out.append(ev.id)  # assigned at flush, so read it after the block
    return out


def test_polling_pages_in_id_order(client, admin, db):
    all_ids = list(db.scalars(select(Event.id).order_by(Event.id)))  # bootstrap's two
    all_ids += _ping(db, 5)

    seen, since = [], None
    while True:
        params = {"limit": 3} | ({"since": since} if since else {})
        page = client.get(f"{API}/events", params=params, headers=admin).json()
        seen += [e["id"] for e in page["events"]]
        since = page["next_since"]
        if not page["has_more"]:
            break
    assert seen == all_ids

    empty = client.get(f"{API}/events", params={"since": since}, headers=admin).json()
    assert empty == {"events": [], "next_since": since, "has_more": False}


def test_polling_payload_matches_the_stream_shape(client, admin, db):
    (eid,) = _ping(db, 1, item_id="item0000001")
    ev = client.get(f"{API}/events", params={"item_id": "item0000001"}, headers=admin).json()
    assert ev["events"] == [
        {
            "id": eid,
            "type": "test.pinged",
            "item_id": "item0000001",
            "subject_id": "item0000001",
            "actor_id": ev["events"][0]["actor_id"],
            "source": "api",
            "field": None,
            "before": None,
            "after": {"n": 0},
            "session_ref": None,
            "at": ev["events"][0]["at"],
        }
    ]


def test_polling_filters(client, admin, db):
    a = _ping(db, 2, type_="test.a")
    b = _ping(db, 1, type_="test.b", item_id="item0000001")
    _ping(db, 1, type_="test.c")

    def ids(**params):
        r = client.get(f"{API}/events", params=params, headers=admin)
        return [e["id"] for e in r.json()["events"]]

    assert ids(type="test.a,test.b") == a + b
    assert ids(item_id="item0000001") == b
    assert ids(type="test.a", since=a[0]) == a[1:]


@pytest.mark.parametrize("limit", [0, 1001])
def test_polling_limit_bounds(client, admin, limit):
    assert client.get(f"{API}/events", params={"limit": limit}, headers=admin).status_code == 422


def test_polling_requires_read_token(client, admin):
    assert client.get(f"{API}/events").status_code == 401
    assert client.get(f"{API}/events", headers=_bearer("nope")).status_code == 401


def test_event_endpoints_are_in_openapi(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert f"{API}/events" in paths
    assert f"{API}/events/stream" in paths


# --- stream: ready/heartbeat frames, durable SQLite wake & generation resets --------------


async def test_stream_emits_visible_ready_and_heartbeat_events_without_id(live, monkeypatch):
    monkeypatch.setattr(events_api, "PING_SECONDS", 0.08)
    reader = live.token("my-agent")
    (tip,) = live.ping(1)
    with live.Session() as s:
        first_id = s.scalar(select(Event.id).order_by(Event.id).limit(1))

    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"controls": "true"},
            headers=_bearer(reader),
        )
        first = await stream.next()
        assert first.event == "ready"
        assert first.id is None
        assert first.comment is None
        assert first.retry == str(events_api.RETRY_MS)
        assert first.data == {"cursor": tip, "generation": first_id, "reset": False}

        hb = await stream.next()
        assert hb.event == "heartbeat"
        assert hb.id is None
        assert hb.comment is None
        assert hb.data == {"cursor": tip, "generation": first_id}


async def test_legacy_stream_without_controls_emits_comments_so_older_clients_only_yield_events(
    live, monkeypatch
):
    """Older copies of slate_client.py parse every `data:` block without checking `event:`.
    Without `controls=true` (or `generation`), control frames stay `: ready` and `: heartbeat`
    SSE comments so an older data-only parser never receives `{cursor, generation}` as an event."""
    monkeypatch.setattr(events_api, "PING_SECONDS", 0.08)
    reader = live.token("my-agent")
    live.ping(1)

    async with live.client() as client, AsyncExitStack() as stack:
        resp = await stack.enter_async_context(
            client.stream("GET", f"{API}/events/stream", headers=_bearer(reader))
        )
        assert resp.status_code == 200
        lines_iter = resp.aiter_lines()

        # Simulate the exact pre-opt-in `Slate.stream()` parser (`if line.startswith("data:")`)
        # across initial ready, an idle heartbeat tick, and a real event.
        saw_ready_comment = False
        saw_heartbeat_comment = False
        yielded_data: list[dict] = []
        data_buf: list[str] = []

        async def next_line() -> str:
            return await asyncio.wait_for(anext(lines_iter), ARRIVES)

        while not (saw_ready_comment and saw_heartbeat_comment):
            line = await next_line()
            if line == ": ready":
                saw_ready_comment = True
            elif line == ": heartbeat":
                saw_heartbeat_comment = True
            elif line.startswith("data:"):
                data_buf.append(line[5:].strip())
            elif not line and data_buf:
                yielded_data.append(json.loads("\n".join(data_buf)))
                data_buf = []

        assert yielded_data == []
        (expected_id,) = live.ping(1, type_="test.legacy_ok")
        while not yielded_data:
            line = await next_line()
            if line.startswith("data:"):
                data_buf.append(line[5:].strip())
            elif not line and data_buf:
                yielded_data.append(json.loads("\n".join(data_buf)))
                data_buf = []

        assert len(yielded_data) == 1
        assert yielded_data[0]["id"] == expected_id
        assert yielded_data[0]["type"] == "test.legacy_ok"


async def test_stream_reads_durable_sqlite_log_on_wake_and_out_of_band_commit(live, monkeypatch):
    monkeypatch.setattr(events_api, "PING_SECONDS", 0.1)
    reader = live.token("my-agent")
    async with live.client() as client, AsyncExitStack() as stack:
        stream = await _open(client, stack, f"{API}/events/stream", headers=_bearer(reader))
        await stream.ready()

        # 1. Simulate post-commit bus payload failure where only bus.wake() fires:
        monkeypatch.setattr(bus, "publish", lambda _msg: None)
        with live.Session() as s:
            with apply_change(s, live.actor) as cx:
                recorded = cx.record("test.durable_wake", after={"step": 1})
            expected_1 = recorded.id
        bus.wake()
        got1 = await stream.event()
        assert got1.id == expected_1
        assert got1.event == "test.durable_wake"

        # 2. Out-of-band SQLite commit with zero bus notification is caught on heartbeat tick:
        with live.Session() as s:
            with apply_change(s, live.actor) as cx:
                recorded2 = cx.record("test.durable_heartbeat", after={"step": 2})
            expected_2 = recorded2.id
        got2 = await stream.event()
        assert got2.id == expected_2
        assert got2.event == "test.durable_heartbeat"


async def test_stream_resets_cleanly_on_stale_cursor_or_restored_db_generation(
    live, tmp_path, monkeypatch
):
    import sqlite3

    monkeypatch.setattr(events_api, "PING_SECONDS", 0.08)
    reader = live.token("my-agent")
    ids = live.ping(2)
    with live.Session() as s:
        first_id = s.scalar(select(Event.id).order_by(Event.id).limit(1))

    # Take an online backup at `ids[-1]` before writing post-backup events.
    live_db_path = live.Session.kw["bind"].url.database
    backup_path = tmp_path / "backup.db"
    src_con = sqlite3.connect(live_db_path)
    bkp_con = sqlite3.connect(backup_path)
    with bkp_con:
        src_con.backup(bkp_con)
    bkp_con.close()
    src_con.close()

    async with live.client() as client, AsyncExitStack() as stack:
        # 1. Stale cursor not present in `events` -> ready(reset=True), no bogus replay.
        stale = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"since": "ZZZZZZZZZZZZ", "controls": "true"},
            headers=_bearer(reader),
        )
        assert await stale.ready() == []
        assert stale.last_ready is not None
        assert stale.last_ready.data == {
            "cursor": ids[-1],
            "generation": first_id,
            "reset": True,
        }

        # 2. Mismatched generation query parameter -> ready(reset=True) (generation opts in).
        wrong_gen = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"since": ids[0], "generation": "000000000001"},
            headers=_bearer(reader),
        )
        assert await wrong_gen.ready() == []
        assert wrong_gen.last_ready is not None
        assert wrong_gen.last_ready.data["reset"] is True

        # 3. Live stream open across a post-backup write and subsequent DB restore:
        active = await _open(
            client,
            stack,
            f"{API}/events/stream",
            params={"controls": "true"},
            headers=_bearer(reader),
        )
        await active.ready()
        (post_backup_id,) = live.ping(1)
        assert (await active.event()).id == post_backup_id

        # Restore the pre-write backup into the live SQLite database.
        bkp_con = sqlite3.connect(backup_path)
        dst_con = sqlite3.connect(live_db_path)
        with dst_con:
            bkp_con.backup(dst_con)
        dst_con.close()
        bkp_con.close()

        # Next heartbeat tick sees `post_backup_id` is gone from SQLite and emits ready(reset=True).
        while True:
            msg = await active.next()
            if msg.event == "ready":
                assert msg.data == {
                    "cursor": ids[-1],
                    "generation": first_id,
                    "reset": True,
                }
                break
