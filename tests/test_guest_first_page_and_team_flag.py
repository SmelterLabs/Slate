"""Guest first-page project metadata, hidden-assignee team flag, and Slate reminder naming."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import SYSTEM_HANDLE, Account, utcnow
from slate.service import reminders


def _ok(r, *codes):
    assert r.status_code in (codes or (200, 201)), r.text
    return r.json() if r.content else None


def _account(client, alex, handle, display_name, kind, role):
    acct = _ok(
        client.post(
            f"{API}/accounts",
            json={"handle": handle, "display_name": display_name, "kind": kind, "role": role},
            headers=alex,
        )
    )
    tok = _ok(
        client.post(
            f"{API}/accounts/{acct['id']}/tokens",
            json={"scopes": ["write"]},
            headers=alex,
        )
    )
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def test_guest_item_json_marks_hidden_workspace_agent_without_leaking_identity(client, alex):
    sec = _ok(
        client.post(
            f"{API}/sections",
            json={"name": "Kitchen", "audience": "work", "color": "blue"},
            headers=alex,
        )
    )
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))
    todo = _ok(
        client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "Todo"}, headers=alex)
    )

    ws_agent, _ = _account(client, alex, "my-agent", "My Agent", "agent", "member")
    proj_agent, _ = _account(client, alex, "other-agent", "Other Agent", "agent", "guest")
    guest, gh = _account(client, alex, "sam", "Sam", "person", "guest")

    for acct in (ws_agent, proj_agent, guest):
        _ok(
            client.put(
                f"{API}/shares",
                json={
                    "account_id": acct["id"],
                    "scope_kind": "section",
                    "scope_id": sec["id"],
                    "level": "edit",
                },
                headers=alex,
            )
        )

    agent_only = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": todo["id"], "title": "Agent task", "assignees": ["my-agent"]},
            headers=alex,
        )
    )
    unassigned = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": todo["id"], "title": "Open task"},
            headers=alex,
        )
    )
    mixed = _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": todo["id"],
                "title": "Shared task",
                "assignees": ["alex", "my-agent"],
            },
            headers=alex,
        )
    )
    project_agent_card = _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": todo["id"],
                "title": "Project agent task",
                "assignees": ["other-agent"],
            },
            headers=alex,
        )
    )

    # Guest reads GET /items and GET /items/{id}.
    listed = {i["id"]: i for i in _ok(client.get(f"{API}/items?list_id={todo['id']}", headers=gh))}
    for item_id in (agent_only["id"], unassigned["id"], mixed["id"], project_agent_card["id"]):
        single = _ok(client.get(f"{API}/items/{item_id}", headers=gh))
        assert single["assigned_hidden"] == listed[item_id]["assigned_hidden"]
        assert single["assignees"] == listed[item_id]["assignees"]

    # Card assigned only to a hidden workspace agent: marked assigned_hidden, zero agent leaks.
    raw = json.dumps(listed[agent_only["id"]])
    assert listed[agent_only["id"]]["assignees"] == []
    assert listed[agent_only["id"]]["assigned_hidden"] is True
    assert listed[agent_only["id"]]["agent"] is None
    assert listed[agent_only["id"]]["agent_threads"] == []
    for forbidden in (ws_agent["id"], "my-agent", "My Agent"):
        assert forbidden not in raw

    # Unassigned card is NOT marked assigned_hidden.
    assert listed[unassigned["id"]]["assignees"] == []
    assert listed[unassigned["id"]]["assigned_hidden"] is False

    # Card assigned to both owner and workspace agent shows only owner + assigned_hidden=True.
    assert [a["handle"] for a in listed[mixed["id"]]["assignees"]] == ["alex"]
    assert listed[mixed["id"]]["assigned_hidden"] is True
    assert ws_agent["id"] not in json.dumps(listed[mixed["id"]])

    # Card assigned to a project-scoped guest agent is visible, not hidden.
    assert [a["handle"] for a in listed[project_agent_card["id"]]["assignees"]] == ["other-agent"]
    assert listed[project_agent_card["id"]]["assigned_hidden"] is False

    # Owner sees real assignees and assigned_hidden=False everywhere.
    owner_listed = {
        i["id"]: i for i in _ok(client.get(f"{API}/items?list_id={todo['id']}", headers=alex))
    }
    assert owner_listed[agent_only["id"]]["assigned_hidden"] is False
    assert [a["handle"] for a in owner_listed[agent_only["id"]]["assignees"]] == ["my-agent"]
    assert owner_listed[mixed["id"]]["assigned_hidden"] is False


def test_project_endpoint_includes_inviter_name_for_invited_guest(client, alex):
    sec = _ok(
        client.post(
            f"{API}/sections",
            json={"name": "Website launch", "audience": "work"},
            headers=alex,
        )
    )
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))

    inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "sam",
                "display_name": "Sam",
                "role": "guest",
            },
            headers=alex,
        )
    )
    accepted = _ok(
        client.post(
            f"{API}/invitations/accept",
            json={"secret": inv["secret"]},
            headers={"X-Slate-Client": "browser"},
        )
    )
    assert accepted["section_id"] == sec["id"]

    # Browser cookie now holds the guest session; inspect GET /sections/{id}/project.
    guest_proj = _ok(
        client.get(f"{API}/sections/{sec['id']}/project", headers={"X-Slate-Client": "browser"})
    )
    assert guest_proj["invited_by_name"] == "Alex"

    # Owner does not get an inviter banner.
    owner_proj = _ok(client.get(f"{API}/sections/{sec['id']}/project", headers=alex))
    assert owner_proj["invited_by_name"] is None


def test_me_exposes_system_account_id_for_slate_reminders(client, alex):
    sec = _ok(
        client.post(f"{API}/sections", json={"name": "Shared", "audience": "work"}, headers=alex)
    )
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))
    todo = _ok(
        client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "Todo"}, headers=alex)
    )
    guest, gh = _account(client, alex, "sam", "Sam", "person", "guest")
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": guest["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "edit",
            },
            headers=alex,
        )
    )
    card = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": todo["id"], "title": "Review proof"},
            headers=alex,
        )
    )
    _ok(
        client.post(
            f"{API}/items/{card['id']}/reminders",
            json={"at": (utcnow() - timedelta(minutes=1)).isoformat(), "note": "Check colors"},
            headers=gh,
        )
    )

    with SessionLocal() as s:
        fired = reminders.fire_reminders(s)
        assert fired >= 1
        sys_acct = s.scalar(select(Account).where(Account.handle == SYSTEM_HANDLE))
        assert sys_acct is not None
        sys_id = sys_acct.id

    guest_me = _ok(client.get(f"{API}/me", headers=gh))
    owner_me = _ok(client.get(f"{API}/me", headers=alex))
    assert guest_me["system_account_id"] == sys_id
    assert owner_me["system_account_id"] == sys_id

    inbox_entries = _ok(client.get(f"{API}/inbox", headers=gh))
    rem = [e for e in inbox_entries if e["event"]["type"] == "item.reminder"]
    assert rem, f"expected item.reminder in guest inbox, got {inbox_entries}"
    assert rem[0]["event"]["actor_id"] == guest_me["system_account_id"]
