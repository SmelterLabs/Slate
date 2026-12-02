"""Smaller limits from the 2026-12 audits: a read-only token revokes only itself."""

from __future__ import annotations

from conftest import API


def test_a_read_only_token_revokes_only_itself(client, alex, make_account):
    acct, writer = make_account("sam", ("write",), kind="person")
    reader = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()
    rh = {"Authorization": f"Bearer {reader['token']}"}
    tokens = client.get(f"{API}/accounts/{acct['id']}/tokens", headers=alex).json()
    other = next(t for t in tokens if t["id"] != reader["id"])
    assert client.delete(f"{API}/tokens/{other['id']}", headers=rh).status_code == 403
    assert client.get(f"{API}/me", headers=writer).status_code == 200
    assert client.delete(f"{API}/tokens/{reader['id']}", headers=rh).status_code == 204
    # A write token still revokes the account's other tokens.
    spare = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()
    assert client.delete(f"{API}/tokens/{spare['id']}", headers=writer).status_code == 204
