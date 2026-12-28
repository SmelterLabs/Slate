"""What reading the log and filing a card cost, in SQLite steps, which other load cannot move:
events and cards that a read does not return must not add to it. And naming a stored file must not
read the file."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import event, insert

from conftest import API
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
    MessageFile,
    Source,
    utcnow,
)
from slate.service import (
    access,
    attachments,
    audit,
    chat,
    comments,
    doc_threads,
    items,
    permissions,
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


@contextmanager
def _walks_no_file(db):
    """Fails if a SELECT run inside reads a stored file's row at or past its bytes: SQLite
    reaches a later column by reading every page of the file before it. Judged from the compiled
    statement (`EXPLAIN`), because how a plan is worded differs between SQLite versions."""
    seen: list[tuple] = []

    def note(_conn, _cursor, sql, params, *_):
        if sql.startswith(("SELECT", "WITH")):  # a guest's filter is a recursive CTE
            seen.append((sql, params))

    event.listen(engine, "before_cursor_execute", note)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", note)
    raw = db.connection().connection.driver_connection
    bytes_at = {  # the table's root page: where `data` stands in its rows
        raw.execute(
            "SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = ?", (t.name,)
        ).fetchone()[0]: list(t.c).index(t.c.data)
        for t in (DocFile.__table__, MessageFile.__table__)
    }
    checked = 0
    for sql, params in seen:
        ops = raw.execute(f"EXPLAIN {sql}", params).fetchall()
        first = {
            p1: bytes_at[p2] for _, op, p1, p2, *_ in ops if op == "OpenRead" if p2 in bytes_at
        }
        late = [p2 for _, op, p1, p2, *_ in ops if op == "Column" and p2 >= first.get(p1, 1000)]
        assert not late, f"reads columns {late} of a file's row: {sql}"
        checked += "doc_files" in sql or "message_files" in sql
    assert checked, "no statement read a files table"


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
