"""What opening the inbox and listing the lists cost, counted in statements, rows and SQLite steps,
which other load cannot move; and that reading in small pages leaves the entries as they were."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import insert, select

from conftest import API
from slate.ids import new_event_id, new_id
from slate.models import Account, Event, Source, utcnow
from slate.service import inbox
from slate.service.core import Actor, apply_change


def ok(r):
    assert r.status_code < 300, r.text
    return r.json()


@pytest.fixture
def me(client, alex, db) -> Account:
    return db.get(Account, ok(client.get(f"{API}/me", headers=alex))["account"]["id"])


@contextmanager
def statements(db):
    seen: list[str] = []

    def note(_conn, _cur, sql, *_):
        seen.append(sql)

    sa_event.listen(db.get_bind(), "before_cursor_execute", note)
    try:
        yield seen
    finally:
        sa_event.remove(db.get_bind(), "before_cursor_execute", note)


def steps(db, fn):
    """`fn()` and how many SQLite steps it took, in tens."""
    raw = db.connection().connection.driver_connection
    count = 0

    def tick():
        nonlocal count
        count += 1
        return 0

    raw.set_progress_handler(tick, 10)
    try:
        return fn(), count
    finally:
        raw.set_progress_handler(None, 0)


def log(db, actor_id, rows):
    """Events written straight to the log, oldest first."""
    base = {"actor_id": actor_id, "source": Source.api, "subject_id": None, "item_id": None}
    base |= {"field": None, "before_json": None, "after_json": None}
    with apply_change(db, Actor(actor_id, Source.api)) as cx:
        db.execute(
            insert(Event), [{**base, "id": new_event_id(), "at": utcnow(), **r} for r in rows]
        )
        cx.record("test.seeded")


def cards(client, headers, todo, n, **extra):
    body = {"list_id": todo["id"], **extra}
    return [
        ok(client.post(f"{API}/items", json={**body, "title": f"Card {i}"}, headers=headers))["id"]
        for i in range(n)
    ]


def test_an_older_log_does_not_slow_the_inbox(client, alex, todo, make_account, me, db):
    agent, agent_h = make_account("my-agent")
    card = cards(client, agent_h, todo, 1, assignees=["alex"])[0]
    ok(client.post(f"{API}/items/{card}/comments", json={"body_md": "hi"}, headers=agent_h))

    def older(n):
        """Reports from before the window."""
        old = {"type": "item.reported", "at": utcnow() - timedelta(days=60)}
        old["after_json"] = {"state": "working"}
        ids = [("0" + new_id()[1:], new_id()) for _ in range(n)]
        log(db, agent["id"], [{**old, "id": i, "item_id": card} for i, card in ids])

    def read():
        return [e["event"]["id"] for e in inbox.entries(db, me)]

    older(100)
    read()
    before, few = steps(db, read)
    older(3000)
    after, many = steps(db, read)
    assert after == before and before
    assert many < few * 1.5 + 20, f"{few} -> {many}"


def test_more_entries_cards_and_authors_cost_no_more_statements(
    client, alex, todo, make_account, me, db
):
    def fill(names, n):
        for name in names:
            _, agent_h = make_account(name)
            for card in cards(client, agent_h, todo, n, assignees=["alex"]):
                body = {"body_md": "@alex look"}
                ok(client.post(f"{API}/items/{card}/comments", json=body, headers=agent_h))

    def cost(**kw):
        db.expunge_all()  # as in a new request: nothing is loaded yet
        account = db.get(Account, me.id)
        with statements(db) as seen:
            got = inbox.entries(db, account, limit=500, **kw)
        return len(got), len(seen)

    fill(["my-agent"], 2)
    small = cost(), cost(unread_only=True)
    fill(["other-agent", "other-agent-2", "other-agent-3"], 10)
    big = cost(), cost(unread_only=True)
    for (few, before), (many, after) in zip(small, big, strict=True):
        assert many >= few + 60
        assert after == before


def test_a_short_inbox_reads_a_short_page(client, alex, todo, make_account, me, db):
    agent, agent_h = make_account("my-agent")
    card = cards(client, agent_h, todo, 1, assignees=["alex"])[0]
    said = {"type": "item.commented", "item_id": card, "after_json": {"mentions": []}}
    log(db, agent["id"], [said] * 300)
    loaded: list[str] = []

    def on_load(target, _ctx):
        loaded.append(target.id)

    db.expunge_all()
    account = db.get(Account, me.id)
    sa_event.listen(Event, "load", on_load)
    try:
        got = inbox.entries(db, account, limit=20)
    finally:
        sa_event.remove(Event, "load", on_load)
    assert len(got) == 20
    assert len(loaded) <= 40


@pytest.fixture
def mixed(client, alex, todo, make_account, me, db):
    """Some of everything the reader has to judge, much of it refused: comments that ride with a
    wait (also just before, just after and too far from it), quiet field changes, description
    saves, marks, a card deleted for good."""
    agent, agent_h = make_account("my-agent")
    other, _ = make_account("other-agent")
    own = cards(client, agent_h, todo, 6, assignees=["alex"])
    ok(client.patch(f"{API}/items/{own[0]}", json={"priority": "urgent"}, headers=agent_h))
    start = utcnow() - timedelta(hours=2)
    rows = []
    for n in range(120):
        at, card = start + timedelta(seconds=30 * n), own[n % 6]
        wait = {"type": "item.updated", "field": "waiting_on_account_id", "after_json": me.id}
        again = {"type": "item.reported", "after_json": {"waiting_on": me.id, "again": True}}
        said = {"type": "item.commented", "after_json": {"mentions": []}}
        named = {"type": "item.commented", "after_json": {"mentions": ["alex"]}}
        moved = {"type": "item.updated", "field": "position", "after_json": n}
        wrote = {"type": "item.updated", "field": "body_md", "after_json": "text"}
        gone = {"type": "item.commented", "after_json": {"mentions": ["alex"]}, "item_id": new_id()}
        for k, (offset, row) in enumerate(
            [
                (0, said),
                (1, wait if n % 2 else again),
                (3, said),
                (3.5, said),
                (4, moved),
                (5, wrote),
                (6, named),
                (7, gone if n % 10 == 0 else moved),
            ]
        ):
            who = other["id"] if (n + k) % 7 == 0 else agent["id"]
            when = at + timedelta(seconds=offset)
            rows.append({"item_id": card, "actor_id": who, "at": when, **row})
    log(db, agent["id"], rows)
    ids = db.scalars(select(Event.id).where(Event.at < start + timedelta(hours=1))).all()
    ok(client.post(f"{API}/inbox/read", json={"event_ids": ids[:200:3]}, headers=alex))
    ok(client.post(f"{API}/inbox/clear", json={"event_ids": ids[1:200:5]}, headers=alex))
    return me


@pytest.mark.parametrize("unread", [False, True])
@pytest.mark.parametrize("reason", [None, "waiting", "comment", "mention", "watching", "chat"])
def test_the_page_size_does_not_change_the_entries(mixed, db, monkeypatch, unread, reason):
    def read(limit):
        kw = {"unread_only": unread, "reason": reason}
        found = inbox.entries(db, mixed, limit=limit, **kw)
        return found, inbox.unread_count(db, mixed)

    everything, unread_all = read(500)
    assert unread_all
    assert everything or reason == "chat"
    for limit in (1, 2, 7, 50):
        assert read(limit) == (everything[:limit], unread_all)
    # Pages so small that a wait and the comment it covers fall on different ones.
    for page in (1, 3):
        monkeypatch.setattr(inbox, "PAGE", page)
        assert read(500) == (everything, unread_all)


def test_a_wait_covers_the_same_actors_comment_on_its_card_only(mixed, db):
    waits = [
        (ev.actor_id, ev.item_id, ev.at)
        for ev in db.scalars(select(Event).where(inbox.made_wait(mixed.id)))
    ]
    shown = {e["event"]["id"]: e["reason"] for e in inbox.entries(db, mixed, limit=500)}
    plain = [
        ev
        for ev in db.scalars(select(Event).where(Event.type == "item.commented"))
        if ev.after_json == {"mentions": []}
    ]
    covered = {
        ev.id
        for ev in plain
        if any(
            a == ev.actor_id and i == ev.item_id and abs(at - ev.at) <= inbox.SAME_CHANGE
            for a, i, at in waits
        )
    }
    assert covered and not covered & set(shown)
    oldest = min(shown)
    left = {ev.id for ev in plain if ev.id > oldest} - covered
    cleared = left - set(shown)
    assert {shown[i] for i in left - cleared} == {"comment"}
    assert len(cleared) < len(left) / 2


def test_loudness_still_knows_the_card_and_the_author(mixed, make_account, client, todo, db):
    """An urgent card is one level louder, and so is a person's word against an agent's."""
    _, person_h = make_account("alex-reviewer", kind="person")
    urgent, plain = cards(client, person_h, todo, 2)
    ok(client.patch(f"{API}/items/{urgent}", json={"priority": "urgent"}, headers=person_h))
    _, agent_h = make_account("other-agent-2")
    for headers in (person_h, agent_h):
        for card in (urgent, plain):
            body = {"body_md": "@alex"}
            ok(client.post(f"{API}/items/{card}/comments", json=body, headers=headers))
    db.expunge_all()
    got = inbox.entries(db, db.get(Account, mixed.id), limit=4, reason="mention")
    assert [e["loudness"] for e in got] == [2, 3, 3, 4]


def test_more_lists_cost_no_more_statements(client, alex, todo, db):
    def add(n):
        for i in range(n):
            body = {
                "section_id": todo["section_id"],
                "name": f"List {new_id()}",
                "statuses": [{"name": name} for name in ("Later", "Now", f"Then {i}")],
            }
            ok(client.post(f"{API}/lists", json=body, headers=alex))

    def read(**params):
        with statements(db) as seen:
            got = ok(client.get(f"{API}/lists", params=params, headers=alex))
        return got, len(seen)

    add(2)
    read()
    few, before = read()
    add(20)
    many, after = read()
    assert len(many) == len(few) + 20
    assert after == before
    # Each list as it is alone, its columns in order.
    for lst in many:
        assert lst == ok(client.get(f"{API}/lists/{lst['id']}", headers=alex))
    assert [s["name"] for s in many[-1]["statuses"]][:2] == ["Later", "Now"]
    assert read(section_id=new_id())[0] == []
