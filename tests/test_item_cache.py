"""The item cache behind `GET /items` must never answer differently from a fresh build.

Each test warms the cache, makes one kind of change through the API, then compares the cached
answer with the answer after the cache is emptied.
"""

from __future__ import annotations

import pytest

from conftest import API
from slate.service import item_cache

QUERIES = [{}, {"include_archived": "true"}]


def _same_as_fresh(client, headers):
    cached = [client.get(f"{API}/items", params=q, headers=headers).json() for q in QUERIES]
    item_cache.cache.clear()
    fresh = [client.get(f"{API}/items", params=q, headers=headers).json() for q in QUERIES]
    assert cached == fresh
    return cached[0]


@pytest.fixture
def board(client, alex, todo):
    def new(title, **extra):
        r = client.post(
            f"{API}/items", json={"list_id": todo["id"], "title": title, **extra}, headers=alex
        )
        assert r.status_code == 201, r.text
        return r.json()

    a, b, c = new("a"), new("b"), new("c")
    child = new("child", parent_id=a["id"])
    client.post(
        f"{API}/items/{b['id']}/links",
        json={"kind": "blocked_by", "item_id": c["id"]},
        headers=alex,
    )
    _same_as_fresh(client, alex)  # warm
    return {"a": a, "b": b, "c": c, "child": child, "list": todo}


def _warm(client, alex):
    for q in QUERIES:
        client.get(f"{API}/items", params=q, headers=alex)


def test_cache_serves_hits(client, alex, board):
    _warm(client, alex)
    before = item_cache.cache.stats()["hits"]
    _warm(client, alex)
    assert item_cache.cache.stats()["hits"] > before


CHANGES = {
    "title": lambda c, h, b: c.patch(
        f"{API}/items/{b['a']['id']}", json={"title": "A2"}, headers=h
    ),
    "blocker done": lambda c, h, b: c.patch(
        f"{API}/items/{b['c']['id']}", json={"status": "Done"}, headers=h
    ),
    "child archived": lambda c, h, b: c.post(f"{API}/items/{b['child']['id']}/archive", headers=h),
    "child trashed": lambda c, h, b: c.post(f"{API}/items/{b['child']['id']}/trash", headers=h),
    "child added": lambda c, h, b: c.post(
        f"{API}/items",
        json={"list_id": b["list"]["id"], "title": "kid", "parent_id": b["b"]["id"]},
        headers=h,
    ),
    "link": lambda c, h, b: c.post(
        f"{API}/items/{b['a']['id']}/links",
        json={"kind": "blocks", "item_id": b["c"]["id"]},
        headers=h,
    ),
    "unlink": lambda c, h, b: c.delete(
        f"{API}/items/{b['b']['id']}/links",
        params={"kind": "blocked_by", "other": b["c"]["id"]},
        headers=h,
    ),
    "comment": lambda c, h, b: c.post(
        f"{API}/items/{b['a']['id']}/comments", json={"body_md": "hi"}, headers=h
    ),
    "checklist": lambda c, h, b: c.post(
        f"{API}/items/{b['a']['id']}/checklists", json={"items": ["x", "y"]}, headers=h
    ),
    "tags": lambda c, h, b: c.patch(
        f"{API}/items/{b['a']['id']}", json={"tags": ["home", "work"]}, headers=h
    ),
    "tag renamed": lambda c, h, b: (
        c.patch(f"{API}/items/{b['a']['id']}", json={"tags": ["home"]}, headers=h),
        _warm(c, h),
        c.patch(f"{API}/tags/home", json={"name": "house"}, headers=h),
    )[-1],
    "statuses renamed": lambda c, h, b: c.put(
        f"{API}/lists/{b['list']['id']}/statuses",
        json={
            "statuses": [
                {"name": "Backlog", "kind": "open"},
                {"name": "Doing", "kind": "active"},
                {"name": "Shipped", "kind": "done"},
            ],
            "fallback": "Backlog",
        },
        headers=h,
    ),  # fmt: skip
    "assignee renamed": lambda c, h, b: (
        c.patch(f"{API}/items/{b['a']['id']}", json={"assignees": ["alex"]}, headers=h),
        _warm(c, h),
        c.patch(
            f"{API}/accounts/{c.get(f'{API}/me', headers=h).json()['account']['id']}",
            json={"display_name": "Alex Renamed"},
            headers=h,
        ),
    )[-1],  # fmt: skip
    "report": lambda c, h, b: c.post(
        f"{API}/items/{b['a']['id']}/report", json={"state": "working", "note": "on it"}, headers=h
    ),
    "list archived": lambda c, h, b: c.patch(
        f"{API}/lists/{b['list']['id']}", json={"archived": True}, headers=h
    ),
    "deleted": lambda c, h, b: c.delete(f"{API}/items/{b['b']['id']}", headers=h),
}


@pytest.mark.parametrize("change", CHANGES)
def test_cached_items_match_a_fresh_build_after(change, client, alex, board):
    r = CHANGES[change](client, alex, board)
    assert r.status_code < 400, r.text
    _same_as_fresh(client, alex)


def test_ids_filter_returns_those_items_in_order(client, alex, board):
    ids = [board["c"]["id"], board["a"]["id"], "nope"]
    got = client.get(f"{API}/items", params={"ids": ",".join(ids)}, headers=alex).json()
    assert [i["id"] for i in got] == [board["a"]["id"], board["c"]["id"]]  # position order


def test_a_write_from_another_process_drops_the_cache(client, alex, board, db):
    """No in-process event: the cache sees the database's newest event moved and starts over."""
    from conftest import raw_write
    from slate.ids import new_event_id

    _warm(client, alex)
    actor = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    raw_write("UPDATE items SET title = 'outside' WHERE id = :id", {"id": board["a"]["id"]})
    raw_write(
        "INSERT INTO events (id, item_id, subject_id, actor_id, source, type, at) "
        "VALUES (:id, :item, :item, :actor, 'system', 'item.updated', "
        "'2026-10-24T00:00:00.000000Z')",
        {"id": new_event_id(), "item": board["a"]["id"], "actor": actor},
    )
    titles = {i["id"]: i["title"] for i in client.get(f"{API}/items", headers=alex).json()}
    assert titles[board["a"]["id"]] == "outside"


def test_fields_reads_are_cut_from_the_cache(client, alex, board):
    whole = client.get(f"{API}/items", headers=alex).json()
    hits = item_cache.cache.hits
    trimmed = client.get(f"{API}/items?fields=title,status,blocked", headers=alex).json()
    assert item_cache.cache.hits > hits
    keep = {"id", "title", "status", "blocked"}
    assert trimmed == [{k: v for k, v in i.items() if k in keep} for i in whole]
    assert list(trimmed[0]) == [k for k in whole[0] if k in keep]  # field order kept


def test_checkin_queue_comes_from_the_cache(client, alex, board):
    for item in client.get(f"{API}/items", headers=alex).json():
        client.patch(f"{API}/items/{item['id']}", json={"assignees": ["alex"]}, headers=alex)
    full = client.get(f"{API}/checkin", headers=alex).json()
    assert len(full["queue"]) == 4
    item_cache.cache.clear()
    assert client.get(f"{API}/checkin", headers=alex).json()["queue"] == full["queue"]
    short = client.get(f"{API}/checkin?fields=title,due_at", headers=alex).json()
    assert short["queue"] == [
        {"id": i["id"], "title": i["title"], "due_at": i["due_at"]} for i in full["queue"]
    ]


def test_later_recomputes_on_clock_advance_and_lead_days_change(client, alex, todo, monkeypatch):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import items

    t0 = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: t0)
    monkeypatch.setattr(items, "utcnow", lambda: t0)

    card = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Future task",
            "due_at": (t0 + timedelta(days=15)).isoformat(),
        },
        headers=alex,
    ).json()

    # Warm whole-item and fields=id,later reads: due in 15 days > default 14 -> later=True.
    first = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    assert first[0]["id"] == card["id"] and first[0]["later"] is True
    first_f = client.get(
        f"{API}/items", params={"list_id": todo["id"], "fields": "later,title"}, headers=alex
    ).json()
    assert first_f == [{"id": card["id"], "title": "Future task", "later": True}]

    # Change lead_days preference to 20 -> later flips to False on cache hit.
    r = client.patch(f"{API}/me/prefs", json={"lead_days": 20}, headers=alex)
    assert r.status_code == 200, r.text
    hits = item_cache.cache.hits
    second = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    assert item_cache.cache.hits > hits
    assert second[0]["later"] is False
    second_f = client.get(
        f"{API}/items", params={"list_id": todo["id"], "fields": "later,title"}, headers=alex
    ).json()
    assert second_f == [{"id": card["id"], "title": "Future task", "later": False}]

    # Reset lead_days to 14 -> later=True again, then advance clock by 2 days -> later=False.
    client.patch(f"{API}/me/prefs", json={"lead_days": 14}, headers=alex).raise_for_status()
    assert (
        client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()[0]["later"]
        is True
    )
    t1 = t0 + timedelta(days=2)
    monkeypatch.setattr(item_cache, "utcnow", lambda: t1)
    monkeypatch.setattr(items, "utcnow", lambda: t1)
    hits = item_cache.cache.hits
    third = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    assert item_cache.cache.hits > hits
    assert third[0]["later"] is False
    third_f = client.get(
        f"{API}/items", params={"list_id": todo["id"], "fields": "later,title"}, headers=alex
    ).json()
    assert third_f == [{"id": card["id"], "title": "Future task", "later": False}]


def test_reference_list_items_are_never_later(client, alex, todo, monkeypatch):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import items

    t0 = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: t0)
    monkeypatch.setattr(items, "utcnow", lambda: t0)

    ref_list = client.post(
        f"{API}/lists",
        json={"section_id": todo["section_id"], "name": "Reference", "reference": True},
        headers=alex,
    ).json()
    card = client.post(
        f"{API}/items",
        json={
            "list_id": ref_list["id"],
            "title": "Ref item",
            "due_at": (t0 + timedelta(days=30)).isoformat(),
        },
        headers=alex,
    ).json()
    assert card["later"] is False
    # Warm and hit cache
    for _ in range(2):
        got = client.get(f"{API}/items", params={"list_id": ref_list["id"]}, headers=alex).json()
        assert got[0]["id"] == card["id"] and got[0]["later"] is False


def test_body_md_containing_later_false_is_preserved_when_later_is_true(
    client, alex, todo, monkeypatch
):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import items

    t0 = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: t0)
    monkeypatch.setattr(items, "utcnow", lambda: t0)

    literal = 'example payload: {"later":false,"note":"keep me"}'
    card = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Literal body",
            "body_md": literal,
            "due_at": (t0 + timedelta(days=30)).isoformat(),
        },
        headers=alex,
    ).json()
    assert card["later"] is True
    assert card["body_md"] == literal

    # Warm then read from cache (whole and fields=)
    for _ in range(2):
        got = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
        assert got[0]["later"] is True
        assert got[0]["body_md"] == literal
        trimmed = client.get(
            f"{API}/items",
            params={"list_id": todo["id"], "fields": "later,body_md"},
            headers=alex,
        ).json()
        assert trimmed == [{"id": card["id"], "body_md": literal, "later": True}]
        assert list(trimmed[0]) == ["id", "body_md", "later"]


def test_warm_whole_and_repeated_fields_reads_skip_json_loads(client, alex, todo, monkeypatch):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import items

    t0 = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: t0)
    monkeypatch.setattr(items, "utcnow", lambda: t0)

    # Create both undated, later=False dated, and later=True dated items.
    client.post(f"{API}/items", json={"list_id": todo["id"], "title": "Undated"}, headers=alex)
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Soon",
            "due_at": (t0 + timedelta(days=2)).isoformat(),
        },
        headers=alex,
    )
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Later",
            "due_at": (t0 + timedelta(days=30)).isoformat(),
        },
        headers=alex,
    )

    # Warm whole-item cache and seed projections for two field sets.
    whole_before = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    f1_before = client.get(
        f"{API}/items",
        params={"list_id": todo["id"], "fields": "due_at,title,status"},
        headers=alex,
    ).json()
    f2_before = client.get(
        f"{API}/items",
        params={"list_id": todo["id"], "fields": "later,title"},
        headers=alex,
    ).json()

    # Disable VERIFY so only the warm render path runs, then forbid json.loads during warm reads.
    monkeypatch.setattr(item_cache, "VERIFY", False)
    real_loads = item_cache.json.loads

    def _forbid_loads(*args, **kwargs):
        raise AssertionError("warm render should not call json.loads()")

    monkeypatch.setattr(item_cache.json, "loads", _forbid_loads)

    whole_resp = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex)
    f1_resp = client.get(
        f"{API}/items",
        params={"list_id": todo["id"], "fields": "due_at,title,status"},
        headers=alex,
    )
    f2_resp = client.get(
        f"{API}/items",
        params={"list_id": todo["id"], "fields": "later,title"},
        headers=alex,
    )
    assert whole_resp.status_code == 200
    assert f1_resp.status_code == 200
    assert f2_resp.status_code == 200

    whole_after = real_loads(whole_resp.content)
    f1_after = real_loads(f1_resp.content)
    f2_after = real_loads(f2_resp.content)
    assert whole_after == whole_before
    assert f1_after == f1_before
    assert f2_after == f2_before
    # Field order matches ItemOut order (id, title, status, due_at) regardless of query param order.
    assert list(f1_after[0]) == ["id", "title", "status", "due_at"]
    assert list(f2_after[0]) == ["id", "title", "later"]


def test_projection_cache_is_bounded_per_entry(client, alex, todo):
    card = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Bounded"}, headers=alex
    ).json()
    field_sets = [
        "title",
        "title,status",
        "title,priority",
        "title,due_at",
        "title,later",
        "title,position",
    ]
    for fields in field_sets:
        got = client.get(
            f"{API}/items", params={"list_id": todo["id"], "fields": fields}, headers=alex
        ).json()
        expected_keys = {"id", *fields.split(",")}
        assert set(got[0]) == expected_keys
        assert got[0]["id"] == card["id"]

    entry = item_cache.cache._entries[card["id"]]
    assert len(entry.projections) <= item_cache.MAX_PROJECTIONS


def test_restricted_caller_computes_later_and_fields_without_touching_cache(
    client, alex, todo, monkeypatch
):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import items

    t0 = utcnow()
    monkeypatch.setattr(item_cache, "utcnow", lambda: t0)
    monkeypatch.setattr(items, "utcnow", lambda: t0)

    card = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Scoped future",
            "due_at": (t0 + timedelta(days=30)).isoformat(),
        },
        headers=alex,
    ).json()
    me = client.get(f"{API}/me", headers=alex).json()["account"]
    tok = client.post(
        f"{API}/accounts/{me['id']}/tokens",
        json={"name": "scoped", "scopes": ["read"], "limit": {"list_ids": [todo["id"]]}},
        headers=alex,
    ).json()["token"]
    scoped = {"Authorization": f"Bearer {tok}"}

    item_cache.cache.clear()
    hits_before = item_cache.cache.hits
    got = client.get(
        f"{API}/items",
        params={"list_id": todo["id"], "fields": "later,title"},
        headers=scoped,
    ).json()
    assert got == [{"id": card["id"], "title": "Scoped future", "later": True}]
    assert item_cache.cache.hits == hits_before
    assert item_cache.cache.stats()["items"] == 0


# --- Who reads must not matter ---------------------------------------------------------------


@pytest.fixture
def readers(client, alex, board, make_account):
    """Callers who each see only part of the event log, by name."""
    _, member = make_account("member", kind="person")
    worker, agent = make_account("my-agent")
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    shared = client.put(
        f"{API}/shares",
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": board["list"]["id"],
            "level": "view",
        },
        headers=alex,
    )
    assert shared.status_code < 300, shared.text

    def token(account_id, **extra):
        r = client.post(
            f"{API}/accounts/{account_id}/tokens",
            json={"name": "t", "scopes": ["read"], **extra},
            headers=alex,
        )
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    return {
        "member": member,
        "agent": agent,
        "guest": token(guest["id"]),
        "limited token": token(worker["id"], limit={"list_ids": [board["list"]["id"]]}),
    }


READERS = ["member", "agent", "guest", "limited token"]
READS = ["/items", "/items?fields=id,title&limit=2", "/today", "/checkin"]


def _hidden_event(client, alex):
    """Record a personal event of alex's, the newest in the log; returns its id."""
    r = client.patch(f"{API}/me/prefs", json={"lead_days": 20}, headers=alex)
    assert r.status_code == 200, r.text
    page = client.get(
        f"{API}/events", params={"type": "account.prefs_changed", "limit": 50}, headers=alex
    ).json()
    return page["events"][-1]["id"]


@pytest.mark.parametrize("who", READERS)
def test_a_reader_who_cannot_see_the_newest_event_keeps_the_cache(
    who, client, alex, board, readers
):
    _hidden_event(client, alex)
    _warm(client, alex)
    kept = dict(item_cache.cache._entries)
    assert len(kept) == 4
    for path in READS:
        assert client.get(f"{API}{path}", headers=readers[who]).status_code == 200
    assert item_cache.cache._entries == kept  # the same entries, not rebuilt ones
    misses = item_cache.cache.misses
    _warm(client, alex)
    assert item_cache.cache.misses == misses


@pytest.mark.parametrize("who", READERS)
def test_a_hidden_event_reaches_no_reader(who, client, alex, board, readers):
    """The cache looks at the whole log; its reader still learns nothing from that."""
    reader = readers[who]
    before = [client.get(f"{API}{path}", headers=reader).content for path in READS[:2]]
    hidden = _hidden_event(client, alex)
    assert [client.get(f"{API}{path}", headers=reader).content for path in READS[:2]] == before
    for path in (*READS, "/events?limit=500"):
        r = client.get(f"{API}{path}", headers=reader)
        assert r.status_code == 200, r.text
        assert hidden not in r.text


@pytest.mark.parametrize("who", READERS)
def test_a_hidden_write_from_another_process_still_drops_the_cache(
    who, client, alex, board, readers
):
    """The reader who comes first cannot see the outside event; the cache notices it anyway."""
    from conftest import raw_write
    from slate.ids import new_event_id

    _warm(client, alex)
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    raw_write("UPDATE items SET title = 'outside' WHERE id = :id", {"id": board["a"]["id"]})
    raw_write(
        "INSERT INTO events (id, subject_id, actor_id, source, type, at) "
        "VALUES (:id, :me, :me, 'system', 'account.prefs_changed', "
        "'2026-10-24T00:00:00.000000Z')",
        {"id": new_event_id(), "me": me},
    )
    for headers in (readers[who], alex):
        titles = {i["id"]: i["title"] for i in client.get(f"{API}/items", headers=headers).json()}
        assert titles[board["a"]["id"]] == "outside"
