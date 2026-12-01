"""Automations and recurring tasks act with their author's rights as they are when they run,
not as they were when the rule was saved; the run log shows a caller only rules it can see,
and a guest no trace of a workspace agent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import API
from slate.models import Recurrence, utcnow
from slate.service import automations, recurrences


def _account(client, alex, handle: str, kind: str, role: str) -> tuple[dict, dict]:
    acct = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": kind, "role": role},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _share(client, alex, account_id: str, section_id: str) -> None:
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": account_id,
            "scope_kind": "section",
            "scope_id": section_id,
            "level": "edit",
        },
        headers=alex,
    )
    assert r.status_code in (200, 201), r.text


def _process(db) -> list[dict]:
    sent: list[dict] = []
    automations.process(db, send=lambda url, payload, secret: sent.append(payload) or (True, "ok"))
    return sent


def _section(client, alex, name: str, *, private: bool = False) -> dict:
    sec = client.post(f"{API}/sections", json={"name": name, "audience": "work"}, headers=alex)
    sec = sec.json()
    if private:
        client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex)
    return sec


def _list(client, alex, section_id: str, name: str, *, private: bool = False) -> dict:
    lst = client.post(
        f"{API}/lists", json={"section_id": section_id, "name": name}, headers=alex
    ).json()
    if private:
        r = client.patch(f"{API}/lists/{lst['id']}", json={"private": True}, headers=alex)
        assert r.status_code == 200
    return lst


def test_a_section_rule_does_not_reach_a_private_list_its_author_cannot_see(client, alex, db):
    member, mh = _account(client, alex, "sam", "person", "member")
    sec = _section(client, alex, "Shared")
    open_ = _list(client, alex, sec["id"], "Open")
    hidden = _list(client, alex, sec["id"], "Hidden", private=True)
    automations.start(db)
    rule = client.post(
        f"{API}/automations",
        json={
            "name": "Tell me",
            "section_id": sec["id"],
            "trigger": {"type": "task_created"},
            "actions": [
                {"type": "webhook", "url": "https://hooks.example.com/x"},
                {"type": "add_tag", "tag": "touched"},
            ],
        },
        headers=mh,
    )
    assert rule.status_code == 201, rule.text

    secret = client.post(
        f"{API}/items",
        json={"list_id": hidden["id"], "title": "Secret plan", "body_md": "private body"},
        headers=alex,
    ).json()
    assert client.get(f"{API}/items/{secret['id']}", headers=mh).status_code == 404
    assert _process(db) == []
    assert "touched" not in client.get(f"{API}/items/{secret['id']}", headers=alex).json()["tags"]

    # The rule still works where its author can see.
    seen = client.post(
        f"{API}/items", json={"list_id": open_["id"], "title": "Plain"}, headers=alex
    ).json()
    assert [p["item"]["title"] for p in _process(db)] == ["Plain"]
    assert "touched" in client.get(f"{API}/items/{seen['id']}", headers=alex).json()["tags"]


def test_a_disabled_authors_rule_stops_sending(client, alex, db):
    member, mh = _account(client, alex, "sam", "person", "member")
    sec = _section(client, alex, "Team")
    lst = _list(client, alex, sec["id"], "Todo")
    automations.start(db)
    r = client.post(
        f"{API}/automations",
        json={
            "name": "Mirror",
            "list_id": lst["id"],
            "trigger": {"type": "task_created"},
            "actions": [{"type": "webhook", "url": "https://hooks.example.com/m"}],
        },
        headers=mh,
    )
    assert r.status_code == 201, r.text
    client.post(f"{API}/items", json={"list_id": lst["id"], "title": "Before"}, headers=alex)
    assert [p["item"]["title"] for p in _process(db)] == ["Before"]

    r = client.patch(f"{API}/accounts/{member['id']}", json={"disabled": True}, headers=alex)
    assert r.status_code == 200
    client.post(f"{API}/items", json={"list_id": lst["id"], "title": "After"}, headers=alex)
    assert _process(db) == []
    last = client.get(f"{API}/automation-runs", headers=alex).json()[0]
    assert last["status"] == "failed"
    assert "no longer an enabled account" in last["results"][0]["detail"]


def test_a_removed_guests_rule_stops_sending_and_guests_see_no_agent_in_runs(client, alex, db):
    sec = _section(client, alex, "Project", private=True)
    todo = _list(client, alex, sec["id"], "Todo")
    agent, ah = _account(client, alex, "my-agent", "agent", "member")
    guest, gh = _account(client, alex, "pat", "person", "guest")
    for a in (agent, guest):
        _share(client, alex, a["id"], sec["id"])
    automations.start(db)
    admin_rule = client.post(
        f"{API}/automations",
        json={
            "name": "route",
            "trigger": {"type": "task_created"},
            "actions": [{"type": "assign", "account": "my-agent"}],
        },
        headers=alex,
    )
    assert admin_rule.status_code == 201, admin_rule.text
    guest_rule = client.post(
        f"{API}/automations",
        json={
            "name": "mine",
            "section_id": sec["id"],
            "trigger": {"type": "task_created"},
            "actions": [{"type": "webhook", "url": "https://hooks.example.com/g"}],
        },
        headers=gh,
    )
    assert guest_rule.status_code == 201, guest_rule.text
    client.post(f"{API}/items", json={"list_id": todo["id"], "title": "by agent"}, headers=ah)
    assert [p["item"]["title"] for p in _process(db)] == ["by agent"]

    runs = client.get(f"{API}/automation-runs", headers=gh)
    assert runs.status_code == 200
    assert "my-agent" not in runs.text
    assert agent["id"] not in runs.text
    assert {r["automation_name"] for r in runs.json()} <= {"mine", "route"}

    shares = client.get(f"{API}/shares", headers=alex).json()
    rows = shares if isinstance(shares, list) else shares.get("shares", [])
    for share in rows:
        if share.get("account_id") == guest["id"]:
            assert client.delete(f"{API}/shares/{share['id']}", headers=alex).status_code in (
                200,
                204,
            )
    client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "After revoke", "body_md": "new private"},
        headers=alex,
    )
    assert _process(db) == []


def test_a_recurring_task_pauses_when_its_creator_loses_the_list(client, alex, db):
    member, mh = _account(client, alex, "sam", "person", "member")
    sec = _section(client, alex, "Chores")
    lst = _list(client, alex, sec["id"], "Weekly")
    now = datetime(2026, 11, 21, 12, tzinfo=UTC)
    r = client.post(
        f"{API}/recurrences",
        headers=mh,
        json={
            "list_id": lst["id"],
            "title_template": "Water plants",
            "rrule": "FREQ=DAILY",
            "dtstart": now.isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    rule_id = r.json()["id"]
    assert (
        client.patch(
            f"{API}/accounts/{member['id']}", json={"disabled": True}, headers=alex
        ).status_code
        == 200
    )

    assert recurrences.materialize(db, utcnow() + timedelta(days=1)) == []
    db.expire_all()
    assert db.get(Recurrence, rule_id).paused_at is not None
    titles = [i["title"] for i in client.get(f"{API}/items", headers=alex).json()]
    assert not [t for t in titles if t.startswith("Water plants")]
