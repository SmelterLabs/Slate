"""Hold an agent's finished card for a person's OK (`PUT /settings/agent-done`): with the
setting on, an agent's `done` leaves the card open under a `review` flag marked `finished`,
and the person closes it."""

from __future__ import annotations

from conftest import API, item_events, workspace_events
from run_proofs import remember, run_fields


def _item(client, h, list_id, title="Send the weekly report", **kw):
    r = client.post(f"{API}/items", json={"list_id": list_id, "title": title, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _report(client, h, item_id, **body):
    r = client.post(f"{API}/items/{item_id}/report", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _hold(client, alex, on=True):
    r = client.put(f"{API}/settings/agent-done", json={"hold": on}, headers=alex)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_setting_is_off_until_an_admin_turns_it_on(client, alex, make_account):
    _, agent = make_account("my-agent")
    assert client.get(f"{API}/settings/agent-done", headers=alex).json() == {"hold": False}
    assert (
        client.put(f"{API}/settings/agent-done", json={"hold": True}, headers=agent).status_code
        == 403
    )
    assert _hold(client, alex) == {"hold": True}
    assert client.get(f"{API}/settings/agent-done", headers=alex).json() == {"hold": True}
    changed = workspace_events(client, alex, "settings.changed")
    assert [(e["field"], e["before"], e["after"]) for e in changed] == [
        ("agents.hold_done", False, True)
    ]
    _hold(client, alex)  # saving the same value is not a change
    assert len(workspace_events(client, alex, "settings.changed")) == 1


def test_an_admin_agent_cannot_change_hold_done_but_an_admin_person_can(client, alex):
    assert _hold(client, alex, True) == {"hold": True}

    admin_agent = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "My Agent", "kind": "agent", "role": "admin"},
        headers=alex,
    )
    assert admin_agent.status_code == 201, admin_agent.text
    agent_tok = client.post(
        f"{API}/accounts/{admin_agent.json()['id']}/tokens",
        json={"scopes": ["admin"]},
        headers=alex,
    )
    assert agent_tok.status_code == 201, agent_tok.text
    agent_headers = {"Authorization": f"Bearer {agent_tok.json()['token']}"}

    r = client.put(f"{API}/settings/agent-done", json={"hold": False}, headers=agent_headers)
    assert r.status_code == 403, r.text
    assert client.get(f"{API}/settings/agent-done", headers=alex).json() == {"hold": True}

    admin_person = client.post(
        f"{API}/accounts",
        json={
            "handle": "other-admin",
            "display_name": "Other Admin",
            "kind": "person",
            "role": "admin",
        },
        headers=alex,
    )
    assert admin_person.status_code == 201, admin_person.text
    person_tok = client.post(
        f"{API}/accounts/{admin_person.json()['id']}/tokens",
        json={"scopes": ["admin"]},
        headers=alex,
    )
    assert person_tok.status_code == 201, person_tok.text
    person_headers = {"Authorization": f"Bearer {person_tok.json()['token']}"}

    r = client.put(f"{API}/settings/agent-done", json={"hold": False}, headers=person_headers)
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/settings/agent-done", headers=alex).json() == {"hold": False}


def test_with_the_setting_off_an_agents_done_closes_the_card(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    view = _report(client, agent, item["id"], state="done", note="Sent it")
    assert view["completed_at"] is not None and view["agent"] is None


def test_a_held_done_leaves_the_card_open_for_the_person(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])

    view = _report(client, agent, item["id"], state="done", reply="Sent it to the team.\n\nDetails")
    assert view["completed_at"] is None
    assert view["agent"]["state"] == "review" and view["agent"]["finished"] is True
    assert view["standing"]["line"] == "Sent it to the team."
    assert view["standing"]["move_id"] == me
    reported = item_events(client, alex, item["id"], "item.reported")[-1]["after"]
    assert reported["state"] == "review" and reported["finished"] is True

    # The person's OK is an ordinary close: the flag goes with it.
    closed = client.patch(f"{API}/items/{item['id']}", json={"status": "Done"}, headers=alex)
    assert closed.status_code == 200, closed.text
    assert closed.json()["completed_at"] is not None and closed.json()["agent"] is None


def test_closing_a_held_card_again_records_nothing(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    url = f"{API}/items/{item['id']}"
    held = client.patch(url, json={"status": "Done"}, headers=agent).json()
    again = client.patch(url, json={"status": "Done"}, headers=agent).json()
    assert again["agent"] == held["agent"] and again["agent"]["finished"] is True
    assert len(item_events(client, alex, item["id"], "item.reported")) == 1


def test_a_held_done_with_no_words_says_finished(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    view = _report(client, agent, item["id"], state="done")
    assert view["standing"]["line"] == "Finished" and view["agent"]["finished"] is True


def test_a_work_finish_is_held_and_the_card_is_not_offered_again(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    taken = remember(client, agent, client.post(f"{API}/work/next", json={}, headers=agent).json())
    assert taken["item"]["id"] == item["id"]
    r = client.post(
        f"{API}/work/{item['id']}/finish",
        json=run_fields(client, agent, item["id"], outcome="done", status="Report sent"),
        headers=agent,
    )
    assert r.status_code == 200, r.text
    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert view["completed_at"] is None and view["agent"]["finished"] is True
    assert view["standing"]["line"] == "Report sent"
    assert client.post(f"{API}/work/next", json={}, headers=agent).json()["item"] is None


def test_only_a_person_takes_a_held_finish_off(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    _report(client, agent, item["id"], state="done", note="Sent it")

    # The agent answering a later question (an idle report) leaves the card held.
    view = _report(client, agent, item["id"], state="idle", comment=False)
    assert view["agent"]["state"] == "review" and view["agent"]["finished"] is True
    # A real review by the agent is no longer a held finish.
    view = _report(client, agent, item["id"], state="review", status="Check the totals")
    assert view["agent"]["state"] == "review" and not view["agent"]["finished"]
    _report(client, agent, item["id"], state="done", note="Sent it again")
    # The person's Clear takes the flag off and leaves the card open.
    view = _report(client, alex, item["id"], state="idle", comment=False)
    assert view["agent"] is None and view["completed_at"] is None


def test_a_persons_done_and_an_already_closed_card_are_not_held(client, alex, todo, make_account):
    _, agent = make_account("my-agent")
    _hold(client, alex)
    item = _item(client, alex, todo["id"], assignees=["my-agent"])
    view = _report(client, alex, item["id"], state="done", comment=False)
    assert view["completed_at"] is not None and view["agent"] is None
    view = _report(client, agent, item["id"], state="done", note="Nothing left")
    assert view["completed_at"] is not None and view["agent"] is None


def test_direct_status_patch_bulk_close_and_closing_comment_by_agent_are_held(
    client, alex, todo, make_account
):
    _, agent = make_account("my-agent")
    _hold(client, alex)

    # 1. Direct PATCH /items/{id} {"status": "Done"} by an agent stays open in review (finished).
    patched_item = _item(client, alex, todo["id"], title="Patch close", assignees=["my-agent"])
    r = client.patch(f"{API}/items/{patched_item['id']}", json={"status": "Done"}, headers=agent)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["completed_at"] is None
    assert view["status"]["kind"] != "done"
    assert view["agent"]["state"] == "review" and view["agent"]["finished"] is True

    # 2. Bulk update status_kind="done" by an agent is also held open for a person's OK.
    bulk_item = _item(client, alex, todo["id"], title="Bulk close", assignees=["my-agent"])
    r = client.post(
        f"{API}/items/bulk",
        json={"ids": [bulk_item["id"]], "changes": {"status_kind": "done"}},
        headers=agent,
    )
    assert r.status_code == 200, r.text
    bulk_view = r.json()[0]
    assert bulk_view["completed_at"] is None
    assert bulk_view["status"]["kind"] != "done"
    assert bulk_view["agent"]["state"] == "review" and bulk_view["agent"]["finished"] is True

    # 3. A person's direct PATCH closes the held card cleanly.
    ok = client.patch(f"{API}/items/{patched_item['id']}", json={"status": "Done"}, headers=alex)
    assert ok.status_code == 200, ok.text
    assert ok.json()["completed_at"] is not None and ok.json()["agent"] is None
