"""Fast lane: Server-Timing, /stats, gzip, ETag/304 and the X-Slate-Cursor header."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import API, raw_write
from slate import fastlane
from slate.models import utcnow
from slate.service import item_cache, items, sections
from slate.settings import settings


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


def test_etag_is_keyed_with_secret_key(monkeypatch):
    import hashlib

    scope = {"path": "/api/v1/me", "query_string": b""}
    cursor = "0000001abcde"
    auth = "Bearer slate_0123456789AB_secretvalue0123456789"

    unkeyed = hashlib.blake2b(digest_size=12)
    for part in (cursor, scope["path"], "", auth):
        unkeyed.update(part.encode())
        unkeyed.update(b"\0")
    unkeyed_etag = f'W/"{unkeyed.hexdigest()}"'

    monkeypatch.setattr(settings, "secret_key", "a" * 32)
    tag_a = fastlane.etag_for(cursor, scope, auth)
    assert tag_a != unkeyed_etag

    monkeypatch.setattr(settings, "secret_key", "b" * 32)
    tag_b = fastlane.etag_for(cursor, scope, auth)
    assert tag_b != tag_a

    # Keys longer than blake2b's 64-byte raw key limit and unset keys are both supported.
    monkeypatch.setattr(settings, "secret_key", "k" * 100)
    assert fastlane.etag_for(cursor, scope, auth) != unkeyed_etag

    monkeypatch.setattr(settings, "secret_key", None)
    assert fastlane.etag_for(cursor, scope, auth) != unkeyed_etag
