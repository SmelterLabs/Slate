"""A refused revert never names a workspace agent to a guest."""

from __future__ import annotations

from conftest import API


def test_a_revert_conflict_does_not_name_a_workspace_agent_to_a_guest(
    client, alex, todo, make_account
):
    agent, _ = make_account("my-agent")
    guest = client.post(
        f"{API}/accounts",
        headers=alex,
        json={"kind": "person", "role": "guest", "handle": "pat", "display_name": "Pat"},
    ).json()
    token = client.post(
        f"{API}/accounts/{guest['id']}/tokens", headers=alex, json={"scopes": ["write"]}
    ).json()["token"]
    gh = {"Authorization": f"Bearer {token}"}
    client.put(
        f"{API}/shares",
        headers=alex,
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": todo["id"],
            "level": "edit",
        },
    ).raise_for_status()
    item = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "T"}, headers=alex
    ).json()
    client.patch(f"{API}/items/{item['id']}", json={"assignees": ["alex"]}, headers=gh)
    events = client.get(
        f"{API}/events", params={"item_id": item["id"], "limit": 100}, headers=gh
    ).json()["events"]
    assigned = next(e for e in events if e["type"] == "item.assigned")
    client.patch(
        f"{API}/items/{item['id']}", json={"assignees": ["alex", "my-agent"]}, headers=alex
    )
    r = client.post(f"{API}/events/{assigned['id']}/revert", headers=gh)
    assert agent["id"] not in r.text and "my-agent" not in r.text


def test_a_guests_revert_never_drops_a_workspace_agent_it_cannot_see(
    client, alex, todo, make_account
):
    agent, _ = make_account("my-agent")
    guest = client.post(
        f"{API}/accounts",
        headers=alex,
        json={"kind": "person", "role": "guest", "handle": "pat", "display_name": "Pat"},
    ).json()
    token = client.post(
        f"{API}/accounts/{guest['id']}/tokens", headers=alex, json={"scopes": ["write"]}
    ).json()["token"]
    gh = {"Authorization": f"Bearer {token}"}
    client.put(
        f"{API}/shares",
        headers=alex,
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": todo["id"],
            "level": "edit",
        },
    ).raise_for_status()
    item = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "T"}, headers=alex
    ).json()
    client.patch(f"{API}/items/{item['id']}", json={"assignees": ["alex"]}, headers=gh)
    events = client.get(
        f"{API}/events", params={"item_id": item["id"], "limit": 100}, headers=gh
    ).json()["events"]
    assigned = next(e for e in events if e["type"] == "item.assigned")
    client.patch(
        f"{API}/items/{item['id']}", json={"assignees": ["alex", "my-agent"]}, headers=alex
    )
    client.post(f"{API}/events/{assigned['id']}/revert", headers=gh)
    full = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert agent["id"] in [a["id"] for a in full["assignees"]]
