"""What a project's guests reach in chat, who they can mention, and who can remove messages."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import API
from slate.models import utcnow


def _acct(client, alex, handle, kind, role):
    r = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": kind, "role": role},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    acct = r.json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _share(client, alex, account_id, section_id):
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
    assert r.status_code == 200, r.text


def _section(client, alex, name="Project"):
    sec = client.post(
        f"{API}/sections", json={"name": name, "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex)
    return sec


def _post(client, h, key, body, **extra):
    r = client.post(f"{API}/channels/{key}/messages", json={"body_md": body, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _bodies(client, h, key):
    r = client.get(f"{API}/channels/{key}/messages", params={"limit": 50}, headers=h)
    assert r.status_code == 200, r.text
    return [m["body_md"] for m in r.json()]


@pytest.fixture
def project(client, alex):
    sec = _section(client, alex)
    agent, ah = _acct(client, alex, "my-agent", "agent", "member")
    guest, gh = _acct(client, alex, "guest", "person", "guest")
    _share(client, alex, agent["id"], sec["id"])
    _share(client, alex, guest["id"], sec["id"])
    return {"sid": sec["id"], "key": f"section:{sec['id']}", "agent": ah, "guest": (guest, gh)}


def test_escalation_only_uses_messages_the_guest_can_read(client, alex, db, project):
    from slate.service.attention import escalate

    key, ah = project["key"], project["agent"]
    _, gh = project["guest"]
    client.patch(f"{API}/me/prefs", json={"escalate_after_minutes": 1}, headers=gh)
    _post(client, alex, key, "@my-agent please check the ledger")
    _post(client, ah, key, "Ledger checked")
    # Plain team chat no longer climbs (#287), so the one the guest can read mentions them.
    _post(client, alex, key, "@guest morning all")
    assert _bodies(client, gh, key) == ["@guest morning all"]
    escalate(db, utcnow() + timedelta(minutes=2))
    entries = client.get(f"{API}/inbox", headers=gh).json()
    escalated = [e for e in entries if e["event"]["type"] == "inbox.escalated"]
    assert len(escalated) == 1
    assert "ledger" not in str(escalated).lower()


def test_a_mention_never_confirms_a_handle_the_guest_cannot_see(client, alex, project):
    _acct(client, alex, "hidden-member", "person", "member")
    _, gh = project["guest"]
    m = _post(client, gh, project["key"], "hi @hidden-member @nobody-here @alex @my-agent")
    assert m["mentions"] == ["alex"]
    sid = project["sid"]
    r = client.post(
        f"{API}/items",
        json={"list_id": _list(client, alex, sid), "title": "Card"},
        headers=alex,
    )
    card = r.json()["id"]
    c = client.post(
        f"{API}/items/{card}/comments", json={"body_md": "@hidden-member @alex"}, headers=gh
    ).json()
    assert c["mentions"] == ["alex"]
    # Alex, who can see the account, still gets the mention it names.
    mine = _post(client, alex, project["key"], "@hidden-member over to you")
    assert mine["mentions"] == ["hidden-member"]


def _list(client, alex, section_id):
    r = client.post(f"{API}/lists", json={"section_id": section_id, "name": "Todo"}, headers=alex)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_an_owner_or_admin_can_take_a_message_down(client, alex, project, db):
    from slate.models import Event

    _, gh = project["guest"]
    other, oh = _acct(client, alex, "other", "person", "member")
    _share(client, alex, other["id"], project["sid"])
    m = _post(client, gh, project["key"], "a pasted secret")
    # Another member may not, and nobody but the author edits it.
    assert client.delete(f"{API}/messages/{m['id']}", headers=oh).status_code == 403
    r = client.patch(f"{API}/messages/{m['id']}", json={"body_md": "changed"}, headers=alex)
    assert r.status_code == 403, r.text
    r = client.delete(f"{API}/messages/{m['id']}", headers=alex)
    assert r.status_code in (200, 204), r.text
    assert "a pasted secret" not in _bodies(client, gh, project["key"])
    ev = db.query(Event).filter(Event.type == "message.deleted").one()
    assert ev.before_json["body_md"] == "a pasted secret"


# --- A project's agent chat belongs to that project ---------------------------------------


@pytest.fixture
def two_projects(client, alex):
    a, b = _section(client, alex, "Project A"), _section(client, alex, "Project B")
    bot, bh = _acct(client, alex, "other-agent", "agent", "guest")
    guest_a, gah = _acct(client, alex, "guest-a", "person", "guest")
    _share(client, alex, bot["id"], a["id"])
    _share(client, alex, guest_a["id"], a["id"])
    return {"a": a, "b": b, "bot": bot, "bot_h": bh, "guest_a": gah}


def test_a_project_agent_joins_one_project_only(client, alex, two_projects):
    bot, b = two_projects["bot"], two_projects["b"]
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": bot["id"],
            "scope_kind": "section",
            "scope_id": b["id"],
            "level": "edit",
        },
        headers=alex,
    )
    assert r.status_code == 422, r.text
    assert "one project" in r.text
    lst = client.post(f"{API}/lists", json={"section_id": b["id"], "name": "B work"}, headers=alex)
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": bot["id"],
            "scope_kind": "list",
            "scope_id": lst.json()["id"],
            "level": "view",
        },
        headers=alex,
    )
    assert r.status_code == 422, r.text
    # A list inside its own project is fine, and so is changing its level there.
    own = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A work"}, headers=alex
    ).json()
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": bot["id"],
            "scope_kind": "list",
            "scope_id": own["id"],
            "level": "view",
        },
        headers=alex,
    )
    assert r.status_code == 200, r.text


def test_atomic_guest_account_rejects_two_projects_with_zero_writes_or_events(
    client, alex, db, two_projects, monkeypatch
):
    from sqlalchemy import select

    from slate.models import Account, Event, Share
    from slate.service.bus import bus

    list_a = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A work"}, headers=alex
    ).json()
    list_b = client.post(
        f"{API}/lists", json={"section_id": two_projects["b"]["id"], "name": "B work"}, headers=alex
    ).json()

    accounts_before = len(list(db.scalars(select(Account))))
    shares_before = len(list(db.scalars(select(Share))))
    events_before = len(list(db.scalars(select(Event))))

    published: list[dict] = []
    orig_publish = bus.publish

    def record_publish(ev: dict) -> None:
        published.append(ev)
        orig_publish(ev)

    monkeypatch.setattr(bus, "publish", record_publish)
    r = client.post(
        f"{API}/accounts",
        json={
            "handle": "cross-project-bot",
            "display_name": "Cross Project Bot",
            "kind": "agent",
            "role": "guest",
            "wake": "manual",
            "initial_shares": {"list_ids": [list_a["id"], list_b["id"]], "level": "edit"},
        },
        headers=alex,
    )

    assert r.status_code == 422, r.text
    assert "one project" in r.text
    db.expire_all()
    assert len(list(db.scalars(select(Account)))) == accounts_before
    assert len(list(db.scalars(select(Share)))) == shares_before
    assert len(list(db.scalars(select(Event)))) == events_before
    assert published == []


def test_atomic_guest_account_creates_account_and_shares_in_one_project(
    client, alex, db, two_projects, monkeypatch
):
    from sqlalchemy import select

    from slate.models import Event, Share
    from slate.service.bus import bus

    list_a1 = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A one"}, headers=alex
    ).json()
    list_a2 = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A two"}, headers=alex
    ).json()

    published: list[dict] = []
    orig_publish = bus.publish

    def record_publish(ev: dict) -> None:
        published.append(ev)
        orig_publish(ev)

    monkeypatch.setattr(bus, "publish", record_publish)
    r = client.post(
        f"{API}/accounts",
        json={
            "handle": "atomic-project-bot",
            "display_name": "Atomic Project Bot",
            "kind": "agent",
            "role": "guest",
            "wake": "manual",
            "initial_shares": {
                "list_ids": [list_a1["id"], list_a2["id"], list_a1["id"]],
                "level": "comment",
            },
        },
        headers=alex,
    )

    assert r.status_code == 201, r.text
    created = r.json()
    assert created["role"] == "guest"
    assert created["wake"] == "manual"
    db.expire_all()
    shares = list(db.scalars(select(Share).where(Share.account_id == created["id"])))
    assert {s.scope_id for s in shares} == {list_a1["id"], list_a2["id"]}
    assert all(s.scope_kind == "list" and s.level == "comment" for s in shares)
    published_types = [ev["type"] for ev in published]
    assert published_types == ["account.created", "share.granted", "share.granted"]
    db_events = list(
        db.scalars(
            select(Event)
            .where(Event.subject_id.in_([created["id"], *(s.id for s in shares)]))
            .order_by(Event.id)
        )
    )
    assert [ev.type for ev in db_events] == ["account.created", "share.granted", "share.granted"]


def test_atomic_account_missing_list_commits_nothing(client, alex, db, two_projects):
    from sqlalchemy import select

    from slate.models import Account, Share

    list_a = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A real"}, headers=alex
    ).json()
    accounts_before = len(list(db.scalars(select(Account))))
    shares_before = len(list(db.scalars(select(Share))))

    r = client.post(
        f"{API}/accounts",
        json={
            "handle": "missing-list-bot",
            "display_name": "Missing List Bot",
            "kind": "agent",
            "role": "guest",
            "wake": "manual",
            "initial_shares": {"list_ids": [list_a["id"], "nonexistent-list"], "level": "edit"},
        },
        headers=alex,
    )
    assert r.status_code == 404, r.text
    db.expire_all()
    assert len(list(db.scalars(select(Account)))) == accounts_before
    assert len(list(db.scalars(select(Share)))) == shares_before


def test_atomic_member_agent_can_receive_shares_across_projects(client, alex, db, two_projects):
    from sqlalchemy import select

    from slate.models import Share

    list_a = client.post(
        f"{API}/lists", json={"section_id": two_projects["a"]["id"], "name": "A mem"}, headers=alex
    ).json()
    list_b = client.post(
        f"{API}/lists", json={"section_id": two_projects["b"]["id"], "name": "B mem"}, headers=alex
    ).json()

    r = client.post(
        f"{API}/accounts",
        json={
            "handle": "member-multi-bot",
            "display_name": "Member Multi Bot",
            "kind": "agent",
            "role": "member",
            "wake": "manual",
            "initial_shares": {"list_ids": [list_a["id"], list_b["id"]], "level": "view"},
        },
        headers=alex,
    )
    assert r.status_code == 201, r.text
    created = r.json()
    db.expire_all()
    shares = list(db.scalars(select(Share).where(Share.account_id == created["id"])))
    assert {s.scope_id for s in shares} == {list_a["id"], list_b["id"]}


def test_an_agent_left_in_two_projects_shows_neither_its_chat(client, alex, db, two_projects):
    from slate.models import Share, Source
    from slate.service.core import Actor, apply_change

    bot, b = two_projects["bot"], two_projects["b"]
    key = f"agent:{bot['id']}"
    guest_b, gbh = _acct(client, alex, "guest-b", "person", "guest")
    _share(client, alex, guest_b["id"], b["id"])
    # Two shares made before the one-project rule existed.
    with apply_change(db, Actor(bot["id"], Source.system)) as cx:
        cx.create(
            Share(
                account_id=bot["id"],
                scope_kind="section",
                scope_id=b["id"],
                level="edit",
                created_by=bot["id"],
            ),
            "share.granted",
        )
    _post(client, alex, key, "@other-agent for B: keep the budget quiet")
    for h in (two_projects["guest_a"], gbh):
        r = client.get(f"{API}/channels/{key}/messages", headers=h)
        assert r.status_code in (403, 404), r.text
        keys = {c["key"] for c in client.get(f"{API}/channels", headers=h).json()}
        assert key not in keys
    assert any("keep the budget quiet" in b for b in _bodies(client, alex, key))


def test_a_project_agents_chat_is_for_those_who_see_the_project(client, alex, two_projects):
    bot, a = two_projects["bot"], two_projects["a"]
    key = f"agent:{bot['id']}"
    _post(client, alex, key, "@other-agent the A launch date is Friday")
    outsider, oh = _acct(client, alex, "outsider", "person", "member")
    insider, ih = _acct(client, alex, "insider", "person", "member")
    _share(client, alex, insider["id"], a["id"])
    assert client.get(f"{API}/channels/{key}/messages", headers=oh).status_code in (403, 404)
    assert key not in {c["key"] for c in client.get(f"{API}/channels", headers=oh).json()}
    assert "@other-agent the A launch date is Friday" in _bodies(client, ih, key)
    assert "@other-agent the A launch date is Friday" in _bodies(
        client, two_projects["guest_a"], key
    )
    assert "@other-agent the A launch date is Friday" in _bodies(client, two_projects["bot_h"], key)
    # A workspace agent's chat stays a workspace conversation: every member reads it.
    ws, wh = _acct(client, alex, "my-agent", "agent", "member")
    _post(client, alex, f"agent:{ws['id']}", "Hello agent")
    assert _bodies(client, oh, f"agent:{ws['id']}") == ["Hello agent"]


def test_an_agent_shared_into_two_projects_cannot_become_a_guest(client, alex, db):
    a, b = _section(client, alex, "Project A"), _section(client, alex, "Project B")
    bot, _ = _acct(client, alex, "my-agent", "agent", "member")
    _share(client, alex, bot["id"], a["id"])
    lst = client.post(f"{API}/lists", json={"section_id": b["id"], "name": "B work"}, headers=alex)
    r = client.put(
        f"{API}/shares",
        json={"account_id": bot["id"], "scope_kind": "list", "scope_id": lst.json()["id"]}
        | {"level": "view"},
        headers=alex,
    )
    assert r.status_code == 200, r.text
    r = client.put(f"{API}/accounts/{bot['id']}/role", json={"role": "guest"}, headers=alex)
    assert r.status_code == 422, r.text
    assert "one project" in r.text and "Project A" in r.text and "Project B" in r.text
    [me] = [
        m
        for m in client.get(f"{API}/members", headers=alex).json()
        if m["account"]["id"] == bot["id"]
    ]
    assert me["role"] == "member"
    # With its shares in one project left, it becomes that project's agent.
    [share] = [
        s
        for s in client.get(f"{API}/shares", params={"account_id": bot["id"]}, headers=alex).json()
        if s["scope_kind"] == "list"
    ]
    assert client.delete(f"{API}/shares/{share['id']}", headers=alex).status_code == 204
    r = client.put(f"{API}/accounts/{bot['id']}/role", json={"role": "guest"}, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "guest"


def test_a_person_in_two_projects_can_still_become_a_guest(client, alex):
    a, b = _section(client, alex, "Project A"), _section(client, alex, "Project B")
    person, _ = _acct(client, alex, "guest-a", "person", "member")
    _share(client, alex, person["id"], a["id"])
    _share(client, alex, person["id"], b["id"])
    r = client.put(f"{API}/accounts/{person['id']}/role", json={"role": "guest"}, headers=alex)
    assert r.status_code == 200, r.text
