"""Member-owned BYO personal agents, unbypassable permission ceiling, effective-access preview,
and capability-aware connection dispatch."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import ChatWake, DocWake, Event
from slate.service import access
from slate.service.core import event_payload

CONN_API = f"{API}/agent-connections"


@pytest.fixture(autouse=True)
def _reset_conn_attempts():
    from slate.api.connections import exchange_attempts, issue_attempts

    for attempts in (exchange_attempts, issue_attempts):
        attempts.clients.clear()


def _make_person(client, alex, handle: str, role: str = "member"):
    r = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": "person", "role": role},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    acct = r.json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens",
        json={"scopes": ["write"]},
        headers=alex,
    ).json()
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _make_section_and_list(client, alex, sec_name: str, list_name: str, *, private: bool = False):
    sec = client.post(
        f"{API}/sections",
        json={"name": sec_name, "audience": "work"},
        headers=alex,
    ).json()
    if private:
        r = client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex)
        assert r.status_code == 200, r.text
    lst = client.post(
        f"{API}/lists",
        json={"section_id": sec["id"], "name": list_name},
        headers=alex,
    ).json()
    return sec, lst


def _share(client, alex, account_id: str, scope_kind: str, scope_id: str, level: str | None):
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": account_id,
            "scope_kind": scope_kind,
            "scope_id": scope_id,
            "level": level,
        },
        headers=alex,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _pair_and_exchange(
    client, headers, account_id: str, list_ids: list[str], capabilities: list[str]
):
    paired = client.post(
        f"{CONN_API}/pairings",
        headers=headers,
        json={"account_id": account_id, "label": "Workstation", "list_ids": list_ids},
    )
    assert paired.status_code == 201, paired.text
    ex = client.post(
        f"{CONN_API}/exchange",
        json={
            "code": paired.json()["code"],
            "device_name": "dev-box",
            "adapter": "custom",
            "version": "1.0",
            "capabilities": capabilities,
        },
    )
    assert ex.status_code == 200, ex.text
    return ex.json()


# --- 1. Member BYO registration & admin policy toggle -----------------------------------------


def test_member_byo_registration_and_policy_toggle(client, alex, todo):
    member, mh = _make_person(client, alex, "member-one", role="member")
    guest, gh = _make_person(client, alex, "guest-one", role="guest")

    # Default policy is enabled.
    assert client.get(f"{API}/settings/agents", headers=alex).json()["allow_member_byo"] is True
    assert client.get(f"{API}/me", headers=mh).json()["allow_member_byo"] is True

    # Guest cannot register a personal agent.
    r = client.post(
        f"{API}/me/agents",
        json={"handle": "guest-bot", "display_name": "Guest Bot"},
        headers=gh,
    )
    assert r.status_code == 403

    # Member registers their own personal agent.
    r = client.post(
        f"{API}/me/agents",
        json={"handle": "my-agent", "display_name": "My Agent", "wake": "push"},
        headers=mh,
    )
    assert r.status_code == 201, r.text
    bot = r.json()
    assert bot["owner_account_id"] == member["id"]
    assert bot["kind"] == "agent"
    assert bot["role"] == "member"

    mine = client.get(f"{API}/me/agents", headers=mh).json()
    assert [a["id"] for a in mine] == [bot["id"]]

    # Member can mint a token for their personal agent.
    tok = client.post(
        f"{API}/accounts/{bot['id']}/tokens",
        json={"scopes": ["write"], "label": "personal"},
        headers=mh,
    )
    assert tok.status_code == 201, tok.text
    bot_tok_id = tok.json()["id"]
    bot_headers = {"Authorization": f"Bearer {tok.json()['token']}"}

    # Personal agent itself cannot register another personal agent.
    r = client.post(
        f"{API}/me/agents",
        json={"handle": "other-agent", "display_name": "Other Agent"},
        headers=bot_headers,
    )
    assert r.status_code == 403

    # Admin turns off member BYO policy.
    r = client.put(f"{API}/settings/agents", json={"allow_member_byo": False}, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json()["allow_member_byo"] is False
    assert client.get(f"{API}/me", headers=mh).json()["allow_member_byo"] is False

    # Member can no longer register new personal agents, mint tokens, or issue pairings.
    assert (
        client.post(
            f"{API}/me/agents",
            json={"handle": "other-agent", "display_name": "Other Agent"},
            headers=mh,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{API}/accounts/{bot['id']}/tokens",
            json={"scopes": ["write"]},
            headers=mh,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{CONN_API}/pairings",
            json={"account_id": bot["id"], "label": "Blocked", "list_ids": [todo["id"]]},
            headers=mh,
        ).status_code
        == 403
    )

    # Safety invariant: owning member can STILL revoke tokens and disable their own agent.
    assert client.delete(f"{API}/tokens/{bot_tok_id}", headers=mh).status_code == 204
    assert (
        client.patch(f"{API}/accounts/{bot['id']}", json={"disabled": True}, headers=mh).status_code
        == 200
    )


# --- 2. Unbypassable 3-layer permission ceiling -----------------------------------------------


def test_personal_agent_ceiling_follows_owner_access_and_scope_and_workspace_rules(client, alex):
    member, mh = _make_person(client, alex, "member-two", role="member")
    other_member, omh = _make_person(client, alex, "member-three", role="member")
    _pub_sec, pub_list = _make_section_and_list(client, alex, "Public", "PubList", private=False)
    priv_a_sec, priv_a_list = _make_section_and_list(
        client, alex, "PrivateA", "PrivAList", private=True
    )
    _priv_b_sec, priv_b_list = _make_section_and_list(
        client, alex, "PrivateB", "PrivBList", private=True
    )

    _share(client, alex, member["id"], "section", priv_a_sec["id"], "edit")

    pub_item = client.post(
        f"{API}/items", json={"list_id": pub_list["id"], "title": "Pub task"}, headers=alex
    ).json()
    priv_a_item = client.post(
        f"{API}/items", json={"list_id": priv_a_list["id"], "title": "PrivA task"}, headers=alex
    ).json()
    priv_b_item = client.post(
        f"{API}/items", json={"list_id": priv_b_list["id"], "title": "PrivB task"}, headers=alex
    ).json()

    # Member creates personal agent with narrower scope: only priv_a_list, deny trash.
    bot = client.post(
        f"{API}/me/agents",
        json={
            "handle": "my-agent",
            "display_name": "My Agent",
            "scope": {
                "list_ids": [priv_a_list["id"]],
                "level": "edit",
                "denied_actions": ["trash"],
            },
        },
        headers=mh,
    ).json()
    # Even requesting admin scope is silently downgraded to write for personal agents.
    tok = client.post(
        f"{API}/accounts/{bot['id']}/tokens",
        json={"scopes": ["admin"]},
        headers=mh,
    ).json()
    assert "admin" not in tok["scopes"]
    bh = {"Authorization": f"Bearer {tok['token']}"}

    # (a) Cannot see PrivateB (owner lacks access); (b) cannot see Public (scope narrowed).
    assert client.get(f"{API}/items/{priv_b_item['id']}", headers=bh).status_code == 404
    assert client.get(f"{API}/items/{pub_item['id']}", headers=bh).status_code == 404
    # Can read and edit PrivateA.
    assert client.get(f"{API}/items/{priv_a_item['id']}", headers=bh).status_code == 200
    assert (
        client.patch(
            f"{API}/items/{priv_a_item['id']}", json={"title": "Updated by bot"}, headers=bh
        ).status_code
        == 200
    )

    # (b) Member-chosen denied action ("trash") is enforced with owner rule.
    r = client.post(f"{API}/items/{priv_a_item['id']}/trash", headers=bh)
    assert r.status_code == 403
    assert "owner rule" in r.text

    # (c) Workspace admin deny-list guardrails ("archive_structure") are also enforced.
    r = client.patch(f"{API}/lists/{priv_a_list['id']}", json={"archived": True}, headers=bh)
    assert r.status_code == 403
    assert "workspace rule" in r.text

    # Another member cannot modify or mint tokens for member's personal agent.
    assert (
        client.patch(
            f"{API}/accounts/{bot['id']}", json={"display_name": "Hijack"}, headers=omh
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{API}/accounts/{bot['id']}/tokens", json={"scopes": ["write"]}, headers=omh
        ).status_code
        == 403
    )

    # Immediate narrowing when owner's share is downgraded from edit -> view.
    _share(client, alex, member["id"], "section", priv_a_sec["id"], "view")
    assert client.get(f"{API}/items/{priv_a_item['id']}", headers=bh).status_code == 200
    assert (
        client.patch(
            f"{API}/items/{priv_a_item['id']}", json={"title": "Should fail"}, headers=bh
        ).status_code
        == 403
    )

    # Immediate narrowing when owner's share is revoked completely.
    _share(client, alex, member["id"], "section", priv_a_sec["id"], None)
    assert client.get(f"{API}/items/{priv_a_item['id']}", headers=bh).status_code == 404

    # Re-grant edit, clear scope narrowing, then disable owner -> agent immediately cut off (401).
    _share(client, alex, member["id"], "section", priv_a_sec["id"], "edit")
    assert (
        client.patch(f"{API}/accounts/{bot['id']}", json={"scope": None}, headers=mh).status_code
        == 200
    )
    assert client.get(f"{API}/items/{pub_item['id']}", headers=bh).status_code == 200

    assert (
        client.patch(
            f"{API}/accounts/{member['id']}", json={"disabled": True}, headers=alex
        ).status_code
        == 200
    )
    assert client.get(f"{API}/items/{pub_item['id']}", headers=bh).status_code == 401


def test_event_gate_narrows_and_denies_personal_agent_live_stream(client, alex, db):
    member, mh = _make_person(client, alex, "member-live", role="member")
    priv_sec, priv_list = _make_section_and_list(client, alex, "PrivLive", "LiveList", private=True)
    _share(client, alex, member["id"], "section", priv_sec["id"], "edit")

    bot = client.post(
        f"{API}/me/agents",
        json={"handle": "my-agent", "display_name": "My Agent"},
        headers=mh,
    ).json()
    tok = client.post(
        f"{API}/accounts/{bot['id']}/tokens", json={"scopes": ["write"]}, headers=mh
    ).json()

    gate = access.EventGate(bot["id"], tok["id"])
    gate.load(db)
    assert gate.access is not None
    assert gate.access.list_level(priv_list["id"]) == access.EDIT

    # Revoking owner's share triggers reload and narrows the personal agent's gate.
    _share(client, alex, member["id"], "section", priv_sec["id"], None)
    db.expire_all()
    assert gate.needs_reload({"type": "share.revoked"}) is True
    gate.load(db)
    assert gate.narrowed is True
    assert gate.access.list_level(priv_list["id"]) == 0

    # Disabling owner triggers reload and denies the personal agent's gate.
    client.patch(f"{API}/accounts/{member['id']}", json={"disabled": True}, headers=alex)
    db.expire_all()
    assert gate.needs_reload({"type": "account.disabled"}) is True
    gate.load(db)
    assert gate.denied is True


# --- 3. Effective-access preview API ----------------------------------------------------------


def test_effective_access_preview_projects_actions_and_signoff(client, alex):
    member, mh = _make_person(client, alex, "member-preview", role="member")
    other, oh = _make_person(client, alex, "member-other", role="member")
    guest, gh = _make_person(client, alex, "guest-preview", role="guest")

    sec_a, list_a = _make_section_and_list(client, alex, "Alpha", "AlphaList", private=False)
    sec_b, list_b = _make_section_and_list(client, alex, "Beta", "BetaList", private=True)
    _share(client, alex, member["id"], "section", sec_b["id"], "comment")

    bot = client.post(
        f"{API}/me/agents",
        json={
            "handle": "my-agent",
            "display_name": "My Agent",
            "scope": {"list_ids": [list_a["id"], list_b["id"]], "denied_actions": ["trash"]},
        },
        headers=mh,
    ).json()
    limited_tok = client.post(
        f"{API}/accounts/{bot['id']}/tokens",
        json={"scopes": ["write"], "label": "alpha-only", "limit": {"list_ids": [list_a["id"]]}},
        headers=mh,
    ).json()
    limited_headers = {"Authorization": f"Bearer {limited_tok['token']}"}

    # Hold-done sign-off rule enabled by admin.
    r_hold = client.put(f"{API}/settings/agent-done", json={"hold": True}, headers=alex)
    assert r_hold.status_code == 200

    # Owner previews account-level effective access.
    r = client.get(f"{API}/accounts/{bot['id']}/effective-access", headers=mh)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account_id"] == bot["id"]
    assert body["owner_account_id"] == member["id"]
    assert body["owner_active"] is True
    levels_by_list = {row["id"]: row["level"] for row in body["lists"]}
    assert levels_by_list == {list_a["id"]: "edit", list_b["id"]: "comment"}
    assert "trash" in body["actions_denied"]
    assert "delete" in body["actions_denied"]
    actions_map = {a["key"]: a for a in body["actions"]}
    assert actions_map["delete"]["denied_by"] == "workspace"
    assert actions_map["trash"]["denied_by"] == "owner"
    assert actions_map["automations"]["allowed"] is True
    assert body["sign_off"] == {
        "hold_done": True,
        "completion_mode": "review_required",
        "runtime_approvals": "workspace_member_only",
    }

    # Previewing a specific limited token narrows to AlphaList only.
    r_tok = client.get(
        f"{API}/accounts/{bot['id']}/effective-access",
        params={"token_id": limited_tok["id"]},
        headers=mh,
    )
    assert r_tok.status_code == 200, r_tok.text
    assert [row["id"] for row in r_tok.json()["lists"]] == [list_a["id"]]
    assert r_tok.json()["token_label"] == "alpha-only"

    # Limited token can preview only itself (automatically scoped to its token_id).
    r_self = client.get(f"{API}/accounts/{bot['id']}/effective-access", headers=limited_headers)
    assert r_self.status_code == 200, r_self.text
    assert r_self.json()["token_id"] == limited_tok["id"]
    assert [row["id"] for row in r_self.json()["lists"]] == [list_a["id"]]

    # Other members and guests are refused (403, no workspace-agent leak).
    assert client.get(f"{API}/accounts/{bot['id']}/effective-access", headers=oh).status_code == 403
    assert client.get(f"{API}/accounts/{bot['id']}/effective-access", headers=gh).status_code == 403


# --- 4. Capability negotiation, healthy aggregation & dispatch checks -------------------------


def test_member_pairing_capability_aggregation_and_dispatch_checks(client, alex, db):
    member, mh = _make_person(client, alex, "member-conn", role="member")
    _sec, list_a = _make_section_and_list(client, alex, "Work", "ListA", private=False)
    _sec2, list_b = _make_section_and_list(client, alex, "Work2", "ListB", private=False)

    bot = client.post(
        f"{API}/me/agents",
        json={"handle": "my-agent", "display_name": "My Agent"},
        headers=mh,
    ).json()

    # Member pairs personal agent declaring tasks + stop_verify only (NO chat, NO docs).
    ex = _pair_and_exchange(
        client, mh, bot["id"], [list_a["id"]], ["tasks", "stop_verify", "probe"]
    )
    conn_id = ex["connection"]["id"]
    conn_headers = {"Authorization": f"Bearer {ex['token']}"}

    # Listing connections returns aggregated healthy summary by work kind and list.
    listed = client.get(CONN_API, params={"account_id": bot["id"]}, headers=mh)
    assert listed.status_code == 200, listed.text
    summary = listed.json()["summary"]
    assert summary["has_connections"] is True
    assert summary["healthy_connections"] == 1
    assert summary["capabilities"] == ["stop_verify", "tasks"]
    assert summary["by_work_kind"]["tasks"]["supported"] is True
    assert summary["by_work_kind"]["stop_verify"]["supported"] is True
    assert summary["by_work_kind"]["chat"]["supported"] is False
    assert summary["by_work_kind"]["docs"]["supported"] is False
    assert summary["by_list"][list_a["id"]]["work_kinds"] == ["stop_verify", "tasks"]

    # Mentioning @my-agent in list_a chat: blocked by capability mismatch, NO ChatWake queued!
    r_chat = client.post(
        f"{API}/channels/list:{list_a['id']}/messages",
        json={"body_md": "Hey @my-agent can you check this?"},
        headers=mh,
    )
    assert r_chat.status_code == 201, r_chat.text
    with SessionLocal() as s:
        assert s.scalars(select(ChatWake).where(ChatWake.account_id == bot["id"])).all() == []
        ev = s.scalars(
            select(Event).where(Event.type == "message.mentioned_agent").order_by(Event.id.desc())
        ).first()
        assert ev is not None
        assert ev.after_json["for"] == []
        mismatches = ev.after_json["capability_mismatches"]
        assert len(mismatches) == 1
        assert mismatches[0]["account_id"] == bot["id"]
        assert mismatches[0]["required"] == "chat"
        assert mismatches[0]["reason"] == "missing_capability"

    # Mentioning @my-agent in a doc comment on list_a: blocked by docs mismatch, NO DocWake!
    doc = client.post(
        f"{API}/docs",
        json={"title": "Spec", "list_id": list_a["id"], "body_md": "Initial"},
        headers=mh,
    ).json()
    r_doc = client.post(
        f"{API}/docs/{doc['id']}/comments",
        json={"body_md": "@my-agent please review"},
        headers=mh,
    )
    assert r_doc.status_code == 201, r_doc.text
    with SessionLocal() as s:
        assert s.scalars(select(DocWake).where(DocWake.account_id == bot["id"])).all() == []
        ev = s.scalars(
            select(Event).where(Event.type == "doc.mentioned_agent").order_by(Event.id.desc())
        ).first()
        assert ev is not None
        assert ev.after_json["for"] == []
        mismatches = ev.after_json["capability_mismatches"]
        assert len(mismatches) == 1
        assert mismatches[0]["required"] == "docs"
        assert mismatches[0]["reason"] == "missing_capability"

    # Pair a second connection on list_a with chat + docs capabilities.
    _pair_and_exchange(client, mh, bot["id"], [list_a["id"]], ["tasks", "chat", "docs"])

    # Now list_a chat mention dispatches normally!
    r_chat_ok = client.post(
        f"{API}/channels/list:{list_a['id']}/messages",
        json={"body_md": "@my-agent now you can answer"},
        headers=mh,
    )
    assert r_chat_ok.status_code == 201, r_chat_ok.text
    with SessionLocal() as s:
        wakes = s.scalars(select(ChatWake).where(ChatWake.account_id == bot["id"])).all()
        assert len(wakes) == 1

    # Mentioning @my-agent in list_b chat (not covered by the connection): list_not_connected!
    r_chat_b = client.post(
        f"{API}/channels/list:{list_b['id']}/messages",
        json={"body_md": "@my-agent check list b"},
        headers=mh,
    )
    assert r_chat_b.status_code == 201, r_chat_b.text
    with SessionLocal() as s:
        ev = s.scalars(
            select(Event).where(Event.type == "message.mentioned_agent").order_by(Event.id.desc())
        ).first()
        assert ev is not None
        assert ev.after_json["for"] == []
        assert ev.after_json["capability_mismatches"][0]["reason"] == "list_not_connected"

    # Member can disconnect their personal agent's connection.
    assert client.delete(f"{CONN_API}/{conn_id}", headers=mh).status_code == 204
    r_hb = client.post(
        f"{CONN_API}/{conn_id}/heartbeat", headers=conn_headers, json={"check": "connected"}
    )
    assert r_hb.status_code == 401


# --- 5. Guest boundary with member-owned personal agents --------------------------------------


def test_guest_never_sees_member_personal_agent_or_capability_mismatches(client, alex, db):
    member, mh = _make_person(client, alex, "member-shared", role="member")
    guest, gh = _make_person(client, alex, "guest-shared", role="guest")
    sec, lst = _make_section_and_list(client, alex, "SharedProj", "SharedList", private=True)
    _share(client, alex, member["id"], "section", sec["id"], "edit")
    _share(client, alex, guest["id"], "section", sec["id"], "edit")

    bot = client.post(
        f"{API}/me/agents",
        json={"handle": "my-agent", "display_name": "My Agent"},
        headers=mh,
    ).json()
    _pair_and_exchange(client, mh, bot["id"], [lst["id"]], ["tasks"])

    # Member mentions @my-agent in the shared list chat -> produces capability_mismatches event.
    assert (
        client.post(
            f"{API}/channels/list:{lst['id']}/messages",
            json={"body_md": "@my-agent check this"},
            headers=mh,
        ).status_code
        == 201
    )

    # Guest cannot inspect effective-access or connections of the member's personal agent.
    assert client.get(f"{API}/accounts/{bot['id']}/effective-access", headers=gh).status_code == 403
    assert client.get(CONN_API, params={"account_id": bot["id"]}, headers=gh).status_code == 403

    # Live EventGate drops the members-only mention/mismatch event completely for the guest.
    with SessionLocal() as s:
        ev = s.scalars(
            select(Event).where(Event.type == "message.mentioned_agent").order_by(Event.id.desc())
        ).first()
        assert ev is not None
        assert ev.after_json["capability_mismatches"][0]["account_id"] == bot["id"]
        gate = access.EventGate(guest["id"])
        gate.load(s)
        assert gate.project(s, event_payload(ev)) is None

    # A page mention that also names the project's own agent reaches the guest, without a sign
    # that another agent was named: not its entry, and no empty list where it stood.
    client.post(
        f"{API}/accounts",
        json={
            "handle": "other-agent",
            "display_name": "Other Agent",
            "kind": "agent",
            "role": "guest",
            "wake": "push",
        },
        headers=alex,
    ).raise_for_status()
    helper = next(
        a
        for a in client.get(f"{API}/accounts", headers=alex).json()
        if a["handle"] == "other-agent"
    )
    _share(client, alex, helper["id"], "section", sec["id"], "comment")
    page = client.post(
        f"{API}/docs", json={"title": "Spec", "list_id": lst["id"]}, headers=alex
    ).json()
    client.post(
        f"{API}/docs/{page['id']}/comments",
        json={"body_md": "@my-agent and @other-agent, read this"},
        headers=mh,
    ).raise_for_status()
    with SessionLocal() as s:
        ev = s.scalars(select(Event).where(Event.type == "doc.mentioned_agent")).one()
        assert ev.after_json["for"] == [helper["id"]]
        assert [m["account_id"] for m in ev.after_json["capability_mismatches"]] == [bot["id"]]
        gate = access.EventGate(guest["id"])
        gate.load(s)
        live = gate.project(s, event_payload(ev))
        assert live["after"]["for"] == [helper["id"]]
        assert "capability_mismatches" not in live["after"]
    history = client.get(
        f"{API}/events", params={"type": "doc.mentioned_agent"}, headers=gh
    ).json()["events"]
    assert [e["after"]["for"] for e in history] == [[helper["id"]]]
    assert all("capability_mismatches" not in e["after"] for e in history)
    assert bot["id"] not in str(history)


# --- 6. What the owning member manages ---------------------------------------------------------


def _roster(client, headers) -> dict:
    r = client.get(f"{API}/agents", headers=headers)
    assert r.status_code == 200, r.text
    return {row["account"]["handle"]: row["account"] for row in r.json()}


@pytest.fixture
def owned(client, alex, todo):
    """A member with a personal agent, another member, and a guest who shares a project."""
    member, mh = _make_person(client, alex, "member-owner")
    _, oh = _make_person(client, alex, "member-other")
    guest, gh = _make_person(client, alex, "guest-owner", role="guest")
    _share(client, alex, guest["id"], "list", todo["id"], "edit")
    bot = client.post(
        f"{API}/me/agents", json={"handle": "my-agent", "display_name": "My Agent"}, headers=mh
    ).json()
    return {"member": member, "bot": bot, "owner": mh, "other": oh, "guest": gh}


def test_the_roster_says_whose_a_personal_agent_is(client, alex, todo, make_account, owned):
    make_account("other-agent")
    for who in (alex, owned["owner"], owned["other"]):
        roster = _roster(client, who)
        assert roster["my-agent"]["owner_account_id"] == owned["member"]["id"]
        assert roster["other-agent"]["owner_account_id"] is None
    # A guest knows no workspace agent, nor from here that someone has one.
    assert "my-agent" not in _roster(client, owned["guest"])
    assert owned["bot"]["id"] not in client.get(f"{API}/agents", headers=owned["guest"]).text
    # Only the roster's account carries it: an assignee stays an assignee.
    item = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Mine", "assignees": ["my-agent"]},
        headers=owned["owner"],
    ).json()
    assert set(item["assignees"][0]) == {"id", "handle", "display_name", "kind"}


def test_the_roster_names_no_owner_its_caller_cannot_see(client, alex, owned):
    """A limited token sees who is on the cards it reaches: the agent assigned there, and its
    owner only where that member belongs to what the token covers."""
    sec, lst = _make_section_and_list(client, alex, "Apart", "ApartList", private=True)
    _share(client, alex, owned["member"]["id"], "section", sec["id"], "edit")
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    card = client.post(
        f"{API}/items", json={"list_id": lst["id"], "title": "Card"}, headers=alex
    ).json()
    client.patch(
        f"{API}/items/{card['id']}", json={"assignees": ["my-agent"]}, headers=owned["owner"]
    ).raise_for_status()

    def owner_seen_with(limit):
        token = client.post(
            f"{API}/accounts/{me}/tokens",
            json={"scopes": ["read"], "limit": {**limit, "level": "view"}},
            headers=alex,
        ).json()["token"]
        roster = _roster(client, {"Authorization": f"Bearer {token}"})
        return roster["my-agent"]["owner_account_id"]

    assert owner_seen_with({"section_ids": [sec["id"]]}) == owned["member"]["id"]
    assert owner_seen_with({"list_ids": [lst["id"]]}) is None


def test_the_owner_reads_its_agents_usage_and_nobody_else_does(client, alex, todo, owned):
    url = f"{API}/accounts/{owned['bot']['id']}/usage"
    token = client.post(
        f"{API}/accounts/{owned['bot']['id']}/tokens",
        json={"scopes": ["write"], "label": "laptop"},
        headers=owned["owner"],
    ).json()
    agent = {"Authorization": f"Bearer {token['token']}"}
    client.post(f"{API}/items", json={"list_id": todo["id"], "title": "Did it"}, headers=agent)
    for headers in (owned["owner"], agent, alex):
        r = client.get(url, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["top_types"] == [{"type": "item.created", "count": 1}]
        assert [t["label"] for t in r.json()["tokens"]] == ["laptop"]
    for headers in (owned["other"], owned["guest"]):
        assert client.get(url, headers=headers).status_code == 403
    # The owner's own usage is still theirs; an agent does not read its owner's.
    theirs = f"{API}/accounts/{owned['member']['id']}/usage"
    assert client.get(theirs, headers=owned["owner"]).status_code == 200
    assert client.get(theirs, headers=agent).status_code == 403


def test_an_owners_limited_token_reads_no_agents_usage(client, alex, todo, owned):
    """Usage counts everything the agent did, wherever: more than a limited token reaches."""
    limited = client.post(
        f"{API}/accounts/{owned['member']['id']}/tokens",
        json={"scopes": ["read"], "limit": {"list_ids": [todo["id"]], "level": "view"}},
        headers=alex,
    ).json()
    headers = {"Authorization": f"Bearer {limited['token']}"}
    assert (
        client.get(f"{API}/accounts/{owned['bot']['id']}/usage", headers=headers).status_code == 403
    )
    own = client.get(f"{API}/accounts/{owned['member']['id']}/usage", headers=headers)
    assert own.status_code == 200, own.text


def test_the_reply_to_a_delivery_change_says_what_was_saved(client, owned):
    url = f"{API}/accounts/{owned['bot']['id']}"
    r = client.patch(url, json={"wake": "manual"}, headers=owned["owner"])
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["wake"]) == (owned["bot"]["id"], "manual")
    assert client.get(f"{API}/accounts", headers=owned["owner"]).status_code == 403
    for who in ("other", "guest"):
        assert client.patch(url, json={"wake": "push"}, headers=owned[who]).status_code == 403
