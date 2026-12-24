"""What an agent may not do to a card, it may not do the long way round: through an automation, a
change to the list's columns, a cancelled status, a bulk change, an undo or AI add."""

from __future__ import annotations

import pytest

from conftest import API, item_events
from slate.service import aiadd, automations


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json() if r.content else None


@pytest.fixture
def agent(make_account):
    return make_account("my-agent")


@pytest.fixture
def held(client, alex, todo, agent):
    """The workspace holds an agent's done for a person's OK, and its list can cancel."""
    _ok(client.put(f"{API}/settings/agent-done", json={"hold": True}, headers=alex))
    statuses = [
        {"name": n, "kind": k}
        for n, k in (("To do", "open"), ("Done", "done"), ("Dropped", "cancelled"))
    ]
    url = f"{API}/lists/{todo['id']}/statuses"
    _ok(client.put(url, json={"statuses": statuses, "fallback": "To do"}, headers=alex))
    body = {"list_id": todo["id"], "title": "Send the report", "assignees": ["my-agent"]}
    return _ok(client.post(f"{API}/items", json=body, headers=alex))


def _get(client, alex, item):
    return _ok(client.get(f"{API}/items/{item['id']}", headers=alex))


def _is_held(client, alex, item, agent_id):
    view = _get(client, alex, item)
    assert view["completed_at"] is None and view["status"]["name"] == "To do"
    assert view["agent"]["state"] == "review" and view["agent"]["finished"] is True
    assert view["agent"]["by"] == agent_id


def _rule(client, headers, todo, *actions, **body):
    rule = {"name": "R", "list_id": todo["id"], "trigger": {"type": "task_created"}, **body}
    r = client.post(f"{API}/automations", json={**rule, "actions": list(actions)}, headers=headers)
    return _ok(r)


FINISH = {"type": "set_status", "status": "Done"}


def test_an_agent_cannot_finish_a_held_card_with_a_rule(client, alex, todo, agent, held):
    account, headers = agent
    for who in (headers, alex):  # its own rule, and a person's rule it runs
        rule = _rule(client, who, todo, FINISH)
        run = {"item_id": held["id"]}
        ran = _ok(client.post(f"{API}/automations/{rule['id']}/run", json=run, headers=headers))
        assert ran["results"][0]["detail"] == "held open for a person's OK"
        _is_held(client, alex, held, account["id"])


def test_an_agents_rule_is_held_when_someone_else_sets_it_off(client, alex, todo, agent, held, db):
    account, headers = agent
    automations.start(db)
    _rule(client, headers, todo, FINISH, trigger={"type": "tag_added", "tag": "ready"})
    _ok(client.patch(f"{API}/items/{held['id']}", json={"tags": ["ready"]}, headers=alex))
    assert automations.process(db) == 1
    _is_held(client, alex, held, account["id"])


def test_a_persons_rule_still_finishes_the_card(client, alex, todo, held):
    rule = _rule(client, alex, todo, FINISH)
    run = {"item_id": held["id"]}
    _ok(client.post(f"{API}/automations/{rule['id']}/run", json=run, headers=alex))
    assert _get(client, alex, held)["completed_at"] is not None


def test_cancelling_first_is_no_way_to_done(client, alex, agent, held):
    _, headers = agent
    url = f"{API}/items/{held['id']}"
    _ok(client.patch(url, json={"status": "Dropped"}, headers=headers))
    r = client.patch(url, json={"status": "Done"}, headers=headers)
    assert r.status_code == 403 and "a person OKs" in r.json()["detail"]
    assert _get(client, alex, held)["status"]["name"] == "Dropped"
    _ok(client.patch(url, json={"status": "Done"}, headers=alex))


def test_turning_a_column_into_done_does_not_finish_its_cards(client, alex, todo, agent, held):
    _, headers = agent
    url = f"{API}/lists/{todo['id']}/statuses"
    body = {"statuses": [{"name": "To do", "kind": "done"}, {"name": "Done", "kind": "done"}]}
    body["fallback"] = "To do"
    r = client.put(url, json=body, headers=headers)
    assert r.status_code == 403 and "finish every card" in r.json()["detail"]
    assert _get(client, alex, held)["completed_at"] is None
    _ok(client.put(url, json=body, headers=alex))


def test_an_asked_only_agent_cannot_end_the_card_in_bulk(client, alex, todo, agent):
    _, headers = agent
    card = {"list_id": todo["id"], "title": "Not the agent's"}
    card = _ok(client.post(f"{API}/items", json=card, headers=alex))
    ask = {"body_md": "What do you think?", "assignee": "my-agent"}
    _ok(client.post(f"{API}/items/{card['id']}/comments", json=ask, headers=alex))
    _ok(client.post(f"{API}/work/next", json={"item_id": card["id"]}, headers=headers))
    for changes in ({"archive": True}, {"trash": True}):
        body = {"ids": [card["id"]], "changes": changes}
        r = client.post(f"{API}/items/bulk", json=body, headers=headers)
        assert r.status_code == 403, r.text
    view = _get(client, alex, card)
    assert view["archived_at"] is None


def test_every_way_to_file_or_undo_keeps_an_agent_from_a_wait_on_a_person(
    client, alex, todo, agent, monkeypatch
):
    _, headers = agent
    waits = {"waiting_on_account_id": "alex"}
    monkeypatch.setattr(aiadd, "enabled", lambda *_: True)
    monkeypatch.setattr(aiadd, "call_model", lambda *_: {"title": "Buy milk"})
    card = _ok(
        client.post(
            f"{API}/items", json={"list_id": todo["id"], "title": "x", **waits}, headers=alex
        )
    )
    _ok(
        client.patch(
            f"{API}/items/{card['id']}", json={"waiting_on_account_id": None}, headers=alex
        )
    )
    cleared = item_events(client, alex, card["id"], "item.updated", "waiting_on_account_id")[-1]
    for path, body in (
        ("/items", {"list_id": todo["id"], "title": "x", **waits}),
        ("/items/ai", {"list_id": todo["id"], "text": "buy milk", "defaults": waits}),
        (f"/items/{card['id']}/split", {"children": [{"title": "x", **waits}]}),
        (f"/events/{cleared['id']}/revert", {}),
        ("/audit/revert-run", {"event_ids": [cleared["id"]]}),
    ):
        r = client.post(f"{API}{path}", json=body, headers=headers)
        assert r.status_code == 422 and "waiting on a person" in r.json()["detail"], (path, r.text)
    _ok(client.post(f"{API}/events/{cleared['id']}/revert", headers=alex))  # a person may


@pytest.mark.parametrize("ref", ["automation:x", "revert:x", " recurrence:x"])
def test_a_caller_cannot_pass_for_slates_own_work(client, alex, todo, ref):
    body = {"list_id": todo["id"], "title": "x"}
    r = client.post(f"{API}/items", json=body, headers={**alex, "X-Slate-Session-Ref": ref})
    assert r.status_code == 422 and "session ref" in r.json()["detail"]


def test_a_rule_fires_on_whatever_slate_did_not_do_itself(client, alex, todo, db):
    """An event stored with a rule's mark by a caller, before callers were refused it."""
    from slate.models import Item, Source
    from slate.service import items
    from slate.service.core import Actor

    automations.start(db)
    _rule(client, alex, todo, {"type": "add_tag", "tag": "seen"})
    me = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    actor = Actor(me, Source.api, session_ref="automation:whatever")
    item = items.create_item(db, actor, list_id=todo["id"], title="x")
    assert automations.process(db) == 1
    db.expire_all()
    assert [t for t in items.views(db, [db.get(Item, item.id)])[0]["tags"]] == ["seen"]
    assert automations.process(db) == 0  # and never on its own change
