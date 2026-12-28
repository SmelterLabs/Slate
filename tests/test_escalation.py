"""The scheduler's climb: which entries reach level 4, at which minute, and what a tick costs."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import select

from conftest import API
from slate.models import Event, utcnow
from slate.service import attention


def ok(response):
    assert response.status_code < 300, response.text
    return response.json()


def prefs(client, headers, **values):
    ok(client.patch(f"{API}/me/prefs", json=values, headers=headers))


def card(client, headers, todo, title="Labels", **extra):
    body = {"list_id": todo["id"], "title": title, **extra}
    return ok(client.post(f"{API}/items", json=body, headers=headers))["id"]


def comment(client, headers, item_id, body):
    return ok(
        client.post(f"{API}/items/{item_id}/comments", json={"body_md": body}, headers=headers)
    )


def say(client, headers, body):
    url = f"{API}/channels/general/messages"
    return ok(client.post(url, json={"body_md": body}, headers=headers))


def ask(client, agent, item_id, who="alex", question="Which one?"):
    body = {"state": "blocked", "waiting_on": who, "question": question}
    ok(client.post(f"{API}/items/{item_id}/report", json=body, headers=agent))


def climbed(db):
    """[(account, reason, the type of the entry that climbed)], oldest first."""
    db.expire_all()
    out = []
    for ev in db.scalars(select(Event).where(Event.type == "inbox.escalated").order_by(Event.id)):
        source = db.get(Event, ev.after_json["event_id"])
        out.append((ev.subject_id, ev.after_json["reason"], source.type))
    return out


def later(minutes):
    return utcnow() + timedelta(minutes=minutes)


@pytest.fixture
def crew(client, alex, make_account):
    """A colleague and an agent; both people climb after one minute."""
    person, person_h = make_account("alex-reviewer", kind="person")
    agent, agent_h = make_account("my-agent")
    prefs(client, person_h, escalate_after_minutes=1)
    prefs(client, alex, escalate_after_minutes=1)
    return {"person": person, "person_h": person_h, "agent": agent, "agent_h": agent_h}


@pytest.fixture
def statements(db, monkeypatch):
    """Runs one tick without the release step and returns its SQL as [(statement, parameters)]."""

    def run(now):
        seen = []

        def record(_conn, _cur, statement, parameters, _ctx, _many):
            seen.append((statement, parameters))

        with monkeypatch.context() as patch:
            patch.setattr(attention, "release", lambda *_a, **_k: None)
            db.commit()
            engine = db.get_bind()
            sa_event.listen(engine, "before_cursor_execute", record)
            try:
                assert attention.escalate(db, now) == 0
            finally:
                sa_event.remove(engine, "before_cursor_execute", record)
        return seen

    return run


def test_a_quiet_tick_costs_the_same_whatever_the_roster_and_the_history(
    client, db, alex, todo, make_account, crew, statements
):
    before = len(statements(later(180)))
    assert before <= 4
    for n in range(6):
        make_account(f"other-agent-{n}")
    for n in range(6):
        iid = card(client, alex, todo, f"Card {n}", assignees=["alex-reviewer", f"other-agent-{n}"])
        comment(client, crew["person_h"], iid, "Plain update")
        # Read and already climbed mentions stay in the window for a month: no cost either.
        comment(client, alex, iid, "@alex-reviewer read this")
        say(client, alex, f"@my-agent @other-agent-{n} have a look")
    ok(client.post(f"{API}/inbox/read", json={"all": True}, headers=crew["person_h"]))
    assert attention.escalate(db, later(180)) == 12
    ran = statements(later(180))
    assert len(ran) == before
    for statement, parameters in ran:
        for row in db.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters):
            assert not row[3].startswith(("SCAN events", "SCAN items", "SCAN comments")), row[3]


def test_the_mention_lookup_reads_only_peoples_events_in_the_window(db, crew, statements):
    lookup = [(s, p) for s, p in statements(later(180)) if "json_each" in s]
    assert len(lookup) == 1
    statement, parameters = lookup[0]
    explain = db.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters)
    plan = [row[3] for row in explain]
    assert "SEARCH events USING INDEX ix_events_actor_id_id (actor_id=? AND id>?)" in plan, plan


def test_an_open_question_that_climbed_costs_a_few_reads_for_its_person(
    client, db, alex, todo, crew, statements
):
    ask(client, crew["agent_h"], card(client, alex, todo, assignees=["my-agent"]))
    assert attention.escalate(db, later(2)) == 1
    one = len(statements(later(3)))
    for n in range(8):
        ask(client, crew["agent_h"], card(client, alex, todo, f"Q {n}", assignees=["my-agent"]))
    assert attention.escalate(db, later(3)) == 8
    assert len(statements(later(4))) == one <= 10


def test_every_kind_of_mention_climbs_once_at_its_minute(client, db, alex, todo, crew):
    person = crew["person"]["id"]
    prefs(client, crew["person_h"], escalate_after_minutes=30)
    iid = card(client, alex, todo)
    comment(client, alex, iid, "@alex-reviewer and again @alex-reviewer")
    plain = comment(client, alex, iid, "No name yet")
    ok(
        client.patch(
            f"{API}/comments/{plain['id']}", json={"body_md": "@alex-reviewer"}, headers=alex
        )
    )
    message = say(client, alex, "Nobody yet")
    say(client, alex, "@alex-reviewer in chat")
    ok(
        client.patch(
            f"{API}/messages/{message['id']}", json={"body_md": "@alex-reviewer"}, headers=alex
        )
    )
    doc = {"title": "Plan", "body_md": "@alex-reviewer read this", "list_id": todo["id"]}
    ok(client.post(f"{API}/docs", json=doc, headers=alex))
    # An agent's mention is not a person waiting, and nobody is told of their own words.
    comment(client, crew["agent_h"], iid, "@alex-reviewer from an agent")
    comment(client, crew["person_h"], iid, "@alex-reviewer to myself")

    assert attention.escalate(db, later(29)) == 0
    assert attention.escalate(db, later(31)) == 5
    assert attention.escalate(db, later(32)) == 0
    assert sorted(climbed(db)) == [
        (person, "mention", kind)
        for kind in (
            "doc.mentioned",
            "item.commented",
            "item.mentioned",
            "message.edited",
            "message.posted",
        )
    ]


def test_agents_climb_too(client, db, alex, todo, crew):
    comment(client, alex, card(client, alex, todo), "@my-agent please look")
    assert attention.escalate(db, later(119)) == 0
    assert attention.escalate(db, later(121)) == 1
    assert climbed(db) == [(crew["agent"]["id"], "mention", "item.commented")]


@pytest.mark.parametrize(
    "how", ["entry", "all", "opened", "channel", "exposed", "cleared", "deleted"]
)
def test_a_mention_dealt_with_does_not_climb(client, db, alex, todo, crew, how):
    h = crew["person_h"]
    iid = card(client, alex, todo)
    chat = how in ("channel", "exposed")
    if chat:
        message = say(client, alex, "@alex-reviewer look")
        body = {"message_ids": [message["id"]]} if how == "exposed" else {}
        ok(client.post(f"{API}/channels/general/read", json=body, headers=h))
    else:
        said = comment(client, alex, iid, "@alex-reviewer look")
        entry = ok(client.get(f"{API}/inbox", headers=h))[0]["event"]["id"]
        if how == "entry":
            ok(client.post(f"{API}/inbox/read", json={"event_ids": [entry]}, headers=h))
        elif how == "all":
            ok(client.post(f"{API}/inbox/read", json={"all": True}, headers=h))
        elif how == "opened":
            ok(client.post(f"{API}/items/{iid}/read", headers=h))
        elif how == "cleared":
            ok(client.post(f"{API}/inbox/clear", json={"event_ids": [entry]}, headers=h))
        else:
            assert client.delete(f"{API}/comments/{said['id']}", headers=alex).status_code < 300
    assert attention.escalate(db, later(5)) == 0
    # What came after is still unseen: a new mention climbs as usual.
    if chat:
        say(client, alex, "@alex-reviewer again")
    else:
        comment(client, alex, iid, "@alex-reviewer again")
    assert attention.escalate(db, later(5)) == 1


def test_a_preference_change_counts_from_the_next_tick(client, db, alex, crew):
    h = crew["person_h"]
    prefs(client, h, escalate_after_minutes=0)
    say(client, alex, "@alex-reviewer look")
    assert attention.escalate(db, later(300)) == 0
    prefs(client, h, escalate_after_minutes=60)
    assert attention.escalate(db, later(59)) == 0
    prefs(client, h, escalate_after_minutes=5)
    assert attention.escalate(db, later(59)) == 1


def test_a_question_asked_again_climbs_by_its_newest_wait(client, db, alex, todo, crew):
    iid = card(client, alex, todo, assignees=["my-agent"])
    ask(client, crew["agent_h"], iid)
    ask(client, crew["agent_h"], iid, question="Or this one?")
    assert attention.escalate(db, later(2)) == 1
    assert climbed(db)[0][1:] == ("waiting", "item.reported")
    assert attention.escalate(db, later(3)) == 0


def test_a_cleared_question_climbs_only_by_an_entry_still_there(client, db, alex, todo, crew):
    iid = card(client, alex, todo, assignees=["my-agent"])
    ask(client, crew["agent_h"], iid)
    ask(client, crew["agent_h"], iid, question="Or this one?")
    waits = [e for e in ok(client.get(f"{API}/inbox", headers=alex)) if e["reason"] == "waiting"]
    assert len(waits) == 2
    body = {"event_ids": [waits[0]["event"]["id"]]}
    ok(client.post(f"{API}/inbox/clear", json=body, headers=alex))
    assert attention.escalate(db, later(2)) == 1
    assert climbed(db)[0][1:] == ("waiting", "item.updated")


@pytest.mark.parametrize("how", ["archived", "done", "parked", "cleared_all", "handed_over"])
def test_a_question_nobody_has_to_answer_now_does_not_climb(client, db, alex, todo, crew, how):
    iid = card(client, alex, todo, assignees=["my-agent"])
    ask(client, crew["agent_h"], iid)
    url = f"{API}/items/{iid}"
    if how == "archived":
        ok(client.post(f"{url}/archive", headers=alex))
    elif how == "done":
        ok(client.patch(url, json={"status": "Done"}, headers=alex))
    elif how == "parked":
        body = {"parked_until": later(60 * 24 * 3).date().isoformat(), "parked_note": "parts"}
        ok(client.patch(url, json=body, headers=alex))
    elif how == "cleared_all":
        ok(client.post(f"{API}/inbox/clear", json={"all": True}, headers=alex))
    else:
        ok(client.patch(url, json={"waiting_on_account_id": "alex-reviewer"}, headers=alex))
    assert attention.escalate(db, later(5)) == 0


def test_lost_access_stops_a_climb_and_shared_access_restarts_it(client, db, alex, todo, crew):
    iid = card(client, alex, todo)
    comment(client, alex, iid, "@alex-reviewer look")
    ok(client.patch(f"{API}/lists/{todo['id']}", json={"private": True}, headers=alex))
    assert attention.escalate(db, later(5)) == 0
    share = {"scope_kind": "list", "scope_id": todo["id"], "level": "view"}
    share["account_id"] = crew["person"]["id"]
    ok(client.put(f"{API}/shares", json=share, headers=alex))
    assert attention.escalate(db, later(6)) == 1


@pytest.mark.parametrize("arrives", ["answer", "read", "opened", "message_deleted", "nothing"])
def test_a_write_that_lands_while_the_tick_runs_is_respected(
    client, db, alex, todo, crew, monkeypatch, arrives
):
    """Between finding what is due and taking the change lock, the person deals with it."""
    iid = card(client, alex, todo, assignees=["my-agent"])
    if arrives == "answer":
        ask(client, crew["agent_h"], iid)
    elif arrives == "message_deleted":
        message = say(client, alex, "@alex-reviewer look")
    else:
        comment(client, alex, iid, "@alex-reviewer look")
    real, landed = attention.apply_change, []

    def change(session, actor):
        if not landed:
            landed.append(arrives)
            if arrives == "answer":
                comment(client, alex, iid, "The first one")
            elif arrives == "read":
                ok(client.post(f"{API}/inbox/read", json={"all": True}, headers=crew["person_h"]))
            elif arrives == "opened":
                ok(client.post(f"{API}/items/{iid}/read", headers=crew["person_h"]))
            elif arrives == "message_deleted":
                url = f"{API}/messages/{message['id']}"
                assert client.delete(url, headers=alex).status_code < 300
        return real(session, actor)

    monkeypatch.setattr(attention, "apply_change", change)
    assert attention.escalate(db, later(5)) == int(arrives == "nothing")
    assert landed


def test_a_comment_deleted_during_one_accounts_climb_does_not_climb_for_the_next(
    client, db, alex, todo, crew, monkeypatch
):
    prefs(client, crew["agent_h"], escalate_after_minutes=1)
    iid = card(client, alex, todo)
    said = [comment(client, alex, iid, f"@{h} look") for h in ("alex-reviewer", "my-agent")]
    real, landed = attention.apply_change, []

    def change(session, actor):
        if not landed:
            landed.append(True)
            for c in said:
                url = f"{API}/comments/{c['id']}"
                assert client.delete(url, headers=alex).status_code < 300
        return real(session, actor)

    monkeypatch.setattr(attention, "apply_change", change)
    assert attention.escalate(db, later(5)) == 1


@pytest.mark.parametrize("read", ["all", "entry", "opened"])
def test_a_mention_read_just_before_access_is_lost_does_not_climb(
    client, db, alex, todo, crew, monkeypatch, read
):
    """What the person has seen is theirs to know, even on a card they can no longer reach."""
    h = crew["person_h"]
    iid = card(client, alex, todo)
    comment(client, alex, iid, "@alex-reviewer look")
    entry = ok(client.get(f"{API}/inbox", headers=h))[0]["event"]["id"]
    real, landed = attention.apply_change, []

    def change(session, actor):
        if not landed:
            landed.append(True)
            if read == "opened":
                ok(client.post(f"{API}/items/{iid}/read", headers=h))
            else:
                body = {"all": True} if read == "all" else {"event_ids": [entry]}
                ok(client.post(f"{API}/inbox/read", json=body, headers=h))
            ok(client.patch(f"{API}/lists/{todo['id']}", json={"private": True}, headers=alex))
        return real(session, actor)

    monkeypatch.setattr(attention, "apply_change", change)
    assert attention.escalate(db, later(5)) == 0
    assert landed
