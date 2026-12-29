"""Fast lane: Server-Timing, /stats, gzip, ETag/304 and the X-Slate-Cursor header."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from datetime import timedelta

import pytest

from conftest import API, raw_write
from measure import ARRIVES
from slate import fastlane
from slate.models import utcnow
from slate.service import item_cache, items, sections


def _item(client, alex, todo, title="one"):
    r = client.post(f"{API}/items", json={"list_id": todo["id"], "title": title}, headers=alex)
    assert r.status_code == 201, r.text
    return r.json()


def test_every_api_response_carries_server_timing(client, alex):
    r = client.get(f"{API}/me", headers=alex)
    assert r.headers["server-timing"].startswith("app;dur=")


def test_stats_reports_latency_per_route_template(client, alex, todo):
    item = _item(client, alex, todo)
    for _ in range(3):
        client.get(f"{API}/items/{item['id']}", headers=alex)
    body = client.get(f"{API}/stats", headers=alex).json()
    routes = {(r["method"], r["route"]): r for r in body["routes"]}
    detail = routes[("GET", "/api/v1/items/{item_id}")]
    assert detail["count"] >= 3
    assert 0 <= detail["p50_ms"] <= detail["p95_ms"] <= detail["max_ms"]
    assert body["items"] == 1 and body["open_items"] == 1
    assert body["events"] > 0 and body["cursor"] != "0"


def test_stats_needs_a_token(client):
    assert client.get(f"{API}/stats").status_code == 401


def test_large_json_is_gzipped(client, alex, todo):
    for i in range(20):
        _item(client, alex, todo, f"item number {i}")
    r = client.get(f"{API}/items", headers={**alex, "Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip"
    assert len(r.json()) == 20


def test_unchanged_read_is_a_304_and_any_change_breaks_the_tag(client, alex, todo):
    path = f"{API}/lists/{todo['id']}"
    first = client.get(path, headers=alex)
    etag = first.headers["etag"]
    again = client.get(path, headers={**alex, "If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag

    client.patch(path, json={"name": "Updated"}, headers=alex).raise_for_status()
    after = client.get(path, headers={**alex, "If-None-Match": etag})
    assert after.status_code == 200 and after.json()["name"] == "Updated"
    assert after.headers["etag"] != etag


def test_tag_is_per_url_and_per_token(client, alex, todo, make_account):
    _, agent = make_account("agent", ("read",))
    a = client.get(f"{API}/lists", headers=alex).headers["etag"]
    b = client.get(f"{API}/lists/{todo['id']}", headers=alex).headers["etag"]
    c = client.get(f"{API}/lists", headers=agent).headers["etag"]
    assert len({a, b, c}) == 3
    # Someone else's tag never short-circuits: a different token gets the full answer.
    r = client.get(f"{API}/lists", headers={**agent, "If-None-Match": a})
    assert r.status_code == 200


def test_no_304_without_a_token(client, alex):
    etag = client.get(f"{API}/lists", headers=alex).headers["etag"]
    r = client.get(f"{API}/lists", headers={"If-None-Match": etag})
    assert r.status_code == 401


def test_time_dependent_reads_are_not_tagged(client, alex, todo):
    _item(client, alex, todo)
    for path in ("today", "items?stale=true", "checkin", "sections"):
        assert "etag" not in client.get(f"{API}/{path}", headers=alex).headers


@pytest.mark.parametrize("date_field", ["start_at", "due_at"])
def test_conditional_item_reads_recalculate_later(client, alex, todo, monkeypatch, date_field):
    now = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: now)
    monkeypatch.setattr(items, "utcnow", lambda: now)
    monkeypatch.setattr(sections, "utcnow", lambda: now)
    client.patch(f"{API}/me/prefs", headers=alex, json={"lead_days": 2}).raise_for_status()
    section_id = todo["section_id"]
    client.patch(
        f"{API}/sections/{section_id}", headers=alex, json={"project": True}
    ).raise_for_status()
    planning = {"due_at": (now + timedelta(days=3)).isoformat()}
    if date_field == "start_at":
        planning = {
            "start_at": (now + timedelta(days=1)).isoformat(),
            "due_at": (now + timedelta(days=2)).isoformat(),
        }
    item = client.post(
        f"{API}/items",
        headers=alex,
        json={
            "list_id": todo["id"],
            "title": "Draft",
            "assignees": ["alex"],
            **planning,
        },
    ).json()
    listing = f"{API}/items?list_id={todo['id']}"
    detail = f"{API}/items/{item['id']}"
    before_list = client.get(listing, headers=alex)
    before_detail = client.get(detail, headers=alex)
    checkin = f"{API}/checkin"
    before_checkin = client.get(checkin, headers=alex)
    before_sections = client.get(f"{API}/sections", headers=alex)
    assert before_list.json()[0]["later"] is True
    assert before_detail.json()["later"] is True
    assert before_checkin.json()["queue"][0]["later"] is True
    assert (
        next(row for row in before_sections.json() if row["id"] == section_id)["next_step"] is None
    )

    now += timedelta(days=2)
    for path, before in [
        (listing, before_list),
        (detail, before_detail),
        (checkin, before_checkin),
    ]:
        headers = {**alex, "If-None-Match": before.headers.get("etag", "*")}
        after = client.get(path, headers=headers)
        assert after.status_code == 200
        assert after.headers["x-slate-cursor"] == before.headers["x-slate-cursor"]
        body = after.json()
        row = body[0] if path == listing else body["queue"][0] if path == checkin else body
        assert row["later"] is False

    after_sections = client.get(
        f"{API}/sections",
        headers={**alex, "If-None-Match": before_sections.headers.get("etag", "*")},
    )
    assert after_sections.status_code == 200
    section = next(row for row in after_sections.json() if row["id"] == section_id)
    assert section["next_step"]["item_id"] == item["id"]


def test_cursor_header_lets_a_reader_follow_on_without_a_gap(client, alex, todo):
    _item(client, alex, todo, "before")
    r = client.get(f"{API}/items", headers=alex)
    cursor = r.headers["x-slate-cursor"]
    assert [i["title"] for i in r.json()] == ["before"]
    _item(client, alex, todo, "after")
    page = client.get(f"{API}/events?since={cursor}", headers=alex).json()
    assert [e["after"]["title"] for e in page["events"] if e["type"] == "item.created"] == ["after"]


# --- GET /items for agents: fields, paging, changed_since ---------------------------------------


def test_fields_trims_each_item_and_always_keeps_id(client, alex, todo):
    _item(client, alex, todo, "one")
    r = client.get(f"{API}/items?fields=title,status", headers=alex)
    assert r.status_code == 200
    [row] = r.json()
    assert set(row) == {"id", "title", "status"}
    assert row["status"]["name"] == "To do"


def test_unknown_field_is_a_422_listing_the_real_ones(client, alex):
    r = client.get(f"{API}/items?fields=title,colour", headers=alex)
    assert r.status_code == 422 and "colour" in r.json()["detail"]
    assert "due_at" in r.json()["detail"]


def test_full_items_keep_the_documented_shape(client, alex, todo):
    _item(client, alex, todo, "one")
    [row] = client.get(f"{API}/items", headers=alex).json()
    assert row["created_at"].endswith("Z")
    from slate.api.schemas import ItemOut

    assert set(row) == set(ItemOut.model_fields)


def test_limit_and_offset_page_in_order(client, alex, todo):
    for i in range(5):
        _item(client, alex, todo, f"t{i}")
    page1 = client.get(f"{API}/items?limit=2&fields=title", headers=alex).json()
    page2 = client.get(f"{API}/items?limit=2&offset=2&fields=title", headers=alex).json()
    page3 = client.get(f"{API}/items?limit=2&offset=4&fields=title", headers=alex).json()
    assert [i["title"] for i in page1 + page2 + page3] == [f"t{i}" for i in range(5)]


def test_changed_since_returns_exactly_the_items_touched_after_the_cursor(client, alex, todo):
    a = _item(client, alex, todo, "a")
    b = _item(client, alex, todo, "b")
    _item(client, alex, todo, "c")
    cursor = client.get(f"{API}/items", headers=alex).headers["x-slate-cursor"]
    assert client.get(f"{API}/items?changed_since={cursor}", headers=alex).json() == []

    client.patch(f"{API}/items/{a['id']}", json={"title": "a2"}, headers=alex)
    client.post(f"{API}/items/{b['id']}/comments", json={"body_md": "hi"}, headers=alex)
    d = _item(client, alex, todo, "d")
    changed = client.get(f"{API}/items?changed_since={cursor}", headers=alex).json()
    assert {i["id"] for i in changed} == {a["id"], b["id"], d["id"]}

    cursor2 = client.get(f"{API}/items?changed_since={cursor}", headers=alex).headers[
        "x-slate-cursor"
    ]
    client.post(f"{API}/items/{d['id']}/archive", headers=alex)
    gone = client.get(
        f"{API}/items?changed_since={cursor2}&include_archived=true&fields=archived_at",
        headers=alex,
    ).json()
    assert [i["id"] for i in gone] == [d["id"]] and gone[0]["archived_at"]


def test_unauthenticated_and_error_responses_omit_cursor_header(client, alex, make_account):
    unauth_me = client.get(f"{API}/me")
    assert unauth_me.status_code == 401
    assert "x-slate-cursor" not in unauth_me.headers
    assert "etag" not in unauth_me.headers

    unauth_items = client.get(f"{API}/items")
    assert unauth_items.status_code == 401
    assert "x-slate-cursor" not in unauth_items.headers

    alex_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    _, reader = make_account("reader", ("read",))
    forbidden = client.get(f"{API}/accounts/{alex_id}/tokens", headers=reader)
    assert forbidden.status_code == 403
    assert "x-slate-cursor" not in forbidden.headers


def test_expired_revoked_and_disabled_tokens_never_get_304(client, alex, make_account):
    acct, agent = make_account("agent", ("read",))
    token_id = agent["Authorization"].split("_")[1]
    first = client.get(f"{API}/me", headers=agent)
    assert first.status_code == 200
    etag = first.headers["etag"]

    hit = client.get(f"{API}/me", headers={**agent, "If-None-Match": etag})
    assert hit.status_code == 304
    assert hit.headers["etag"] == etag
    assert "x-slate-cursor" in hit.headers

    past = (utcnow() - timedelta(minutes=5)).isoformat()
    raw_write("UPDATE tokens SET expires_at = :at WHERE id = :id", {"at": past, "id": token_id})
    expired = client.get(f"{API}/me", headers={**agent, "If-None-Match": etag})
    assert expired.status_code == 401
    assert "x-slate-cursor" not in expired.headers

    raw_write(
        "UPDATE tokens SET expires_at = NULL, revoked_at = :at WHERE id = :id",
        {"at": past, "id": token_id},
    )
    revoked = client.get(f"{API}/me", headers={**agent, "If-None-Match": etag})
    assert revoked.status_code == 401
    assert "x-slate-cursor" not in revoked.headers

    raw_write("UPDATE tokens SET revoked_at = NULL WHERE id = :id", {"id": token_id})
    raw_write(
        "UPDATE accounts SET disabled_at = :at WHERE id = :id", {"at": past, "id": acct["id"]}
    )
    disabled = client.get(f"{API}/me", headers={**agent, "If-None-Match": etag})
    assert disabled.status_code == 401
    assert "x-slate-cursor" not in disabled.headers


def test_cookie_authenticated_request_keeps_cursor_header(client, alex):
    plain = alex["Authorization"].split(" ", 1)[1]
    token_id = plain.split("_")[1]
    raw_write("UPDATE tokens SET browser_session = 1 WHERE id = :id", {"id": token_id})
    client.cookies.set("slate_session", plain)
    r = client.get(f"{API}/me")
    assert r.status_code == 200
    assert "x-slate-cursor" in r.headers


def test_cursor_and_etag_bind_to_route_read_snapshot_not_pre_request_sample(
    client, alex, todo, monkeypatch
):
    """If a write commits after auth finishes and before the route opens its read snapshot,
    X-Slate-Cursor and ETag reflect the route's actual read snapshot rather than a stale
    pre-request sample; writes also return their committed X-Slate-Cursor."""
    from slate import db as slate_db
    from slate.api import auth as auth_api
    from slate.models import Source
    from slate.service import lists as lists_svc
    from slate.service.core import Actor

    created = _item(client, alex, todo, "Initial")
    patched = client.patch(f"{API}/items/{created['id']}", json={"title": "Patched"}, headers=alex)
    assert patched.status_code == 200
    patch_cursor = patched.headers["x-slate-cursor"]
    assert patch_cursor > "0"

    me = client.get(f"{API}/me", headers=alex).json()
    actor = Actor(account_id=me["account"]["id"], source=Source.api)
    real_bind = auth_api._bind_and_release
    injected_cursor = None

    def racing_bind(session, principal, state=None):
        nonlocal injected_cursor
        real_bind(session, principal, state)
        if injected_cursor is None:
            with slate_db.SessionLocal() as writer:
                lists_svc.update_list(writer, actor, todo["id"], name="Renamed Mid-Flight")
                from sqlalchemy import func, select

                from slate.models import Event

                injected_cursor = writer.scalar(select(func.max(Event.id)))

    monkeypatch.setattr(auth_api, "_bind_and_release", racing_bind)
    res = client.get(f"{API}/lists/{todo['id']}", headers=alex)
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed Mid-Flight"
    assert injected_cursor is not None and injected_cursor > patch_cursor
    assert res.headers["x-slate-cursor"] == injected_cursor

    # Matching If-None-Match with the returned ETag now hits 304 cleanly at `injected_cursor`.
    recheck = client.get(
        f"{API}/lists/{todo['id']}",
        headers={**alex, "If-None-Match": res.headers["etag"]},
    )
    assert recheck.status_code == 304
    assert recheck.headers["x-slate-cursor"] == injected_cursor


def test_snapshot_cursor_stays_pinned_to_wal_read_transaction_across_concurrent_writes(
    tmp_path, monkeypatch
):
    """While a GET /items transaction is pinned at WAL snapshot C0, a concurrent commit C1
    (and another reader warming item_cache at C1) neither leaks C1 views into the C0 read
    nor advances X-Slate-Cursor past C0."""
    import threading

    from fastapi.testclient import TestClient
    from sqlalchemy import func, select
    from sqlalchemy.orm import sessionmaker

    from slate import db as slate_db
    from slate.app import create_app
    from slate.models import Base, Event, Source
    from slate.service import accounts
    from slate.service import items as items_svc
    from slate.service import lists as lists_svc
    from slate.service import sections as sec_svc
    from slate.service.core import Actor
    from slate.settings import settings

    db_file = tmp_path / "snapshot.db"
    eng = slate_db.make_engine(f"sqlite+pysqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(eng)
    Factory = sessionmaker(bind=eng, expire_on_commit=False)
    monkeypatch.setattr(slate_db, "engine", eng)
    monkeypatch.setattr(slate_db, "SessionLocal", Factory)
    monkeypatch.setattr(settings, "database_path", str(db_file))
    item_cache.cache.clear()

    try:
        with Factory() as s:
            owner, _, plain_token = accounts.bootstrap(s, handle="alex", display_name="Alex")
            actor = Actor(account_id=owner.id, source=Source.api)
            sec = sec_svc.create_section(s, actor, name="Work", audience="work")
            lst = lists_svc.create_list(s, actor, section_id=sec.id, name="Tasks")
            it = items_svc.create_item(s, actor, list_id=lst.id, title="At C0")
            c0 = s.scalar(select(func.max(Event.id)))
            item_id = it.id

        headers = {"Authorization": f"Bearer {plain_token}"}
        real_query = items_svc.query_items
        c1_box: list[str] = []

        def racing_query(session, **kwargs):
            ids = real_query(session, **kwargs)
            if (
                not c1_box
                and kwargs.get("only_ids")
                and session.info.get(slate_db.SNAPSHOT_STATE_KEY) is not None
            ):
                # Commit C1 on a separate connection and warm item_cache at C1 while `session`
                # stays pinned to WAL snapshot C0.
                def concurrent_writer():
                    with Factory() as w:
                        items_svc.update_item(w, actor, item_id, {"title": "At C1"})
                        c1_box.append(w.scalar(select(func.max(Event.id))))
                    with Factory() as reader_c1:
                        tok = item_cache.cache.begin(reader_c1)
                        from slate.api.items import ITEM_ADAPTER

                        item_cache.render(reader_c1, [item_id], items_svc.views, ITEM_ADAPTER, tok)

                t = threading.Thread(target=concurrent_writer)
                t.start()
                t.join(ARRIVES)
            return ids

        monkeypatch.setattr(items_svc, "query_items", racing_query)
        with TestClient(create_app()) as tc:
            resp = tc.get(f"{API}/items", headers=headers)
            assert resp.status_code == 200
            assert len(c1_box) == 1 and c1_box[0] > c0
            assert resp.headers["x-slate-cursor"] == c0
            assert [row["title"] for row in resp.json() if row["id"] == item_id] == ["At C0"]

            delta = tc.get(f"{API}/events?since={resp.headers['x-slate-cursor']}", headers=headers)
            assert delta.status_code == 200
            assert [e["after"] for e in delta.json()["events"] if e["field"] == "title"] == [
                "At C1"
            ]
    finally:
        item_cache.cache.clear()
        eng.dispose()


def test_a_worker_thread_closes_its_cursor_connection_when_it_ends(tmp_path, monkeypatch):
    """sqlite3 ties a connection to itself, so one that is only dropped keeps its file and page
    cache until a garbage collection, and for good once the heap is frozen (app._freeze_again)."""
    from slate.settings import settings

    db_file = tmp_path / "cursor.db"
    with contextlib.closing(sqlite3.connect(db_file)) as conn:
        conn.execute("CREATE TABLE events (id TEXT)")
    monkeypatch.setattr(settings, "database_path", db_file)
    opened = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        opened.append(real(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", connect)
    read = []

    def work():
        read.extend([fastlane.current_cursor(), fastlane.current_cursor()])

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(ARRIVES)
    assert read == ["0", "0"] and len(opened) == 1  # one connection for the thread's life
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].execute("SELECT 1")
