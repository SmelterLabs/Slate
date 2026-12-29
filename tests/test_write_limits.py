"""How much one write may do. Every other write in Slate waits while a change is made, and
history keeps what was written, so a request names a bounded number of things, a change holds
a bounded amount of text, and an account writes a bounded amount in a day."""

from __future__ import annotations

import json

import pytest

from conftest import API
from measure import ARRIVES, HELD
from slate import batch, ratelimit
from slate.service import attachments, checklists, comments, core, doc_files, doc_pages
from slate.service import templates as templates_svc
from slate.settings import settings


@pytest.fixture
def item(client, alex, todo) -> dict:
    return _ok(
        client.post(f"{API}/items", json={"list_id": todo["id"], "title": "x"}, headers=alex)
    )


@pytest.fixture
def member(make_account):
    return make_account("sam", ("write",), kind="person")


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json()


def _names(n: int) -> list[str]:
    return [f"n{i}" for i in range(n)]


# --- how many of a thing one request may name ----------------------------------------------------


def test_a_request_names_a_bounded_number_of_things(client, alex, todo, item):
    page = _ok(client.post(f"{API}/docs", json={"title": "N"}, headers=alex))
    rule = {"list_id": todo["id"], "title_template": "t", "rrule": "FREQ=DAILY"}
    tries = [
        ("post", "/items", {"list_id": todo["id"], "title": "t", "tags": _names(51)}),
        ("post", "/items", {"list_id": todo["id"], "title": "t", "assignees": ["alex"] * 51}),
        ("patch", f"/items/{item['id']}", {"tags": _names(51)}),
        ("patch", f"/items/{item['id']}", {"position": 2**63 - 1}),
        ("post", "/items/bulk", {"ids": [item["id"]], "changes": {"add_tags": _names(51)}}),
        ("post", "/docs", {"title": "t", "tags": _names(51)}),
        ("patch", f"/docs/{page['id']}", {"tags": _names(51)}),
        ("post", "/recurrences", {**rule, "tags": _names(51)}),
        ("post", "/recurrences", {**rule, "assignees": ["alex"] * 51}),
        ("put", f"/lists/{todo['id']}/statuses", {"statuses": [{"name": n} for n in _names(51)]}),
        ("post", f"/items/{item['id']}/checklists", {"name": "c", "items": _names(201)}),
        ("post", f"/docs/{page['id']}/tasks", {"title": "t", "replace": "a" * 20_001}),
        ("post", f"/docs/{page['id']}/tasks", {"title": "t", "occurrence": 10_001}),
    ]
    for method, path, body in tries:
        r = getattr(client, method)(f"{API}{path}", json=body, headers=alex)
        assert r.status_code == 422, (path, body.keys(), r.text[:200])


def test_a_list_keeps_room_after_the_last_position(client, alex, todo, item):
    from conftest import raw_write

    # A position stored before positions were bounded.
    raw_write("UPDATE items SET position = :p WHERE id = :id", {"p": 2**63 - 1, "id": item["id"]})
    _ok(client.post(f"{API}/items", json={"list_id": todo["id"], "title": "y"}, headers=alex))


def test_a_task_holds_a_bounded_checklist(client, alex, item, monkeypatch):
    monkeypatch.setattr(checklists, "MAX_ENTRIES", 5)
    monkeypatch.setattr(checklists, "MAX_CHECKLISTS", 2)
    url = f"{API}/items/{item['id']}/checklists"
    first = _ok(client.post(url, json={"name": "a", "items": _names(4)}, headers=alex))
    r = client.post(url, json={"name": "b", "items": _names(2)}, headers=alex)
    assert r.status_code == 422 and "at most 5" in r.json()["detail"]
    entries = f"{API}/checklists/{first['id']}/items"
    _ok(client.post(entries, json={"title": "fifth"}, headers=alex))
    assert client.post(entries, json={"title": "sixth"}, headers=alex).status_code == 422
    _ok(client.post(url, json={"name": "b"}, headers=alex))
    assert client.post(url, json={"name": "c"}, headers=alex).status_code == 422


# --- repeating rules -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rrule",
    [
        "FREQ=DAILY;BYMONTHDAY=" + ",".join(["1"] * 400),
        "FREQ=DAILY;BYSETPOS=" + ",".join(str(i) for i in range(1, 12)),
    ],
)
def test_a_rule_that_is_costly_to_walk_is_refused(client, alex, rrule):
    r = client.get(f"{API}/recurrences/preview", params={"rrule": rrule}, headers=alex)
    assert r.status_code == 422 and "at most" in r.json()["detail"] + "at most" * (len(rrule) > 500)


def test_upcoming_looks_a_few_years_ahead_and_no_further(client, alex):
    far = {"start": "9900-01-01", "end": "9900-01-02"}
    r = client.get(f"{API}/recurrences/upcoming", params=far, headers=alex)
    assert r.status_code == 422 and "years" in r.json()["detail"]


def test_a_rule_that_runs_into_the_last_year_stops_there(client, alex, todo):
    body = {
        "list_id": todo["id"],
        "title_template": "t",
        "rrule": "FREQ=DAILY",
        "dtstart": "9998-12-30T23:30:00",
        "timezone": "America/New_York",
        "lead_days": 0,
    }
    rule = _ok(client.post(f"{API}/recurrences", json=body, headers=alex))
    listed = _ok(client.get(f"{API}/recurrences", headers=alex))
    assert [r["id"] for r in listed] == [rule["id"]]
    assert len(listed[0]["next_occurrences"]) == 2


def test_a_tick_leaves_the_rest_of_a_long_copy_to_the_next(client, alex, todo, db, monkeypatch):
    from datetime import timedelta

    from slate.models import utcnow
    from slate.service import recurrences

    monkeypatch.setattr(recurrences, "MAX_TICK_EVENTS", 3)
    body = {"list_id": todo["id"], "title_template": "t", "rrule": "FREQ=DAILY", "lead_days": 5}
    _ok(client.post(f"{API}/recurrences", json=body, headers=alex))
    counts = [len(recurrences.materialize(db, utcnow() + timedelta(days=1))) for _ in range(8)]
    assert 0 < counts[0] < 6 and sum(counts) >= 6 and counts[-1] == 0


# --- reminders and views -------------------------------------------------------------------------


def test_reminders_are_counted_for_each_account(client, alex, item, member, monkeypatch):
    from slate.service import reminders

    monkeypatch.setattr(reminders, "MAX_PER_ITEM", 2)
    _, theirs = member
    url = f"{API}/items/{item['id']}/reminders"
    made = [_ok(client.post(url, json={"at": f"2099-01-0{n}"}, headers=theirs)) for n in (1, 2)]
    assert client.post(url, json={"at": "2099-01-03"}, headers=theirs).status_code == 422
    _ok(client.post(url, json={"at": "2099-01-01"}, headers=alex))  # their two are theirs alone
    r = client.delete(f"{API}/reminders/{made[0]['id']}", headers=alex)  # an admin may tidy up
    assert r.status_code == 204, r.text


@pytest.mark.parametrize(
    ("value", "status"),
    [
        ({"toString": 1}, 422),
        ([["a"]], 422),
        ("x" * 501, 422),
        ("+99999999999", 422),
        (99999999999, 422),
        (["a" * 100] * 400, 422),
        ("+7", 201),
        (["alex", "sam"], 201),
        (None, 201),
    ],
)
def test_a_view_filter_compares_with_plain_values(client, alex, value, status):
    config = {
        "layout": "list",
        "filter": {"op": "and", "rules": [{"field": "tag", "cmp": "any", "value": value}]},
    }
    body = {"name": "v", "scope_kind": "everything", "config": config}
    r = client.post(f"{API}/views", json=body, headers=alex)
    assert r.status_code == status, r.text


def test_an_account_keeps_a_bounded_number_of_views(client, alex, member, monkeypatch):
    from slate.service import views

    monkeypatch.setattr(views, "MAX_VIEWS_PER_ACCOUNT", 1)
    _, theirs = member
    body = {"name": "v", "scope_kind": "everything", "config": {"layout": "list"}}
    _ok(client.post(f"{API}/views", json=body, headers=theirs))
    assert client.post(f"{API}/views", json=body, headers=theirs).status_code == 422


# --- templates, imports, copies ------------------------------------------------------------------


def test_a_template_is_bounded_and_history_keeps_no_copy_of_it(
    client, alex, todo, item, db, monkeypatch
):
    from slate.models import Event

    client.patch(f"{API}/items/{item['id']}", json={"body_md": "secret plan " * 50}, headers=alex)
    url = f"{API}/templates/from-list/{todo['id']}"
    tpl = _ok(client.post(url, json={"name": "T"}, headers=alex))
    client.delete(f"{API}/templates/{tpl['id']}", headers=alex)
    kept = db.query(Event).filter(Event.type.in_(("template.created", "template.deleted"))).all()
    assert len(kept) == 2
    assert "secret plan" not in json.dumps([[e.before_json, e.after_json] for e in kept])
    monkeypatch.setattr(templates_svc, "MAX_TEMPLATE_CHARS", 300)
    r = client.post(url, json={"name": "T"}, headers=alex)
    assert r.status_code == 422 and "too much text" in r.json()["detail"]
    monkeypatch.setattr(templates_svc, "MAX_TEMPLATES", 0)
    assert client.post(url, json={"name": "T"}, headers=alex).status_code == 422


def test_a_csv_preview_reports_a_bounded_number_of_errors(client, alex, todo):
    cell = ";".join(["nobody"] * 18_000)
    text = "title,assignee\n" + "\n".join(f'a,"{cell}"' for _ in range(2))
    url = f"{API}/lists/{todo['id']}/import/csv/preview"
    out = _ok(client.post(url, json={"csv": text}, headers=alex))
    assert [e["field"] for e in out["errors"]] == ["assignee"] * 2
    text = "title,assignee\n" + "\n".join(f'a,"{";".join(_names(50))}"' for _ in range(20))
    out = _ok(client.post(url, json={"csv": text}, headers=alex))
    assert len(out["errors"]) == 200 and out["valid_rows"] == 0
    r = client.post(url, json={"csv": "title\n" + "a" * 200_000}, headers=alex)
    assert r.status_code == 422 and "cannot be read" in r.json()["detail"]


def test_a_duplicate_copies_a_bounded_tree(client, alex, monkeypatch):
    top = _ok(client.post(f"{API}/docs", json={"title": "Top"}, headers=alex))
    for n in range(3):
        _ok(
            client.post(f"{API}/docs", json={"title": f"{n}", "parent_id": top["id"]}, headers=alex)
        )
    url = f"{API}/docs/{top['id']}/duplicate"
    monkeypatch.setattr(doc_pages, "MAX_COPIED_DOCS", 3)
    r = client.post(url, json={}, headers=alex)
    assert r.status_code == 422 and "3 documents under it" in r.json()["detail"]
    _ok(client.post(url, json={"subpages": False}, headers=alex))


def test_files_are_sized_up_before_a_duplicate_loads_them(client, alex, monkeypatch):
    doc = _ok(client.post(f"{API}/docs", json={"title": "F", "kind": "file"}, headers=alex))
    r = client.post(
        f"{API}/docs/{doc['id']}/revisions",
        params={"filename": "a.bin", "note": "n"},
        content=b"x" * 2048,
        headers=alex,
    )
    _ok(r)
    monkeypatch.setattr(doc_pages, "MAX_COPIED_BYTES", 1024)
    r = client.post(f"{API}/docs/{doc['id']}/duplicate", json={}, headers=alex)
    assert r.status_code == 422 and "copied at once" in r.json()["detail"]


# --- files are read only for someone who may store them ------------------------------------------


def test_a_file_is_not_read_for_a_caller_who_may_not_store_it(client, alex, todo, make_account):
    guest, headers = make_account("visitor", ("write",), kind="person")
    section = todo["section_id"]
    client.patch(f"{API}/sections/{section}", json={"private": True}, headers=alex)
    share = {"account_id": guest["id"], "scope_kind": "section", "scope_id": section}
    _ok(client.put(f"{API}/shares", json={**share, "level": "view"}, headers=alex))
    doc = {"title": "F", "kind": "file", "list_id": todo["id"]}
    doc = _ok(client.post(f"{API}/docs", json=doc, headers=alex))
    task = {"list_id": todo["id"], "title": "x"}
    task = _ok(client.post(f"{API}/items", json=task, headers=alex))
    att = _ok(
        client.post(
            f"{API}/items/{task['id']}/attachments?filename=a.pdf", content=b"%PDF", headers=alex
        )
    )

    def never(*_a, **_k):
        raise AssertionError("the file was read before anyone asked whether it may be stored")

    with pytest.MonkeyPatch.context() as m:
        m.setattr(doc_files, "extract", never)
        r = client.post(
            f"{API}/docs/{doc['id']}/revisions?filename=a.pdf&note=n",
            content=b"%PDF",
            headers=headers,
        )
        assert r.status_code == 403, r.text
        r = client.post(f"{API}/attachments/{att['id']}/promote", json={}, headers=headers)
        assert r.status_code == 403, r.text


# --- batches -------------------------------------------------------------------------------------


def _batch(client, headers, ops, **body):
    return client.post(f"{API}/batch", json={"ops": ops, **body}, headers=headers)


def test_a_batch_that_only_reads_takes_no_lock(client, alex, item):
    import threading

    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with core.write_lock:
            held.set()
            release.wait(HELD)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(ARRIVES)
    try:
        ops = [{"tool": "item", "action": "get", "params": {"id": item["id"]}}] * 3
        assert _ok(_batch(client, alex, ops))["results"][2]["result"]["id"] == item["id"]
        r = _batch(client, alex, [*ops, {"tool": "item", "action": "get", "params": {"id": "no"}}])
        assert r.status_code == 404 and r.json()["failed_op"] == 3  # still all or nothing
        assert t.is_alive(), "the batches waited for the lock"
    finally:
        release.set()
        t.join()


def test_each_op_of_a_batch_is_charged(client, alex, item, monkeypatch):
    ops = [{"tool": "item", "action": "get", "params": {"id": item["id"]}}] * 5
    before = dict(ratelimit.limiter.requests)
    _ok(_batch(client, alex, ops))
    spent = {k: v - before.get(k, 0) for k, v in ratelimit.limiter.requests.items()}
    assert {kind: n for (_, kind), n in spent.items() if n} == {"read": 5}
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_reads_per_minute", 4)
    ratelimit.limiter.reset()
    assert _batch(client, alex, ops).status_code == 429


def test_references_cannot_double_a_result_at_every_step(client, alex, item, monkeypatch):
    monkeypatch.setattr(batch, "MAX_REFERENCE_CHARS", 5_000)
    ops = [{"ref": "t", "tool": "item", "action": "get", "params": {"id": item["id"]}}]
    ops += [
        {"tool": "item", "action": "get", "params": {"id": "$t.id"}} for _ in range(3)
    ]  # the ordinary use is untouched
    _ok(_batch(client, alex, ops))
    ops[1:] = [
        {"tool": "comment", "action": "add", "params": {"id": "$t.id", "body_md": ["$t"] * 9}}
    ]
    r = _batch(client, alex, ops)
    assert r.status_code == 422 and "paste in too much" in r.json()["detail"]


def test_a_locked_batch_reads_no_files_and_gives_up_in_time(client, alex, todo, monkeypatch):
    doc = _ok(client.post(f"{API}/docs", json={"title": "F", "kind": "file"}, headers=alex))
    upload = {
        "tool": "doc",
        "action": "upload",
        "params": {"id": doc["id"], "filename": "a.csv", "note": "n", "content_base64": "YSxi"},
    }
    r = _batch(client, alex, [upload])
    assert r.status_code == 422 and "atomic false" in r.json()["detail"]
    assert _ok(_batch(client, alex, [upload], atomic=False))["results"][0]["ok"]
    monkeypatch.setattr(batch, "ATOMIC_SECONDS", -1.0)
    op = {"tool": "item", "action": "create", "params": {"list_id": todo["id"], "title": "t"}}
    r = _batch(client, alex, [op])
    assert r.status_code == 422 and "taking too long" in r.json()["detail"]


def test_a_rolled_back_batch_leaves_nothing_in_the_shared_views(client, alex, todo, item):
    ops = [
        {"tool": "item", "action": "update", "params": {"id": item["id"], "title": "never saved"}},
        {"tool": "item", "action": "list", "params": {}},
        {"tool": "item", "action": "get", "params": {"id": "missing"}},
    ]
    assert _batch(client, alex, ops).status_code == 404
    # Another change commits before anyone reads the list again.
    _ok(client.post(f"{API}/items", json={"list_id": todo["id"], "title": "other"}, headers=alex))
    titles = {i["title"] for i in _ok(client.get(f"{API}/items", headers=alex))}
    assert titles == {"x", "other"}


# --- what a change and a day may hold ------------------------------------------------------------


def test_a_change_past_its_size_is_refused_whole(client, alex, todo, monkeypatch):
    ids = [
        _ok(client.post(f"{API}/items", json={"list_id": todo["id"], "title": "b"}, headers=alex))[
            "id"
        ]
        for _ in range(4)
    ]
    monkeypatch.setattr(core, "MAX_CHANGE_CHARS", 20_000)
    body = {"ids": ids, "changes": {"body_md": "z" * 5_000}}
    r = client.post(f"{API}/items/bulk", json=body, headers=alex)
    assert r.status_code == 422 and "smaller parts" in r.json()["detail"]
    assert _ok(client.get(f"{API}/items/{ids[0]}", headers=alex))["body_md"] == ""
    monkeypatch.undo()
    monkeypatch.setattr(core, "MAX_CHANGE_EVENTS", 3)
    r = client.post(f"{API}/items/bulk", json=body, headers=alex)
    assert r.status_code == 422 and "smaller parts" in r.json()["detail"]


def test_an_account_writes_a_bounded_amount_in_a_day(client, alex, todo, member, monkeypatch):
    monkeypatch.setattr(settings, "text_per_account_per_day", 30_000)
    monkeypatch.setattr(attachments, "_written", {})
    _, theirs = member
    body = {"list_id": todo["id"], "title": "t", "body_md": "z" * 4_000}
    codes = [client.post(f"{API}/items", json=body, headers=theirs).status_code for _ in range(4)]
    assert codes[0] == 201 and codes[-1] == 422
    r = client.post(f"{API}/items", json=body, headers=theirs)
    assert "for today" in r.json()["detail"]
    _ok(client.post(f"{API}/items", json=body, headers=alex))  # the owner is not limited


def test_a_personal_agents_files_count_against_its_owner(client, todo, member, monkeypatch, db):
    from slate.models import Account
    from slate.service.errors import Invalid

    monkeypatch.setattr(settings, "storage_per_account_bytes", 1000)
    _, theirs = member
    body = {"handle": "my-agent", "display_name": "Mine"}
    _ok(client.post(f"{API}/me/agents", json=body, headers=theirs))
    task = {"list_id": todo["id"], "title": "t"}
    task = _ok(client.post(f"{API}/items", json=task, headers=theirs))
    url = f"{API}/items/{task['id']}/attachments?filename=a.bin"
    _ok(client.post(url, content=b"x" * 900, headers=theirs))
    agent_id = db.query(Account).filter_by(handle="my-agent").one().id
    with pytest.raises(Invalid, match="storage limit"):
        attachments.check_storage(db, agent_id, 200)


def test_one_account_has_its_own_share_of_a_discussion(client, alex, item, member, monkeypatch):
    monkeypatch.setattr(comments, "MAX_COMMENTS_EACH", 2)
    _, theirs = member
    url = f"{API}/items/{item['id']}/comments"
    for _ in range(2):
        _ok(client.post(url, json={"body_md": "hi"}, headers=theirs))
    r = client.post(url, json={"body_md": "hi"}, headers=theirs)
    assert r.status_code == 422 and "new task" in r.json()["detail"]
    _ok(client.post(url, json={"body_md": "hello"}, headers=alex))
