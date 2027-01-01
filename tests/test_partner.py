"""Project Partner level: per-private-section partner access, sliding sessions, guest
management within one project, owner visibility of invitations, and strict boundaries across
REST, MCP and the live stream."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import select

from slate.app import create_app
from slate.models import Event, utcnow
from slate.service import access, sessions
from test_mcp import call, http_mcp, ok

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
    monkeypatch.setattr(collaboration, "preview_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "login_attempts", collaboration.Attempts())
    monkeypatch.setattr(
        auth_human, "login_failures", collaboration.Attempts(limit=100, window=3600)
    )


def _ok(r, *codes):
    assert r.status_code in (codes or (200, 201)), r.text
    return r.json() if r.content else None


def _private_section(client, alex, name="Project Alpha"):
    sec = _ok(client.post(f"{API}/sections", json={"name": name, "audience": "work"}, headers=alex))
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))
    lst = _ok(
        client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "Tasks"}, headers=alex)
    )
    return sec, lst


def _account(client, alex, handle, display_name, kind="person", role="member", scopes=None):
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
            json={"scopes": scopes or ["write"]},
            headers=alex,
        )
    )
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _accept_browser(secret, *, password=None, ua=LAPTOP_UA):
    browser = TestClient(create_app())
    body = {"secret": secret}
    if password is not None:
        body["password"] = password
    r = browser.post(
        f"{API}/invitations/accept",
        json=body,
        headers={**BROWSER, "User-Agent": ua},
    )
    assert r.status_code == 200, r.text
    return browser, r.json()


def test_owner_invites_partner_and_promotes_demotes_guest(client, alex, db):
    sec, lst = _private_section(client, alex, "Launch")
    pub_sec = _ok(
        client.post(f"{API}/sections", json={"name": "Public", "audience": "work"}, headers=alex)
    )

    # Partner level is refused on a non-private section, on a list, and for an agent.
    ws_agent, _ = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")
    proj_agent, _ = _account(client, alex, "other-agent", "Other Agent", kind="agent", role="guest")
    guest_p, _ = _account(client, alex, "pat", "Pat", kind="person", role="guest")
    for bad in (
        {
            "account_id": guest_p["id"],
            "scope_kind": "list",
            "scope_id": lst["id"],
            "level": "partner",
        },
        {
            "account_id": guest_p["id"],
            "scope_kind": "section",
            "scope_id": pub_sec["id"],
            "level": "partner",
        },
        {
            "account_id": ws_agent["id"],
            "scope_kind": "section",
            "scope_id": sec["id"],
            "level": "partner",
        },
        {
            "account_id": proj_agent["id"],
            "scope_kind": "section",
            "scope_id": sec["id"],
            "level": "partner",
        },
    ):
        assert client.put(f"{API}/shares", json=bad, headers=alex).status_code == 422

    # Owner invites Sam as Partner on the private project.
    inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "sam",
                "display_name": "Sam",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    assert inv["level"] == "partner"
    assert inv["role"] == "guest"

    preview = _ok(
        client.post(f"{API}/invitations/preview", json={"secret": inv["secret"]}, headers=BROWSER)
    )
    assert preview["level"] == "partner"
    assert preview["renews"] is True
    assert preview["section_name"] == "Launch"

    sam_browser, accepted = _accept_browser(inv["secret"])
    assert accepted["section_id"] == sec["id"]
    me = _ok(sam_browser.get(f"{API}/me"))
    assert me["account"]["role"] == "guest"
    assert me["access"]["sections"] == {sec["id"]: "partner"}
    assert me["access"]["lists"] == {lst["id"]: "edit"}
    assert me["access"]["manage"] is False
    assert me["access"]["general"] is False
    assert me["session_expires_at"] is None

    # Owner invites Pat as a regular guest, then promotes Pat to Partner and demotes back.
    pat_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "pat",
                "display_name": "Pat",
                "role": "guest",
                "level": "edit",
            },
            headers=alex,
        )
    )
    pat_browser, _ = _accept_browser(pat_inv["secret"])
    pat_me = _ok(pat_browser.get(f"{API}/me"))
    assert pat_me["access"]["sections"] == {sec["id"]: "edit"}
    assert pat_me["session_expires_at"] is not None
    assert pat_browser.get(f"{API}/sections/{sec['id']}/access").status_code == 403

    gate = access.EventGate(pat_me["account"]["id"], pat_me["token_id"])
    gate.load(db)
    assert gate.access.section_level(sec["id"]) == access.EDIT

    # Promote Pat -> Partner
    promoted = _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": pat_me["account"]["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "partner",
            },
            headers=alex,
        )
    )
    assert promoted["level"] == "partner"
    pat_me = _ok(pat_browser.get(f"{API}/me"))
    assert pat_me["access"]["sections"] == {sec["id"]: "partner"}
    assert pat_me["session_expires_at"] is None
    assert pat_browser.get(f"{API}/sections/{sec['id']}/access").status_code == 200
    gate.load(db)
    assert gate.access.section_level(sec["id"]) == access.PARTNER
    assert not gate.narrowed

    # Demote Pat -> edit
    demoted = _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": pat_me["account"]["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "edit",
            },
            headers=alex,
        )
    )
    assert demoted["level"] == "edit"
    pat_me = _ok(pat_browser.get(f"{API}/me"))
    assert pat_me["access"]["sections"] == {sec["id"]: "edit"}
    assert pat_me["session_expires_at"] is not None
    assert pat_browser.get(f"{API}/sections/{sec['id']}/access").status_code == 403
    gate.load(db)
    assert gate.access.section_level(sec["id"]) == access.EDIT
    assert gate.narrowed

    # Turning Private off downgrades remaining partner share (Sam) to edit.
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": False}, headers=alex))
    sam_me = _ok(sam_browser.get(f"{API}/me"))
    assert sam_me["access"]["sections"] == {sec["id"]: "edit"}
    assert sam_me["session_expires_at"] is not None


def test_partner_session_renews_while_used_and_ends_on_removal(client, alex, db):
    sec, lst = _private_section(client, alex, "Evergreen")
    laptop = TestClient(create_app())
    phone = TestClient(create_app())
    phone2 = TestClient(create_app())
    # Warm route analysis before freezing datetime so FastAPI sees real datetime annotations.
    laptop.get("/healthz")
    phone.get("/healthz")
    phone2.get("/healthz")
    base = utcnow()
    with freeze_time(base) as clock:
        inv = _ok(
            client.post(
                f"{API}/invitations",
                json={
                    "section_id": sec["id"],
                    "handle": "sam",
                    "display_name": "Sam",
                    "role": "guest",
                    "level": "partner",
                },
                headers=alex,
            )
        )
        r = laptop.post(
            f"{API}/invitations/accept",
            json={"secret": inv["secret"]},
            headers={**BROWSER, "User-Agent": LAPTOP_UA},
        )
        assert r.status_code == 200, r.text
        sam_id = _ok(laptop.get(f"{API}/me"))["account"]["id"]
        # Second device link also has no fixed end date.
        dev_link = _ok(laptop.post(f"{API}/me/device-link", headers=BROWSER))
        assert dev_link["session_expires_at"] is None
        r = phone.post(
            f"{API}/invitations/accept",
            json={"secret": dev_link["secret"]},
            headers={**BROWSER, "User-Agent": PHONE_UA},
        )
        assert r.status_code == 200, r.text
        assert _ok(phone.get(f"{API}/me"))["session_expires_at"] is None

        # Day 20: active use on laptop updates last_used_at.
        clock.move_to(base + timedelta(days=20))
        assert laptop.get(f"{API}/me").status_code == 200

        # Day 28: scheduler does NOT send 3-day expiry notices for partners.
        clock.move_to(base + timedelta(days=28))
        assert sessions.notify_expiring(db, utcnow()) == 0

        # Day 35: past original 30-day mark, laptop is STILL signed in (used on day 20).
        clock.move_to(base + timedelta(days=35))
        r = laptop.get(f"{API}/me")
        assert r.status_code == 200, r.text
        assert r.json()["session_expires_at"] is None
        # Phone was never used since Day 0 (35 days idle): expired by inactivity.
        assert phone.get(f"{API}/me").status_code == 401

        # Day 55: still signed in on laptop (20 days since Day 35).
        clock.move_to(base + timedelta(days=55))
        assert laptop.get(f"{API}/me").status_code == 200

        # Add a fresh phone session via device-link on Day 55.
        dev_link2 = _ok(laptop.post(f"{API}/me/device-link", headers=BROWSER))
        r = phone2.post(
            f"{API}/invitations/accept",
            json={"secret": dev_link2["secret"]},
            headers={**BROWSER, "User-Agent": PHONE_UA},
        )
        assert r.status_code == 200, r.text
        assert phone2.get(f"{API}/me").status_code == 200

        # Owner removes Sam: BOTH devices end immediately!
        removed = _ok(client.delete(f"{API}/sections/{sec['id']}/access/{sam_id}", headers=alex))
        assert removed["removed_shares"] == 1
        assert removed["revoked_sessions"] >= 2
        assert laptop.get(f"{API}/me").status_code == 401
        assert phone2.get(f"{API}/me").status_code == 401


def test_partner_invites_manages_and_removes_guests_in_project_only(client, alex, db):
    sec, lst = _private_section(client, alex, "Studio")
    card = _ok(
        client.post(f"{API}/items", json={"list_id": lst["id"], "title": "Draft"}, headers=alex)
    )
    ws_agent, _ = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": ws_agent["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "edit",
            },
            headers=alex,
        )
    )
    sam_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "sam",
                "display_name": "Sam",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    sam_browser, _ = _accept_browser(sam_inv["secret"])
    sam_id = _ok(sam_browser.get(f"{API}/me"))["account"]["id"]

    # Partner sees who has access, WITHOUT the workspace agent.
    access_rows = _ok(sam_browser.get(f"{API}/sections/{sec['id']}/access"))
    handles = {r["handle"] for r in access_rows}
    assert {"alex", "sam"} <= handles
    assert "my-agent" not in handles

    # Partner invites Lee as a guest to Studio.
    lee_inv = _ok(
        sam_browser.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "lee",
                "display_name": "Lee",
                "role": "guest",
                "level": "edit",
            },
            headers=BROWSER,
        )
    )
    assert lee_inv["level"] == "edit"
    preview = _ok(
        client.post(
            f"{API}/invitations/preview", json={"secret": lee_inv["secret"]}, headers=BROWSER
        )
    )
    assert preview["inviter_name"] == "Sam"
    assert preview["section_name"] == "Studio"
    assert preview["level"] == "edit"
    assert preview["renews"] is False

    lee_browser, _ = _accept_browser(lee_inv["secret"], password="lee-password-1")
    lee_id = _ok(lee_browser.get(f"{API}/me"))["account"]["id"]
    assert lee_browser.get(f"{API}/items/{card['id']}").status_code == 200
    assert _ok(lee_browser.get(f"{API}/me"))["session_expires_at"] is not None

    # Owner sees who invited Lee in both /sections/{id}/access and /invitations.
    owner_access = _ok(client.get(f"{API}/sections/{sec['id']}/access", headers=alex))
    lee_row = next(r for r in owner_access if r["account_id"] == lee_id)
    assert lee_row["invited_by_id"] == sam_id
    assert lee_row["invited_by_name"] == "Sam"
    owner_invites = _ok(client.get(f"{API}/invitations?section_id={sec['id']}", headers=alex))
    lee_inv_row = next(r for r in owner_invites if r["id"] == lee_inv["id"])
    assert lee_inv_row["invited_by_id"] == sam_id
    assert lee_inv_row["invited_by_name"] == "Sam"

    # Partner lists guest invitations in Studio (sees Lee, NOT Sam's own partner invite).
    partner_invites = _ok(sam_browser.get(f"{API}/invitations?section_id={sec['id']}"))
    assert [r["id"] for r in partner_invites] == [lee_inv["id"]]

    # Partner adjusts Lee's level, extends Lee's session, reissues a link, and removes Lee.
    assert (
        sam_browser.put(
            f"{API}/shares",
            json={
                "account_id": lee_id,
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "comment",
            },
            headers=BROWSER,
        ).status_code
        == 200
    )
    assert (
        sam_browser.post(f"{API}/invitations/{lee_inv['id']}/extend", headers=BROWSER).status_code
        == 200
    )
    spare = _ok(sam_browser.post(f"{API}/invitations/{lee_inv['id']}/reissue", headers=BROWSER))
    assert spare["level"] == "edit"

    removed = _ok(
        sam_browser.delete(f"{API}/sections/{sec['id']}/access/{lee_id}", headers=BROWSER)
    )
    assert removed["removed_shares"] == 1
    assert removed["revoked_sessions"] >= 1
    assert lee_browser.get(f"{API}/me").status_code == 401
    # Spare link is dead too.
    assert (
        TestClient(create_app())
        .post(f"{API}/invitations/accept", json={"secret": spare["secret"]}, headers=BROWSER)
        .status_code
        == 410
    )


def test_owner_removes_partner_keeps_or_removes_invited_guests(client, alex, db):
    sec, lst = _private_section(client, alex, "Roadmap")

    # Partner 1 (Sam) invites Lee (accepted) and Noah (pending).
    sam_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "sam",
                "display_name": "Sam",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    sam_browser, _ = _accept_browser(sam_inv["secret"])
    sam_id = _ok(sam_browser.get(f"{API}/me"))["account"]["id"]

    lee_inv = _ok(
        sam_browser.post(
            f"{API}/invitations",
            json={"section_id": sec["id"], "handle": "lee", "display_name": "Lee", "role": "guest"},
            headers=BROWSER,
        )
    )
    lee_browser, _ = _accept_browser(lee_inv["secret"])
    lee_id = _ok(lee_browser.get(f"{API}/me"))["account"]["id"]

    noah_inv = _ok(
        sam_browser.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "noah",
                "display_name": "Noah",
                "role": "guest",
            },
            headers=BROWSER,
        )
    )

    # Default removal: keep guests Sam invited, cancel unused pending links, end Sam's session.
    removed = _ok(client.delete(f"{API}/sections/{sec['id']}/access/{sam_id}", headers=alex))
    assert removed["removed_invited_guests"] == 0
    assert sam_browser.get(f"{API}/me").status_code == 401
    assert lee_browser.get(f"{API}/me").status_code == 200
    assert _ok(lee_browser.get(f"{API}/me"))["access"]["sections"] == {sec["id"]: "edit"}
    # Noah's unused link from removed partner Sam is dead.
    assert (
        TestClient(create_app())
        .post(f"{API}/invitations/accept", json={"secret": noah_inv["secret"]}, headers=BROWSER)
        .status_code
        == 410
    )
    # 3-day expiry warning for Lee does NOT notify removed partner Sam (notifies owner instead).
    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    assert sessions.notify_expiring(db, utcnow() + timedelta(days=27, hours=1)) >= 1
    db.expire_all()
    expiring_subjects = {
        e.subject_id for e in db.scalars(select(Event).where(Event.type == "session.expiring"))
    }
    assert sam_id not in expiring_subjects
    assert {lee_id, alex_id} <= expiring_subjects

    # Partner 2 (Pat) invites Mia (accepted). Owner removes Pat WITH remove_invited_guests=true.
    pat_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "pat",
                "display_name": "Pat",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    pat_browser, _ = _accept_browser(pat_inv["secret"])
    pat_id = _ok(pat_browser.get(f"{API}/me"))["account"]["id"]

    mia_inv = _ok(
        pat_browser.post(
            f"{API}/invitations",
            json={"section_id": sec["id"], "handle": "mia", "display_name": "Mia", "role": "guest"},
            headers=BROWSER,
        )
    )
    mia_browser, _ = _accept_browser(mia_inv["secret"])

    removed2 = _ok(
        client.delete(
            f"{API}/sections/{sec['id']}/access/{pat_id}?remove_invited_guests=true",
            headers=alex,
        )
    )
    assert removed2["removed_invited_guests"] == 1
    assert pat_browser.get(f"{API}/me").status_code == 401
    assert mia_browser.get(f"{API}/me").status_code == 401
    # Lee (invited by Sam, not Pat) still has access!
    assert lee_browser.get(f"{API}/me").status_code == 200


def test_partner_cannot_do_any_forbidden_action(client, alex):
    sec, lst = _private_section(client, alex, "Project One")
    other_sec, other_lst = _private_section(client, alex, "Secret Two")
    pub_sec = _ok(
        client.post(f"{API}/sections", json={"name": "Workspace", "audience": "work"}, headers=alex)
    )

    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    admin_acct, _ = _account(client, alex, "jordan", "Jordan", kind="person", role="admin")
    member_acct, _ = _account(client, alex, "taylor", "Taylor", kind="person", role="member")
    ws_agent, ws_ah = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")
    proj_agent, _ = _account(client, alex, "other-agent", "Other Agent", kind="agent", role="guest")
    other_guest, _ = _account(client, alex, "outsider", "Outsider", kind="person", role="guest")

    for acct in (ws_agent, proj_agent):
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
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": other_guest["id"],
                "scope_kind": "section",
                "scope_id": other_sec["id"],
                "level": "edit",
            },
            headers=alex,
        )
    )

    # Partner 1 (Sam), Partner 2 (Pat), Guest (Lee) in Project One.
    sam_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "sam",
                "display_name": "Sam",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    pat_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "pat",
                "display_name": "Pat",
                "role": "guest",
                "level": "partner",
            },
            headers=alex,
        )
    )
    lee_inv = _ok(
        client.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "lee",
                "display_name": "Lee",
                "role": "guest",
                "level": "edit",
            },
            headers=alex,
        )
    )
    sam_b, _ = _accept_browser(sam_inv["secret"])
    pat_b, _ = _accept_browser(pat_inv["secret"])
    lee_b, _ = _accept_browser(lee_inv["secret"])
    sam_id = sam_inv["account_id"]
    pat_id = pat_inv["account_id"]
    lee_id = lee_inv["account_id"]

    pat_share_id = next(
        s["id"]
        for s in _ok(client.get(f"{API}/shares?account_id={pat_id}", headers=alex))
        if s["scope_id"] == sec["id"]
    )
    proj_agent_share_id = next(
        s["id"]
        for s in _ok(client.get(f"{API}/shares?account_id={proj_agent['id']}", headers=alex))
        if s["scope_id"] == sec["id"]
    )

    # 1. Cannot remove or change owner, admin, member, project agent, self, or another partner.
    for target_id in (
        alex_id,
        admin_acct["id"],
        member_acct["id"],
        proj_agent["id"],
        sam_id,
        pat_id,
    ):
        assert (
            sam_b.put(
                f"{API}/shares",
                json={
                    "account_id": target_id,
                    "scope_kind": "section",
                    "scope_id": sec["id"],
                    "level": "view",
                },
                headers=BROWSER,
            ).status_code
            == 403
        ), target_id
        assert sam_b.delete(
            f"{API}/sections/{sec['id']}/access/{target_id}", headers=BROWSER
        ).status_code in (403, 404), target_id

    assert sam_b.delete(f"{API}/shares/{pat_share_id}", headers=BROWSER).status_code == 403
    assert sam_b.delete(f"{API}/shares/{proj_agent_share_id}", headers=BROWSER).status_code == 403
    assert (
        sam_b.post(f"{API}/invitations/{pat_inv['id']}/extend", headers=BROWSER).status_code == 403
    )
    assert (
        sam_b.post(f"{API}/invitations/{pat_inv['id']}/reissue", headers=BROWSER).status_code == 403
    )
    assert sam_b.delete(f"{API}/invitations/{pat_inv['id']}", headers=BROWSER).status_code == 403
    assert (
        sam_b.put(
            f"{API}/accounts/{pat_id}/role", json={"role": "guest"}, headers=BROWSER
        ).status_code
        == 403
    )
    assert (
        sam_b.patch(
            f"{API}/accounts/{pat_id}", json={"disabled": True}, headers=BROWSER
        ).status_code
        == 403
    )

    # 2. Cannot make anyone a partner or invite member/admin/owner or enumerate outside accounts.
    assert (
        sam_b.put(
            f"{API}/shares",
            json={
                "account_id": lee_id,
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "partner",
            },
            headers=BROWSER,
        ).status_code
        == 403
    )
    assert (
        sam_b.post(
            f"{API}/invitations",
            json={
                "section_id": sec["id"],
                "handle": "newp",
                "display_name": "New P",
                "role": "guest",
                "level": "partner",
            },
            headers=BROWSER,
        ).status_code
        == 403
    )
    for bad_role in ("member", "admin"):
        assert (
            sam_b.post(
                f"{API}/invitations",
                json={
                    "section_id": sec["id"],
                    "handle": f"new-{bad_role}",
                    "display_name": "X",
                    "role": bad_role,
                },
                headers=BROWSER,
            ).status_code
            == 403
        )
    # Handle belonging to a member or guest in another section returns generic 409 (no leak).
    r_member = sam_b.post(
        f"{API}/invitations",
        json={
            "section_id": sec["id"],
            "handle": "taylor",
            "display_name": "Taylor",
            "role": "guest",
        },
        headers=BROWSER,
    )
    r_outsider = sam_b.post(
        f"{API}/invitations",
        json={
            "section_id": sec["id"],
            "handle": "outsider",
            "display_name": "Outsider",
            "role": "guest",
        },
        headers=BROWSER,
    )
    assert r_member.status_code == 409 and r_outsider.status_code == 409
    assert r_member.json()["detail"] == r_outsider.json()["detail"]

    # 3. Cannot turn Private off (section or list) or view private-preview.
    assert (
        sam_b.patch(
            f"{API}/sections/{sec['id']}", json={"private": False}, headers=BROWSER
        ).status_code
        == 403
    )
    assert (
        sam_b.patch(f"{API}/lists/{lst['id']}", json={"private": True}, headers=BROWSER).status_code
        == 403
    )
    assert sam_b.get(f"{API}/sections/{sec['id']}/private-preview").status_code == 403
    assert sam_b.get(f"{API}/lists/{lst['id']}/private-preview").status_code == 403
    assert sam_b.get(f"{API}/lists/{lst['id']}/access").status_code == 403
    assert (
        sam_b.put(
            f"{API}/shares",
            json={
                "account_id": lee_id,
                "scope_kind": "list",
                "scope_id": lst["id"],
                "level": "edit",
            },
            headers=BROWSER,
        ).status_code
        == 403
    )

    # 4. Cannot share project agent elsewhere or create personal agent or mint agent tokens.
    assert sam_b.put(
        f"{API}/shares",
        json={
            "account_id": proj_agent["id"],
            "scope_kind": "section",
            "scope_id": other_sec["id"],
            "level": "edit",
        },
        headers=BROWSER,
    ).status_code in (403, 404)
    assert sam_b.put(
        f"{API}/shares",
        json={
            "account_id": proj_agent["id"],
            "scope_kind": "section",
            "scope_id": pub_sec["id"],
            "level": "edit",
        },
        headers=BROWSER,
    ).status_code in (403, 404)
    assert (
        sam_b.post(
            f"{API}/me/agents",
            json={"handle": "sam-bot", "display_name": "Sam Bot"},
            headers=BROWSER,
        ).status_code
        == 403
    )
    assert (
        sam_b.post(
            f"{API}/accounts/{proj_agent['id']}/tokens",
            json={"scopes": ["write"]},
            headers=BROWSER,
        ).status_code
        == 403
    )

    # 5. Cannot reach workspace settings, other sections, or workspace agents.
    for path in (
        "/members",
        "/accounts",
        "/shares",
        "/invitations",
        "/health",
        "/stats",
        "/settings/inbox",
        "/settings/agents",
        "/settings/ai",
        "/settings/schedule",
        "/settings/updates",
    ):
        assert sam_b.get(f"{API}{path}").status_code == 403, path

    assert sam_b.get(f"{API}/sections/{other_sec['id']}/access").status_code in (403, 404)
    assert sam_b.get(f"{API}/sections/{other_sec['id']}/project").status_code == 404
    assert sam_b.get(f"{API}/invitations?section_id={other_sec['id']}").status_code in (403, 404)
    assert (
        sam_b.post(
            f"{API}/sections",
            json={"name": "Rogue", "audience": "work"},
            headers=BROWSER,
        ).status_code
        == 403
    )
    assert (
        sam_b.patch(
            f"{API}/sections/{sec['id']}", json={"position": 5}, headers=BROWSER
        ).status_code
        == 403
    )

    # 6. Product Rule 12: workspace-agent answers stay hidden until shared by owner/admin.
    card = _ok(
        client.post(f"{API}/items", json={"list_id": lst["id"], "title": "Brief"}, headers=alex)
    )
    agent_comment = _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": "Internal agent analysis"},
            headers=ws_ah,
        )
    )
    assert sam_b.get(f"{API}/items/{card['id']}/comments").json() == []
    # Partner cannot share or unshare workspace agent answers.
    assert (
        sam_b.post(f"{API}/comments/{agent_comment['id']}/share", headers=BROWSER).status_code
        == 403
    )
    # Once owner shares the answer, partner sees it under Alex's name (no agent trace).
    _ok(client.post(f"{API}/comments/{agent_comment['id']}/share", headers=alex))
    visible = _ok(sam_b.get(f"{API}/items/{card['id']}/comments"))
    assert len(visible) == 1
    assert visible[0]["body_md"] == "Internal agent analysis"
    assert visible[0]["author_handle"] == "alex"
    assert visible[0]["shared_by_id"] is None
    assert (
        sam_b.delete(f"{API}/comments/{agent_comment['id']}/share", headers=BROWSER).status_code
        == 403
    )
    # Partner cannot direct/assign the workspace agent.
    assert sam_b.patch(
        f"{API}/items/{card['id']}", json={"assignees": ["my-agent"]}, headers=BROWSER
    ).status_code in (403, 404, 422)
    # Partner's own session & Pat's session remain intact after all refused calls.
    assert pat_b.get(f"{API}/me").status_code == 200
    assert lee_b.get(f"{API}/me").status_code == 200


@pytest.mark.asyncio
async def test_partner_mcp_parity(client, alex):
    sec, lst = _private_section(client, alex, "MCP Project")
    other_sec, _ = _private_section(client, alex, "Other Project")
    sam, sam_h = _account(client, alex, "sam", "Sam", kind="person", role="guest")
    pat, _ = _account(client, alex, "pat", "Pat", kind="person", role="guest")
    lee, _ = _account(client, alex, "lee", "Lee", kind="person", role="guest")
    ws_agent, _ = _account(client, alex, "my-agent", "My Agent", kind="agent", role="member")

    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": sam["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "partner",
            },
            headers=alex,
        )
    )
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": pat["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "partner",
            },
            headers=alex,
        )
    )
    for acct in (lee, ws_agent):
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

    async with http_mcp(sam_h) as mcp:
        # Allowed: who on partner section (omits workspace agent).
        who = ok(await call(mcp, "slate_share", "who", scope_kind="section", scope_id=sec["id"]))
        assert "my-agent" not in str(who)
        assert any(r["account_id"] == lee["id"] for r in who)

        # Allowed: change Lee's level in partner section.
        changed = ok(
            await call(
                mcp,
                "slate_share",
                "set",
                account_id=lee["id"],
                scope_kind="section",
                scope_id=sec["id"],
                level="comment",
            )
        )
        assert changed["level"] == "comment"

        # Refused: make Lee partner, touch Pat, turn Private off, list shares, or other section.
        for action, params in (
            (
                "set",
                {
                    "account_id": lee["id"],
                    "scope_kind": "section",
                    "scope_id": sec["id"],
                    "level": "partner",
                },
            ),
            (
                "set",
                {
                    "account_id": pat["id"],
                    "scope_kind": "section",
                    "scope_id": sec["id"],
                    "level": "view",
                },
            ),
            ("remove", {"section_id": sec["id"], "account_id": pat["id"]}),
            ("private", {"scope_kind": "section", "scope_id": sec["id"], "private": False}),
            ("who", {"scope_kind": "section", "scope_id": other_sec["id"]}),
            ("who", {"scope_kind": "list", "scope_id": lst["id"]}),
            ("list", {}),
            ("private_preview", {"scope_kind": "section", "scope_id": sec["id"]}),
        ):
            res = await call(mcp, "slate_share", action, **params)
            assert res.is_error, (action, params, res)

        # Allowed: remove guest Lee from partner section via MCP.
        removed = ok(
            await call(mcp, "slate_share", "remove", section_id=sec["id"], account_id=lee["id"])
        )
        assert removed["removed_shares"] == 1
