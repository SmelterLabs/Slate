"""A batch cannot run an automation: its actions commit on their own and call webhooks."""

from __future__ import annotations

from conftest import API


def test_an_automation_run_is_refused_inside_a_batch(client, alex, todo):
    rule = client.post(
        f"{API}/automations",
        json={
            "name": "tag",
            "list_id": todo["id"],
            "trigger": {"type": "task_created"},
            "actions": [{"type": "add_tag", "tag": "x"}],
        },
        headers=alex,
    ).json()
    item = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "T"}, headers=alex
    ).json()
    r = client.post(
        f"{API}/batch",
        json={
            "ops": [
                {
                    "tool": "automation",
                    "action": "run",
                    "params": {"id": rule["id"], "item_id": item["id"]},
                }
            ]
        },
        headers=alex,
    )
    assert r.status_code == 422 and "cannot run inside a batch" in r.text
