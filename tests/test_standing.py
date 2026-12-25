"""One line of truth on every card (`standing`, and whose move it is), review only with
something to check, questions that close when answered, stale badges and stalled cards."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest
from sqlalchemy import event, select

from conftest import API
from conftest import item_events as _events
from run_proofs import remember, run_fields
from slate.models import Event, Source, utcnow
from slate.service import access, core, due, push, work
from slate.service import items as items_svc
from slate.service.brief import closing_line
from slate.service.core import Actor
from test_migrations import _alembic, _row


def _item(client, h, list_id, title="Send the invoice", **kw):
    r = client.post(f"{API}/items", json={"list_id": list_id, "title": title, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _next(client, h, **body):
    r = client.post(f"{API}/work/next", json=body, headers=h)
    assert r.status_code == 200, r.text
    return remember(client, h, r.json())


def _finish(client, h, item_id, **body):
    return client.post(
        f"{API}/work/{item_id}/finish", json=run_fields(client, h, item_id, **body), headers=h
    )


def _done(client, h, item_id, **body):
    r = _finish(client, h, item_id, **body)
    assert r.status_code == 200, r.text
    return r.json()["item"]


def _view(client, h, item_id):
    return client.get(f"{API}/items/{item_id}", headers=h).json()


def _me(client, h):
    return client.get(f"{API}/me", headers=h).json()["account"]


def _taken(client, alex, ch, todo, **kw):
    item = _item(client, alex, todo["id"], **{"assignees": ["agent"], **kw})
    assert _next(client, ch)["item"]["id"] == item["id"]
    return item


def _inbox(client, h):
    return client.get(f"{API}/inbox", headers=h).json()


# --- standing ----------------------------------------------------------------------------------


def test_status_is_the_standing_and_it_rides_on_the_events(client, alex, todo, make_account):
    agent, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    view = _done(client, ch, item["id"], outcome="answered", reply="Long reply…",
                 status="Waiting on the bank, not on you")  # fmt: skip
    standing = view["standing"]
    assert standing["line"] == "Waiting on the bank, not on you"
    assert standing["by_id"] == agent["id"] and standing["at"]
    reported = _events(client, alex, item["id"], "item.reported")[-1]
    assert reported["after"]["status"] == "Waiting on the bank, not on you"
    finished = _events(client, alex, item["id"], "item.work_finished")[-1]
    assert finished["after"]["status"] == "Waiting on the bank, not on you"
    assert not [e for e in _events(client, alex, item["id"]) if e["type"] == "item.standing"]


def test_standing_is_derived_from_the_reply_then_the_note(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    reply = "\n\n## **Sent** the `invoice` to [the client](https://example.com/c).\nMore text."
    assert _done(client, ch, item["id"], outcome="answered", reply=reply)["standing"]["line"] == (
        "Sent the invoice to the client."
    )
    other = _taken(client, alex, ch, todo, title="Other")
    view = _done(client, ch, other["id"], outcome="blocked", note="x" * 300)
    assert view["standing"]["line"] == "x" * 139 + "…"


def test_a_working_report_never_changes_the_standing(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    r = client.post(
        f"{API}/items/{item['id']}/report",
        json={"state": "blocked", "note": "Need the VPN", "status": "Stuck on the VPN"},
        headers=ch,
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"{API}/items/{item['id']}/report", json={"state": "working", "note": "Trying"}, headers=ch
    )
    assert r.json()["standing"]["line"] == "Stuck on the VPN"


def test_the_question_is_an_asks_standing_and_a_status_with_ask_is_refused(
    client, alex, todo, make_account
):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    bad = _finish(client, ch, item["id"], outcome="ask", question="Go?", status="Asking")
    assert bad.status_code == 422
    view = _done(client, ch, item["id"], outcome="ask", question="Start the import now?")
    assert view["standing"]["line"] == "Start the import now?"


@pytest.mark.parametrize("status", ["", "two\nlines", "x" * 141])
def test_status_is_one_line_of_1_to_140(client, alex, todo, make_account, status):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    assert _finish(client, ch, item["id"], outcome="done", status=status).status_code == 422


def test_no_report_no_standing_and_it_stays_after_done(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    assert _view(client, alex, item["id"])["standing"] is None
    view = _done(client, ch, item["id"], outcome="done", reply="Sent it.")
    assert view["status"]["kind"] == "done"
    assert view["standing"]["line"] == "Sent it."


# --- whose move --------------------------------------------------------------------------------


def test_move_is_whoever_the_card_waits_on(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    view = _done(client, ch, item["id"], outcome="ask", question="Go?")
    assert view["standing"]["move_id"] == _me(client, alex)["id"]


def test_move_for_a_review_is_the_person_it_is_for(client, alex, todo, make_account):
    _, ch = make_account("agent")
    bob, _ = make_account("bob", kind="person")
    item = _taken(client, alex, ch, todo)
    view = _done(client, ch, item["id"], outcome="review", status="Check the draft")
    assert view["standing"]["move_id"] == _me(client, alex)["id"]  # default: the owner
    assert view["waiting_on_account_id"] is None
    other = _taken(client, alex, ch, todo, title="Other")
    view = _done(client, ch, other["id"], outcome="review", status="Check it", waiting_on="bob")
    assert view["standing"]["move_id"] == bob["id"]


def test_move_is_nobody_on_a_closed_card(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    assert (
        _done(client, ch, item["id"], outcome="done", reply="Sent.")["standing"]["move_id"] is None
    )


def test_move_is_an_agent_assignee_but_never_a_person_just_for_being_assigned(
    client, alex, todo, make_account
):
    agent, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    view = _done(client, ch, item["id"], outcome="answered", reply="Half done.")
    assert view["standing"]["move_id"] == agent["id"]

    people = _item(client, alex, todo["id"], title="People", assignees=["alex"])
    client.post(
        f"{API}/items/{people['id']}/comments",
        json={"body_md": "Rows?", "assignee": "agent"},
        headers=alex,
    )
    assert _next(client, ch)["item"]["id"] == people["id"]
    view = _done(client, ch, people["id"], outcome="answered", reply="Waiting on the vendor.")
    assert view["standing"]["move_id"] is None
    r = client.patch(
        f"{API}/items/{people['id']}", json={"waiting_on_account_id": "alex"}, headers=alex
    )
    assert r.status_code == 200, r.text
    assert _view(client, alex, people["id"])["standing"]["move_id"] == _me(client, alex)["id"]


def test_move_is_nobody_on_an_open_card_with_no_assignee_or_wait(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _item(client, alex, todo["id"], title="Loose")
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Rows?", "assignee": "agent"},
        headers=alex,
    )
    assert _next(client, ch)["item"]["id"] == item["id"]
    view = _done(client, ch, item["id"], outcome="answered", reply="1,204.")
    assert view["standing"]["move_id"] is None


# --- review needs something to check ------------------------------------------------------------


def test_review_without_a_status_stays_in_review_and_requests_clarification(
    client, alex, todo, make_account
):
    from slate.service.reports import CLARIFICATION_STANDING

    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    r = _finish(client, ch, item["id"], outcome="review", reply="All done, have a look")
    assert r.status_code == 200, r.text
    view = _view(client, alex, item["id"])
    assert view["completed_at"] is None
    assert view["agent"]["state"] == "review"
    assert view["standing"]["line"] == CLARIFICATION_STANDING
    reported = _events(client, alex, item["id"], "item.reported")[-1]["after"]
    assert reported["clarification_requested"] is True
    brief = client.get(f"{API}/items/{item['id']}/brief", headers=alex).json()["text"]
    assert "clarify in one line" in brief

    other = _item(client, alex, todo["id"], title="Direct report", assignees=["agent"])
    r = client.post(f"{API}/items/{other['id']}/report", json={"state": "review"}, headers=ch)
    assert r.status_code == 200, r.text
    other_view = r.json()
    assert other_view["completed_at"] is None
    assert other_view["agent"]["state"] == "review"
    assert other_view["standing"]["line"] == CLARIFICATION_STANDING


def test_closing_lines_carry_the_status():
    assert closing_line("x\nSLATE: done: Sent the invoice.").status == "Sent the invoice."
    assert closing_line("SLATE: review: Check the draft linked above.").outcome == "review"
    assert closing_line("SLATE: later").status is None
    assert closing_line("SLATE: answered.").outcome == "answered"
    ask = closing_line("SLATE: ask alex: Start? [Yes | No]")
    assert (ask.outcome, ask.status) == ("ask", None)
    assert ask.questions == [{"question": "Start?", "options": ["Yes", "No"]}]


@pytest.mark.parametrize("line", ["SLATE: review", "SLATE: review:"])
def test_a_bare_review_line_stays_in_review_and_a_review_line_with_text_sets_standing(
    client, alex, todo, make_account, line
):
    from slate.service.reports import CLARIFICATION_STANDING

    _, ch = make_account("agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": f"Finished.\n{line}"},
        headers=ch,
    )
    bare_view = _view(client, alex, item["id"])
    assert bare_view["completed_at"] is None
    assert bare_view["status"]["kind"] != "done"
    assert bare_view["agent"]["state"] == "review"
    assert bare_view["standing"]["line"] == CLARIFICATION_STANDING
    other = _item(client, alex, todo["id"], title="Draft", assignees=["agent"])
    client.post(
        f"{API}/items/{other['id']}/comments",
        json={"body_md": "Drafted.\nSLATE: review: Check the draft linked above."},
        headers=ch,
    )
    view = _view(client, alex, other["id"])
    assert view["agent"]["state"] == "review"
    assert view["standing"]["line"] == "Check the draft linked above."


# --- questions close when answered -------------------------------------------------------------


def _asked(client, alex, ch, todo, **kw):
    item = _item(client, alex, todo["id"], assignees=["agent"], **kw)
    ask = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Can you post it Friday?", "assignee": "agent"},
        headers=alex,
    ).json()
    assert _next(client, ch)["item"]["id"] == item["id"]
    return item, ask


def _resolved(client, h, item_id, comment_id):
    return [
        e["after"]["reason"]
        for e in _events(client, h, item_id, "comment.resolved")
        if e["subject_id"] == comment_id
    ]


@pytest.mark.parametrize(
    ("outcome", "body"),
    [
        ("later", {}),
        ("review", {"status": "Check the post"}),
        ("ask", {"question": "Which Friday?"}),
        ("blocked", {"note": "The site is down"}),
        ("done", {}),
    ],
)
def test_every_finish_but_failed_and_release_resolves_the_turns_asks(
    client, alex, todo, make_account, outcome, body
):
    _, ch = make_account("agent")
    item, ask = _asked(client, alex, ch, todo, due_at=(utcnow() + timedelta(days=3)).isoformat())
    assert _finish(client, ch, item["id"], outcome=outcome, **body).status_code == 200
    assert _resolved(client, alex, item["id"], ask["id"]) == ["answered"]


@pytest.mark.parametrize(
    ("outcome", "body"), [("failed", {"note": "exit 1"}), ("release", {})]
)  # fmt: skip
def test_failed_and_release_leave_the_asks_open(client, alex, todo, make_account, outcome, body):
    _, ch = make_account("agent")
    item, ask = _asked(client, alex, ch, todo)
    assert _finish(client, ch, item["id"], outcome=outcome, **body).status_code == 200
    assert _resolved(client, alex, item["id"], ask["id"]) == []


def test_the_migration_resolves_old_asks_the_agent_already_answered(tmp_path):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "d8f6b2e4c913").returncode == 0
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="acc000000001", handle="alex", kind="person", role="owner")
        _row(conn, "accounts", id="acc000000002", handle="my-agent", kind="agent", role="member")
        _row(conn, "sections", id="sec000000001", slug="home", audience="work")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="l")
        _row(conn, "items", id="itm000000001", list_id="lst000000001", kind="task",
             created_by="acc000000001")  # fmt: skip
        # Asked, then answered by the agent: resolved. Asked after its last word: left open.
        _row(conn, "comments", id="com000000001", item_id="itm000000001",
             author_id="acc000000001", assignee_id="acc000000002",
             created_at="2026-11-01T10:00:00.000000Z")  # fmt: skip
        _row(conn, "comments", id="com000000002", item_id="itm000000001",
             author_id="acc000000002", created_at="2026-11-01T11:00:00.000000Z")  # fmt: skip
        _row(conn, "comments", id="com000000003", item_id="itm000000001",
             author_id="acc000000001", assignee_id="acc000000002",
             created_at="2026-11-01T12:00:00.000000Z")  # fmt: skip
        # Addressed to a person: never touched.
        _row(conn, "comments", id="com000000004", item_id="itm000000001",
             author_id="acc000000002", assignee_id="acc000000001",
             created_at="2026-11-01T09:00:00.000000Z")  # fmt: skip
    assert _alembic(db, "upgrade", "head").returncode == 0
    with sqlite3.connect(db) as conn:
        rows = dict(conn.execute("SELECT id, resolved_at FROM comments ORDER BY id"))
        untouched = conn.execute(
            "SELECT resolved_by_id FROM comments WHERE id IN ('com000000003', 'com000000004')"
        ).fetchall()
        by = conn.execute("SELECT resolved_by_id FROM comments WHERE id='com000000001'").fetchone()
    assert rows["com000000001"] == "2026-11-01T11:00:00.000000Z" and by == ("acc000000002",)
    assert rows["com000000003"] is None and rows["com000000004"] is None
    assert untouched == [(None,), (None,)]


# --- stale badges ------------------------------------------------------------------------------


def test_a_working_badge_with_no_run_is_cleared_after_30_minutes(
    client, alex, todo, make_account, db
):
    _, ch = make_account("agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    client.post(f"{API}/items/{item['id']}/report", json={"state": "working"}, headers=ch)
    seen = {e["event"]["id"] for e in _inbox(client, alex)}
    db.expire_all()
    assert due.clear_stale_badges(db, now=utcnow() + timedelta(minutes=29)) == 0
    assert due.clear_stale_badges(db, now=utcnow() + timedelta(minutes=31)) == 1
    view = _view(client, alex, item["id"])
    assert view["agent"] is None
    last = _events(client, alex, item["id"], "item.reported")[-1]
    assert last["after"]["state"] == "idle" and last["after"]["reason"] == "stale"
    assert last["source"] == "system"
    assert [e for e in _inbox(client, alex) if e["event"]["id"] not in seen] == []


def test_a_working_badge_with_a_live_lease_stays(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    _next(client, ch, lease_seconds=7200)
    db.expire_all()
    assert due.clear_stale_badges(db, now=utcnow() + timedelta(minutes=45)) == 0
    assert _view(client, alex, item["id"])["agent"]["state"] == "working"


# --- stalled cards -----------------------------------------------------------------------------


def _answered(client, alex, ch, todo, **kw):
    item = _taken(client, alex, ch, todo, **kw)
    _done(client, ch, item["id"], outcome="answered", reply="Did part of it.")
    return item


def _tick(db, hours=4.1):
    db.expire_all()
    return due.poke_stalled(db, now=utcnow() + timedelta(hours=hours))


def _pokes(client, h, item_id):
    return [
        e for e in _events(client, h, item_id, "item.run_requested")
        if e["after"]["reason"] == "stalled"
    ]  # fmt: skip


def test_an_answered_card_is_poked_once_after_4_hours(client, alex, todo, make_account, db):
    agent, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    assert _tick(db, hours=3.9) == 0
    assert _tick(db) == 1
    assert _tick(db) == 0  # once
    (poke,) = _pokes(client, alex, item["id"])
    assert poke["after"]["for"] == [agent["id"]] and poke["source"] == "system"
    assert _next(client, ch)["item"]["id"] == item["id"]  # takeable once
    brief = client.get(f"{API}/items/{item['id']}/brief", headers=ch).json()["text"]
    assert "still open" in brief and "`done`, `ask`, `later` or `review`" in brief
    _done(client, ch, item["id"], outcome="done", reply="Finished it.")
    assert _view(client, alex, item["id"])["stalled"] is False


@pytest.mark.parametrize(
    "kw",
    [
        {"due_at": "2099-01-01"},
        {"start_at": "2099-01-01"},
        {"waiting_on_account_id": "other-agent"},
    ],
)
def test_a_card_with_time_to_come_or_a_wait_is_not_stalled(
    client, alex, todo, make_account, db, kw
):
    _, ch = make_account("agent")
    make_account("other-agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    _next(client, ch)
    _done(client, ch, item["id"], outcome="answered", reply="Part.")
    client.patch(f"{API}/items/{item['id']}", json=kw, headers=alex)
    assert _tick(db) == 0


def _stalled(client, alex, ch, todo, db):
    item = _answered(client, alex, ch, todo)
    seen = {e["event"]["id"] for e in _inbox(client, alex)}
    assert _tick(db) == 1
    assert _next(client, ch)["item"]["id"] == item["id"]
    _done(client, ch, item["id"], outcome="answered", reply="Still part of it.")
    return item, seen


def test_reference_list_does_not_poke_an_answered_card(client, alex, todo, make_account, db):
    _, agent = make_account("my-agent")
    item = _answered(client, alex, agent, todo, assignees=["my-agent"])
    client.patch(
        f"{API}/lists/{todo['id']}", headers=alex, json={"reference": True}
    ).raise_for_status()
    assert _tick(db) == 0
    assert not _events(client, alex, item["id"], "item.run_requested")


@pytest.mark.parametrize("defer", ["parked", "later"])
def test_deferred_card_is_not_poked_or_marked_stalled(client, alex, todo, make_account, db, defer):
    _, agent = make_account("my-agent")
    item = _answered(client, alex, agent, todo, assignees=["my-agent"])
    route = f"{API}/items/{item['id']}"
    until = utcnow() + timedelta(days=10)
    if defer == "later":
        client.patch(f"{API}/me/prefs", headers=alex, json={"lead_days": 20}).raise_for_status()
        deferred, clear = {"due_at": until.isoformat()}, {"due_at": None}
    else:
        deferred = {
            "parked_until": until.date().isoformat(),
            "parked_note": "Waiting for the draft",
        }
        clear = {"parked_until": None, "parked_note": None}
    client.patch(route, headers=alex, json=deferred).raise_for_status()
    assert _tick(db) == 0
    client.patch(route, headers=alex, json=clear).raise_for_status()
    assert _tick(db) == 1
    assert _next(client, agent)["item"]["id"] == item["id"]
    client.patch(route, headers=alex, json=deferred).raise_for_status()
    _done(client, agent, item["id"], outcome="answered", reply="Still waiting.")
    assert not _view(client, alex, item["id"])["stalled"]
    assert not _events(client, alex, item["id"], "item.stalled")


def test_a_poked_run_that_answers_again_marks_the_card_stalled(
    client, alex, todo, make_account, db
):
    agent, ch = make_account("agent")
    item, seen = _stalled(client, alex, ch, todo, db)
    view = _view(client, alex, item["id"])
    assert view["stalled"] is True
    (ev,) = _events(client, alex, item["id"], "item.stalled")
    assert ev["after"]["agent_id"] == agent["id"]
    new = [e for e in _inbox(client, alex) if e["event"]["id"] not in seen]
    assert ("stalled", "item.stalled") in [(e["reason"], e["event"]["type"]) for e in new]
    assert _tick(db, hours=9) == 0  # no further poke
    db.expire_all()
    stalled = db.scalar(select(Event).where(Event.type == "item.stalled"))
    note = push.notification_for(db, stalled, "stalled")
    assert note["title"] == f"{agent['display_name']} stopped without finishing: {item['title']}"
    assert "stalled" in push.DEFAULT_REASONS


def test_run_now_clears_stalled(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item, _ = _stalled(client, alex, ch, todo, db)
    assert client.post(f"{API}/items/{item['id']}/run", headers=alex).status_code == 202
    assert _view(client, alex, item["id"])["stalled"] is False


def test_a_new_ask_clears_stalled(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item, _ = _stalled(client, alex, ch, todo, db)
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Where are we?", "assignee": "agent"},
        headers=alex,
    )
    assert _view(client, alex, item["id"])["stalled"] is False


def test_a_finish_other_than_answered_clears_stalled(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item, _ = _stalled(client, alex, ch, todo, db)
    r = client.post(
        f"{API}/work/{item['id']}/finish",
        json={"outcome": "review", "status": "Check the half that is done"},
        headers=ch,
    )
    assert r.status_code == 200, r.text
    assert _view(client, alex, item["id"])["stalled"] is False


# --- review round: guests, races, binding, migration, dedup, blanks, recipients -------------


def test_a_persons_finish_carries_no_status_it_did_not_write(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    _done(client, ch, item["id"], outcome="answered", reply="Half done.")
    me = _me(client, alex)["id"]
    r = client.post(f"{API}/work/{item['id']}/finish", json={"outcome": "release"}, headers=alex)
    assert r.status_code == 200, r.text
    finished = _events(client, alex, item["id"], "item.work_finished")
    assert [e["after"]["status"] for e in finished if e["actor_id"] != me] == ["Half done."]
    assert all("status" not in e["after"] for e in finished if e["actor_id"] == me)


def _between(monkeypatch, during):
    """Run `during()` once, after the scheduler step has read its candidates and before it
    takes the write lock: another request winning that gap."""
    real = due.apply_change
    fired = []

    def wrapped(*a, **kw):
        if not fired:
            fired.append(True)
            during()
        return real(*a, **kw)

    monkeypatch.setattr(due, "apply_change", wrapped)


def test_the_stale_sweep_rechecks_under_the_lock(client, alex, todo, make_account, db, monkeypatch):
    agent, ch = make_account("agent")
    item = _item(client, alex, todo["id"], assignees=["agent"])
    client.post(f"{API}/items/{item['id']}/report", json={"state": "working"}, headers=ch)
    db.expire_all()
    # Between the read and the write the agent takes the card: a live run, a fresh badge.
    actor = Actor(account_id=agent["id"], source=Source.api)
    _between(monkeypatch, lambda: work.take(db, actor, item["id"], lease=7200))
    assert due.clear_stale_badges(db, now=utcnow() + timedelta(minutes=31)) == 0
    assert _view(client, alex, item["id"])["agent"]["state"] == "working"
    reported = _events(client, alex, item["id"], "item.reported")
    assert all(e["after"].get("reason") != "stale" for e in reported)


def test_the_stalled_poke_rechecks_under_the_lock(
    client, alex, todo, make_account, db, monkeypatch
):
    _, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    db.expire_all()
    actor = Actor(account_id=_me(client, alex)["id"], source=Source.api)
    later = {"due_at": "2099-01-01"}
    _between(monkeypatch, lambda: items_svc.update_item(db, actor, item["id"], later))
    assert due.poke_stalled(db, now=utcnow() + timedelta(hours=4.1)) == 0
    assert _pokes(client, alex, item["id"]) == []


def test_a_poke_is_for_its_agent_only(client, alex, todo, make_account, db):
    agent, ch = make_account("agent")
    _, oh = make_account("other-agent")
    item = _answered(client, alex, ch, todo)  # assigned to agent only, so the poke is its
    both = {"assignees": ["agent", "other-agent"]}
    client.patch(f"{API}/items/{item['id']}", json=both, headers=alex)
    assert _tick(db) == 1
    # The other assignee takes the card: its run is not the poked one.
    assert _next(client, oh)["item"]["id"] == item["id"]
    brief = client.get(f"{API}/items/{item['id']}/brief", headers=oh).json()["text"]
    assert "still open" not in brief
    _done(client, oh, item["id"], outcome="answered", reply="I looked too.")
    assert _view(client, alex, item["id"])["stalled"] is False
    # The poke still waits for its agent, whose run is the poked one.
    assert _next(client, ch)["item"]["id"] == item["id"]
    brief = client.get(f"{API}/items/{item['id']}/brief", headers=ch).json()["text"]
    assert "still open" in brief
    _done(client, ch, item["id"], outcome="answered", reply="Still not done.")
    assert _view(client, alex, item["id"])["stalled"] is True
    stalled = [e["after"] for e in _events(client, alex, item["id"], "item.stalled")]
    assert stalled == [{"agent_id": agent["id"]}]


def test_an_unleased_answer_after_a_poke_does_not_stall(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    assert _tick(db) == 1
    body = {"outcome": "answered", "reply": "Hm."}
    r = client.post(f"{API}/work/{item['id']}/finish", json=body, headers=ch)
    assert r.status_code == 200, r.text
    assert _view(client, alex, item["id"])["stalled"] is False
    assert _events(client, alex, item["id"], "item.stalled") == []


def test_a_closed_card_answered_for_an_ask_does_not_stall(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    assert _tick(db) == 1
    client.patch(f"{API}/items/{item['id']}", json={"status": "Done"}, headers=alex)
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "One more question", "assignee": "agent"},
        headers=alex,
    )
    assert _next(client, ch)["item"]["id"] == item["id"]
    _done(client, ch, item["id"], outcome="answered", reply="Answered it.")
    assert _events(client, alex, item["id"], "item.stalled") == []


def test_a_disabled_agent_is_not_poked(client, alex, todo, make_account, db):
    agent, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    r = client.patch(f"{API}/accounts/{agent['id']}", json={"disabled": True}, headers=alex)
    assert r.status_code == 200, r.text
    assert _tick(db) == 0
    assert _pokes(client, alex, item["id"]) == []


def test_the_migration_counts_an_ask_from_when_it_reached_the_agent(tmp_path):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "d8f6b2e4c913").returncode == 0
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="acc000000001", handle="alex", kind="person", role="owner")
        _row(conn, "accounts", id="acc000000002", handle="my-agent", kind="agent", role="member")
        _row(conn, "sections", id="sec000000001", slug="home", audience="work")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="l")
        _row(conn, "items", id="itm000000001", list_id="lst000000001", kind="task",
             created_by="acc000000001")  # fmt: skip
        # Written at 09:00, addressed to the agent at 11:00; the agent's 10:00 comment came
        # before it was asked anything, so the Ask stays open.
        _row(conn, "comments", id="com000000001", item_id="itm000000001",
             author_id="acc000000001", assignee_id="acc000000002",
             created_at="2026-11-01T09:00:00.000000Z")  # fmt: skip
        _row(conn, "comments", id="com000000002", item_id="itm000000001",
             author_id="acc000000002", created_at="2026-11-01T10:00:00.000000Z")  # fmt: skip
        _row(conn, "events", id="0000000000001", type="comment.assigned", item_id="itm000000001",
             subject_id="com000000001", actor_id="acc000000001", source="api",
             after_json='{"assignee_id": "acc000000002", "comment_id": "com000000001"}',
             at="2026-11-01T11:00:00.000000Z")  # fmt: skip
    assert _alembic(db, "upgrade", "head").returncode == 0
    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT resolved_at FROM comments WHERE id='com000000001'").fetchone()
    assert row == (None,)


def test_a_finish_that_repeats_a_report_keeps_the_meaningful_line(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    reply = "Sent the invoice to the client.\nDetails follow."
    r = client.post(
        f"{API}/items/{item['id']}/report",
        json=run_fields(client, ch, item["id"], state="done", reply=reply),
        headers=ch,
    )
    assert r.status_code == 200, r.text
    view = _done(client, ch, item["id"], outcome="done", reply=reply)
    assert view["standing"]["line"] == "Sent the invoice to the client."
    said = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    assert [c["body_md"] for c in said].count(reply) == 1


@pytest.mark.parametrize("status", ["   ", "\t", " a\nb "])
def test_a_blank_or_multiline_status_is_refused_at_the_door(
    client, alex, todo, make_account, status
):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    assert _finish(client, ch, item["id"], outcome="review", status=status).status_code == 422
    body = {"state": "review", "status": status}
    r = client.post(f"{API}/items/{item['id']}/report", json=body, headers=ch)
    assert r.status_code == 422


def test_a_status_is_trimmed(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    view = _done(client, ch, item["id"], outcome="review", status="  Check the draft  ")
    assert view["standing"]["line"] == "Check the draft"


def test_a_person_switching_the_reviewer_moves_the_move(client, alex, todo, make_account):
    _, ch = make_account("agent")
    bob, _ = make_account("bob", kind="person")
    item = _taken(client, alex, ch, todo)
    _done(client, ch, item["id"], outcome="review", status="Check the draft")
    body = {"state": "review", "status": "Bob checks it", "waiting_on": "bob"}
    r = client.post(f"{API}/items/{item['id']}/report", json=body, headers=alex)
    assert r.status_code == 200, r.text
    view = _view(client, alex, item["id"])
    assert view["standing"]["line"] == "Check the draft"  # a person's report keeps the line
    assert view["standing"]["move_id"] == bob["id"]


def _poked_and_answered(client, ch, item, db):
    assert _tick(db) == 1
    assert _next(client, ch)["item"]["id"] == item["id"]
    _done(client, ch, item["id"], outcome="answered", reply="Still partway.")


def _told(client, h, item_id):
    return [
        e for e in _inbox(client, h) if e["event"]["type"] == "item.stalled"
        and e["event"]["item_id"] == item_id
    ]  # fmt: skip


def test_a_stall_is_told_to_the_cards_people_not_the_owner(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    _, bh = make_account("bob", kind="person")
    wendy, wh = make_account("wendy", kind="person")
    # An assignee (who filed it) and a watcher are told; the owner, who does not follow it,
    # is not.
    body = {"list_id": todo["id"], "title": "People", "assignees": ["agent", "bob"]}
    filed = client.post(f"{API}/items", json=body, headers=bh).json()
    r = client.put(f"{API}/items/{filed['id']}/watchers", json={"watchers": ["wendy"]}, headers=bh)
    assert r.status_code == 200, r.text
    assert _next(client, ch)["item"]["id"] == filed["id"]
    _done(client, ch, filed["id"], outcome="answered", reply="Part.")
    _poked_and_answered(client, ch, filed, db)
    ev = _events(client, alex, filed["id"], "item.stalled")[0]
    assert set(ev["after"]) == {"agent_id"}
    assert _told(client, bh, filed["id"]) and _told(client, wh, filed["id"])
    assert _told(client, alex, filed["id"]) == []
    assert wendy["id"]


def test_a_stall_nobody_can_see_goes_to_the_owner(client, alex, make_account, db):
    agent, ch = make_account("agent")
    gone, _ = make_account("gone", kind="person")
    sec = client.post(f"{API}/sections", json={"name": "P", "audience": "work"}, headers=alex)
    sec = sec.json()
    client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex)
    lst = client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "L"}, headers=alex)
    lst = lst.json()
    for acct in (agent, gone):
        share = {"account_id": acct["id"], "scope_kind": "section", "scope_id": sec["id"],
                 "level": "edit"}  # fmt: skip
        r = client.put(f"{API}/shares", json=share, headers=alex)
        assert r.status_code in (200, 201), r.text
    body = {"list_id": lst["id"], "title": "Private", "assignees": ["agent", "gone"]}
    item = client.post(f"{API}/items", json=body, headers=alex).json()
    client.put(f"{API}/items/{item['id']}/watchers", json={"watchers": []}, headers=alex)
    assert _next(client, ch)["item"]["id"] == item["id"]
    _done(client, ch, item["id"], outcome="answered", reply="Part.")
    # The one person on it loses access before the stall: the owner is told instead.
    gone_share = {"account_id": gone["id"], "scope_kind": "section", "scope_id": sec["id"],
                  "level": None}  # fmt: skip
    r = client.put(f"{API}/shares", json=gone_share, headers=alex)
    assert r.status_code in (200, 201, 204), r.text
    _poked_and_answered(client, ch, item, db)
    assert _told(client, alex, item["id"])


def test_closing_a_stalled_card_ends_the_stall_for_good(client, alex, todo, make_account, db):
    _, ch = make_account("agent")
    item, _ = _stalled(client, alex, ch, todo, db)
    for status in ("Done", "In progress"):
        r = client.patch(f"{API}/items/{item['id']}", json={"status": status}, headers=alex)
        assert r.status_code == 200, r.text
    assert _view(client, alex, item["id"])["stalled"] is False  # reopened: not stalled again


def test_the_agents_page_lists_a_card_whose_run_failed(client, alex, todo, make_account):
    _, ch = make_account("agent")
    item = _taken(client, alex, ch, todo)
    _done(client, ch, item["id"], outcome="failed", note="The login expired.")
    r = client.get(f"{API}/agents", headers=alex)
    assert r.status_code == 200, r.text
    states = [w["state"] for a in r.json() for w in a["working"] if w["item_id"] == item["id"]]
    assert states == ["failed"]


def test_a_retried_run_is_told_why_its_last_run_failed(client, alex, todo, make_account):
    _, ch = make_account("agent")
    _, oh = make_account("other-agent")
    item = _taken(client, alex, ch, todo)
    why = "Slate refused this run's ending (ask): question is at most 200 characters"
    _done(client, ch, item["id"], outcome="failed", note=why + "\n\nIt said: I compared three.")
    assert client.post(f"{API}/items/{item['id']}/run", headers=alex).status_code == 202
    taken = _next(client, ch)
    assert taken["item"]["id"] == item["id"]

    for text in (
        taken["brief"],
        client.get(f"{API}/items/{item['id']}/brief", headers=ch).json()["text"],
    ):
        assert "Your last run on this card failed" in text
        assert "> " + why in text and "> It said: I compared three." in text
    # Another account's brief of the same card says nothing about it.
    other = client.get(f"{API}/items/{item['id']}/brief", headers=oh).json()["text"]
    assert "last run" not in other

    _done(client, ch, item["id"], outcome="answered", reply="Sorted.")
    after = client.get(f"{API}/items/{item['id']}/brief", headers=ch).json()["text"]
    assert "last run" not in after


def test_poke_stalled_skips_write_lock_and_stays_o1_on_non_stalled_items(
    client, alex, todo, make_account, db, monkeypatch
):
    _, ch = make_account("agent")
    make_account("person", kind="person")
    # Create a private list so access.compute() would run its full path if invoked.
    priv_sec = client.post(
        f"{API}/sections", json={"name": "Priv", "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{priv_sec['id']}", json={"private": True}, headers=alex)
    # Non-stalled open items: agent-assigned with a finish younger than STALL_AFTER,
    # unassigned, person-assigned, and agent-assigned with no finish.
    recent = _answered(client, alex, ch, todo, title="Recent answer")
    assert recent["id"]
    for i in range(5):
        _item(client, alex, todo["id"], title=f"Unassigned {i}")
        _item(client, alex, todo["id"], title=f"Person {i}", assignees=["person"])
        _item(client, alex, todo["id"], title=f"Agent {i}", assignees=["agent"])

    sql_queries: list[str] = []

    def count_sql(_conn, _cursor, statement, *_rest):
        sql_queries.append(statement)

    apply_calls = 0
    real_apply = due.apply_change

    def spy_apply(*a, **kw):
        nonlocal apply_calls
        apply_calls += 1
        return real_apply(*a, **kw)

    lock_acquisitions = 0
    real_lock = core.write_lock

    class CountingLock:
        def __enter__(self):
            nonlocal lock_acquisitions
            lock_acquisitions += 1
            return real_lock.__enter__()

        def __exit__(self, *a):
            return real_lock.__exit__(*a)

    monkeypatch.setattr(due, "apply_change", spy_apply)
    monkeypatch.setattr(core, "write_lock", CountingLock())
    event.listen(db.get_bind(), "before_cursor_execute", count_sql)
    try:
        db.expire_all()
        poked = due.poke_stalled(db, now=utcnow() + timedelta(hours=1))
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_sql)

    assert poked == 0
    assert apply_calls == 0
    assert lock_acquisitions == 0
    assert len(sql_queries) == 1


def test_poke_stalled_caches_access_compute_per_agent_per_tick(
    client, alex, make_account, db, monkeypatch
):
    agent, ch = make_account("agent")
    sec = client.post(f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=alex)
    sec = sec.json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Private"}, headers=alex
    ).json()
    client.patch(f"{API}/lists/{lst['id']}", json={"private": True}, headers=alex)
    share = {
        "account_id": agent["id"],
        "scope_kind": "list",
        "scope_id": lst["id"],
        "level": "edit",
    }
    assert client.put(f"{API}/shares", json=share, headers=alex).status_code in (200, 201)

    items = [_answered(client, alex, ch, lst, title=f"Card {i}") for i in range(4)]

    # Revoke edit share so the 4 answered cards are candidates in SQL but fail can_take().
    revoke = {
        "account_id": agent["id"],
        "scope_kind": "list",
        "scope_id": lst["id"],
        "level": None,
    }
    assert client.put(f"{API}/shares", json=revoke, headers=alex).status_code in (200, 201, 204)

    compute_calls = 0
    real_compute = access.compute

    def spy_compute(*a, **kw):
        nonlocal compute_calls
        compute_calls += 1
        return real_compute(*a, **kw)

    monkeypatch.setattr(access, "compute", spy_compute)
    db.expire_all()
    assert due.poke_stalled(db, now=utcnow() + timedelta(hours=4.1)) == 0
    assert compute_calls == 1

    # Re-grant edit share: the next tick must not reuse the previous tick's cache.
    assert client.put(f"{API}/shares", json=share, headers=alex).status_code in (200, 201)
    compute_calls = 0
    db.expire_all()
    assert due.poke_stalled(db, now=utcnow() + timedelta(hours=4.1)) == len(items)
    assert compute_calls == 1


def test_poke_stalled_rechecks_event_race_under_lock(
    client, alex, todo, make_account, db, monkeypatch
):
    _, ch = make_account("agent")
    item = _answered(client, alex, ch, todo)
    db.expire_all()
    actor = Actor(account_id=_me(client, alex)["id"], source=Source.api)
    # Between read-only discovery and apply_change(), someone triggers Run now.
    _between(monkeypatch, lambda: work.request_run(db, actor, item["id"]))
    assert due.poke_stalled(db, now=utcnow() + timedelta(hours=4.1)) == 0
    assert _pokes(client, alex, item["id"]) == []


def test_poke_stalled_preserves_agent_assignee_order(client, alex, todo, make_account, db):
    first, fh = make_account("agent")
    second, sh = make_account("other-agent")
    item = _item(client, alex, todo["id"], assignees=["agent", "other-agent"])
    # Both agents take and finish with `answered` long ago.
    assert _next(client, fh)["item"]["id"] == item["id"]
    _done(client, fh, item["id"], outcome="answered", reply="First part.")
    assert _next(client, sh)["item"]["id"] == item["id"]
    _done(client, sh, item["id"], outcome="answered", reply="Second part.")

    expected_agent = min(first["id"], second["id"])
    assert _tick(db) == 1
    (poke,) = _pokes(client, alex, item["id"])
    assert poke["after"]["for"] == [expected_agent]
