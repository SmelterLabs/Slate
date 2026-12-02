"""Only the owner can issue a token for another person."""

from __future__ import annotations

from conftest import API


def _admin(client, alex, handle: str) -> tuple[dict, dict]:
    acct = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": "person", "role": "admin"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["admin"]}, headers=alex
    ).json()
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def test_an_admin_cannot_mint_a_token_for_another_person(client, alex, make_account):
    pat, pat_hdr = _admin(client, alex, "pat")
    sam, _ = make_account("sam", ("write",), kind="person")
    agent, _ = make_account("my-agent", ("write",))
    r = client.post(
        f"{API}/accounts/{sam['id']}/tokens", json={"scopes": ["write"]}, headers=pat_hdr
    )
    assert r.status_code == 403
    r = client.post(
        f"{API}/accounts/{agent['id']}/tokens", json={"scopes": ["write"]}, headers=pat_hdr
    )
    assert r.status_code == 201
    r = client.post(
        f"{API}/accounts/{pat['id']}/tokens", json={"scopes": ["read"]}, headers=pat_hdr
    )
    assert r.status_code == 201


def test_an_admin_still_hands_an_invited_person_their_first_token(client, alex):
    _, pat_hdr = _admin(client, alex, "pat")
    new = client.post(
        f"{API}/accounts",
        json={"handle": "lee", "display_name": "Lee", "kind": "person", "role": "member"},
        headers=pat_hdr,
    ).json()
    first = client.post(
        f"{API}/accounts/{new['id']}/tokens", json={"scopes": ["write"]}, headers=pat_hdr
    )
    assert first.status_code == 201
    again = client.post(
        f"{API}/accounts/{new['id']}/tokens", json={"scopes": ["write"]}, headers=pat_hdr
    )
    assert again.status_code == 403
