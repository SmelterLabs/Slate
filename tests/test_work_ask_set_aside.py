"""An Ask reaches the agent it names on a card that is set aside: parked, not started yet,
blocked by another card, or on a reference list. Those gates hold back work nobody asked for
now; a question on the card is answered now, and the card stays set aside afterwards."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import API
from slate import dates
from slate.api import checkin as checkin_api
from slate.models import utcnow
from slate.service import access, due
from test_assigned_comments import _comment, _item
from test_work import _finish, _link, _next

GATES = ["parked", "later", "blocked", "reference"]


def _set_aside(client, h, todo, item, gate):
    route = f"{API}/items/{item['id']}"
    if gate == "parked":
        until = (dates.local_today() + timedelta(days=9)).isoformat()
        body = {"parked_until": until, "parked_note": "An answer from the vendor"}
        r = client.patch(route, headers=h, json=body)
    elif gate == "later":
        start = (utcnow() + timedelta(days=9)).isoformat()
        r = client.patch(route, headers=h, json={"start_at": start})
    elif gate == "reference":
        r = client.patch(f"{API}/lists/{todo['id']}", headers=h, json={"reference": True})
    else:
        blocker = _item(client, h, todo["id"], "Wait for the vendor")
        _link(client, h, blocker["id"], item["id"])
        return
    assert r.is_success, r.text


@pytest.mark.parametrize("assigned", [False, True])
@pytest.mark.parametrize("gate", GATES)
def test_an_ask_is_answered_on_a_card_that_is_set_aside(
    client, alex, todo, make_account, gate, assigned
):
    _, ch = make_account("my-agent")
    item = _item(client, alex, todo["id"], assignees=["my-agent"] if assigned else ["alex"])
    _set_aside(client, alex, todo, item, gate)
    assert _next(client, ch)["item"] is None  # set aside: not offered as work

    ask = _comment(client, alex, item["id"], "Should we move the date?", assignee="my-agent")
    got = _next(client, ch, item_id=item["id"])
    assert got["item"] is not None and got["item"]["id"] == item["id"]
    assert [a["id"] for a in got["asks"]] == [ask["id"]]

    before = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    _finish(client, ch, item["id"], outcome="answered", reply="Keep it.")
    after = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    for field in ("parked_until", "parked_note", "start_at"):
        assert after[field] == before[field]  # answering does not bring the card back
    assert _next(client, ch)["item"] is None


@pytest.mark.parametrize("gate", GATES)
def test_the_ask_wakes_the_agents_runner_at_once(client, alex, todo, make_account, db, gate):
    agent, _ = make_account("my-agent")
    item = _item(client, alex, todo["id"], assignees=["alex"])
    _set_aside(client, alex, todo, item, gate)
    _comment(client, alex, item["id"], "Should we move the date?", assignee="my-agent")
    event = client.get(
        f"{API}/events", headers=alex, params={"type": "comment.assigned", "item_id": item["id"]}
    ).json()["events"][-1]
    sent = checkin_api._judge(
        access.EventGate(None), checkin_api._me(agent["id"]), False, event, set()
    )
    assert "work" in [message.event for message in sent]


@pytest.mark.parametrize("gate", GATES)
def test_a_failed_answer_is_retried_while_the_card_is_set_aside(
    client, alex, todo, make_account, db, gate
):
    _, ch = make_account("my-agent")
    item = _item(client, alex, todo["id"], assignees=["alex"])
    _set_aside(client, alex, todo, item, gate)
    ask = _comment(client, alex, item["id"], "Should we move the date?", assignee="my-agent")
    assert _next(client, ch)["item"]["id"] == item["id"]
    _finish(client, ch, item["id"], outcome="failed", note="Connection refused")
    assert _next(client, ch)["item"] is None

    assert due.retry_failed_runs(db, now=utcnow() + timedelta(minutes=6)) == 1
    retry = _next(client, ch)
    assert retry["item"]["id"] == item["id"]
    assert [a["id"] for a in retry["asks"]] == [ask["id"]]
