"""What reading the log and filing a card cost, in SQLite steps, which other load cannot move:
events and cards that a read does not return must not add to it. And naming a stored file must not
read the file, nor picking tasks by status or date their text."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import event, insert

from conftest import API
from measure import steps
from slate.api.events import Filters, read_events
from slate.db import engine
from slate.ids import new_event_id, new_id
from slate.models import (
    Account,
    ChatWake,
    Comment,
    DocFile,
    DocWake,
    Event,
    Item,
    Message,
    MessageFile,
    Source,
    utcnow,
)
from slate.service import (
    access,
    agents,
    attachments,
    audit,
    chat,
    comments,
    doc_threads,
    due,
    items,
    permissions,
    tags,
    today,
    turns,
)
from slate.service.core import Actor, apply_change
from slate.service.errors import Invalid
from slate.settings import settings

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
    before, few = steps(db, fn)
    _older_log(db, actor, 2000)
    after, many = steps(db, fn)
    assert after == before
    assert many < few * 1.5 + 200, f"{few} -> {many}"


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
            doc_threads.add_comment(db, who, page, body_md=source.value, parent_id=first.id)
        wake = DocWake(
            account_id=agent.id,
            doc_id=page,
            thread_id=first.id,
            comment_id=first.id,
            by_id=actor.account_id,
        )
        types = ("doc.commented", "doc.comment_edited")

        def read():
            # Sorted: comments made within one tick of a coarse clock come in any order.
            said = turns._doc_view(db, wake)["comments"]
            return sorted((c["body_md"], c["authorizes"]) for c in said)

        expected = sorted([("Hello", False), *((s.value, s == Source.ui) for s in sources)])
    _older_log(db, actor, 100, types)
    access.bind(db, agent, None)
    read()
    before, few = steps(db, read)
    _older_log(db, actor, 2000, types)
    after, many = steps(db, read)
    assert after == before == expected
    assert many < few * 1.5 + 200, f"{few} -> {many}"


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
    position, few = steps(db, last)
    assert position == 100
    add(2000)
    position, many = steps(db, last)
    assert position == 2000
    assert many < few * 1.5 + 200, f"{few} -> {many}"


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


@contextmanager
def _reads(db, *tables) -> Iterator[list[tuple[str, dict[str, set[str]]]]]:
    """Fills the list, at the end, with each SELECT run inside and the columns it takes from the
    rows of `tables`: `{table: columns}`, a table left out when it is not even opened. SQLite
    reaches a column by reading what is stored before it in the row. Judged from the compiled
    statement (`EXPLAIN`), because how a plan is worded differs between SQLite versions."""
    seen: list[tuple] = []
    found: list[tuple[str, dict[str, set[str]]]] = []

    def note(_conn, _cursor, sql, params, *_):
        if sql.startswith(("SELECT", "WITH")):  # a guest's filter is a recursive CTE
            seen.append((sql, params))

    event.listen(engine, "before_cursor_execute", note)
    try:
        yield found
    finally:
        event.remove(engine, "before_cursor_execute", note)
    raw = db.connection().connection.driver_connection
    at_page = {
        raw.execute(
            "SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = ?", (t.name,)
        ).fetchone()[0]: t
        for t in (model.__table__ for model in tables)
    }
    for sql, params in seen:
        ops = raw.execute(f"EXPLAIN {sql}", params).fetchall()
        reads = [(p1, p2) for _, op, p1, p2, *_ in ops if op == "OpenRead"]
        opened = {cursor: at_page[page] for cursor, page in reads if page in at_page}
        rows: dict[str, set[str]] = {t.name: set() for t in opened.values()}
        for _, op, p1, p2, *_ in ops:
            if op == "Column" and p1 in opened:
                rows[opened[p1].name].add(opened[p1].c[p2].name)
        found.append((sql, rows))


@contextmanager
def _walks_no_file(db):
    """Fails if a SELECT run inside reads a stored file's row at or past its bytes."""
    with _reads(db, DocFile, MessageFile) as reads:
        yield
    for sql, rows in reads:
        for model in (DocFile, MessageFile):
            names = [c.name for c in model.__table__.c]
            late = rows.get(model.__tablename__, set()) & set(names[names.index("data") :])
            assert not late, f"reads {late} of a file's row: {sql}"
    assert any("doc_files" in sql or "message_files" in sql for sql, _ in reads), "no file read"


@pytest.mark.parametrize("who", ["owner", "guest"])
def test_naming_files_does_not_read_them(client, alex, todo, db, who):
    drawer = client.post(
        f"{API}/lists",
        json={"section_id": todo["section_id"], "name": "Files", "kind": "drawer"},
        headers=alex,
    ).json()
    doc = client.post(
        f"{API}/docs",
        json={"kind": "file", "title": "Quote", "list_id": drawer["id"]},
        headers=alex,
    ).json()
    for n in (1, 2):
        r = client.post(
            f"{API}/docs/{doc['id']}/revisions",
            params={"filename": f"q{n}.csv", "note": f"take {n}"},
            content=b"bolt,1\n",
            headers={**alex, "Content-Type": "text/csv"},
        )
        assert r.status_code == 201, r.text
    chat = f"{API}/channels/section:{todo['section_id']}"
    names = ["b.png", "a.png"]
    sent = [
        client.post(
            f"{chat}/files",
            params={"filename": name},
            content=b"png",
            headers={**alex, "Content-Type": "image/png"},
        ).json()
        for name in names
    ]
    r = client.post(
        f"{chat}/messages",
        json={"body_md": "two shots", "file_ids": [f["id"] for f in sent]},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    reader = alex
    if who == "guest":
        account = client.post(
            f"{API}/accounts",
            json={"handle": "alex-guest", "display_name": "G", "kind": "person", "role": "guest"},
            headers=alex,
        ).json()
        share = {"scope_kind": "section", "scope_id": todo["section_id"], "level": "comment"}
        r = client.put(f"{API}/shares", json={"account_id": account["id"], **share}, headers=alex)
        assert r.status_code == 200, r.text
        token = client.post(
            f"{API}/accounts/{account['id']}/tokens", json={"scopes": ["write"]}, headers=alex
        ).json()["token"]
        reader = {"Authorization": f"Bearer {token}"}

    def get(path):
        r = client.get(path, headers=reader)
        assert r.status_code == 200, r.text
        return r.json()

    with _walks_no_file(db):
        index = get(f"{API}/docs")
    with _walks_no_file(db):
        shelf = get(f"{API}/lists/{drawer['id']}/drawer")
    with _walks_no_file(db):
        page = get(f"{API}/docs/{doc['id']}")
    with _walks_no_file(db):
        revisions = get(f"{API}/docs/{doc['id']}/revisions")
    with _walks_no_file(db):
        messages = get(f"{chat}/messages")

    current = next(d["file"] for d in index if d["id"] == doc["id"])
    assert (current["filename"], current["note"], current["has_text"]) == ("q2.csv", "take 2", True)
    assert current == page["file"] == revisions[0]
    assert current in [d["file"] for d in shelf["entries"]]
    assert [r["revision_no"] for r in page["revisions"]] == [2, 1]
    assert page["revisions"] == revisions
    assert [f["filename"] for f in messages[-1]["files"]] == names  # in upload order


def test_an_upload_does_not_read_every_file_to_check_the_quota(make_account, db, monkeypatch):
    monkeypatch.setattr(settings, "storage_per_account_bytes", 1000)
    member, _ = make_account("alex-member", kind="person")
    with _walks_no_file(db):
        attachments.check_storage(db, member["id"], 1000)
    with pytest.raises(Invalid, match="storage limit"):
        attachments.check_storage(db, member["id"], 1001)


@pytest.mark.parametrize("read", ["board", "list", "archive", "agenda", "everyone", "tags"])
def test_picking_tasks_does_not_read_them(client, alex, todo, actor, db, read):
    """A task's status, dates and archive mark are stored after its text."""
    card = {"list_id": todo["id"], "title": "Milk", "due_at": "2020-01-01", "tags": ["shop"]}
    kept, gone = (client.post(f"{API}/items", json=card, headers=alex).json() for _ in "ab")
    client.post(f"{API}/items/{gone['id']}/archive", headers=alex)
    me = actor.account_id
    fn = {
        "board": lambda: items.query_items(db, only_ids=True),
        "list": lambda: items.query_items(db, list_id=todo["id"], closed=False, only_ids=True),
        "archive": lambda: items.query_items(db, archived=True, order="archived", only_ids=True),
        "agenda": lambda: [i.id for i in today.today(db, me, keys_only=True)["overdue"]],
        "everyone": lambda: [
            i.id for i in today.today(db, me, keys_only=True, scope="all")["overdue"]
        ],
        "tags": lambda: list(tags.usage_counts(db).values()),
    }[read]
    with _reads(db, Item) as reads:
        got = fn()
    assert got == {"archive": [gone["id"]], "tags": [1]}.get(read, [kept["id"]])
    assert [rows for sql, rows in reads if "FROM items" in sql or "JOIN items" in sql]
    # The Asks of an agenda start from the few open questions and look their cards up.
    assert not [sql for sql, rows in reads if "items" in rows and "min(comments" not in sql]


def test_counting_an_agents_open_tasks_does_not_read_them(client, alex, todo, make_account, db):
    make_account("my-agent")
    card = {"list_id": todo["id"], "title": "Milk", "assignees": ["my-agent"]}
    client.post(f"{API}/items", json=card, headers=alex)
    with _reads(db, Item) as reads:
        roster = agents.roster(db)
    assert [a["open_assigned"] for a in roster] == [1]
    counts = [rows for sql, rows in reads if "count(*)" in sql and "item_assignees" in sql]
    assert counts == [{}]


def test_the_due_check_reads_only_the_tasks_it_acts_on(client, alex, todo, db):
    card = {"list_id": todo["id"], "title": "Milk", "due_at": "2020-01-01"}
    client.post(f"{API}/items", json=card, headers=alex)
    with _reads(db, Item) as reads:
        assert due.emit_due_events(db, now=utcnow())
        db.rollback()
    picked = next(rows["items"] for sql, rows in reads if "items.last_due_event !=" in sql)
    # The row itself is only read for a task that passed: what it is judged by is in the index.
    assert not picked & {"due_at", "archived_at", "parked_until", "last_due_event", "status_id"}


def _more(db, actor, todo, n):
    """`n` more tasks and `n` more chat messages, none of them in question."""
    task = {
        "list_id": todo["id"],
        "title": "Old card",
        "created_by": actor.account_id,
        "status_id": todo["default_status_id"],
    }
    said = {"channel": "general", "author_id": actor.account_id, "body_md": "Hi"}
    with apply_change(db, actor) as cx:
        db.execute(insert(Item), [{**task, "id": new_id()} for _ in range(n)])
        db.execute(insert(Message), [{**said, "id": new_event_id()} for _ in range(n)])
        cx.record("test.seeded")


@pytest.mark.parametrize("read", ["open", "badges", "retries"])
def test_more_tasks_and_chat_do_not_slow_a_read_of_one(client, alex, todo, actor, db, read):
    body = {"list_id": todo["id"], "title": "Milk"}
    card = client.post(f"{API}/items", json=body, headers=alex).json()["id"]
    now = utcnow() + timedelta(days=1)
    fn = {
        "open": lambda: items.views(db, [db.get(Item, card)])[0]["title"],
        "badges": lambda: due.clear_stale_badges(db, now=now),
        "retries": lambda: due.retry_failed_runs(db, now=now),
    }[read]
    _more(db, actor, todo, 100)
    fn()
    before, few = steps(db, fn)
    _more(db, actor, todo, 2000)
    after, many = steps(db, fn)
    assert after == before
    assert many < few * 1.5 + 200, f"{few} -> {many}"


def test_finding_open_questions_does_not_read_the_discussion(client, alex, todo, make_account, db):
    make_account("my-agent")
    body = {"list_id": todo["id"], "title": "Milk"}
    card = client.post(f"{API}/items", json=body, headers=alex).json()["id"]
    for text, asked in (("Hello", None), ("Which?", "my-agent")):
        note = {"body_md": text} | ({"assignee": asked} if asked else {})
        r = client.post(f"{API}/items/{card}/comments", json=note, headers=alex)
        assert r.status_code == 201, r.text
    with _reads(db, Comment) as reads:
        view = items.views(db, [db.get(Item, card)])[0]
    assert view["comment_count"] == 2
    [asks] = [r for sql, r in reads if sql.startswith("SELECT comments.item_id, comments.assignee")]
    assert not asks.get("comments")


def test_an_agenda_lists_equal_tasks_oldest_first(client, alex, todo, actor, db):
    """Same priority, same due date: in the order they were filed, whichever list they are in."""
    body = {"section_id": todo["section_id"], "name": "Errands"}
    other = client.post(f"{API}/lists", json=body, headers=alex).json()
    filed = [
        client.post(
            f"{API}/items",
            json={"list_id": place["id"], "title": "Milk", "due_at": "2020-01-01"},
            headers=alex,
        ).json()["id"]
        for place in (todo, other, todo, other)
    ]
    for scope in ("mine", "all"):
        r = client.get(f"{API}/today", params={"scope": scope, "fields": "id"}, headers=alex)
        assert [i["id"] for i in r.json()["overdue"]] == filed
