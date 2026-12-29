"""The step that collects and releases alerts: what it costs, when a hold ends, and what a write
or a crash in the middle of it does."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import AttentionAlert, Event, PoisonEvent, utcnow
from slate.service import accounts, attention, cursors, health, inbox, push
from test_escalation import ask, card, comment, later, ok, prefs, say
from test_push import Browser


@pytest.fixture
def crew(client, db, alex, make_account):
    """A colleague and an agent; every step starts after their set-up."""
    person, person_h = make_account("alex-reviewer", kind="person")
    agent, agent_h = make_account("my-agent")
    attention.release(db, utcnow())
    return {"person": person, "person_h": person_h, "agent": agent, "agent_h": agent_h}


@pytest.fixture
def statements(db):
    """Runs one step and returns its SQL as [(statement, parameters)], COMMIT included."""

    def run(step=lambda session: attention.release(session, utcnow())):
        seen = []

        def record(_conn, _cur, statement, parameters, _ctx, _many):
            seen.append((statement, parameters))

        def commit(_conn):
            seen.append(("COMMIT", ()))

        db.commit()
        engine = db.get_bind()
        sa_event.listen(engine, "before_cursor_execute", record)
        sa_event.listen(engine, "commit", commit)
        try:
            step(db)
        finally:
            sa_event.remove(engine, "before_cursor_execute", record)
            sa_event.remove(engine, "commit", commit)
        return seen

    return run


def alex_of(client, alex):
    return ok(client.get(f"{API}/me", headers=alex))["account"]


def queries(ran):
    return [s for s, _ in ran if s != "COMMIT"]


def quiet_now(client, headers, hours=2):
    """Quiet hours around the present, ending within `hours`."""
    local = utcnow().astimezone(accounts.timezone_of(None))
    hold = {
        "from": (local - timedelta(hours=1)).strftime("%H:%M"),
        "to": (local + timedelta(hours=hours)).strftime("%H:%M"),
    }
    prefs(client, headers, quiet_hours=hold)


def alerts(db, account, released=None):
    """[(the source event's type, the reason)] for one account, oldest first."""
    db.expire_all()
    rows = db.execute(
        select(AttentionAlert, Event)
        .join(Event, Event.id == AttentionAlert.event_id)
        .where(AttentionAlert.account_id == account["id"])
        .order_by(AttentionAlert.event_id)
    )
    return [
        (ev.type, row.reason)
        for row, ev in rows
        if released is None or (row.cursor is not None) == released
    ]


def test_a_step_with_nothing_new_costs_the_same_whatever_the_workspace(
    client, db, alex, todo, make_account, crew, statements
):
    before = queries(statements())
    assert len(before) <= 5, before
    for n in range(5):
        make_account(f"other-agent-{n}")
        iid = card(client, alex, todo, f"Card {n}", assignees=["alex-reviewer", f"other-agent-{n}"])
        comment(client, crew["person_h"], iid, "Plain update")
    attention.release(db, utcnow())
    ran = statements()
    assert queries(ran) == before
    assert not [s for s, _ in ran if not s.startswith(("SELECT", "COMMIT"))]
    for statement, parameters in ran:
        if statement != "COMMIT":
            explain = db.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters)
            for row in explain:
                assert not row[3].startswith(("SCAN events", "SCAN attention_alerts")), row[3]


def test_released_alerts_cost_a_device_nothing_more(client, db, alex, todo, crew, statements):
    ok(client.post(f"{API}/push/subscriptions", json=Browser().body(), headers=alex))
    iid = card(client, alex, todo)

    def step(session):
        push.process(session, lambda *_: (201, ""))

    def told(n):
        comment(client, crew["person_h"], iid, f"@alex look {n}")
        push.process(db, lambda *_: (201, ""))

    told(0)
    before = len(statements(step))
    for n in range(5):
        told(n + 1)
    assert len(statements(step)) == before


@pytest.mark.parametrize("hold", ["quiet hours", "a running agent"])
def test_held_alerts_are_judged_together(client, db, alex, todo, crew, statements, hold):
    iid = card(client, alex, todo, assignees=["my-agent"])
    if hold == "quiet hours":
        quiet_now(client, alex)
    else:
        ok(client.post(f"{API}/work/next", json={"item_id": iid}, headers=crew["agent_h"]))

    def hold_one(n):
        comment(client, crew["agent_h"], iid, f"@alex note {n}")
        other = card(client, alex, todo, f"Card {n}")
        if hold == "quiet hours":
            comment(client, crew["agent_h"], other, "Plain update")
        attention.release(db, utcnow())

    hold_one(0)
    before, held = len(queries(statements())), len(alerts(db, alex_of(client, alex), False))
    assert held
    for n in range(6):
        hold_one(n + 1)
    assert len(alerts(db, alex_of(client, alex), False)) == held * 7
    assert len(queries(statements())) == before


def test_a_burst_of_events_is_judged_together(
    client, db, alex, todo, make_account, crew, statements
):
    def burst(size):
        for n in range(size):
            iid = card(client, alex, todo, f"Card {n}", assignees=["alex-reviewer", "my-agent"])
            comment(client, crew["person_h"], iid, f"@my-agent plain update {n}")
        return statements()

    small = len(queries(burst(1)))
    assert len(queries(burst(8))) <= small + 2  # one page and one set of releases, however many


def test_a_step_reads_first_and_only_then_writes(client, db, alex, todo, crew, statements):
    """A write statement takes SQLite's write lock until the commit; nothing is judged under it."""
    quiet_now(client, alex)
    for n in range(4):
        iid = card(client, alex, todo, f"Card {n}", assignees=["alex", "alex-reviewer"])
        comment(client, crew["person_h"], iid, f"@my-agent @alex update {n}")
        comment(client, crew["agent_h"], iid, "@alex-reviewer done")
    ran = [s for s, _ in statements()]
    ran += [s for s, _ in statements(lambda s: attention.release(s, later(60 * 5)))]
    writing = False
    for statement in ran:
        verb = statement.split()[0]
        assert not (writing and verb == "SELECT"), statement
        writing = verb != "COMMIT" and (writing or verb != "SELECT")
    assert sum(s.startswith("INSERT INTO attention_alerts") for s in ran)
    assert sum(s.startswith(("UPDATE attention_alerts", "DELETE FROM attention")) for s in ran)


def test_one_event_that_cannot_be_judged_holds_up_no_other(
    client, db, alex, todo, crew, monkeypatch
):
    iid = card(client, alex, todo)
    attention.release(db, utcnow())
    said = [comment(client, crew["person_h"], iid, f"@alex note {n}") for n in range(3)]
    real = inbox.reason_for

    def reason_for(ev, account, follows):
        if ev.type == "item.commented" and ev.subject_id == said[1]["id"]:
            raise ValueError("unreadable")
        return real(ev, account, follows)

    with monkeypatch.context() as patch:
        patch.setattr(inbox, "reason_for", reason_for)
        attention.release(db, utcnow())
    me = alex_of(client, alex)
    assert alerts(db, me) == [("item.commented", "mention")] * 2
    assert db.scalars(select(PoisonEvent.error)).all() == ["ValueError: unreadable"]
    assert health.replay_quarantined(db, "push") == {"replayed": 1, "failed": 0, "missing": 0}
    # Replaying writes no event; the next step still finds the alert waiting for release.
    attention.release(db, utcnow())
    assert alerts(db, me, released=True) == [("item.commented", "mention")] * 3


@pytest.mark.parametrize("losing", ["the new alerts", "the releases"])
def test_a_crash_before_the_save_loses_and_repeats_nothing(
    client, db, alex, todo, crew, monkeypatch, losing
):
    iid = card(client, alex, todo)
    attention.release(db, utcnow())
    for n in range(3):
        comment(client, crew["person_h"], iid, f"@alex note {n}")
    me = alex_of(client, alex)
    with SessionLocal() as doomed:
        real, commits = doomed.commit, []

        def commit():
            commits.append(1)
            if len(commits) > (losing == "the releases"):
                raise RuntimeError("the process stopped here")
            real()

        monkeypatch.setattr(doomed, "commit", commit)
        with pytest.raises(RuntimeError):
            attention.release(doomed, utcnow())
        doomed.rollback()
    assert len(alerts(db, me)) == (3 if losing == "the releases" else 0)
    assert alerts(db, me, released=True) == []
    attention.release(db, utcnow())
    assert alerts(db, me, released=True) == [("item.commented", "mention")] * 3
    before = attention.latest_cursor(db, me["id"])
    attention.release(db, utcnow())
    assert attention.latest_cursor(db, me["id"]) == before
    assert len(alerts(db, me)) == 3


def test_what_is_written_during_a_step_is_told_once_by_the_next(
    client, db, alex, todo, crew, monkeypatch
):
    iid = card(client, alex, todo)
    attention.release(db, utcnow())
    comment(client, crew["person_h"], iid, "@alex first")
    real, landed = inbox.reason_for, []

    def reason_for(ev, account, follows):
        if not landed:
            landed.append(1)
            comment(client, crew["person_h"], iid, "@alex second")
        return real(ev, account, follows)

    monkeypatch.setattr(inbox, "reason_for", reason_for)
    me = alex_of(client, alex)
    attention.release(db, utcnow())
    assert landed and len(alerts(db, me, released=True)) == 1
    attention.release(db, utcnow())
    attention.release(db, utcnow())
    assert len(alerts(db, me, released=True)) == 2


def test_quiet_hours_end_on_time_with_no_event(client, db, alex, todo, crew):
    iid = card(client, alex, todo)
    quiet_now(client, alex, hours=2)
    comment(client, crew["person_h"], iid, "@alex note")
    me = alex_of(client, alex)
    attention.release(db, utcnow())
    attention.release(db, later(110))
    assert alerts(db, me, released=True) == []
    attention.release(db, later(121))
    assert alerts(db, me, released=True) == [("item.commented", "mention")]


def test_turning_quiet_hours_off_releases_what_they_held(client, db, alex, todo, crew):
    iid = card(client, alex, todo)
    quiet_now(client, alex)
    comment(client, crew["person_h"], iid, "@alex note")
    me = alex_of(client, alex)
    attention.release(db, utcnow())
    assert alerts(db, me, released=True) == []
    prefs(client, alex, quiet_hours=None)
    attention.release(db, utcnow())
    assert alerts(db, me, released=True) == [("item.commented", "mention")]


def test_a_run_that_is_never_finished_stops_holding_when_its_lease_ends(
    client, db, alex, todo, crew
):
    iid = card(client, alex, todo, assignees=["my-agent"])
    body = {"item_id": iid, "lease_seconds": 600}
    ok(client.post(f"{API}/work/next", json=body, headers=crew["agent_h"]))
    comment(client, crew["agent_h"], iid, "@alex halfway")
    comment(client, crew["agent_h"], iid, "@alex nearly")
    me = alex_of(client, alex)
    attention.release(db, later(9))
    assert alerts(db, me, released=True) == []
    attention.release(db, later(11))
    # One run is one alert: the newest of the loudest speaks for it.
    assert alerts(db, me) == [("item.commented", "mention")]
    assert alerts(db, me, released=True) == [("item.commented", "mention")]


def test_only_the_running_agents_own_words_wait_for_its_run(client, db, alex, todo, crew):
    iid = card(client, alex, todo, assignees=["my-agent"])
    ok(client.post(f"{API}/work/next", json={"item_id": iid}, headers=crew["agent_h"]))
    comment(client, crew["agent_h"], iid, "@alex halfway")
    comment(client, crew["person_h"], iid, "@alex a colleague's note")
    attention.release(db, utcnow())
    me = alex_of(client, alex)
    assert alerts(db, me, released=True) == [("item.commented", "mention")]
    assert alerts(db, me, released=False) == [("item.commented", None)]


def test_a_finished_run_is_told_while_the_agents_next_run_goes_on(client, db, alex, todo, crew):
    iid = card(client, alex, todo, assignees=["my-agent"])
    take = {"item_id": iid}
    took = ok(client.post(f"{API}/work/next", json=take, headers=crew["agent_h"]))
    comment(client, crew["agent_h"], iid, "@alex first run")
    over = {"run_id": took["lease"]["run_id"], "outcome": "release"}
    ok(client.post(f"{API}/work/{iid}/finish", json=over, headers=crew["agent_h"]))
    ok(client.patch(f"{API}/items/{iid}", json={"assignees": ["my-agent"]}, headers=alex))
    ok(client.post(f"{API}/work/next", json=take, headers=crew["agent_h"]))
    comment(client, crew["agent_h"], iid, "@alex second run")
    attention.release(db, utcnow())
    me = alex_of(client, alex)
    assert alerts(db, me, released=True) == [("item.commented", "mention")]
    assert alerts(db, me, released=False) == [("item.commented", None)]


def test_a_change_that_makes_a_card_wait_is_told_once(client, db, alex, todo, crew):
    """An agent's question is a comment, a report and a wait; its reader hears of the wait."""
    iid = card(client, alex, todo, assignees=["alex"])
    attention.release(db, utcnow())
    ask(client, crew["agent_h"], iid)
    attention.release(db, utcnow())
    assert [reason for _, reason in alerts(db, alex_of(client, alex))] == ["waiting"]


def test_an_event_already_told_is_not_told_again(client, db, alex, todo, crew):
    iid = card(client, alex, todo)
    attention.release(db, utcnow())
    start = cursors.engine_cursor(db, "push").event_id
    comment(client, crew["person_h"], iid, "@alex note")
    attention.release(db, utcnow())
    me = alex_of(client, alex)
    told = attention.latest_cursor(db, me["id"])
    cursors.engine_cursor(db, "push").event_id = start
    db.commit()
    attention.release(db, utcnow())
    assert len(alerts(db, me)) == 1 and attention.latest_cursor(db, me["id"]) == told


def test_a_held_alert_is_dropped_after_a_day(client, db, alex, todo, crew, monkeypatch):
    comment(client, crew["person_h"], card(client, alex, todo), "@alex note")
    hold_ends = later(60 * 48)
    monkeypatch.setattr(attention, "quiet_until", lambda *_: hold_ends)
    me = alex_of(client, alex)
    attention.release(db, utcnow())
    assert len(alerts(db, me, released=False)) == 1
    attention.release(db, later(60 * 24 + 1))
    assert alerts(db, me) == []


def test_following_is_read_as_the_batch_left_it(client, db, alex, todo, crew):
    """A watcher added in the batch hears what follows it, a parent's watcher hears of a subtask,
    and nobody hears that a parked card is due."""
    from slate.service import due

    iid = card(client, alex, todo)
    ok(
        client.put(
            f"{API}/items/{iid}/watchers", json={"watchers": ["alex-reviewer"]}, headers=alex
        )
    )
    ok(client.patch(f"{API}/items/{iid}", json={"title": "New name"}, headers=alex))
    card(client, alex, todo, "Part", parent_id=iid)
    say(client, alex, "@my-agent hello")
    attention.release(db, utcnow())
    told = alerts(db, crew["person"])
    assert ("item.watched", "watching") in told
    assert ("item.updated", "update") in told
    assert ("item.created", "watching") in told

    when = (utcnow() + timedelta(minutes=5)).isoformat()
    late = card(client, alex, todo, "Late", due_at=when, assignees=["alex-reviewer"])
    parked = card(client, alex, todo, "Parked", due_at=when, assignees=["alex-reviewer"])
    due.run_due_checks(db, later(10))
    away = {"parked_until": "2099-01-01", "parked_note": "The supplier"}
    ok(client.patch(f"{API}/items/{parked}", json=away, headers=alex))
    attention.release(db, utcnow())
    db.expire_all()
    heard = {
        ev.item_id
        for ev in db.scalars(
            select(Event)
            .join(AttentionAlert, AttentionAlert.event_id == Event.id)
            .where(
                Event.type.in_(inbox.DUE_TYPES), AttentionAlert.account_id == crew["person"]["id"]
            )
        )
    }
    assert heard == {late}


def test_the_step_stops_where_the_log_stood_when_it_began(client, db, alex, todo, crew):
    """More than a page of events: each page is saved with its cursor."""
    iid = card(client, alex, todo)
    attention.release(db, utcnow())
    for n in range(5):
        comment(client, crew["person_h"], iid, f"@alex note {n}")
    size, cursors.PAGE = cursors.PAGE, 2
    try:
        attention.release(db, utcnow())
    finally:
        cursors.PAGE = size
    assert len(alerts(db, alex_of(client, alex), released=True)) == 5
