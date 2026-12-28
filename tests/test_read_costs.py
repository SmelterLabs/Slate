"""What reading the log and filing a card cost, in SQLite steps, which other load cannot move:
events and cards that a read does not return must not add to it."""

from __future__ import annotations

import pytest
from sqlalchemy import insert

from conftest import API
from slate.api.events import Filters, read_events
from slate.ids import new_event_id, new_id
from slate.models import Account, ChatWake, Comment, DocWake, Event, Item, Source, utcnow
from slate.service import access, audit, chat, comments, doc_threads, items, permissions, turns
from slate.service.core import Actor, apply_change

UPDATED = Filters(types=frozenset({"item.updated"}))


@pytest.fixture
def actor(client, alex) -> Actor:
    return Actor(client.get(f"{API}/me", headers=alex).json()["account"]["id"], Source.api)


def _older_log(db, actor, n, types=("item.updated",)):
    """`n` more events of each of `types`, about other rows and older than any real one."""
    rows = [
        {
            "id": "0" + new_id()[1:],
            "item_id": new_id(),
            "subject_id": new_id(),
            "actor_id": actor.account_id,
            "source": Source.api,
            "type": type_,
            "after_json": {"comment_id": new_id()},
            "at": utcnow(),
        }
        for type_ in types
        for _ in range(n)
    ]
    with apply_change(db, actor) as cx:
        db.execute(insert(Event), rows)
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


@pytest.mark.parametrize("read", ["stale", "newest", "since", "audit", "members", "facets"])
def test_a_longer_log_does_not_slow_a_read(client, alex, todo, actor, db, read):
    since = new_event_id()
    card = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Milk"}, headers=alex
    ).json()
    for day in range(1, 6):  # five new due dates, so the card counts as stale
        r = client.patch(
            f"{API}/items/{card['id']}", json={"due_at": f"2030-01-0{day}"}, headers=alex
        )
        assert r.status_code == 200, r.text
    fn = {
        "stale": lambda: [i.id for i in items.query_items(db, stale=True)],
        "newest": lambda: [e["id"] for e in read_events(db, None, UPDATED, 3, tail=True)[0]],
        "since": lambda: [e["id"] for e in read_events(db, since, UPDATED, 3)[0]],
        "audit": lambda: [
            e["id"]
            for e in audit.page(db, audit.AuditFilter(types=("item.updated",)), limit=3)["entries"]
        ],
        "members": lambda: [m["account"].handle for m in permissions.members(db)],
        "facets": lambda: audit.facets(db)["types"],
    }[read]
    _older_log(db, actor, 100)
    assert fn()
    before, few = _steps(db, fn)
    _older_log(db, actor, 2000)
    after, many = _steps(db, fn)
    assert after == before
    assert many < few * 1.5 + 20, f"{few} -> {many}"


@pytest.mark.parametrize("place", ["card", "chat", "page"])
def test_a_longer_log_does_not_slow_an_agent_reading_a_discussion(
    client, alex, todo, make_account, actor, db, place
):
    """Forty things said, half of them on the board: whose word counts, and on a card also which
    questions were answered and which messages the agent saw."""
    agent = db.get(Account, make_account("my-agent")[0]["id"])
    now = utcnow()
    sources = [Source.ui, Source.api] * 20
    if place == "card":
        body = {"list_id": todo["id"], "title": "Milk"}
        card = client.post(f"{API}/items", json=body, headers=alex).json()["id"]
        ask = {"questions": [{"question": "Which?", "options": ["Red", "Blue"]}]}
        said = [
            Comment(
                id=new_id(),
                item_id=card,
                author_id=actor.account_id,
                body_md="Hello",
                assignee_id=agent.id,
                ask_json=ask,
                resolved_at=now,
            )
            for _ in sources
        ]
        for c, source in zip(said, sources, strict=True):
            with apply_change(db, Actor(actor.account_id, source)) as cx:
                db.add(c)
                about = {"item_id": card, "subject_id": c.id}
                cx.record("item.commented", **about, after={"body_md": "Hello"}, covers=[c])
                reason = "answered" if source == Source.ui else "by_hand"
                cx.record("comment.resolved", **about, after={"reason": reason})
                cx.record("comment.seen", **about)
        types = ("item.commented", "comment.edited", "comment.resolved", "comment.seen")

        def read():
            views = comments.comment_views(db, items.comments_of(db, card))
            return [
                (v["authorizes"], v["ask"]["answered"], v["seen_by_id"] is not None) for v in views
            ]

        expected = [(s == Source.ui, s == Source.ui, True) for s in sources]
    elif place == "chat":
        first = chat.post(db, actor, "general", body_md="Hello")
        for source in sources:
            who = Actor(actor.account_id, source)
            chat.post(db, who, "general", body_md="Hello", parent_id=first.id)
        wake = ChatWake(
            account_id=agent.id,
            channel="general",
            thread_id=first.id,
            message_id=first.id,
            since_id=first.id,
        )
        types = ("message.posted", "message.edited")

        def read():
            return [m["authorizes"] for m in turns._chat_view(db, wake)["messages"]]

        expected = [False, *(s == Source.ui for s in sources)]
    else:
        body = {"list_id": todo["id"], "title": "Page"}
        page = client.post(f"{API}/docs", json=body, headers=alex).json()["id"]
        first = doc_threads.add_comment(db, actor, page, body_md="Hello")
        for source in sources:
            who = Actor(actor.account_id, source)
            doc_threads.add_comment(db, who, page, body_md="Hello", parent_id=first.id)
        wake = DocWake(
            account_id=agent.id,
            doc_id=page,
            thread_id=first.id,
            comment_id=first.id,
            by_id=actor.account_id,
        )
        types = ("doc.commented", "doc.comment_edited")

        def read():
            return [c["authorizes"] for c in turns._doc_view(db, wake)["comments"]]

        expected = [False, *(s == Source.ui for s in sources)]
    _older_log(db, actor, 100, types)
    access.bind(db, agent, None)
    read()
    before, few = _steps(db, read)
    _older_log(db, actor, 2000, types)
    after, many = _steps(db, read)
    assert after == before == expected
    assert many < few * 1.5 + 20, f"{few} -> {many}"


def test_a_longer_list_does_not_slow_a_new_card(todo, actor, db):
    def add(n):
        with apply_change(db, actor) as cx:
            row = {
                "list_id": todo["id"],
                "title": "Old card",
                "created_by": actor.account_id,
                "status_id": todo["default_status_id"],
            }
            db.execute(insert(Item), [{**row, "id": new_id(), "position": p} for p in range(n)])
            cx.record("test.seeded")

    def last():
        return items.create_item(db, actor, list_id=todo["id"], title="New card").position

    add(100)
    position, few = _steps(db, last)
    assert position == 100
    add(2000)
    position, many = _steps(db, last)
    assert position == 2000
    assert many < few * 1.5 + 20, f"{few} -> {many}"


def test_members_and_facets_name_who_acted(client, alex, todo, make_account, db):
    make_account("my-agent")
    _, other = make_account("other-agent")
    r = client.post(f"{API}/items", json={"list_id": todo["id"], "title": "Milk"}, headers=other)
    assert r.status_code == 201, r.text
    newest = client.get(f"{API}/events", params={"tail": True}, headers=alex).json()["events"][-1]

    last = {
        m["account"]["handle"]: m["last_active_at"]
        for m in client.get(f"{API}/members", headers=alex).json()
    }
    assert last["other-agent"] == newest["at"] and last["alex"] and last["my-agent"] is None
    facets = client.get(f"{API}/audit/facets", headers=alex).json()
    assert [a["handle"] for a in facets["actors"]] == ["alex", "other-agent"]
    events = client.get(f"{API}/events", params={"limit": 500}, headers=alex).json()["events"]
    assert facets["types"] == sorted({e["type"] for e in events})
