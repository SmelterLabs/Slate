"""GET /checkin/stream: an agent's check-in pushed live (news with why, work hints), resumable
from a cursor and limited to what the token can see. Runs on the real server of
test_api_events (SSE never finishes, so TestClient cannot read it)."""

from __future__ import annotations

import asyncio
import time
from contextlib import AsyncExitStack
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import event as sa_event

from measure import ARRIVES, HELD, quickest, until
from slate import db as slate_db
from slate.api import events as events_api
from slate.models import utcnow
from slate.service import fanout
from slate.service.bus import bus
from slate.service.core import apply_change
from test_api_events import _bearer, _open, live  # noqa: F401 (live is a fixture)

API = "/api/v1"


async def _setup(client: httpx.AsyncClient, admin: str) -> dict:
    h = _bearer(admin)
    section = (
        await client.post(f"{API}/sections", json={"name": "Ops", "audience": "ai"}, headers=h)
    ).json()
    todo = (
        await client.post(
            f"{API}/lists", json={"section_id": section["id"], "name": "Todo"}, headers=h
        )
    ).json()
    return todo


async def _agent(client: httpx.AsyncClient, admin: str, handle: str, **limit) -> tuple[dict, str]:
    h = _bearer(admin)
    acct = (
        await client.post(
            f"{API}/accounts",
            json={"handle": handle, "display_name": handle.title(), "kind": "agent"},
            headers=h,
        )
    ).json()
    body = {"scopes": ["write"], **({"limit": limit} if limit else {})}
    tok = await client.post(f"{API}/accounts/{acct['id']}/tokens", json=body, headers=h)
    assert tok.status_code == 201, tok.text
    return acct, tok.json()["token"]


async def _item(client, admin, list_id, title, **kw) -> dict:
    r = await client.post(
        f"{API}/items", json={"list_id": list_id, "title": title, **kw}, headers=_bearer(admin)
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_assignment_arrives_as_news_and_a_work_hint(live):  # noqa: F811
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        assert await stream.ready(ARRIVES) == []

        item = await _item(client, live.admin_token, todo["id"], "Do it", assignees=["agent"])
        # Both notifications share one deadline after the acknowledged write.
        async with asyncio.timeout(ARRIVES):
            got = [await stream.event(ARRIVES), await stream.event(ARRIVES)]
        kinds = {(m.event, m.data.get("why")) for m in got}
        assert ("news", "assigned") in kinds
        assert ("work", None) in kinds
        hint = next(m for m in got if m.event == "work")
        assert hint.data["item_id"] == item["id"]

        # Taking it: my own events are not news to me, and nothing is hinted.
        r = await client.post(f"{API}/work/next", json={}, headers=_bearer(tok))
        assert r.json()["item"]["id"] == item["id"]
        r = await client.post(
            f"{API}/items/{item['id']}/comments",
            json={"body_md": "how is it going?"},
            headers=_bearer(live.admin_token),
        )
        msg = await stream.event(ARRIVES)
        assert msg.event == "news" and msg.data["why"] == "on_your_item"
        assert msg.data["type"] == "item.commented"


async def test_an_agent_hears_of_a_task_within_a_second(live):  # noqa: F811
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        await stream.ready(ARRIVES)

        async def assign() -> None:
            item = await _item(client, live.admin_token, todo["id"], "Do it", assignees=["agent"])
            got = [await stream.event(), await stream.event()]
            assert {m.event for m in got} == {"news", "work"}
            assert {m.data["item_id"] for m in got} == {item["id"]}

        await quickest(assign, within=1)


async def test_resume_from_last_event_id_replays_what_was_missed(live):  # noqa: F811
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        first = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        await first.ready(ARRIVES)
        a = await _item(client, live.admin_token, todo["id"], "A", assignees=["agent"])
        seen = await first.event(ARRIVES)
        cursor = seen.id

        # Offline: two more things happen.
        b = await _item(client, live.admin_token, todo["id"], "B", assignees=["agent"])
        await client.post(
            f"{API}/items/{a['id']}/comments",
            json={"body_md": "@agent ping"},
            headers=_bearer(live.admin_token),
        )
        again = await _open(
            client,
            stack,
            f"{API}/checkin/stream",
            headers={**_bearer(tok), "Last-Event-ID": cursor},
        )
        replayed = await again.ready(ARRIVES)
        news = [(m.data["why"], m.data.get("item_title")) for m in replayed if m.event == "news"]
        assert ("assigned", "B") in news
        assert ("on_your_item", "A") in news or ("mentioned", "A") in news
        hints = [m.data["item_id"] for m in replayed if m.event == "work"]
        assert len(hints) == len(set(hints))  # one hint per task in a replay
        assert b["id"] in hints


async def test_a_long_replay_that_concerns_nobody_keeps_the_stream_alive(
    live,  # noqa: F811
    monkeypatch,
):
    """An agent back after weeks replays thousands of events that say nothing to it. Silence that
    long reads as a dead connection, and the client would start the same replay over for ever."""
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        for n in range(3):
            await _item(client, live.admin_token, todo["id"], f"Not yours {n}")
        monkeypatch.setattr(events_api, "PING_SECONDS", 0)
        before_ready: list[str] = []
        async with (
            asyncio.timeout(ARRIVES),
            client.stream("GET", f"{API}/checkin/stream?since=0", headers=_bearer(tok)) as r,
        ):
            async for line in r.aiter_lines():
                if line.strip() == ": ready":
                    break
                before_ready.append(line.strip())
        assert ": heartbeat" in before_ready


async def test_pool_hints_follow_list_limits(live):  # noqa: F811
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        other = (
            await client.post(
                f"{API}/lists",
                json={"section_id": todo["section_id"], "name": "Secret"},
                headers=_bearer(live.admin_token),
            )
        ).json()
        _, tok = await _agent(client, live.admin_token, "agent", list_ids=[todo["id"]])
        stream = await _open(
            client, stack, f"{API}/checkin/stream", params={"pool": "true"}, headers=_bearer(tok)
        )
        await stream.ready(ARRIVES)
        await _item(client, live.admin_token, other["id"], "hidden")
        visible = await _item(client, live.admin_token, todo["id"], "open to anyone")
        msg = await stream.event(ARRIVES)
        assert msg.event == "work" and msg.data["item_id"] == visible["id"]
        # Events come in order, so if the next one is this task's, nothing was sent for "hidden",
        # however slow the machine is.
        last = await _item(client, live.admin_token, todo["id"], "open too")
        msg = await stream.event(ARRIVES)
        assert msg.event == "work" and msg.data["item_id"] == last["id"]
        try:
            extra = await stream.event(timeout=0.3)
        except TimeoutError:
            extra = None
        assert extra is None


async def test_checkin_wait_returns_as_soon_as_news_arrives(live):  # noqa: F811
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        since = (await client.get(f"{API}/checkin", headers=_bearer(tok))).json()["next_since"]

        async def later():
            await asyncio.sleep(0.3)
            await _item(client, live.admin_token, todo["id"], "ping", assignees=["agent"])

        start = time.monotonic()
        task = asyncio.create_task(later())
        r = await client.get(
            f"{API}/checkin", params={"since": since, "wait": 2 * ARRIVES}, headers=_bearer(tok)
        )
        await task
        assert r.status_code == 200, r.text
        assert [n["why"] for n in r.json()["news"]] == ["assigned"]
        assert time.monotonic() - start < ARRIVES  # it did not wait out `wait`

        # Nothing new: it waits out `wait` and answers empty.
        start = time.monotonic()
        r = await client.get(
            f"{API}/checkin",
            params={"since": r.json()["next_since"], "wait": 1},
            headers=_bearer(tok),
        )
        assert r.json()["news"] == [] and time.monotonic() - start >= 0.9


async def test_a_chat_mention_reaches_the_runner_as_a_work_hint(live):  # noqa: F811
    """Chat wakes (docs/chat.md): a person's @mention in a channel
    is a `work` hint with the channel and thread, the runner takes exactly that turn, a second
    mention while it is open is hinted as queued, and the reply ends it."""
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        _, tok = await _agent(client, live.admin_token, "agent")
        stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        assert await stream.ready(ARRIVES) == []
        key = f"list:{todo['id']}"
        admin = _bearer(live.admin_token)

        r = await client.post(
            f"{API}/channels/{key}/messages", json={"body_md": "@agent summarise?"}, headers=admin
        )
        assert r.status_code == 201, r.text
        msg = r.json()
        # Receipt of both SSE messages is the signal. The deadline only bounds missing events.
        got = [await stream.event(ARRIVES), await stream.event(ARRIVES)]
        news = next(m for m in got if m.event == "news")
        assert news.data["why"] == "mentioned" and news.data["type"] == "message.posted"
        hint = next(m for m in got if m.event == "work")
        assert hint.data == {
            **hint.data,
            "type": "message.mentioned_agent",
            "channel": key,
            "thread_id": None,
            "message_id": msg["id"],
            "queued": False,
        }
        assert "item_id" not in hint.data

        # The runner answers the hint with exactly that turn.
        r = await client.post(f"{API}/work/next", json={"channel": key}, headers=_bearer(tok))
        assert r.status_code == 200, r.text
        assert r.json()["chat"]["message_id"] == msg["id"] and r.json()["item"] is None
        run_id = r.json()["chat"]["lease"]["run_id"]

        # A second mention while the turn is open: hinted, marked queued (no second run).
        r = await client.post(
            f"{API}/channels/{key}/messages", json={"body_md": "@agent also this"}, headers=admin
        )
        got = [await stream.event(ARRIVES), await stream.event(ARRIVES)]
        hint = next(m for m in got if m.event == "work")
        assert hint.data["queued"] is True and hint.data["message_id"] == r.json()["id"]

        # The reply ends the turn; the agent's own events are never hinted back to it.
        r = await client.post(
            f"{API}/work/chat/finish",
            json={
                "channel": key,
                "outcome": "done",
                "reply": "Two things, both open.",
                "run_id": run_id,
            },
            headers=_bearer(tok),
        )
        assert r.status_code == 200, r.text
        assert r.json()["message"]["body_md"] == "Two things, both open."
        assert r.json()["pending"] is True
        # The turn is pending again for the queued mention; one more mention folds into it and
        # is hinted as a fresh turn (not queued): the runner's next take answers both.
        r = await client.post(
            f"{API}/channels/{key}/messages", json={"body_md": "@agent and this"}, headers=admin
        )
        got = [await stream.event(ARRIVES), await stream.event(ARRIVES)]
        hint = next(m for m in got if m.event == "work")
        assert hint.data["queued"] is False and hint.data["message_id"] == r.json()["id"]
        r = await client.post(f"{API}/work/next", json={"channel": key}, headers=_bearer(tok))
        assert r.json()["chat"]["message_id"] == hint.data["message_id"]


async def _statements_for(live, act) -> int:  # noqa: F811
    """How many statements the server and its streams send for `act()`, until all is quiet."""
    ran: list[str] = []

    def on_exec(_conn, _cursor, statement, *_):
        ran.append(statement)

    engine = live.Session.kw["bind"]
    sa_event.listen(engine, "before_cursor_execute", on_exec)
    try:
        await act()
        seen = -1
        while seen != len(ran):
            seen = len(ran)
            await asyncio.sleep(0.3)
    finally:
        sa_event.remove(engine, "before_cursor_execute", on_exec)
    return len(ran)


async def test_an_edit_costs_the_same_however_many_agents_are_connected(live):  # noqa: F811
    """Each new event is read once for all of them: an agent it does not concern reads nothing."""
    admin = _bearer(live.admin_token)
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        task = await _item(client, live.admin_token, todo["id"], "A", assignees=["alex"])

        async def edit() -> None:
            r = await client.patch(
                f"{API}/items/{task['id']}", json={"title": f"A{time.monotonic()}"}, headers=admin
            )
            assert r.status_code == 200, r.text

        counts, streams = [], []
        for size in (1, 6):
            for n in range(size):
                _, tok = await _agent(client, live.admin_token, f"agent-{size}-{n}")
                stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
                await stream.ready(ARRIVES)
                streams.append(stream)  # one that is let go of closes
            await _statements_for(live, edit)  # the first event after a start reads more
            counts.append(await _statements_for(live, edit))
        assert counts[0] == counts[1], counts


# --- a stream that passes events over -------------------------------------------------------------


@pytest.fixture
def no_heartbeat(monkeypatch):
    """Whatever ends or wakes a stream here is an event, not the look every 15 s."""
    monkeypatch.setattr(events_api, "PING_SECONDS", HELD)


async def _passed(live, item_id: str) -> None:  # noqa: F811
    """An edit that is nothing to whoever is connected, seen and passed over by them."""
    (event_id,) = live.ping(item_id=item_id, type_="item.updated")
    await until(lambda: fanout.recent._kept.newest >= event_id, "the shared read")
    await asyncio.sleep(0.1)


async def _ended(stream) -> list:
    """What still arrives before the server closes the stream."""
    got = []
    async with asyncio.timeout(ARRIVES):
        while True:
            try:
                got.append(await anext(stream._it))
            except StopAsyncIteration:
                return got


async def test_a_task_moved_unheard_is_looked_for_where_it_is_now(live, no_heartbeat):  # noqa: F811
    """A move that is nothing to an agent is passed over, but it decides whether the agent may
    read what happens to the task next."""
    admin = _bearer(live.admin_token)
    async with live.client() as client, AsyncExitStack() as stack:
        seen = await _setup(client, live.admin_token)
        body = {"section_id": seen["section_id"], "name": "Secret"}
        hidden = (await client.post(f"{API}/lists", json=body, headers=admin)).json()
        _, tok = await _agent(client, live.admin_token, "agent", list_ids=[seen["id"]])
        comes = await _item(client, live.admin_token, hidden["id"], "Comes", assignees=["alex"])
        goes = await _item(client, live.admin_token, seen["id"], "Goes", assignees=["alex"])
        stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        await stream.ready(ARRIVES)

        async def ask(task: dict, text: str) -> None:
            body = {"body_md": f"@agent {text}"}
            r = await client.post(f"{API}/items/{task['id']}/comments", json=body, headers=admin)
            assert r.status_code == 201, r.text

        await ask(comes, "one")  # each place is looked up and remembered
        await ask(goes, "two")
        assert (await stream.event(ARRIVES)).data["item_id"] == goes["id"]
        for task, to in ((comes, seen), (goes, hidden)):
            body = {"ids": [task["id"]], "changes": {"list_id": to["id"]}}
            r = await client.post(f"{API}/items/bulk", json=body, headers=admin)
            assert r.status_code == 200, r.text
        await _passed(live, comes["id"])
        await ask(goes, "three")
        await ask(comes, "four")
        msg = await stream.event(ARRIVES)
        assert (msg.data["item_id"], msg.data["why"]) == (comes["id"], "mentioned")


@pytest.mark.parametrize("how", ["revoked", "expired", "disabled", "narrowed"])
async def test_a_stream_that_passes_events_over_is_cut_off_at_the_next_one(
    live,  # noqa: F811
    no_heartbeat,
    how,
):
    admin = _bearer(live.admin_token)
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        body = {"section_id": todo["section_id"], "name": "Other"}
        other = (await client.post(f"{API}/lists", json=body, headers=admin)).json()
        task = await _item(client, live.admin_token, todo["id"], "A", assignees=["alex"])
        body = {"handle": "agent", "display_name": "Agent", "kind": "agent"}
        account = (await client.post(f"{API}/accounts", json=body, headers=admin)).json()
        account_url = f"{API}/accounts/{account['id']}"
        scope = {"list_ids": [todo["id"], other["id"]]}
        r = await client.patch(account_url, json={"scope": scope}, headers=admin)
        assert r.status_code == 200, r.text
        lasts = 2 if how == "expired" else 600
        ends = (utcnow() + timedelta(seconds=lasts)).isoformat()
        body = {"scopes": ["write"], "expires_at": ends}
        r = await client.post(f"{account_url}/tokens", json=body, headers=admin)
        assert r.status_code == 201, r.text
        token = r.json()
        stream = await _open(
            client, stack, f"{API}/checkin/stream", headers=_bearer(token["token"])
        )
        await stream.ready(ARRIVES)
        await _passed(live, task["id"])
        assert bus.subscriber_count == 1
        if how == "revoked":
            r = await client.delete(f"{API}/tokens/{token['id']}", headers=admin)
        elif how == "expired":
            await asyncio.sleep(lasts)
            await _passed(live, task["id"])
        else:
            scope = {"list_ids": [todo["id"]]}
            body = {"disabled": True} if how == "disabled" else {"scope": scope}
            r = await client.patch(account_url, json=body, headers=admin)
        assert r.is_success, r.text
        assert [m for m in await _ended(stream) if m.data] == []


async def test_steady_traffic_for_others_does_not_put_off_the_heartbeat(live, monkeypatch):  # noqa: F811
    """It keeps the connection alive, moves the client's cursor on and rechecks the token."""
    monkeypatch.setattr(events_api, "PING_SECONDS", 0.5)
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        task = await _item(client, live.admin_token, todo["id"], "A", assignees=["alex"])
        _, tok = await _agent(client, live.admin_token, "agent")
        url = f"{API}/checkin/stream?controls=true"
        stream = await _open(client, stack, url, headers=_bearer(tok))
        await stream.ready(ARRIVES)
        sent: list[str] = []

        async def others() -> None:
            while True:
                sent.extend(await asyncio.to_thread(live.ping, 1, task["id"], "item.updated"))
                await asyncio.sleep(0.02)

        traffic = asyncio.create_task(others())
        try:
            cursors = []
            for _ in range(4):
                msg = await stream.next(ARRIVES)
                assert msg.event == "heartbeat"
                cursors.append(msg.data["cursor"])
            assert cursors == sorted(set(cursors)) and set(cursors[1:]) <= set(sent)
        finally:
            traffic.cancel()


@pytest.mark.parametrize("cause", ["lost publish", "another process", "far behind"])
async def test_what_the_bus_did_not_bring_is_still_heard(
    live,  # noqa: F811
    no_heartbeat,
    monkeypatch,
    cause,
):
    async with live.client() as client, AsyncExitStack() as stack:
        todo = await _setup(client, live.admin_token)
        agent, tok = await _agent(client, live.admin_token, "agent")
        task = await _item(client, live.admin_token, todo["id"], "A", assignees=["alex"])
        if cause == "far behind":
            monkeypatch.setattr(bus, "_max_queue", 2)
            monkeypatch.setattr(fanout, "KEEP", 5)
        stream = await _open(client, stack, f"{API}/checkin/stream", headers=_bearer(tok))
        await stream.ready(ARRIVES)
        await _passed(live, task["id"])

        real = bus.publish

        def broken(message) -> None:
            if message["type"] == "item.commented":
                raise RuntimeError("no payload")
            real(message)

        with live.Session() as s, monkeypatch.context() as patched:
            if cause == "lost publish":  # `apply_change` wakes everyone instead
                patched.setattr(bus, "publish", broken)
            elif cause == "another process":
                patched.setattr(bus, "publish", lambda _message: None)
            with apply_change(s, live.actor) as cx:
                cx.record("item.updated", item_id=task["id"], after={})
                said = cx.record(
                    "item.commented", item_id=task["id"], after={"reply_to": [agent["id"]]}
                )
                for _ in range(30 if cause == "far behind" else 0):
                    cx.record("item.updated", item_id=task["id"], after={})
        if cause == "another process":
            await _passed(live, task["id"])  # the next event of its own brings it
        msg = await stream.event(ARRIVES)
        assert (msg.id, msg.data["why"]) == (said.id, "reply")


@pytest.mark.parametrize("path", ["events", "checkin"])
async def test_a_token_taken_away_during_the_replay_ends_it_without_ready(
    live,  # noqa: F811
    monkeypatch,
    path,
):
    """`ready` says "caught up", and a client keeps its cursor: it would never ask again for what
    it was not sent."""
    reader = live.token("reader")
    monkeypatch.setattr(events_api, "REPLAY_PAGE", 5)
    live.ping(20)
    real, pages = events_api._read_page, []

    def read_page(since, filters, gate=None):
        pages.append(since)
        if len(pages) == 2:
            with slate_db.SessionLocal.kw["bind"].begin() as conn:
                conn.exec_driver_sql("UPDATE tokens SET revoked_at = '2020-01-01T00:00:00Z'")
        return real(since, filters, gate)

    monkeypatch.setattr(events_api, "_read_page", read_page)
    async with live.client() as client, asyncio.timeout(ARRIVES):
        r = await client.get(f"{API}/{path}/stream?since=0", headers=_bearer(reader))
        assert len(pages) == 2 and ": ready" not in r.text
