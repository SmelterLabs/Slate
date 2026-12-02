"""A guest shares a saved view only where it can edit; a next step is chosen among the cards
the caller can see."""

from __future__ import annotations

from conftest import API


def _guest(client, alex, list_id: str) -> dict:
    guest = client.post(
        f"{API}/accounts",
        headers=alex,
        json={"kind": "person", "role": "guest", "handle": "pat", "display_name": "Pat"},
    ).json()
    token = client.post(
        f"{API}/accounts/{guest['id']}/tokens", headers=alex, json={"scopes": ["write"]}
    ).json()["token"]
    client.put(
        f"{API}/shares",
        headers=alex,
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": list_id,
            "level": "edit",
        },
    ).raise_for_status()
    return {"Authorization": f"Bearer {token}"}


def _view(client, headers, **scope) -> object:
    return client.post(
        f"{API}/views",
        json={"name": "Mine", "config": {"layout": "list"}, **scope},
        headers=headers,
    )


def test_a_guest_shares_a_view_only_where_it_can_edit(client, alex, todo):
    other = client.post(
        f"{API}/lists", json={"section_id": todo["section_id"], "name": "Other"}, headers=alex
    ).json()
    gh = _guest(client, alex, todo["id"])

    everywhere = _view(client, gh, scope_kind="everything")
    assert everywhere.status_code == 201, everywhere.text
    assert everywhere.json()["shared"] is False
    seen = [v["id"] for v in client.get(f"{API}/views", headers=alex).json()]
    assert everywhere.json()["id"] not in seen

    assert _view(client, gh, scope_kind="list", scope_id=other["id"]).status_code == 404
    assert _view(client, gh, scope_kind="list", scope_id="nope12345678").status_code == 404

    mine = _view(client, gh, scope_kind="list", scope_id=todo["id"])
    assert mine.status_code == 201 and mine.json()["shared"] is True
    # Turning sharing on later follows the same rule.
    r = client.patch(f"{API}/views/{everywhere.json()['id']}", json={"shared": True}, headers=gh)
    assert r.status_code == 200 and r.json()["shared"] is False
    # A member's Everything view is shared as before.
    assert _view(client, alex, scope_kind="everything").json()["shared"] is True


def test_a_next_step_is_chosen_among_the_cards_the_caller_can_see(client, alex, make_account):
    _, member = make_account("sam", ("write",), kind="person")
    section = client.post(
        f"{API}/sections", json={"name": "Launch", "audience": "work"}, headers=alex
    ).json()
    r = client.patch(f"{API}/sections/{section['id']}", json={"project": True}, headers=alex)
    assert r.status_code == 200, r.text
    open_ = client.post(
        f"{API}/lists", json={"section_id": section["id"], "name": "Open"}, headers=alex
    ).json()
    hidden = client.post(
        f"{API}/lists", json={"section_id": section["id"], "name": "Hidden"}, headers=alex
    ).json()
    client.patch(f"{API}/lists/{hidden['id']}", json={"private": True}, headers=alex)
    client.post(
        f"{API}/items",
        json={
            "list_id": hidden["id"],
            "title": "Secret",
            "due_at": "2026-12-05",
            "assignees": ["alex"],
        },
        headers=alex,
    ).raise_for_status()
    client.post(
        f"{API}/items",
        json={
            "list_id": open_["id"],
            "title": "Visible",
            "due_at": "2026-12-09",
            "assignees": ["alex"],
        },
        headers=alex,
    ).raise_for_status()

    def step(headers) -> dict | None:
        rows = client.get(f"{API}/sections", headers=headers).json()
        return next(s for s in rows if s["id"] == section["id"]).get("next_step")

    assert step(alex)["title"] == "Secret"
    assert step(member)["title"] == "Visible"
