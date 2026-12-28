"""What finding an agent's next task costs: SQLite steps, which other load cannot move. The
agent's long history and other people's cards must not add to it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import insert, text

from conftest import API
from slate.ids import new_event_id, new_id
from slate.models import Event, Item, Source, utcnow
from slate.service import agents, work
from slate.service.core import Actor, apply_change


def _item(client, h, todo, title, **kw):
    r = client.post(f"{API}/items", json={"list_id": todo["id"], "title": title, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _ask(client, h, item):
    body = {"body_md": "Can you check this?", "assignee": "my-agent"}
    r = client.post(f"{API}/items/{item['id']}/comments", json=body, headers=h)
    assert r.status_code == 201, r.text


def _finishes(db, agent, rows, type_="item.work_finished"):
    """Record `(item id, outcome, at)` finishes by the agent, ids in the order given."""
    with apply_change(db, Actor(agent["id"], Source.api)) as cx:
        db.execute(
            insert(Event),
            [
                {
                    "id": new_event_id(),
                    "item_id": item_id,
                    "subject_id": item_id,
                    "actor_id": agent["id"],
                    "source": Source.api,
                    "type": type_,
                    "after_json": {"outcome": outcome},
                    "at": at,
                }
                for item_id, outcome, at in rows
            ],
        )
        cx.record("test.seeded")


def _steps(db, fn):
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


@pytest.mark.parametrize("index", [None, "events (item_id, type, id)"])
@pytest.mark.parametrize("read", ["own", "pool", "asks", "plan", "brief"])
def test_an_agents_history_does_not_slow_its_next_task(
    client, alex, todo, make_account, db, read, index
):
    agent, _ = make_account("my-agent")
    mine = [_item(client, alex, todo, f"Mine {n}", assignees=["my-agent"]) for n in range(3)]
    asked = _item(client, alex, todo, "Asked")
    _ask(client, alex, asked)
    now = utcnow()
    _finishes(db, agent, [(card["id"], "done", now) for card in mine])
    if index:
        db.execute(text(f"CREATE INDEX extra ON {index}"))

    def ids(pool):
        return {i.id for i in db.scalars(work.eligible(db, agent["id"], pool=pool))}

    fn = {
        "own": lambda: ids(False),
        "pool": lambda: ids(True),
        "asks": lambda: {c.item_id for c in work.pending_asks(db, agent["id"])},
        "plan": lambda: {n["item_id"] for a in agents.plan(db) for n in a["next"]},
        "brief": lambda: (
            work.last_failure(db, agent["id"], mine[0]["id"]),
            work.unanswered_ask(db, agent["id"], mine[0]["id"]),
        ),
    }[read]
    ready = {asked["id"], *(c["id"] for c in mine)}
    expected = {"asks": {asked["id"]}, "brief": (None, False)}.get(read, ready)
    before, few = _steps(db, fn)

    # History outlives its card, so 2,000 finishes need no cards of their own.
    _finishes(db, agent, [(new_id(), "done", now) for _ in range(2000)])
    if read != "pool":  # the pool is every open card nobody has: it does read the cards
        with apply_change(db, Actor(agent["id"], Source.api)) as cx:
            keep = {"list_id": todo["id"], "status_id": todo["default_status_id"], "position": 9.0}
            db.execute(
                insert(Item),
                [
                    {"id": new_id(), "title": "Other", "created_by": agent["id"], **keep}
                    for _ in range(500)
                ],
            )
            cx.record("test.seeded")
    after, many = _steps(db, fn)
    assert before == after == expected
    assert many < few * 1.5, f"{few} -> {many}"


def test_history_does_not_slow_taking_a_card(client, alex, todo, make_account, db):
    agent, _ = make_account("my-agent")
    now, actor = utcnow(), Actor(agent["id"], Source.api)
    cards = [_item(client, alex, todo, f"Mine {n}", assignees=["my-agent"]) for n in range(3)]
    work.take(db, actor, cards[0]["id"])  # the first take also fills caches
    _, few = _steps(db, lambda: work.take(db, actor, cards[1]["id"]))
    for type_ in ("item.work_finished", "item.run_requested"):
        _finishes(db, agent, [(new_id(), "done", now) for _ in range(2000)], type_)
    _, many = _steps(db, lambda: work.take(db, actor, cards[2]["id"]))
    assert many < few * 1.5, f"{few} -> {many}"


def test_the_newest_finish_is_the_one_recorded_last_whatever_the_clock_said(
    client, alex, todo, make_account, db
):
    """Two finishes can share a timestamp, and a clock set back dates the later one earlier."""
    agent, _ = make_account("my-agent")
    now = utcnow()
    ready, rows = set(), []
    for step in (timedelta(0), timedelta(minutes=-5)):
        for first, last in (("done", "answered"), ("answered", "done")):
            card = _item(client, alex, todo, f"{first}, {last}", assignees=["my-agent"])
            rows += [(card["id"], first, now), (card["id"], last, now + step)]
            if last == "done":
                ready.add(card["id"])
    _finishes(db, agent, rows)
    for pool in (False, True):
        assert {i.id for i in db.scalars(work.eligible(db, agent["id"], pool=pool))} == ready
    [plan] = [a for a in agents.plan(db) if a["id"] == agent["id"]]
    assert {n["item_id"] for n in plan["next"]} == ready
