"""An invitation link never gives back access an admin took away: removing a guest's section
share or cancelling an invitation retires the guest's unused links for that section, and
accepting a link never changes a share the admin already set."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from slate.app import create_app
from test_collaboration import API, accept, invite


@pytest.fixture(autouse=True)
def fresh_attempts(monkeypatch):
    from slate.api import collaboration

    monkeypatch.setattr(collaboration, "attempts", collaboration.Attempts())


def _shares(client, alex, account_id):
    r = client.get(f"{API}/shares", params={"account_id": account_id}, headers=alex)
    assert r.status_code == 200, r.text
    return r.json()


def _device(invitation):
    browser = TestClient(create_app())
    return browser, accept(browser, invitation)


def test_removing_the_share_retires_unused_links(client, alex, todo):
    first = invite(client, alex, todo)
    phone, r = _device(first)
    assert r.status_code == 200, r.text
    second = client.post(f"{API}/invitations/{first['id']}/reissue", headers=alex).json()
    for share in _shares(client, alex, first["account_id"]):
        assert client.delete(f"{API}/shares/{share['id']}", headers=alex).status_code == 204
    laptop, r = _device(second)
    assert r.status_code == 410, r.text
    assert _shares(client, alex, first["account_id"]) == []


def test_revoking_the_share_by_level_none_retires_unused_links(client, alex, todo):
    first = invite(client, alex, todo)
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": first["account_id"],
            "scope_kind": "section",
            "scope_id": todo["section_id"],
            "level": None,
        },
        headers=alex,
    )
    assert r.status_code in (200, 204), r.text
    _, r = _device(first)
    assert r.status_code == 410, r.text
    assert _shares(client, alex, first["account_id"]) == []


def test_cancelling_an_invitation_retires_its_sibling_links(client, alex, todo):
    first = invite(client, alex, todo)
    phone, r = _device(first)
    assert r.status_code == 200
    sibling = client.post(f"{API}/invitations/{first['id']}/reissue", headers=alex).json()
    assert client.delete(f"{API}/invitations/{first['id']}", headers=alex).status_code == 204
    assert phone.get(f"{API}/me").status_code == 401
    laptop, r = _device(sibling)
    assert r.status_code == 410, r.text
    rows = client.get(f"{API}/invitations", params={"section_id": todo["section_id"]}, headers=alex)
    assert all(row["revoked_at"] for row in rows.json())


def test_accepting_never_raises_a_share_the_admin_lowered(client, alex, todo):
    first = invite(client, alex, todo)
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": first["account_id"],
            "scope_kind": "section",
            "scope_id": todo["section_id"],
            "level": "view",
        },
        headers=alex,
    )
    assert r.status_code == 200, r.text
    _, r = _device(first)
    assert r.status_code == 200, r.text
    assert [s["level"] for s in _shares(client, alex, first["account_id"])] == ["view"]


def test_a_link_from_an_inviter_who_lost_admin_no_longer_works(client, alex, todo):
    other = client.post(
        f"{API}/accounts",
        json={"handle": "other-admin", "display_name": "Other", "kind": "person", "role": "admin"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{other['id']}/tokens", json={"scopes": ["admin"]}, headers=alex
    ).json()
    oh = {"Authorization": f"Bearer {tok['token']}"}
    client.patch(f"{API}/sections/{todo['section_id']}", json={"private": True}, headers=alex)
    r = client.post(
        f"{API}/invitations",
        headers=oh,
        json={"section_id": todo["section_id"], "handle": "guest", "display_name": "Guest"},
    )
    assert r.status_code == 201, r.text
    link = r.json()
    assert (
        client.put(
            f"{API}/accounts/{other['id']}/role", json={"role": "member"}, headers=alex
        ).status_code
        == 200
    )
    _, r = _device(link)
    assert r.status_code == 410, r.text
    assert _shares(client, alex, link["account_id"]) == []


def test_a_fresh_link_after_removal_still_works(client, alex, todo):
    first = invite(client, alex, todo)
    _, r = _device(first)
    assert r.status_code == 200
    for share in _shares(client, alex, first["account_id"]):
        client.delete(f"{API}/shares/{share['id']}", headers=alex)
    again = client.post(
        f"{API}/invitations",
        headers=alex,
        json={"section_id": todo["section_id"], "handle": "guest", "display_name": "Guest"},
    )
    assert again.status_code == 201, again.text
    _, r = _device(again.json())
    assert r.status_code == 200, r.text
    assert [s["level"] for s in _shares(client, alex, first["account_id"])] == ["edit"]


def _invite_person(client, headers, handle, role):
    return client.post(
        f"{API}/invitations",
        json={"handle": handle, "display_name": handle.title(), "role": role},
        headers=headers,
    )


@pytest.fixture
def staff(client, alex):
    """An admin who is not the owner, and a member who has joined: (admin headers, invitation)."""
    admin = client.post(
        f"{API}/accounts",
        json={"handle": "other-admin", "display_name": "Other", "kind": "person", "role": "admin"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{admin['id']}/tokens", json={"scopes": ["admin"]}, headers=alex
    ).json()
    sam = _invite_person(client, alex, "sam", "member").json()
    assert _device(sam)[1].status_code == 200
    return {"Authorization": f"Bearer {tok['token']}"}, sam


def test_an_admin_cannot_sign_in_as_a_member_who_joined(client, alex, staff):
    admin, sam = staff
    r = _invite_person(client, admin, "sam", "member")
    assert r.status_code == 403, r.text
    r = client.post(f"{API}/invitations/{sam['id']}/reissue", headers=admin)
    assert r.status_code == 403, r.text
    # The owner still can: a person who lost every device needs a way back in.
    again = client.post(f"{API}/invitations/{sam['id']}/reissue", headers=alex)
    assert again.status_code == 201, again.text
    assert _device(again.json())[1].status_code == 200


def test_a_spare_link_dies_once_the_person_has_joined(client, alex, staff):
    admin, _ = staff
    first = _invite_person(client, admin, "kim", "member")
    spare = _invite_person(client, admin, "kim", "member")
    assert first.status_code == spare.status_code == 201, spare.text
    assert _device(first.json())[1].status_code == 200
    assert _device(spare.json())[1].status_code == 410


def test_an_invitation_never_outlives_the_role_it_was_for(client, alex, staff):
    _, sam = staff
    spare = client.post(f"{API}/invitations/{sam['id']}/reissue", headers=alex).json()
    r = client.put(f"{API}/accounts/{sam['account_id']}/role", json={"role": "admin"}, headers=alex)
    assert r.status_code == 200, r.text
    assert _device(spare)[1].status_code == 410
    r = client.post(f"{API}/invitations/{sam['id']}/reissue", headers=alex)
    assert r.status_code == 422, r.text


def test_emailed_invitation_links_use_board_fragment_format(client, alex, todo, monkeypatch):
    """Emailed issue and reissue links use `#/invite?secret=<secret>` so the board accepts them."""
    from urllib.parse import parse_qs, urlsplit

    from slate.service import collaboration
    from slate.settings import settings
    from test_collaboration import BROWSER

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "public_url", "https://slate.example.com/")
    monkeypatch.setattr(
        "slate.mailer.send",
        lambda to, subj, body, **_kw: sent.append((to, subj, body)) or None,
    )

    client.patch(f"{API}/sections/{todo['section_id']}", json={"private": True}, headers=alex)
    created = client.post(
        f"{API}/invitations",
        headers=alex,
        json={
            "section_id": todo["section_id"],
            "handle": "emailed-guest",
            "display_name": "Emailed Guest",
            "email": "guest@example.com",
            "send_email": True,
        },
    )
    assert created.status_code == 201, created.text
    inv = created.json()
    assert inv["emailed"] is True

    reissued = client.post(
        f"{API}/invitations/{inv['id']}/reissue",
        params={"send_email": True},
        headers=alex,
    )
    assert reissued.status_code == 201, reissued.text
    reinv = reissued.json()
    assert reinv["emailed"] is True
    assert len(sent) == 2

    for row, (to, _subj, body) in zip((inv, reinv), sent, strict=True):
        assert to == "guest@example.com"
        expected = f"https://slate.example.com/#/invite?secret={row['secret']}"
        assert expected in body
        assert f"/#/invite/{row['secret']}" not in body
        # Parse the emailed URL the same way the board reads `#/invite?secret=...`.
        url_line = next(
            line.strip() for line in body.splitlines() if line.strip().startswith("https://")
        )
        fragment = urlsplit(url_line).fragment
        assert fragment.startswith("/invite?")
        parsed_secret = parse_qs(fragment.split("?", 1)[1])["secret"][0]
        assert parsed_secret == row["secret"]

    # The secret parsed from the emailed link previews and signs a browser in.
    browser = TestClient(create_app())
    emailed_url = next(
        line.strip() for line in sent[0][2].splitlines() if line.strip().startswith("https://")
    )
    emailed_secret = parse_qs(urlsplit(emailed_url).fragment.split("?", 1)[1])["secret"][0]
    prev = browser.post(
        f"{API}/invitations/preview", json={"secret": emailed_secret}, headers=BROWSER
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["handle"] == "emailed-guest"
    acc = browser.post(
        f"{API}/invitations/accept", json={"secret": emailed_secret}, headers=BROWSER
    )
    assert acc.status_code == 200, acc.text

    # Without PUBLIC_URL, the email falls back to the bare secret.
    sent.clear()
    monkeypatch.setattr(settings, "public_url", "")
    assert collaboration.send_invite_email("guest@example.com", inv["secret"], role="guest") is True
    assert inv["secret"] in sent[0][2]
    assert "/#/invite" not in sent[0][2]
