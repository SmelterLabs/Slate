"""Removing a guest from a section ends access and sessions cleanly; turning on Private previews
affected members/agents and keeps selected accounts in one change; invitations carry name and
device metadata."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from slate.app import create_app
from slate.models import Event

API = "/api/v1"
BROWSER = {"X-Slate-Client": "browser", "Origin": "http://testserver"}
LAPTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
PHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)


@pytest.fixture(autouse=True)
def fresh_attempts(monkeypatch):
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(collaboration, "attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "login_attempts", collaboration.Attempts())
    monkeypatch.setattr(
        auth_human, "login_failures", collaboration.Attempts(limit=100, window=3600)
    )


def _post(client, path, body, headers):
    r = client.post(f"{API}{path}", json=body, headers=headers)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _private_section(client, alex, name):
    sec = _post(client, "/sections", {"name": name, "audience": "work"}, alex)
    r = client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex)
    assert r.status_code == 200, r.text
    lst = _post(client, "/lists", {"section_id": sec["id"], "name": "Tasks"}, alex)
    return sec, lst


def _account(client, alex, handle, display_name, kind="person", role="member"):
    acct = _post(
        client,
        "/accounts",
        {"handle": handle, "display_name": display_name, "kind": kind, "role": role},
        alex,
    )
    tok = _post(client, f"/accounts/{acct['id']}/tokens", {"scopes": ["write"]}, alex)
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def test_remove_guest_with_password_and_two_devices_ends_all_access_and_sessions(client, alex, db):
    sec, lst = _private_section(client, alex, "Project Alpha")
    card = _post(client, "/items", {"list_id": lst["id"], "title": "Confidential brief"}, alex)

    inv = _post(
        client,
        "/invitations",
        {"section_id": sec["id"], "handle": "sam", "display_name": "Sam"},
        alex,
    )
    # Device 1 accepts the invitation and sets a password.
    laptop = TestClient(create_app())
    r = laptop.post(
        f"{API}/invitations/accept",
        json={"secret": inv["secret"], "password": "sam-password-1"},
        headers={**BROWSER, "User-Agent": LAPTOP_UA},
    )
    assert r.status_code == 200, r.text
    assert laptop.get(f"{API}/items/{card['id']}").status_code == 200

    # Device 2 signs in with the password.
    phone = TestClient(create_app())
    r = phone.post(
        f"{API}/auth/login",
        json={"identifier": "sam", "password": "sam-password-1"},
        headers={**BROWSER, "User-Agent": PHONE_UA},
    )
    assert r.status_code == 200, r.text
    assert phone.get(f"{API}/items/{card['id']}").status_code == 200

    # Plus an unused reissued invitation link for this section.
    spare = _post(client, f"/invitations/{inv['id']}/reissue", {}, alex)

    # Owner removes Sam from Project Alpha in one action.
    removed = client.delete(f"{API}/sections/{sec['id']}/access/{inv['account_id']}", headers=alex)
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["removed_shares"] == 1
    assert body["revoked_sessions"] == 2
    assert body["revoked_invitations"] >= 1
    assert body["remaining_shares"] == 0

    # Both devices are signed out immediately and the spare link is dead.
    assert laptop.get(f"{API}/me").status_code == 401
    assert phone.get(f"{API}/me").status_code == 401
    assert (
        TestClient(create_app())
        .post(f"{API}/invitations/accept", json={"secret": spare["secret"]}, headers=BROWSER)
        .status_code
        == 410
    )

    # Every part of the removal recorded its event under alex.
    alex_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    recent_types = {
        e.type
        for e in db.scalars(select(Event).where(Event.actor_id == alex_id))
        if e.type
        in {"share.revoked", "section.participants_changed", "invitation.revoked", "token.revoked"}
    }
    assert recent_types == {
        "share.revoked",
        "section.participants_changed",
        "invitation.revoked",
        "token.revoked",
    }

    # Signing in again with the password lands on an empty guest session: Project Alpha stays gone.
    again = TestClient(create_app())
    r = again.post(
        f"{API}/auth/login",
        json={"identifier": "sam", "password": "sam-password-1"},
        headers=BROWSER,
    )
    assert r.status_code == 200, r.text
    me = again.get(f"{API}/me").json()
    assert me["account"]["role"] == "guest"
    assert me["access"]["sections"] == {}
    assert me["access"]["lists"] == {}
    assert again.get(f"{API}/sections").json() == []
    assert again.get(f"{API}/items").json() == []
    assert again.get(f"{API}/items/{card['id']}").status_code == 404
    assert again.get(f"{API}/sections/{sec['id']}/project").status_code == 404


def test_remove_guest_in_two_sections_keeps_other_section_and_sessions(client, alex):
    sec_a, lst_a = _private_section(client, alex, "Project Alpha")
    sec_b, lst_b = _private_section(client, alex, "Project Beta")
    card_a = _post(client, "/items", {"list_id": lst_a["id"], "title": "Alpha task"}, alex)
    card_b = _post(client, "/items", {"list_id": lst_b["id"], "title": "Beta task"}, alex)

    inv_a = _post(
        client,
        "/invitations",
        {"section_id": sec_a["id"], "handle": "sam", "display_name": "Sam"},
        alex,
    )
    guest = TestClient(create_app())
    assert (
        guest.post(
            f"{API}/invitations/accept",
            json={"secret": inv_a["secret"], "password": "sam-password-1"},
            headers=BROWSER,
        ).status_code
        == 200
    )
    # Also share Project Beta with Sam, plus unused links for both sections.
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": inv_a["account_id"],
            "scope_kind": "section",
            "scope_id": sec_b["id"],
            "level": "edit",
        },
        headers=alex,
    )
    assert r.status_code == 200, r.text
    spare_a = _post(client, f"/invitations/{inv_a['id']}/reissue", {}, alex)
    spare_b = _post(
        client,
        "/invitations",
        {"section_id": sec_b["id"], "handle": "sam", "display_name": "Sam"},
        alex,
    )

    # Remove Sam from Project Alpha only.
    removed = client.delete(
        f"{API}/sections/{sec_a['id']}/access/{inv_a['account_id']}", headers=alex
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["removed_shares"] == 1
    assert body["revoked_sessions"] == 0
    assert body["remaining_shares"] == 1

    # Sam stays signed in, loses Project Alpha, and keeps Project Beta.
    assert guest.get(f"{API}/me").status_code == 200
    assert [s["id"] for s in guest.get(f"{API}/sections").json()] == [sec_b["id"]]
    assert guest.get(f"{API}/items/{card_a['id']}").status_code == 404
    assert guest.get(f"{API}/sections/{sec_a['id']}/project").status_code == 404
    assert guest.get(f"{API}/items/{card_b['id']}").status_code == 200

    # Spare link for Alpha is dead; spare link for Beta still works.
    assert (
        TestClient(create_app())
        .post(f"{API}/invitations/accept", json={"secret": spare_a["secret"]}, headers=BROWSER)
        .status_code
        == 410
    )
    assert (
        TestClient(create_app())
        .post(f"{API}/invitations/accept", json={"secret": spare_b["secret"]}, headers=BROWSER)
        .status_code
        == 200
    )


def test_private_preview_lists_affected_members_and_agents_with_work(client, alex):
    sec = _post(client, "/sections", {"name": "Launch", "audience": "work"}, alex)
    lst = _post(client, "/lists", {"section_id": sec["id"], "name": "Plan"}, alex)
    empty_sec = _post(client, "/sections", {"name": "Fresh", "audience": "work"}, alex)

    agent_a, _ = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")
    agent_b, _ = _account(client, alex, "other-agent", "Other Agent", kind="agent", role="member")
    member_active, mh = _account(client, alex, "member-one", "Member One", kind="person")
    _member_idle, _ = _account(client, alex, "member-idle", "Member Idle", kind="person")
    guest, gh = _account(client, alex, "sam", "Sam", kind="person", role="guest")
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

    c1 = _post(
        client,
        "/items",
        {"list_id": lst["id"], "title": "Write announcement", "assignees": ["my-agent"]},
        alex,
    )
    c2 = _post(
        client,
        "/items",
        {"list_id": lst["id"], "title": "Check pricing", "assignees": ["other-agent"]},
        alex,
    )
    # Ask member-one on c1, watch c2.
    _post(
        client,
        f"/items/{c1['id']}/comments",
        {"body_md": "Can you check this?", "assignee": "member-one"},
        alex,
    )
    r = client.put(
        f"{API}/items/{c2['id']}/watchers",
        json={"watchers": ["member-one"]},
        headers=alex,
    )
    assert r.status_code == 200, r.text

    # Non-admins cannot read the preview.
    assert client.get(f"{API}/sections/{sec['id']}/private-preview", headers=mh).status_code == 403
    assert client.get(f"{API}/sections/{sec['id']}/private-preview", headers=gh).status_code == 403

    preview = client.get(f"{API}/sections/{sec['id']}/private-preview", headers=alex).json()
    assert preview["already_private"] is False
    by_handle = {row["handle"]: row for row in preview["affected"]}
    assert set(by_handle) == {"my-agent", "other-agent", "member-one"}
    assert by_handle["my-agent"]["assigned"] == 1
    assert by_handle["other-agent"]["assigned"] == 1
    assert by_handle["member-one"]["asked"] == 1
    assert by_handle["member-one"]["watching"] == 1
    assert preview["other_losing_access"] == 1

    # Section with no active work has an empty affected list (one-click Private).
    empty_preview = client.get(
        f"{API}/sections/{empty_sec['id']}/private-preview", headers=alex
    ).json()
    assert empty_preview["affected"] == []

    # List preview works the same way.
    list_preview = client.get(f"{API}/lists/{lst['id']}/private-preview", headers=alex).json()
    assert {row["handle"] for row in list_preview["affected"]} == {
        "my-agent",
        "other-agent",
        "member-one",
    }


def test_private_with_keep_account_ids_keeps_assigned_agent_and_leaves_other_out(client, alex):
    sec = _post(client, "/sections", {"name": "Launch", "audience": "work"}, alex)
    lst = _post(client, "/lists", {"section_id": sec["id"], "name": "Plan"}, alex)
    kept_agent, kept_h = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")
    left_agent, left_h = _account(
        client, alex, "other-agent", "Other Agent", kind="agent", role="member"
    )
    c1 = _post(
        client,
        "/items",
        {"list_id": lst["id"], "title": "Write announcement", "assignees": ["my-agent"]},
        alex,
    )
    c2 = _post(
        client,
        "/items",
        {"list_id": lst["id"], "title": "Check pricing", "assignees": ["other-agent"]},
        alex,
    )

    # Share with kept_agent and turn Private on in one change; leave left_agent out.
    r = client.patch(
        f"{API}/sections/{sec['id']}",
        json={"private": True, "keep_account_ids": [kept_agent["id"]]},
        headers=alex,
    )
    assert r.status_code == 200, r.text
    assert r.json()["private"] is True

    # Kept agent sees its card and is still offered it by /work/next.
    assert client.get(f"{API}/items/{c1['id']}", headers=kept_h).status_code == 200
    w_kept = client.post(
        f"{API}/work/next", json={"item_id": c1["id"], "kinds": ["task"]}, headers=kept_h
    )
    assert w_kept.status_code == 200, w_kept.text
    assert w_kept.json()["lease"]["item_id"] == c1["id"]

    # Left-out agent cannot see its card and is not offered it.
    assert client.get(f"{API}/items/{c2['id']}", headers=left_h).status_code == 404
    w_left = client.post(
        f"{API}/work/next", json={"item_id": c2["id"], "kinds": ["task"]}, headers=left_h
    )
    assert w_left.status_code == 200, w_left.text
    assert w_left.json()["lease"] is None and w_left.json()["item"] is None

    # List privacy with keep_account_ids works in one change too.
    sec2 = _post(client, "/sections", {"name": "Shared", "audience": "work"}, alex)
    lst2 = _post(client, "/lists", {"section_id": sec2["id"], "name": "Ops"}, alex)
    c3 = _post(
        client,
        "/items",
        {"list_id": lst2["id"], "title": "Ops check", "assignees": ["my-agent"]},
        alex,
    )
    r_list = client.patch(
        f"{API}/lists/{lst2['id']}",
        json={"private": True, "keep_account_ids": [kept_agent["id"]]},
        headers=alex,
    )
    assert r_list.status_code == 200 and r_list.json()["private"] is True
    assert client.get(f"{API}/items/{c3['id']}", headers=kept_h).status_code == 200
    assert client.get(f"{API}/items/{c3['id']}", headers=left_h).status_code == 404

    # keep_account_ids without private: true is refused.
    assert (
        client.patch(
            f"{API}/sections/{sec2['id']}",
            json={"private": False, "keep_account_ids": [kept_agent["id"]]},
            headers=alex,
        ).status_code
        == 422
    )

    # Plain `private: true` over the API still works as before on another section.
    plain = _post(client, "/sections", {"name": "Plain", "audience": "work"}, alex)
    r_plain = client.patch(f"{API}/sections/{plain['id']}", json={"private": True}, headers=alex)
    assert r_plain.status_code == 200 and r_plain.json()["private"] is True


def test_invitations_include_guest_name_and_device_metadata(client, alex):
    sec, _ = _private_section(client, alex, "Client Work")
    inv = _post(
        client,
        "/invitations",
        {"section_id": sec["id"], "handle": "sam", "display_name": "Sam Example"},
        alex,
    )
    rows = client.get(f"{API}/invitations?section_id={sec['id']}", headers=alex).json()
    assert len(rows) == 1
    assert rows[0]["display_name"] == "Sam Example"
    assert rows[0]["handle"] == "sam"
    assert rows[0]["session_user_agent"] is None

    browser = TestClient(create_app())
    r = browser.post(
        f"{API}/invitations/accept",
        json={"secret": inv["secret"]},
        headers={**BROWSER, "User-Agent": PHONE_UA},
    )
    assert r.status_code == 200, r.text
    rows = client.get(f"{API}/invitations?section_id={sec['id']}", headers=alex).json()
    assert rows[0]["display_name"] == "Sam Example"
    assert rows[0]["handle"] == "sam"
    assert "iPhone" in (rows[0]["session_user_agent"] or "")
