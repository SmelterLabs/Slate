"""Invitation preview privacy, rate limiting, and guest self-service second-device links."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time

from slate.app import app
from slate.models import utcnow
from test_collaboration import API, BROWSER, accept, invite


@pytest.fixture(autouse=True)
def fresh_attempts(monkeypatch):
    from slate.api import collaboration

    monkeypatch.setattr(collaboration, "attempts", collaboration.Attempts())
    monkeypatch.setattr(collaboration, "preview_attempts", collaboration.Attempts())


def _preview(client, secret: str):
    return client.post(f"{API}/invitations/preview", json={"secret": secret}, headers=BROWSER)


def test_preview_shows_names_only_for_valid_unused_link(client, alex, todo):
    inv = invite(client, alex, todo, handle="sam", display_name="Sam Example")

    # Valid unused link reveals inviter, project, and sign-in name without exposing secrets.
    r = _preview(client, inv["secret"])
    assert r.status_code == 200, r.text
    assert r.headers.get("cache-control") == "no-store"
    assert r.headers.get("referrer-policy") == "no-referrer"
    data = r.json()
    assert data["inviter_name"] == "Alex"
    assert data["section_name"] == "Personal"
    assert data["handle"] == "sam"
    assert data["display_name"] == "Sam Example"
    assert data["role"] == "guest"
    assert data["self_device"] is False
    assert data["has_password"] is False
    assert data["session_days"] == 30

    # Malformed or fabricated secret reveals nothing.
    for bad in ("not-a-valid-secret", f"invite_{inv['id']}_{'A' * 43}"):
        resp = _preview(client, bad)
        assert resp.status_code == 410
        for forbidden in ("Alex", "Personal", "sam", "Sam Example"):
            assert forbidden not in resp.text

    # Consuming the link makes preview return 410 and reveal nothing.
    assert accept(client, inv).status_code == 200
    used = _preview(client, inv["secret"])
    assert used.status_code == 410
    for forbidden in ("Alex", "Personal", "sam", "Sam Example"):
        assert forbidden not in used.text

    # Revoked link returns 410 and reveals nothing.
    inv2 = invite(client, alex, todo, handle="sam", display_name="Sam Example")
    assert client.delete(f"{API}/invitations/{inv2['id']}", headers=alex).status_code == 204
    revoked = _preview(client, inv2["secret"])
    assert revoked.status_code == 410
    for forbidden in ("Alex", "Personal", "sam", "Sam Example"):
        assert forbidden not in revoked.text

    # Expired link returns 410 and reveals nothing.
    inv3 = invite(client, alex, todo, handle="sam", display_name="Sam Example")
    with freeze_time(utcnow() + timedelta(days=8)):
        expired = _preview(client, inv3["secret"])
        assert expired.status_code == 410
        for forbidden in ("Alex", "Personal", "sam", "Sam Example"):
            assert forbidden not in expired.text


def test_preview_enforces_attempt_limits(client, alex, todo):
    for i in range(10):
        resp = _preview(client, f"bad-secret-{i}")
        assert resp.status_code == 410
    limited = _preview(client, "bad-secret-overflow")
    assert limited.status_code == 429


def test_guest_second_device_link_keeps_same_access_and_end_date(client, alex, todo):
    base = utcnow()
    with freeze_time(base):
        inv = invite(client, alex, todo, handle="sam", display_name="Sam Example")
        assert accept(client, inv).status_code == 200
        me1 = client.get(f"{API}/me").json()
        end1 = me1["session_expires_at"]
        assert end1 is not None

    # 20 days later, Sam creates a link for a second device from Settings.
    with freeze_time(base + timedelta(days=20)):
        created = client.post(f"{API}/me/device-link", headers=BROWSER)
        assert created.status_code == 201, created.text
        assert created.headers.get("cache-control") == "no-store"
        link = created.json()
        assert link["secret"].startswith("invite_")
        assert link["session_expires_at"] == end1

        prev = _preview(client, link["secret"])
        assert prev.status_code == 200, prev.text
        pdata = prev.json()
        assert pdata["self_device"] is True
        assert pdata["handle"] == "sam"
        assert pdata["display_name"] == "Sam Example"
        assert pdata["session_expires_at"] == end1

        # Second device accepts the link and gets the exact same account, access, and end date.
        device2 = TestClient(app)
        acc = device2.post(
            f"{API}/invitations/accept", json={"secret": link["secret"]}, headers=BROWSER
        )
        assert acc.status_code == 200, acc.text
        me2 = device2.get(f"{API}/me").json()
        assert me2["account"]["id"] == me1["account"]["id"]
        assert me2["session_expires_at"] == end1
        assert me2["access"]["sections"] == {todo["section_id"]: "edit"}
        assert not me2["access"]["general"]

        # Reusing the link fails (single-use).
        again = device2.post(
            f"{API}/invitations/accept", json={"secret": link["secret"]}, headers=BROWSER
        )
        assert again.status_code == 410

        # Device 1 is still signed in.
        assert client.get(f"{API}/me").status_code == 200


def test_device_link_cannot_outlive_or_exceed_guest_access(client, alex, todo, db):
    base = utcnow()
    with freeze_time(base):
        other = client.post(
            f"{API}/sections", json={"name": "Private Two", "audience": "work"}, headers=alex
        ).json()
        client.patch(f"{API}/sections/{other['id']}", json={"private": True}, headers=alex)
        inv = invite(client, alex, todo, handle="sam", display_name="Sam Example")
        assert accept(client, inv).status_code == 200
        me1 = client.get(f"{API}/me").json()
        end_dt = datetime.fromisoformat(me1["session_expires_at"].replace("Z", "+00:00"))

    # Lower Sam's share to view: device link must never raise access back to edit.
    client.put(
        f"{API}/shares",
        json={
            "account_id": me1["account"]["id"],
            "scope_kind": "section",
            "scope_id": todo["section_id"],
            "level": "view",
        },
        headers=alex,
    )

    # 10 minutes before session end: link expires_at is capped at the session end, not +1 hour.
    with freeze_time(end_dt - timedelta(minutes=10)):
        r = client.post(f"{API}/me/device-link", headers=BROWSER)
        assert r.status_code == 201, r.text
        link = r.json()
        link_exp = datetime.fromisoformat(link["expires_at"].replace("Z", "+00:00"))
        assert link_exp <= end_dt

        # Self-device link refuses setting a password during accept (never signs out Device 1).
        device2 = TestClient(app)
        bad_pw = device2.post(
            f"{API}/invitations/accept",
            json={"secret": link["secret"], "password": "new-password-123"},
            headers=BROWSER,
        )
        assert bad_pw.status_code == 422

        # Accepting within the remaining 10 minutes gives view-only access and never touches other.
        assert (
            device2.post(
                f"{API}/invitations/accept", json={"secret": link["secret"]}, headers=BROWSER
            ).status_code
            == 200
        )
        me2 = device2.get(f"{API}/me").json()
        assert me2["access"]["sections"] == {todo["section_id"]: "view"}
        assert device2.get(f"{API}/sections/{other['id']}/project").status_code == 404

    # A link issued before expiry cannot be accepted after the session's end date.
    with freeze_time(end_dt - timedelta(minutes=5)):
        late_link = client.post(f"{API}/me/device-link", headers=BROWSER).json()
    with freeze_time(end_dt + timedelta(minutes=1)):
        device3 = TestClient(app)
        assert (
            device3.post(
                f"{API}/invitations/accept",
                json={"secret": late_link["secret"]},
                headers=BROWSER,
            ).status_code
            == 410
        )


def test_device_link_and_second_device_die_when_guest_is_removed(client, alex, todo):
    inv = invite(client, alex, todo, handle="sam", display_name="Sam Example")
    assert accept(client, inv).status_code == 200
    me1 = client.get(f"{API}/me").json()
    sam_id = me1["account"]["id"]

    # Create two device links: accept one on Device 2, leave the other unused.
    link_used = client.post(f"{API}/me/device-link", headers=BROWSER).json()
    link_unused = client.post(f"{API}/me/device-link", headers=BROWSER).json()

    device2 = TestClient(app)
    assert (
        device2.post(
            f"{API}/invitations/accept", json={"secret": link_used["secret"]}, headers=BROWSER
        ).status_code
        == 200
    )
    assert device2.get(f"{API}/me").status_code == 200

    # Owner removes Sam from the section.
    rem = client.delete(f"{API}/sections/{todo['section_id']}/access/{sam_id}", headers=alex)
    assert rem.status_code == 200, rem.text

    # Both devices are signed out immediately, and the unused device link is dead.
    assert client.get(f"{API}/me").status_code == 401
    assert device2.get(f"{API}/me").status_code == 401

    device3 = TestClient(app)
    assert _preview(device3, link_unused["secret"]).status_code == 410
    assert (
        device3.post(
            f"{API}/invitations/accept",
            json={"secret": link_unused["secret"]},
            headers=BROWSER,
        ).status_code
        == 410
    )


def test_device_link_dies_when_source_session_signs_out_or_has_no_shares(client, alex, todo):
    inv = invite(client, alex, todo, handle="sam", display_name="Sam Example")
    assert (
        client.post(
            f"{API}/invitations/accept",
            json={"secret": inv["secret"], "password": "sam-password-123"},
            headers=BROWSER,
        ).status_code
        == 200
    )
    me1 = client.get(f"{API}/me").json()
    sam_id = me1["account"]["id"]

    link = client.post(f"{API}/me/device-link", headers=BROWSER).json()
    # Signing out Device 1 kills any unused device link minted from that session.
    assert client.post(f"{API}/session/logout", headers=BROWSER).status_code == 204
    device2 = TestClient(app)
    assert (
        device2.post(
            f"{API}/invitations/accept", json={"secret": link["secret"]}, headers=BROWSER
        ).status_code
        == 410
    )

    # Removing Sam and signing back in with password: no remaining shares -> device-link refused.
    rem_resp = client.delete(f"{API}/sections/{todo['section_id']}/access/{sam_id}", headers=alex)
    assert rem_resp.status_code == 200
    removed = TestClient(app)
    assert (
        removed.post(
            f"{API}/auth/login",
            json={"identifier": "sam", "password": "sam-password-123"},
            headers=BROWSER,
        ).status_code
        == 200
    )
    refused = removed.post(f"{API}/me/device-link", headers=BROWSER)
    assert refused.status_code == 403


def test_non_browser_token_cannot_issue_device_link(client, alex):
    # API bearer token (not a browser session) is refused.
    r = client.post(f"{API}/me/device-link", headers={**alex, **BROWSER})
    assert r.status_code == 403
