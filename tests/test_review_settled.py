"""A review a person settled is over: clearing it, moving the card or undoing a close never hands
the card back to the agent. A message, Run now or a run time still to come does."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import API
from run_proofs import remember, run_fields
from slate.models import utcnow
from slate.service import agents, work


def _review(client, alex, todo, ch, outcome="review", **card):
    r = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Draft the notice",
            "assignees": ["my-agent"],
            **card,
        },
        headers=alex,
    )
    assert r.status_code == 201, r.text
    item = r.json()["id"]
    if card:  # a future run time: the first run is asked for by hand
        assert client.post(f"{API}/items/{item}/run", headers=alex).status_code == 202
    assert _take(client, ch, item)
    body = {"outcome": outcome, "reply": "Draft one."}
    if outcome == "review":
        body["status"] = "Check the draft"
    r = client.post(
        f"{API}/work/{item}/finish", json=run_fields(client, ch, item, **body), headers=ch
    )
    assert r.status_code == 200, r.text
    assert r.json()["item"]["agent"]["state"] == "review"
    assert not _take(client, ch, item)
    return item


def _take(client, ch, item):
    r = client.post(f"{API}/work/next", json={"item_id": item, "kinds": ["task"]}, headers=ch)
    assert r.status_code == 200, r.text
    remember(client, ch, r.json())
    return r.json()["item"] is not None


def _keep_open(client, alex, item):
    r = client.post(
        f"{API}/items/{item}/report", json={"state": "idle", "comment": False}, headers=alex
    )
    assert r.status_code == 200 and r.json()["agent"] is None, r.text


def _status(client, alex, item, status):
    r = client.patch(f"{API}/items/{item}", json={"status": status}, headers=alex)
    assert r.status_code == 200 and r.json()["agent"] is None, r.text


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("settle", ["keep open", "move", "close and undo"])
def test_a_settled_review_does_not_start_the_agent_again(
    client, alex, todo, make_account, db, settle, held
):
    agent, ch = make_account("my-agent")
    client.put(f"{API}/settings/agent-done", json={"hold": held}, headers=alex)
    item = _review(client, alex, todo, ch, outcome="done" if held else "review")
    if settle == "keep open":
        _keep_open(client, alex, item)
    elif settle == "move":
        _status(client, alex, item, todo["statuses"][1]["id"])
    else:
        _status(client, alex, item, "Done")
        _status(client, alex, item, todo["statuses"][0]["id"])
    assert not _take(client, ch, item)
    [plan] = [a for a in agents.plan(db) if a["id"] == agent["id"]]
    assert plan["next"] == []

    assert client.post(f"{API}/items/{item}/run", headers=alex).status_code == 202
    assert _take(client, ch, item)


def test_sending_a_review_back_is_the_agents_next_turn_and_its_move(
    client, alex, todo, make_account
):
    agent, ch = make_account("my-agent")
    item = _review(client, alex, todo, ch)
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    view = client.get(f"{API}/items/{item}", headers=alex).json()
    assert view["standing"]["move_id"] == me
    r = client.post(
        f"{API}/items/{item}/comments",
        json={"body_md": "Shorter, please.", "assignee": "my-agent"},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    view = client.get(f"{API}/items/{item}", headers=alex).json()
    assert view["standing"]["move_id"] == agent["id"]
    assert _take(client, ch, item)


def test_a_message_after_a_settled_review_starts_the_agent(client, alex, todo, make_account):
    _, ch = make_account("my-agent")
    item = _review(client, alex, todo, ch)
    _keep_open(client, alex, item)
    client.post(
        f"{API}/items/{item}/comments",
        json={"body_md": "One more line about parking.", "assignee": "my-agent"},
        headers=alex,
    )
    assert _take(client, ch, item)


@pytest.mark.parametrize("field", ["due_at", "start_at"])
def test_a_run_time_still_to_come_runs_after_a_settled_review(
    client, alex, todo, make_account, db, field
):
    agent, ch = make_account("my-agent")
    later = utcnow() + timedelta(days=2)
    item = _review(client, alex, todo, ch, **{field: later.isoformat()})
    _keep_open(client, alex, item)
    assert not _take(client, ch, item)
    soon, then = later - timedelta(minutes=1), later + timedelta(minutes=1)
    assert [i.id for i in db.scalars(work.eligible(db, agent["id"], now=soon))] == []
    assert [i.id for i in db.scalars(work.eligible(db, agent["id"], now=then))] == [item]


def test_a_due_date_that_passed_before_the_review_was_settled_runs_nothing(
    client, alex, todo, make_account
):
    _, ch = make_account("my-agent")
    item = _review(client, alex, todo, ch, due_at=(utcnow() - timedelta(days=1)).isoformat())
    _keep_open(client, alex, item)
    assert not _take(client, ch, item)


def test_another_agent_given_the_card_after_the_review_takes_it(client, alex, todo, make_account):
    _, ch = make_account("my-agent")
    _, other = make_account("other-agent")
    item = _review(client, alex, todo, ch)
    _keep_open(client, alex, item)
    client.patch(f"{API}/items/{item}", json={"assignees": ["other-agent"]}, headers=alex)
    assert _take(client, other, item)
