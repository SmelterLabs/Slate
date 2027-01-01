"""An agent closing a person's own card is told to that person as `closed`, above an ordinary
status change; every other close stays a `status` entry or no entry at all."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from conftest import API
from slate.models import Event, utcnow
from slate.service import attention, push


def _card(client, alex, todo, **fields):
    r = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Renew the permit", **fields},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _move(client, headers, item, status):
    r = client.patch(f"{API}/items/{item}", json={"status": status}, headers=headers)
    assert r.status_code == 200, r.text


def _told(client, headers, item):
    entries = client.get(f"{API}/inbox", headers=headers).json()
    return [
        (e["reason"], e["loudness"])
        for e in entries
        if e["event"]["item_id"] == item and e["event"]["type"] == "item.status_changed"
    ]


@pytest.mark.parametrize("assignees", [["alex"], ["alex", "my-agent"], []])
def test_an_agent_closing_my_card_is_told_as_closed(client, alex, todo, make_account, assignees):
    _, ch = make_account("my-agent")
    item = _card(client, alex, todo, assignees=assignees)
    _move(client, ch, item, "Done")
    assert _told(client, alex, item) == [("closed", 2)]


def test_only_the_close_itself_is_closed(client, alex, todo, make_account):
    _, ch = make_account("my-agent")
    item = _card(client, alex, todo, assignees=["alex"])
    _move(client, ch, item, todo["statuses"][1]["id"])
    _move(client, ch, item, "Done")
    _move(client, ch, item, todo["statuses"][0]["id"])
    assert _told(client, alex, item) == [("status", 1), ("closed", 2), ("status", 1)]


def test_a_card_that_is_an_agents_or_a_persons_close_is_no_such_notice(
    client, alex, todo, make_account
):
    _, ch = make_account("my-agent")
    _, sam = make_account("sam", kind="person")
    theirs = _card(client, alex, todo, assignees=["my-agent"])
    _move(client, ch, theirs, "Done")
    assert _told(client, alex, theirs) == [("status", 1)]  # watched, as its filer

    mine = _card(client, alex, todo, assignees=["alex"])
    _move(client, sam, mine, "Done")
    assert [reason for reason, _ in _told(client, alex, mine)] == ["status"]
    assert _told(client, sam, mine) == []


def test_the_notice_says_who_closed_it_and_is_released_once(client, alex, todo, make_account, db):
    _, ch = make_account("my-agent")
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    item = _card(client, alex, todo, assignees=["alex"])
    attention.release(db, utcnow())
    _move(client, ch, item, "Done")
    ev = db.scalar(
        select(Event)
        .where(Event.item_id == item, Event.type == "item.status_changed")
        .order_by(Event.id.desc())
    )
    note = push.notification_for(db, ev, "closed")
    assert note["title"].endswith("closed your task") and note["body"] == "Renew the permit"
    assert "closed" in push.DEFAULT_REASONS

    attention.release(db, utcnow())
    from slate.models import Account

    released = attention.released(db, db.get(Account, me))
    assert [r["reason"] for r in released if r["item_id"] == item] == ["closed"]
