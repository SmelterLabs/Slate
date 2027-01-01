"""The item cache behind `GET /items` must never answer differently from a fresh build.

Each test warms the cache, makes one kind of change through the API, then compares the cached
answer with the answer after the cache is emptied. With something private, readers who see only a
part of the workspace share the cache and must still be told nothing of the rest.
"""

from __future__ import annotations

import json
from types import SimpleNamespace, UnionType
from typing import Union, get_args, get_origin

import pytest
from pydantic import BaseModel

from conftest import API
from slate.api.items import ITEM_ADAPTER
from slate.api.schemas import ItemOut
from slate.models import Account
from slate.service import access, item_cache, items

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
    "duplicate deleted": lambda c, h, b: (
        c.post(
            f"{API}/items/{b['a']['id']}/links",
            json={"kind": "duplicated_by", "item_id": b["b"]["id"]},
            headers=h,
        ),
        _warm(c, h),
        c.delete(f"{API}/items/{b['b']['id']}", headers=h),
    )[-1],
    "source message deleted": lambda c, h, b: (
        _from_chat(c, h, f"list:{b['list']['id']}", b["list"]),
        _warm(c, h),
        c.delete(f"{API}/messages/{_sources(c, h)[0]}", headers=h),
    )[-1],
}


def _from_chat(client, headers, channel, lst) -> tuple[str, str]:
    """A card made from a new message in `channel`: `(message id, card id)`."""
    m = client.post(f"{API}/channels/{channel}/messages", json={"body_md": "hi"}, headers=headers)
    assert m.status_code == 201, m.text
    message = m.json()["id"]
    r = client.post(f"{API}/messages/{message}/task", json={"list_id": lst["id"]}, headers=headers)
    assert r.status_code == 201, r.text
    return message, r.json()["id"]


def _sources(client, headers) -> list[str]:
    """The messages the caller's cards say they came from."""
    cards = client.get(f"{API}/items", headers=headers).json()
    return [i["source_chat"]["message_id"] for i in cards if i["source_chat"]]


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


def test_a_limited_token_gets_later_and_fields_from_the_shared_cache(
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
    for hits in (0, 1):
        before = item_cache.cache.hits
        got = client.get(
            f"{API}/items",
            params={"list_id": todo["id"], "fields": "later,title"},
            headers=scoped,
        ).json()
        assert got == [{"id": card["id"], "title": "Scoped future", "later": True}]
        assert item_cache.cache.hits - before == hits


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


# --- A private section: one cache, and nobody learns of the other side -----------------------


LINKS = {
    "blocks": "blocking",
    "blocked_by": "blocked_by",
    "relates": "related",
    "duplicate_of": "duplicate_of",
    "duplicated_by": "duplicated_by",
}


@pytest.fixture
def border(client, alex, todo, make_account):
    """Open cards beside a private list: `<kind>` is linked to its own card in the private list,
    `<kind> open` to one everybody sees, `chat` was made from a message in the private channel,
    `chat open` from one in the open channel, `plain` names nothing. `readers`: who sees only the
    open side."""

    def post(path, body, headers=alex):
        r = client.post(f"{API}{path}", json=body, headers=headers)
        assert r.status_code < 300, r.text
        return r.json()

    secret = post("/sections", {"name": "Secret", "audience": "work"})
    hidden = post("/lists", {"section_id": secret["id"], "name": "Hidden"})
    ids, secrets = {}, [secret["id"], hidden["id"]]
    ids["plain"] = post("/items", {"list_id": todo["id"], "title": "plain"})["id"]
    ids["seen"] = post("/items", {"list_id": todo["id"], "title": "seen"})["id"]
    for kind in LINKS:
        behind = post("/items", {"list_id": hidden["id"], "title": f"behind {kind}"})["id"]
        secrets.append(behind)
        for name, other in ((kind, behind), (f"{kind} open", ids["seen"])):
            ids[name] = post("/items", {"list_id": todo["id"], "title": name})["id"]
            post(f"/items/{ids[name]}/links", {"kind": kind, "item_id": other})
    message, ids["chat"] = _from_chat(client, alex, f"list:{hidden['id']}", todo)
    secrets.append(message)
    # What a task says of its message is its own text, for whoever reads the task.
    client.patch(f"{API}/items/{ids['chat']}", json={"body_md": "", "title": "chat"}, headers=alex)
    _, ids["chat open"] = _from_chat(client, alex, f"list:{todo['id']}", todo)
    r = client.patch(f"{API}/sections/{secret['id']}", json={"private": True}, headers=alex)
    assert r.status_code == 200, r.text

    person, member = make_account("member", kind="person")
    worker, agent = make_account("other-agent")
    own = post("/me/agents", {"handle": "my-agent", "display_name": "My agent"}, member)

    def token(account_id, **extra):
        body = {"name": "t", "scopes": ["read"], **extra}
        made = post(f"/accounts/{account_id}/tokens", body)
        return {"Authorization": f"Bearer {made['token']}"}

    return SimpleNamespace(
        ids=ids,
        secrets=secrets,
        hidden=hidden,
        section=secret,
        list=todo,
        member_id=person["id"],
        readers={
            "member": member,
            "agent": agent,
            "personal agent": token(own["id"]),
            "limited token": token(worker["id"], limit={"list_ids": [todo["id"]]}),
        },
    )


SEES_A_PART = ["member", "agent", "personal agent", "limited token"]


def _by_id(client, headers, **params) -> dict[str, dict]:
    r = client.get(f"{API}/items", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return {i["id"]: i for i in r.json()}


def _count_builds(monkeypatch) -> list[str]:
    """The id of every card view built from now on, in a list that grows."""
    built: list[str] = []
    real = items.views

    def views(session, rows):
        built.extend(i.id for i in rows)
        return real(session, rows)

    monkeypatch.setattr(items, "views", views)
    monkeypatch.setattr(item_cache, "VERIFY", False)
    return built


@pytest.mark.parametrize("warm", [True, False], ids=["warm", "cold"])
@pytest.mark.parametrize("who", SEES_A_PART)
def test_a_card_names_nothing_its_reader_cannot_see(who, warm, client, alex, border):
    reader = border.readers[who]
    if warm:
        _warm(client, alex)
    else:
        item_cache.cache.clear()
    for _ in range(2):  # the second read finds what the first one left in the cache
        got = _by_id(client, reader)
        assert set(got) == set(border.ids.values())
        text = json.dumps(got)
        assert not [s for s in border.secrets if s in text]
        for kind, field in LINKS.items():
            assert got[border.ids[kind]][field] == []
            assert got[border.ids[f"{kind} open"]][field] == [border.ids["seen"]]
        # Waiting on a card it cannot see, it is not told that the card waits at all.
        assert got[border.ids["blocked_by"]]["blocked"] is False
        assert got[border.ids["blocked_by open"]]["blocked"] is True
        assert got[border.ids["chat"]]["source_chat"] is None
        assert got[border.ids["chat open"]]["source_chat"]["channel"] == f"list:{border.list['id']}"
    # And the owner's next read is whole again, whatever the reader left in the cache.
    whole = _by_id(client, alex)
    for kind, field in LINKS.items():
        assert len(whole[border.ids[kind]][field]) == 1
    assert whole[border.ids["blocked_by"]]["blocked"] is True
    assert whole[border.ids["chat"]]["source_chat"] is not None


@pytest.mark.parametrize("who", SEES_A_PART)
def test_only_cards_that_name_something_hidden_are_built_for_a_reader(
    who, client, alex, border, monkeypatch
):
    _warm(client, alex)
    built = _count_builds(monkeypatch)
    _by_id(client, border.readers[who])
    assert sorted(built) == sorted(border.ids[k] for k in (*LINKS, "chat"))


def test_what_a_reader_builds_is_kept_for_everyone(client, alex, border, monkeypatch):
    built = _count_builds(monkeypatch)
    item_cache.cache.clear()
    _by_id(client, border.readers["member"])
    built.clear()
    _by_id(client, border.readers["agent"], ids=border.ids["plain"])
    _by_id(client, alex, list_id=border.list["id"])
    assert built == []


def test_a_guest_neither_reads_nor_fills_the_cache(client, alex, border):
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    _share(client, alex, guest["id"], "list", border.list["id"])
    made = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    )
    headers = {"Authorization": f"Bearer {made.json()['token']}"}
    item_cache.cache.clear()
    hits = item_cache.cache.hits
    assert len(_by_id(client, headers)) == len(border.ids)
    assert item_cache.cache.stats() == {**item_cache.cache.stats(), "items": 0, "hits": hits}


def _share(client, alex, account_id, kind, scope_id) -> dict:
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": account_id,
            "scope_kind": kind,
            "scope_id": scope_id,
            "level": "view",
        },
        headers=alex,
    )
    assert r.status_code < 300, r.text
    return r.json()


def test_a_card_follows_what_its_reader_may_see_now(client, alex, border):
    """The same cached view, asked about again on every read: a card crossing the border and a
    share given or taken back show at once."""
    member = border.readers["member"]
    near = border.ids["blocked_by open"]
    seen = border.ids["seen"]

    def told():
        _warm(client, alex)
        view = _by_id(client, member)[near]
        return view["blocked_by"], view["blocked"]

    def move(list_id):
        r = client.post(
            f"{API}/items/bulk", json={"ids": [seen], "changes": {"list_id": list_id}}, headers=alex
        )
        assert r.status_code == 200, r.text

    assert told() == ([seen], True)
    move(border.hidden["id"])
    assert told() == ([], False)
    share = _share(client, alex, border.member_id, "section", border.section["id"])
    assert told() == ([seen], True)
    assert client.delete(f"{API}/shares/{share['id']}", headers=alex).status_code == 204
    assert told() == ([], False)
    move(border.list["id"])
    assert told() == ([seen], True)


def test_render_leaves_out_a_card_its_caller_cannot_see(client, alex, border, db):
    """Whatever ids it is handed: the cache holds everyone's cards."""
    _warm(client, alex)
    behind = border.secrets[2]
    assert behind in item_cache.cache._entries
    account = db.get(Account, border.member_id)
    access.attach(db, access.compute(db, account))
    token = item_cache.cache.begin(db)
    ids = [behind, border.ids["plain"]]
    got = item_cache.render(db, ids, items.views, ITEM_ADAPTER, token)
    assert [json.loads(v)["id"] for v in got] == [border.ids["plain"]]


@pytest.mark.parametrize("field", ["related", "source_chat"])
def test_a_field_missing_from_names_fails_the_suite(field, client, alex, border, monkeypatch):
    """`VERIFY`, on in every test, compares what a reader is given with a view built for it."""
    monkeypatch.setattr(item_cache, "NAMES", tuple(f for f in item_cache.NAMES if f != field))
    item_cache.cache.clear()
    with pytest.raises(item_cache.StaleView):
        client.get(f"{API}/items", headers=border.readers["member"])


def test_a_view_that_names_something_gone_meanwhile_is_not_kept(
    client, alex, border, db, monkeypatch
):
    """Its message is deleted while the view is being built, before the cache knows who names it."""
    card = border.ids["chat open"]
    monkeypatch.setattr(item_cache, "VERIFY", False)  # it would build, and so delete, twice
    item_cache.cache.clear()

    def views(session, rows):
        out = items.views(session, rows)
        event = SimpleNamespace(
            id="0",
            type="message.deleted",
            item_id=None,
            subject_id=out[0]["source_chat"]["message_id"],
        )
        item_cache.cache.invalidate(session, [event])
        return out

    token = item_cache.cache.begin(db)
    assert len(item_cache.render(db, [card], views, ITEM_ADAPTER, token)) == 1
    assert card not in item_cache.cache._entries


def test_a_reader_behind_the_last_change_stores_nothing(client, alex, board):
    """Its read began before a change that the cache was told of before it asked for its token.
    What it builds is the card as it was, and a later change to another card must not hide that."""
    card, other = board["a"]["id"], board["b"]["id"]
    before = client.get(f"{API}/items?ids={card}", headers=alex)
    pinned = before.headers["x-slate-cursor"]

    def rename(item_id):
        r = client.patch(f"{API}/items/{item_id}", json={"title": "new"}, headers=alex)
        assert r.status_code == 200, r.text

    rename(card)
    behind = SimpleNamespace(info={})
    behind.connection = lambda: behind
    behind.exec_driver_sql = lambda _: SimpleNamespace(scalar=lambda: pinned)
    stale = item_cache._Entry(
        before.content[1:-1],
        None,
        list_id=board["list"]["id"],
        is_open=True,
        start_at=None,
        due_at=None,
        names=(),
    )
    for _ in range(2):
        token = item_cache.cache.begin(behind)
        item_cache.cache.put(token, [(card, stale, ())])
        assert item_cache.cache.stats()["items"] == 0
    rename(other)
    assert client.get(f"{API}/items?ids={card}", headers=alex).json()[0]["title"] == "new"


# Every field of a card that everyone who sees the card may read: it follows from the card's own
# row, list, comments, files, runs and assignees. A subtask lives in its parent's list.
SAME_FOR_ALL_WHO_SEE_THE_CARD = """
    id list_id parent_id kind title body_md
    status.id status.name status.kind status.color
    priority start_at due_at due_date_only parked_until parked_note later completed_at
    waiting_on_account_id acceptance_md recurrence_id occurrence_at external_ref position
    created_by created_at updated_at archived_at trashed_at purge_at
    assignees.id assignees.handle assignees.display_name assignees.kind assigned_hidden
    tags custom_fields subtask_count comment_count open_asks checklist_done checklist_total
    attachment_count
    agent.state agent.by agent.at agent.note agent.progress agent.url agent.finished
    agent.reconciliation_required agent.attempts agent.last_error agent.next_retry_at
    agent.retries_paused
    agent_threads.account_id agent_threads.ref agent_threads.url
    run_requested_at
    ask.questions.id ask.questions.question ask.questions.options ask.questions.status
    ask.questions.answer ask.question ask.options ask.answered ask.comment_id ask.by_id ask.at
    standing.line standing.by_id standing.at standing.move_id
    stalled
"""
# These follow from a field in `item_cache.NAMES`: hidden with it.
FOLLOWS_A_NAME = """
    blocked
    source_chat.channel source_chat.channel_name source_chat.thread_id source_chat.message_id
    source_chat.url
"""


def _paths(model: type[BaseModel], prefix: str = "") -> set[str]:
    def models(hint) -> list[type[BaseModel]]:
        if get_origin(hint) in (Union, UnionType, list):
            return [m for arg in get_args(hint) for m in models(arg)]
        return [hint] if isinstance(hint, type) and issubclass(hint, BaseModel) else []

    out = set()
    for name, field in model.model_fields.items():
        inner = models(field.annotation)
        out |= {prefix + name} if not inner else set()
        for m in inner:
            out |= _paths(m, f"{prefix}{name}.")
    return out


def test_every_field_of_a_card_says_who_may_read_it():
    """A new field belongs in one of these lists. If it can name something outside the card's own
    list (another card, a message, a page), its reader may not be allowed to see that: put it in
    `item_cache.NAMES`, and have `item_cache._names` give the id it names."""
    named = {f for f in item_cache.NAMES if f != "source_chat"}
    decided = {*SAME_FOR_ALL_WHO_SEE_THE_CARD.split(), *FOLLOWS_A_NAME.split(), *named}
    assert _paths(ItemOut) == decided
