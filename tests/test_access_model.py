"""Who counts as an admin, and what members can see (service/access.py).

One rule answers "is this caller an admin": an owner or admin account, through a token that
carries the `admin` scope and is not limited to some lists. It holds whether or not anything
in the workspace is private, and for every door (REST, MCP, the live gate).
"""

from __future__ import annotations

import base64

import test_permissions
from measure import steps
from test_permissions import share  # noqa: F401

world = test_permissions.world

API = "/api/v1"


def _me(client, h) -> str:
    return client.get(f"{API}/me", headers=h).json()["account"]["id"]


def _token(client, alex, account_id, scopes=("admin",), limit=None) -> dict[str, str]:
    body = {"scopes": list(scopes)}
    if limit:
        body["limit"] = limit
    r = client.post(f"{API}/accounts/{account_id}/tokens", json=body, headers=alex)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# --- One admin rule ---------------------------------------------------------------------------


def test_member_cannot_rename_merge_or_delete_tags_when_nothing_is_private(client, alex, world):
    _, mh = world["account"]("member2", "member")
    _, bot = world["account"]("bot", "member", kind="agent")
    for name in ("alpha", "beta"):
        assert client.post(f"{API}/tags", json={"name": name}, headers=alex).status_code == 201
    for h in (mh, bot):
        r = client.patch(f"{API}/tags/alpha", json={"name": "renamed"}, headers=h)
        assert r.status_code == 403, r.text
        r = client.post(f"{API}/tags/alpha/merge", json={"into": "beta"}, headers=h)
        assert r.status_code == 403, r.text
        assert client.delete(f"{API}/tags/alpha", headers=h).status_code == 403
    # Nothing private changes nothing: the same refusal once a section is private.
    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    assert client.delete(f"{API}/tags/alpha", headers=mh).status_code == 403
    assert client.delete(f"{API}/tags/alpha", headers=alex).status_code == 204


def test_admin_needs_an_unlimited_admin_token_for_admin_only_writes(client, alex, world):
    me = _me(client, alex)
    assert client.post(f"{API}/tags", json={"name": "alpha"}, headers=alex).status_code == 201
    limited = _token(client, alex, me, limit={"list_ids": [world["todo"]["id"]]})
    write_only = _token(client, alex, me, scopes=("write",))
    for h in (limited, write_only):
        r = client.patch(f"{API}/tags/alpha", json={"color": "#ff0000"}, headers=h)
        assert r.status_code == 403, r.text
        assert client.get(f"{API}/me", headers=h).json()["access"]["manage"] is False
    assert client.get(f"{API}/me", headers=alex).json()["access"]["manage"] is True


def test_list_limited_admin_token_is_not_an_admin_for_card_comments(client, alex, world):
    member, mh = world["account"]("member2", "member")
    me = _me(client, alex)
    limited = _token(client, alex, me, limit={"list_ids": [world["todo"]["id"]]})
    item = world["milk"]["id"]
    r = client.post(
        f"{API}/items/{item}/comments", json={"body_md": "mine", "assignee": "alex"}, headers=mh
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert (
        client.patch(f"{API}/comments/{cid}", json={"assignee": None}, headers=limited).status_code
        == 403
    )
    assert client.delete(f"{API}/comments/{cid}", headers=limited).status_code == 403
    # Through the unlimited admin token the same account may.
    assert (
        client.patch(f"{API}/comments/{cid}", json={"assignee": None}, headers=alex).status_code
        == 200
    )
    assert client.delete(f"{API}/comments/{cid}", headers=alex).status_code == 204


def test_list_limited_admin_token_is_not_an_admin_for_doc_threads(client, alex, world):
    _, mh = world["account"]("member2", "member")
    me = _me(client, alex)
    limited = _token(client, alex, me, limit={"list_ids": [world["todo"]["id"]]})
    page = client.post(
        f"{API}/docs",
        json={"title": "p", "body_md": "the price is 10\n", "list_id": world["todo"]["id"]},
        headers=alex,
    ).json()
    c = client.post(
        f"{API}/docs/{page['id']}/comments",
        json={"body_md": "check", "anchor": {"quote": "price"}},
        headers=mh,
    ).json()
    url = f"{API}/doc-comments/{c['id']}/assign"
    r = client.post(url, json={"assignee": "alex"}, headers=limited)
    assert r.status_code == 403, r.text
    r = client.post(url, json={"assignee": "alex"}, headers=alex)
    assert r.status_code == 200, r.text


# --- Personal events --------------------------------------------------------------------------

# Push keys are only length-checked: an uncompressed point (65 bytes) and 16 bytes.
P256 = base64.urlsafe_b64encode(b"\x04" + b"k" * 64).rstrip(b"=").decode()
PUSH_AUTH = base64.urlsafe_b64encode(b"a" * 16).rstrip(b"=").decode()
PERSONAL = ("account.prefs_changed", "push.", "token.", "favorite.", "inbox.")


def _personal_history(client, alex, world) -> None:
    """alex changes prefs, adds a device and a favorite, and reads the inbox."""
    me = _me(client, alex)
    r = client.patch(f"{API}/me/prefs", json={"email_to": "alex@example.com"}, headers=alex)
    assert r.status_code == 200, r.text
    r = client.post(
        f"{API}/push/subscriptions",
        json={
            "endpoint": "https://push.example.com/send/abc",
            "keys": {"p256dh": P256, "auth": PUSH_AUTH},
            "label": "Alex phone",
        },
        headers=alex,
    )
    assert r.status_code in (200, 201), r.text
    fav = client.post(
        f"{API}/favorites", json={"kind": "list", "target_id": world["todo"]["id"]}, headers=alex
    )
    assert fav.status_code in (200, 201), fav.text
    assert client.delete(f"{API}/favorites/{fav.json()['id']}", headers=alex).status_code == 204
    tok = client.post(f"{API}/accounts/{me}/tokens", json={"scopes": ["read"]}, headers=alex)
    assert client.delete(f"{API}/tokens/{tok.json()['id']}", headers=alex).status_code == 204
    r = client.post(f"{API}/inbox/read", json={"all": True}, headers=alex)
    assert r.status_code == 200, r.text


def _about(e: dict, account_id: str) -> bool:
    snaps = [s for s in (e.get("before"), e.get("after")) if isinstance(s, dict)]
    return e["subject_id"] == account_id or any(s.get("account_id") == account_id for s in snaps)


def _personal(events: list[dict], who: str, viewer: str | None = None) -> list[str]:
    """Personal event types `who` caused, leaving out those about `viewer` itself."""
    return sorted(
        {
            e["type"]
            for e in events
            if e["type"].startswith(PERSONAL)
            and (e.get("actor_id") or (e.get("actor") or {}).get("id")) == who
            and not (viewer and _about(e, viewer))
        }
    )


def _gate_passes(db, account_id: str, who: str) -> list[str]:
    from sqlalchemy import select

    from slate.models import Event
    from slate.service import access
    from slate.service.core import event_payload

    gate = access.EventGate(account_id)
    gate.load(db)
    evs = [event_payload(e) for e in db.scalars(select(Event).order_by(Event.id))]
    return sorted(
        {
            e["type"]
            for e in evs
            if e["type"].startswith(PERSONAL)
            and e["actor_id"] == who
            and not (account_id != who and _about(e, account_id))
            and gate.allows(db, e)
        }
    )


def test_member_never_reads_another_accounts_personal_events(client, alex, world, db):
    me = _me(client, alex)
    _personal_history(client, alex, world)
    member, mh = world["account"]("member2", "member", scopes=("read",))
    # Nothing is private: the member's access is unrestricted, and still none of it shows.
    for path in ("/events", "/audit"):
        r = client.get(f"{API}{path}", params={"limit": 500}, headers=mh)
        assert r.status_code == 200, r.text
        rows = r.json().get("events") or r.json().get("entries")
        assert _personal(rows, me, member["id"]) == [], path
    assert _gate_passes(db, member["id"], me) == []
    # The account itself and an admin see them.
    own = client.get(f"{API}/events", params={"limit": 500}, headers=alex).json()["events"]
    assert {"account.prefs_changed", "push.subscribed"} <= set(_personal(own, me))
    assert "push.subscribed" in _gate_passes(db, me, me)
    # Once something is private the member is restricted: the same rule, the same answer.
    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    rows = client.get(f"{API}/events", params={"limit": 500}, headers=mh).json()["events"]
    assert _personal(rows, me, member["id"]) == []
    db.expire_all()
    assert _gate_passes(db, member["id"], me) == []


def test_member_sees_its_own_personal_events(client, alex, world):
    member, mh = world["account"]("member2", "member")
    r = client.patch(f"{API}/me/prefs", json={"email_to": "member@example.com"}, headers=mh)
    assert r.status_code == 200, r.text
    rows = client.get(f"{API}/events", params={"limit": 500}, headers=mh).json()["events"]
    assert "account.prefs_changed" in _personal(rows, member["id"])


def test_restricted_member_replay_matches_the_live_gate_for_tags_and_accounts(
    client, alex, world, db
):
    from slate.service import access
    from slate.service.core import event_payload

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    member, mh = world["account"]("member2", "member")
    assert client.post(f"{API}/tags", json={"name": "fresh"}, headers=alex).status_code == 201
    world["account"]("newcomer", "member")
    rows = client.get(f"{API}/events", params={"limit": 500}, headers=mh).json()["events"]
    replay = {e["id"] for e in rows if e["type"].startswith(("tag.", "account."))}

    from sqlalchemy import select

    from slate.models import Event

    gate = access.EventGate(member["id"])
    gate.load(db)
    live = {
        e["id"]
        for e in map(event_payload, db.scalars(select(Event).order_by(Event.id)))
        if e["type"].startswith(("tag.", "account.")) and gate.allows(db, e)
    }
    assert replay == live
    assert any(e["type"] == "tag.created" for e in rows)
    assert sum(e["type"] == "account.created" for e in rows) >= 3


# --- Accounts ---------------------------------------------------------------------------------


def test_the_system_handle_is_reserved_and_takes_no_token(client, alex, db):
    from slate.service.due import system_actor

    r = client.post(
        f"{API}/accounts",
        json={"handle": "slate", "display_name": "Fake", "kind": "agent"},
        headers=alex,
    )
    assert r.status_code == 422, r.text
    system = system_actor(db).account_id
    db.commit()
    r = client.post(f"{API}/accounts/{system}/tokens", json={"scopes": ["write"]}, headers=alex)
    assert r.status_code == 422, r.text


def test_bootstrap_refuses_the_system_handle(client):
    r = client.post(f"{API}/bootstrap", json={"handle": "slate", "display_name": "Slate person"})
    assert r.status_code == 422, r.text


def test_bootstrap_still_works_after_slate_recorded_something(client, db):
    from slate.service.due import system_actor

    system_actor(db)  # a scheduler alarm before anyone has bootstrapped
    db.commit()
    r = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    assert r.status_code == 201, r.text
    again = client.post(f"{API}/bootstrap", json={"handle": "alex2", "display_name": "Alex 2"})
    assert again.status_code == 410


def test_an_admin_cannot_act_as_disable_or_rename_another_admin_or_the_owner(client, alex, world):
    owner = _me(client, alex)
    admin, ah = world["account"]("admin2", "admin", scopes=("admin",))
    other, oh = world["account"]("admin3", "admin", scopes=("admin",))
    member, _ = world["account"]("member2", "member")
    tok = client.post(
        f"{API}/accounts/{other['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    )
    for path, body in (
        (f"/accounts/{other['id']}/tokens", {"scopes": ["write"]}),
        (f"/accounts/{owner}/tokens", {"scopes": ["write"]}),
    ):
        assert client.post(f"{API}{path}", json=body, headers=ah).status_code == 403, path
    for target in (other["id"], owner):
        for body in ({"disabled": True}, {"display_name": "Renamed"}):
            r = client.patch(f"{API}/accounts/{target}", json=body, headers=ah)
            assert r.status_code == 403, (target, body, r.text)
    assert client.delete(f"{API}/tokens/{tok.json()['id']}", headers=ah).status_code == 403
    # An admin still manages members, and itself; the owner manages admins.
    assert (
        client.patch(
            f"{API}/accounts/{member['id']}", json={"display_name": "M"}, headers=ah
        ).status_code
        == 200
    )
    # Not a token for a member person: that would act as them (the owner hands those out).
    assert (
        client.post(
            f"{API}/accounts/{member['id']}/tokens", json={"scopes": ["write"]}, headers=ah
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"{API}/accounts/{admin['id']}", json={"display_name": "Me"}, headers=ah
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"{API}/accounts/{other['id']}", json={"disabled": True}, headers=alex
        ).status_code
        == 200
    )


# --- Deny-list, automations, doc threads ------------------------------------------------------


def test_default_agent_rules_stop_an_agent_deleting_an_attachment_for_good(client, alex, world):
    _, bot = world["account"]("bot", "member", kind="agent")
    item = world["milk"]["id"]
    r = client.post(
        f"{API}/items/{item}/attachments",
        params={"filename": "notes.txt"},
        content=b"keep me",
        headers={**alex, "Content-Type": "text/plain"},
    )
    assert r.status_code == 201, r.text
    att = r.json()["id"]
    r = client.delete(f"{API}/attachments/{att}", headers=bot)
    assert r.status_code == 403, r.text
    assert client.delete(f"{API}/attachments/{att}", headers=alex).status_code == 204
    # Its own upload it may take back.
    r = client.post(
        f"{API}/items/{item}/attachments",
        params={"filename": "draft.txt"},
        content=b"mine",
        headers={**bot, "Content-Type": "text/plain"},
    )
    assert r.status_code == 201, r.text
    assert client.delete(f"{API}/attachments/{r.json()['id']}", headers=bot).status_code == 204


def test_an_automation_cannot_move_tasks_into_a_list_its_author_cannot_edit(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "edit")
    share(client, alex, guest["id"], "list", world["clients"]["id"], "view")
    rule = {
        "name": "push along",
        "list_id": world["todo"]["id"],
        "trigger": {"type": "task_created"},
        "actions": [{"type": "move_list", "list_id": world["clients"]["id"]}],
    }
    r = client.post(f"{API}/automations", json=rule, headers=gh)
    assert r.status_code == 403, r.text
    ok = {**rule, "actions": [{"type": "set_priority", "priority": "high"}]}
    r = client.post(f"{API}/automations", json=ok, headers=gh)
    assert r.status_code == 201, r.text
    r = client.patch(
        f"{API}/automations/{r.json()['id']}", json={"actions": rule["actions"]}, headers=gh
    )
    assert r.status_code == 403, r.text
    # Into a list it may edit, the same rule is fine.
    share(client, alex, guest["id"], "list", world["clients"]["id"], "edit")
    assert client.post(f"{API}/automations", json=rule, headers=gh).status_code == 201


def _ask_on_page(client, alex, world, assignee="alex"):
    page = world["post"](
        "/docs", {"title": "p", "body_md": "the price is 10\n", "list_id": world["todo"]["id"]}
    )
    return world["post"](
        f"/docs/{page['id']}/comments",
        {"body_md": "check this", "anchor": {"quote": "price"}, "assignee": assignee},
    )


def test_comment_level_caller_cannot_resolve_or_reopen_someone_elses_thread(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "comment")
    c = _ask_on_page(client, alex, world)
    assert client.post(f"{API}/doc-comments/{c['id']}/resolve", headers=gh).status_code == 403
    assert client.post(f"{API}/doc-comments/{c['id']}/resolve", headers=alex).status_code == 200
    assert client.post(f"{API}/doc-comments/{c['id']}/reopen", headers=gh).status_code == 403
    # Edit on the doc is enough, and so is being the Ask's assignee.
    share(client, alex, guest["id"], "list", world["todo"]["id"], "edit")
    assert client.post(f"{API}/doc-comments/{c['id']}/reopen", headers=gh).status_code == 200
    share(client, alex, guest["id"], "list", world["todo"]["id"], "comment")
    asked = _ask_on_page(client, alex, world, assignee="guest")
    assert client.post(f"{API}/doc-comments/{asked['id']}/resolve", headers=gh).status_code == 200


# --- Saved views ------------------------------------------------------------------------------

SEED = "vwthisweek01"


def _view(client, h, scope="everything", **extra) -> dict:
    kind, _, ref = scope.partition(":")
    body = {"name": "Mine", "scope_kind": kind, "config": {}, **extra}
    if ref:
        body["scope_id"] = ref
    r = client.post(f"{API}/views", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_only_an_admin_changes_the_built_in_landing_views(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "edit")
    _, mh = world["account"]("member2", "member")
    for h in (gh, mh):
        assert client.get(f"{API}/views/{SEED}", headers=h).status_code == 200
        r = client.patch(f"{API}/views/{SEED}", json={"name": "renamed"}, headers=h)
        assert r.status_code == 403, r.text
        assert client.post(f"{API}/views/{SEED}/archive", headers=h).status_code == 403
    assert (
        client.patch(f"{API}/views/{SEED}", json={"name": "Week"}, headers=alex).status_code == 200
    )


def test_a_saved_view_is_changed_only_by_its_owner_or_an_admin(client, alex, world):
    member, mh = world["account"]("member2", "member")
    _, oh = world["account"]("member3", "member")
    guest, gh = world["account"]("guest", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "edit")
    alexs = _view(client, alex, f"list:{world['todo']['id']}")
    theirs = _view(client, mh)
    for h, view in ((mh, alexs), (gh, alexs), (oh, theirs)):
        r = client.patch(f"{API}/views/{view['id']}", json={"name": "taken"}, headers=h)
        assert r.status_code == 403, r.text
        assert client.post(f"{API}/views/{view['id']}/archive", headers=h).status_code == 403
    assert (
        client.patch(
            f"{API}/views/{theirs['id']}", json={"name": "still mine"}, headers=mh
        ).status_code
        == 200
    )
    # An admin tidies anyone's.
    assert client.post(f"{API}/views/{theirs['id']}/archive", headers=alex).status_code == 200
    assert client.post(f"{API}/views/{theirs['id']}/unarchive", headers=mh).status_code == 200


def test_a_view_that_is_not_shared_is_its_owners_alone(client, alex, world):
    member, mh = world["account"]("member2", "member")
    private = _view(client, mh, name="Just me", shared=False)
    public = _view(client, mh, name="Everyone")
    for h in (alex, world["account"]("member3", "member")[1]):
        ids = [v["id"] for v in client.get(f"{API}/views", headers=h).json()]
        assert public["id"] in ids and private["id"] not in ids
        assert client.get(f"{API}/views/{private['id']}", headers=h).status_code == 404
        events = client.get(f"{API}/events", params={"limit": 500}, headers=h).json()["events"]
        assert not any(e["subject_id"] == private["id"] for e in events)
    ids = [v["id"] for v in client.get(f"{API}/views", headers=mh).json()]
    assert private["id"] in ids
    r = client.patch(f"{API}/views/{private['id']}", json={"shared": True}, headers=mh)
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/views/{private['id']}", headers=alex).status_code == 200


# --- Unauthenticated doors --------------------------------------------------------------------

BROWSER = {"X-Slate-Client": "browser"}


def test_bad_attempts_from_many_addresses_do_not_lock_out_a_real_visitor(client, monkeypatch):
    from slate.api import collaboration, connections

    monkeypatch.setattr(collaboration, "attempts", collaboration.Attempts())
    monkeypatch.setattr(connections, "exchange_attempts", collaboration.Attempts())
    for limiter in (collaboration.attempts, connections.exchange_attempts):
        for address in range(30):  # 300 bad attempts, ten from each of 30 addresses
            for _ in range(10):
                limiter.take(f"198.51.100.{address}")
    r = client.post(f"{API}/invitations/accept", json={"secret": "bad"}, headers=BROWSER)
    assert r.status_code == 410, r.text
    r = client.post(f"{API}/exchange", json={"code": "bad"})
    assert r.status_code != 429, r.text


# --- One token check for every door -----------------------------------------------------------


async def test_an_mcp_call_resolves_its_token_with_one_write_at_most(alex, monkeypatch, db):
    from datetime import timedelta

    from slate.models import Token, utcnow
    from slate.service import accounts
    from test_mcp import call, http_mcp, ok

    token_id = alex["Authorization"].split("_")[1]
    db.get(Token, token_id).last_used_at = utcnow() - timedelta(hours=1)
    db.commit()
    touched: list[str] = []
    real = accounts.touch_token
    monkeypatch.setattr(accounts, "touch_token", lambda s, tid: (touched.append(tid), real(s, tid)))
    async with http_mcp(alex) as client:
        ok(await call(client, "slate_section", "list"))
    assert touched == [token_id]


def test_a_cookie_only_works_with_a_browser_session_on_every_door(client, alex):
    plain = alex["Authorization"].split(" ")[1]
    client.cookies.set("slate_session", plain)
    assert client.get(f"{API}/me").status_code == 401
    with client.stream("GET", f"{API}/events/stream") as r:
        assert r.status_code == 401


# --- Who can see a place ----------------------------------------------------------------------


def _queries(client, h, path) -> int:
    from sqlalchemy import event

    from slate.db import engine

    seen = []

    def count(*_args):
        seen.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert client.get(f"{API}{path}", headers=h).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return len(seen)


def test_the_project_page_costs_the_same_whatever_the_roster(client, alex, world):
    project = world["work"]["id"]
    client.patch(f"{API}/sections/{project}", json={"private": True}, headers=alex)
    path = f"/sections/{project}/project"
    _queries(client, alex, path)  # warm
    few = _queries(client, alex, path)
    for n in range(12):
        acct, _ = world["account"](f"member{n}", "member" if n % 2 else "guest")
        if n % 3 == 0:
            share(client, alex, acct["id"], "section", project, "comment")
    many = _queries(client, alex, path)
    assert many == few, (few, many)


def test_who_can_see_agrees_with_each_accounts_own_access(client, alex, world, db):
    from slate.models import Account
    from slate.service import access

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    hidden = world["post"](
        "/lists", {"section_id": world["personal"]["id"], "name": "Hidden", "private": True}
    )
    accounts_made = [
        world["account"](f"p{n}", role)[0]
        for n, role in enumerate(("member", "guest", "admin", "member", "guest"))
    ]
    share(client, alex, accounts_made[1]["id"], "list", hidden["id"], "view")
    share(client, alex, accounts_made[3]["id"], "section", world["work"]["id"], "comment")
    share(client, alex, accounts_made[4]["id"], "list", world["clients"]["id"], "edit")
    db.expire_all()
    places = [("section", world["personal"]["id"]), ("section", world["work"]["id"])]
    places += [("list", x["id"]) for x in (world["todo"], world["clients"], hidden)]
    for kind, ref in places:
        got = access.levels_on(db, kind, ref)
        for account in db.query(Account).filter(Account.disabled_at.is_(None)):
            found = access.compute(db, account)
            want = found.list_level(ref) if kind == "list" else found.section_level(ref)
            assert got.get(account.id, 0) == want, (kind, ref, account.handle)


# --- Cached read_criteria by referenced tables ------------------------------------------------


def test_read_criteria_skips_unrelated_tables_and_caches_per_table(
    client, alex, world, db, monkeypatch
):
    from sqlalchemy import event, select

    from slate.models import Account, Doc, Item, Tag
    from slate.service import access

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    guest, _ = world["account"]("guest_cache", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "view")
    assert client.post(f"{API}/tags", json={"name": "alpha"}, headers=alex).status_code == 201

    guest_acc = access.compute(db, db.get(Account, guest["id"]))
    access.attach(db, guest_acc)

    visible_docs_calls = 0
    real_visible_docs = access._visible_docs

    def spy_visible_docs(*args, **kwargs):
        nonlocal visible_docs_calls
        visible_docs_calls += 1
        return real_visible_docs(*args, **kwargs)

    monkeypatch.setattr(access, "_visible_docs", spy_visible_docs)

    seen_opts: list[tuple] = []

    def record_opts(state):
        if state.is_select:
            seen_opts.append(getattr(state.statement, "_with_options", ()))

    event.listen(db, "do_orm_execute", record_opts)
    try:
        tags = db.scalars(select(Tag)).all()
        assert [t.name for t in tags] == ["alpha"]
        assert seen_opts[-1] == ()
        assert visible_docs_calls == 0

        items1 = db.scalars(select(Item)).all()
        opts1 = seen_opts[-1]
        items2 = db.scalars(select(Item)).all()
        opts2 = seen_opts[-1]
        assert [i.id for i in items1] == [world["milk"]["id"]]
        assert [i.id for i in items2] == [world["milk"]["id"]]
        assert len(opts1) == 1
        assert opts1[0] is opts2[0]
        assert visible_docs_calls == 0

        db.scalars(select(Doc)).all()
        db.scalars(select(Doc)).all()
        assert visible_docs_calls == 1
    finally:
        event.remove(db, "do_orm_execute", record_opts)


def test_read_criteria_filters_joins_subqueries_ctes_aliases_and_get(client, alex, world, db):
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from slate.models import Account, Item, ItemTag, Tag
    from slate.service import access

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    guest, _ = world["account"]("guest_shapes", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "view")

    t_vis = client.post(f"{API}/tags", json={"name": "vis-tag"}, headers=alex).json()
    t_hid = client.post(f"{API}/tags", json={"name": "hid-tag"}, headers=alex).json()
    assert (
        client.patch(
            f"{API}/items/{world['milk']['id']}", json={"tags": ["vis-tag"]}, headers=alex
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"{API}/items/{world['renewal']['id']}", json={"tags": ["hid-tag"]}, headers=alex
        ).status_code
        == 200
    )

    guest_acc = access.compute(db, db.get(Account, guest["id"]))
    access.attach(db, guest_acc)

    item_alias = aliased(Item)
    assert [i.id for i in db.scalars(select(item_alias)).all()] == [world["milk"]["id"]]

    joined = db.scalars(select(Tag).join(ItemTag, Tag.id == ItemTag.tag_id)).all()
    assert [t.name for t in joined] == ["vis-tag"]

    subq = db.scalars(select(Tag).where(Tag.id.in_(select(ItemTag.tag_id)))).all()
    assert [t.name for t in subq] == ["vis-tag"]

    cte = select(ItemTag.item_id).cte("tagged_items")
    cte_items = db.scalars(select(Item).where(Item.id.in_(select(cte.c.item_id)))).all()
    assert [i.id for i in cte_items] == [world["milk"]["id"]]

    db.expire_all()
    assert db.get(Item, world["milk"]["id"]) is not None
    assert db.get(Item, world["renewal"]["id"]) is None
    assert db.get(Tag, t_vis["id"]) is not None
    assert db.get(Tag, t_hid["id"]) is not None


def test_read_criteria_respects_unrestricted_reading_as_pop_and_slate_unfiltered(
    client, alex, world, db
):
    from sqlalchemy import select

    from slate.models import Account, Item, View
    from slate.service import access

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    guest1, _ = world["account"]("guest_ctx1", "guest")
    guest2, _ = world["account"]("guest_ctx2", "guest")
    share(client, alex, guest1["id"], "list", world["todo"]["id"], "view")
    share(client, alex, guest2["id"], "list", world["clients"]["id"], "view")

    private_view = _view(client, alex, name="Alex private", shared=False)

    acc1 = access.compute(db, db.get(Account, guest1["id"]))
    guest2_row = db.get(Account, guest2["id"])
    access.attach(db, acc1)

    both_ids = {world["milk"]["id"], world["renewal"]["id"]}
    assert {i.id for i in db.scalars(select(Item)).all()} == {world["milk"]["id"]}

    with access.unrestricted(db):
        assert {i.id for i in db.scalars(select(Item)).all()} == both_ids
    assert {i.id for i in db.scalars(select(Item)).all()} == {world["milk"]["id"]}

    with access.reading_as(db, guest2_row):
        assert {i.id for i in db.scalars(select(Item)).all()} == {world["renewal"]["id"]}
    assert {i.id for i in db.scalars(select(Item)).all()} == {world["milk"]["id"]}

    # Direct session.info.pop(ACCESS_KEY, None) (service/reminders.py) takes effect immediately.
    db.info.pop(access.ACCESS_KEY, None)
    assert {i.id for i in db.scalars(select(Item)).all()} == both_ids

    # slate_unfiltered bypasses restricted criteria while keeping bound view/event criteria.
    access.attach(db, acc1)
    unfiltered_items = db.scalars(select(Item).execution_options(slate_unfiltered=True)).all()
    assert {i.id for i in unfiltered_items} == both_ids
    unfiltered_views = db.scalars(select(View).execution_options(slate_unfiltered=True)).all()
    assert private_view["id"] not in {v.id for v in unfiltered_views}


def test_read_criteria_fallback_with_loader_options_and_compiled_cache_reuse(
    client, alex, world, db
):
    from sqlalchemy import event, select
    from sqlalchemy.orm import undefer

    from slate.models import Account, Doc, Item
    from slate.service import access

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    guest1, _ = world["account"]("guest_cc1", "guest")
    guest2, _ = world["account"]("guest_cc2", "guest")
    share(client, alex, guest1["id"], "list", world["todo"]["id"], "view")
    share(client, alex, guest2["id"], "list", world["clients"]["id"], "view")

    doc_vis = client.post(
        f"{API}/docs",
        json={"title": "Visible", "body_md": "ok\n", "list_id": world["todo"]["id"]},
        headers=alex,
    ).json()
    doc_hid = client.post(
        f"{API}/docs",
        json={"title": "Hidden", "body_md": "secret\n", "list_id": world["clients"]["id"]},
        headers=alex,
    ).json()

    acc1 = access.compute(db, db.get(Account, guest1["id"]))
    acc2 = access.compute(db, db.get(Account, guest2["id"]))

    # Loader options trigger fallback to all cached criteria.
    seen_counts: list[int] = []

    def count_opts(state):
        if state.is_select:
            seen_counts.append(len(getattr(state.statement, "_with_options", ())))

    access.attach(db, acc1)
    event.listen(db, "do_orm_execute", count_opts)
    try:
        docs = db.scalars(select(Doc).options(undefer(Doc.body_md))).all()
        assert [d.id for d in docs] == [doc_vis["id"]]
        assert doc_hid["id"] not in {d.id for d in docs}
        # 1 undefer + 3 bound (non-admin) + all restricted (including guest) criteria.
        assert seen_counts[-1] > 10
    finally:
        event.remove(db, "do_orm_execute", count_opts)

    # SQLAlchemy compiled statement cache stays shared across different restricted callers.
    compiled_cache = db.get_bind()._compiled_cache
    access.attach(db, acc1)
    assert [i.id for i in db.scalars(select(Item)).all()] == [world["milk"]["id"]]
    before = len(compiled_cache)

    access.attach(db, acc2)
    assert [i.id for i in db.scalars(select(Item)).all()] == [world["renewal"]["id"]]
    assert len(compiled_cache) == before


# --- Links across a private border ------------------------------------------------------------


def _read_as(db, headers) -> None:
    """Read through `db` as the caller of `headers`."""
    from slate.service import access, accounts

    db.info.pop(access.ACCESS_KEY, None)
    who = accounts.authenticate(db, headers["Authorization"].removeprefix("Bearer "))
    access.bind(db, who.account, who.token_id)


def test_a_link_is_seen_only_by_who_sees_both_its_tasks(client, alex, world, db):
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from slate.models import Item, ItemLink
    from slate.service import links

    post, account = world["post"], world["account"]
    todo, clients = world["todo"]["id"], world["clients"]["id"]
    milk, renewal = world["milk"]["id"], world["renewal"]["id"]
    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    bread = post("/items", {"list_id": todo, "title": "Bake bread"})["id"]
    invoice = post("/items", {"list_id": clients, "title": "Send invoice"})["id"]
    shared, private = (milk, bread), (renewal, invoice)
    into_private, out_of_private = (milk, renewal), (invoice, bread)
    everything = {shared, private, into_private, out_of_private}
    for source, target in everything:
        post(f"/items/{source}/links", {"kind": "blocks", "item_id": target})

    guest, guest_h = account("guest", "guest")
    share(client, alex, guest["id"], "section", world["personal"]["id"], "edit")
    private_guest, private_guest_h = account("private-guest", "guest")
    share(client, alex, private_guest["id"], "list", clients, "view")
    insider, insider_h = account("insider", "member")
    share(client, alex, insider["id"], "section", world["work"]["id"], "view")
    limit = {"list_ids": [todo]}
    callers = {
        "owner": (alex, everything),
        "owner, list-limited token": (
            _token(client, alex, _me(client, alex), limit=limit),
            {shared},
        ),
        "member": (account("member", "member")[1], {shared}),
        "member of the private section": (insider_h, everything),
        "agent": (account("my-agent", "member", kind="agent")[1], {shared}),
        "agent, list-limited token": (
            account("other-agent", "member", kind="agent", limit=limit)[1],
            {shared},
        ),
        "guest of the open section": (guest_h, {shared}),
        "guest of the private list": (private_guest_h, {private}),
        "guest of nothing": (account("stranger", "guest")[1], set()),
    }
    cards = [milk, bread, renewal, invoice]
    for name, (h, seen) in callers.items():
        _read_as(db, h)
        for link in (ItemLink, aliased(ItemLink)):
            rows = db.execute(select(link.from_item_id, link.to_item_id)).all()
            assert sorted(map(tuple, rows)) == sorted(seen), name
        found = links.links_of(db, cards)
        assert {(a, b) for a in cards for b in found[a]["blocking"]} == seen, name
        assert {(a, b) for b in cards for a in found[b]["blocked_by"]} == seen, name
        blocked = db.scalars(select(Item.id).where(Item.id.in_(links.blocked_item_ids())))
        assert set(blocked) == {b for _, b in seen}, name
        for card in cards:
            r = client.get(f"{API}/items/{card}/links", headers=h)
            if r.status_code == 404:
                assert all(card not in link for link in seen), name
                continue
            assert r.status_code == 200, r.text
            assert set(r.json()["blocking"]) == {b for a, b in seen if a == card}, name
            assert set(r.json()["blocked_by"]) == {a for a, b in seen if b == card}, name


def _more_tasks(lst: dict, account_id: str, tag_id: str) -> None:
    """300 more tasks in `lst`, each with a comment and a tag."""
    from sqlalchemy import insert

    from conftest import raw_write
    from slate.models import Comment, Item, ItemTag, utcnow

    now = utcnow()
    ids = [f"chore{n:07d}" for n in range(300)]
    chore = {
        "list_id": lst["id"],
        "kind": "task",
        "title": "Chore",
        "body_md": "",
        "status_id": lst["default_status_id"],
        "position": 1,
        "created_by": account_id,
        "created_at": now,
        "updated_at": now,
    }
    comment = {"author_id": account_id, "body_md": "Noted", "created_at": now}
    raw_write(insert(Item).values([{**chore, "id": i} for i in ids]))
    raw_write(insert(Comment).values([{**comment, "id": i, "item_id": i} for i in ids]))
    raw_write(insert(ItemTag).values([{"item_id": i, "tag_id": tag_id} for i in ids]))


def test_reading_a_card_does_not_cost_more_as_the_board_grows(client, alex, world, db):
    """What a restricted caller pays to read a card's links, comments, tags and assignees follows
    those rows, not the tasks it can see: never a list of every visible task, let alone one
    against every other."""
    from sqlalchemy import select

    from slate.models import Comment, Item, ItemAssignee, ItemTag
    from slate.service import links

    post = world["post"]
    todo, milk = world["todo"], world["milk"]["id"]
    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    agent, h = world["account"]("my-agent", "member", kind="agent")
    tag = post("/tags", {"name": "shop"})
    bread = post("/items", {"list_id": todo["id"], "title": "Bake bread"})["id"]
    post(f"/items/{milk}/links", {"kind": "blocks", "item_id": bread})
    post(f"/items/{milk}/comments", {"body_md": "Two litres"})
    r = client.patch(
        f"{API}/items/{milk}", json={"tags": ["shop"], "assignees": ["my-agent"]}, headers=alex
    )
    assert r.status_code == 200, r.text
    _read_as(db, h)

    def read_links() -> None:
        assert links.links_of(db, [milk, bread])[bread]["open_blockers"] == [milk]

    def read_blocked() -> None:
        assert db.scalars(links.blocked_item_ids()).all() == [bread]

    def read_rows(model):
        def read() -> None:
            rows = db.scalars(select(model.item_id).where(model.item_id.in_([milk, bread]))).all()
            assert rows == [milk]

        return read

    reads = {
        "links": read_links,
        "blocked": read_blocked,
        **{m.__tablename__: read_rows(m) for m in (Comment, ItemTag, ItemAssignee)},
    }
    before = {name: steps(db, read)[1] for name, read in reads.items()}
    _more_tasks(todo, agent["id"], tag["id"])
    assert len(db.scalars(select(Item.id)).all()) == 302
    after = {name: steps(db, read)[1] for name, read in reads.items()}
    # The blocked rule walks the visible tasks once: a few steps for each of the 300.
    assert 0 < after.pop("blocked") < before.pop("blocked") + 300 * 20
    assert all(0 < after[k] < before[k] * 1.5 for k in before), (before, after)


def test_a_caller_who_sees_few_tasks_does_not_pay_for_the_rest(client, alex, world, db):
    """Listing tags and a search that finds no word read a list-limited caller's own tasks, not
    every tag and comment in the workspace."""
    from slate.service import search, tags

    post, milk = world["post"], world["milk"]["id"]
    limit = {"list_ids": [world["todo"]["id"]]}
    agent, h = world["account"]("my-agent", "member", kind="agent", limit=limit)
    shop, office = post("/tags", {"name": "shop"}), post("/tags", {"name": "office"})
    post(f"/items/{milk}/comments", {"body_md": "Two litres"})
    r = client.patch(f"{API}/items/{milk}", json={"tags": ["shop"]}, headers=alex)
    assert r.status_code == 200, r.text
    _read_as(db, h)

    def list_tags() -> None:
        assert [t.id for t in tags.list_tags(db)] == [shop["id"]]

    def search_for(q: str, found: list[str]):
        def read() -> None:
            assert [hit["id"] for hit in search.search(db, q)] == found

        return read

    # "itre" is inside a word: only the scan of the comments' text finds it.
    reads = {"tags": list_tags, "none": search_for("zzz", []), "part": search_for("itre", [milk])}
    before = {name: steps(db, read)[1] for name, read in reads.items()}
    _more_tasks(world["clients"], agent["id"], office["id"])
    after = {name: steps(db, read)[1] for name, read in reads.items()}
    assert all(0 < after[k] < before[k] + 300 for k in before), (before, after)


# --- History, reactions, files and runs across a private border -------------------------------


def _said_and_done(client, alex, world) -> dict[str, dict[str, str]]:
    """On a card of the open list and one of the private list, by alex: a comment with a reaction,
    a file, a rule's run (and one of no card), and in the list's chat a message with a reaction
    and a file. Their ids by kind and side."""
    from sqlalchemy import insert

    from conftest import raw_write
    from slate.models import Automation, AutomationRun

    def upload(path: str, side: str) -> str:
        r = client.post(
            f"{API}{path}", params={"filename": f"{side}.txt"}, content=b"text", headers=alex
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    post, me = world["post"], _me(client, alex)
    rule = {"trigger_json": {}, "conditions_json": [], "actions_json": [], "created_by": me}
    raw_write(insert(Automation).values({"id": "rule", "name": "Rule", **rule}))
    run = {"automation_id": "rule", "triggered_by": me, "status": "ok"}
    raw_write(insert(AutomationRun).values({**run, "id": "run-none", "item_id": None}))
    made: dict[str, dict[str, str]] = {"comment": {}, "file": {}, "message": {}}
    for side, card, lst in (("open", "milk", "todo"), ("private", "renewal", "clients")):
        item, channel = f"/items/{world[card]['id']}", f"/channels/list:{world[lst]['id']}"
        row = {**run, "id": f"run-{side}", "item_id": world[card]["id"]}
        raw_write(insert(AutomationRun).values(row))
        made["file"][side] = upload(f"{item}/attachments", side)
        comment = post(f"{item}/comments", {"body_md": f"About the {side} card"})["id"]
        post(f"/comments/{comment}/reactions", {"emoji": "👍"})
        sent = {"body_md": f"The {side} list", "file_ids": [upload(f"{channel}/files", side)]}
        message = post(f"{channel}/messages", sent)["id"]
        post(f"/messages/{message}/reactions", {"emoji": "👍"})
        made["comment"][side], made["message"][side] = comment, message
    return made


def test_rows_one_hop_from_a_card_are_seen_only_by_who_sees_the_card(client, alex, world, db):
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from slate.models import (
        AttachmentBlob,
        AutomationRun,
        CommentReaction,
        Event,
        MessageFile,
        MessageReaction,
    )

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    made = _said_and_done(client, alex, world)
    account = world["account"]
    guest, guest_h = account("guest", "guest")
    share(client, alex, guest["id"], "section", world["personal"]["id"], "edit")
    private_guest, private_guest_h = account("private-guest", "guest")
    share(client, alex, private_guest["id"], "list", world["clients"]["id"], "view")
    insider, insider_h = account("insider", "member")
    share(client, alex, insider["id"], "section", world["work"]["id"], "view")
    limit = {"list_ids": [world["todo"]["id"]]}
    both = {"open", "private"}
    callers = {  # caller: the cards it sees, and whether it sees a run of no card
        "owner": (alex, both, True),
        "owner, list-limited token": (
            _token(client, alex, _me(client, alex), limit=limit),
            {"open"},
            False,
        ),
        "member": (account("member", "member")[1], {"open"}, True),
        "member of the private section": (insider_h, both, True),
        "agent": (account("my-agent", "member", kind="agent")[1], {"open"}, True),
        "agent, list-limited token": (
            account("other-agent", "member", kind="agent", limit=limit)[1],
            {"open"},
            False,
        ),
        "guest of the open section": (guest_h, {"open"}, False),
        "guest of the private list": (private_guest_h, {"private"}, False),
        "guest of nothing": (account("stranger", "guest")[1], set(), False),
    }
    files = made["file"]
    # Twice: the second round runs every statement from the cache the callers share.
    for name, (h, sides, workspace) in [*callers.items(), *callers.items()]:
        _read_as(db, h)
        for alias in (lambda model: model, aliased):
            reaction, chat_reaction = alias(CommentReaction), alias(MessageReaction)
            blob, chat_file, run = alias(AttachmentBlob), alias(MessageFile), alias(AutomationRun)
            event = alias(Event)
            comments = {made["comment"][s] for s in sides}
            messages = {made["message"][s] for s in sides}
            assert set(db.scalars(select(reaction.comment_id))) == comments, name
            assert set(db.scalars(select(chat_reaction.message_id))) == messages, name
            assert set(db.scalars(select(chat_file.message_id))) == messages, name
            assert set(db.scalars(select(blob.attachment_id))) == {files[s] for s in sides}, name
            runs = {f"run-{s}" for s in sides} | ({"run-none"} if workspace else set())
            assert set(db.scalars(select(run.id))) == runs, name
            commented = select(event.subject_id).where(event.type == "item.commented")
            assert set(db.scalars(commented)) == comments, name
            posted = select(event.subject_id).where(event.type == "message.posted")
            assert set(db.scalars(posted)) == messages, name
        for side, card in (("open", world["milk"]), ("private", world["renewal"])):
            code = 200 if side in sides else 404
            for path in (f"/items/{card['id']}/activity", f"/attachments/{files[side]}"):
                assert client.get(f"{API}{path}", headers=h).status_code == code, (name, path)


def test_a_cards_history_does_not_cost_more_as_the_board_grows(client, alex, world, db):
    """History, reactions, file contents and rule runs of one card, and the chat of one list, cost
    a restricted caller what those rows cost: never a list of every visible card, comment, file or
    message."""
    from sqlalchemy import insert, select

    from conftest import raw_write
    from slate.models import (
        AttachmentBlob,
        AutomationRun,
        CommentReaction,
        Event,
        Message,
        MessageFile,
        MessageReaction,
        utcnow,
    )
    from slate.service import access, comments

    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    made = _said_and_done(client, alex, world)
    milk = world["milk"]["id"]
    comment, message, file = (made[kind]["open"] for kind in ("comment", "message", "file"))
    agent, agent_h = world["account"]("my-agent", "member", kind="agent")
    guest, guest_h = world["account"]("guest", "guest")
    share(client, alex, guest["id"], "list", world["todo"]["id"], "edit")
    tag = world["post"]("/tags", {"name": "shop"})
    history = db.scalars(select(Event.id).where(Event.item_id == milk)).all()
    assert len(history) >= 3
    posted = db.scalars(select(Event.id).where(Event.subject_id == message)).all()

    def rows(query, want):
        def read() -> None:
            assert sorted(db.scalars(query)) == sorted(want)

        return read

    def stream() -> None:
        assert access.shown_to_guest(db, history) == set(history)

    run = select(AutomationRun.id).where(AutomationRun.item_id == milk)
    of_message = MessageReaction.message_id == message

    def named() -> None:
        assert comments.mentions_of(db, ["@alex and @nobody"]) == [["alex"]]

    reads = {
        "people named": named,
        "history": rows(select(Event.id).where(Event.item_id == milk), history),
        "chat history": rows(select(Event.id).where(Event.subject_id == message), posted),
        "reactions": rows(
            select(CommentReaction.comment_id).where(CommentReaction.comment_id == comment),
            [comment],
        ),
        "file": rows(
            select(AttachmentBlob.attachment_id).where(AttachmentBlob.attachment_id == file),
            [file],
        ),
        "runs": rows(run, ["run-open"]),
        "chat reactions": rows(select(MessageReaction.message_id).where(of_message), [message]),
        "chat files": rows(
            select(MessageFile.message_id).where(MessageFile.message_id == message), [message]
        ),
        "a guest's stream": stream,
    }

    def cost() -> dict[tuple[str, str], int]:
        out = {}
        for who, h in (("agent", agent_h), ("guest", guest_h)):
            _read_as(db, h)
            out.update({(who, name): steps(db, read)[1] for name, read in reads.items()})
        return out

    before = cost()
    _more_tasks(world["todo"], agent["id"], tag["id"])
    now = utcnow()
    line = {"channel": f"list:{world['todo']['id']}", "author_id": agent["id"], "body_md": "Hi"}
    ids = [f"line{n:08d}" for n in range(300)]
    raw_write(
        insert(Message).values(
            [{**line, "id": i, "created_at": now, "members_only": n % 2} for n, i in enumerate(ids)]
        )
    )
    after = cost()
    assert all(0 < after[k] < before[k] * 1.5 for k in before), (before, after)


def test_asking_about_one_account_answers_as_the_whole_directory_does(client, alex, world, db):
    """`participant_ids(among=...)` skips the cards when a role or share settles the question;
    whoever is asked about, it must agree with the list made from everything."""
    from sqlalchemy import select

    from slate.models import Account
    from slate.service import access

    account, post = world["account"], world["post"]
    client.patch(f"{API}/sections/{world['work']['id']}", json={"private": True}, headers=alex)
    guest, guest_h = account("guest", "guest")
    share(client, alex, guest["id"], "section", world["work"]["id"], "edit")
    _, member_h = account("member", "member")
    account("other-member", "member")
    account("other-agent", "member", kind="agent")
    owned = post("/me/agents", {"handle": "my-agent", "display_name": "My agent"}, member_h)
    # Known by a card alone: two assigned (one brings its own agent), one that filed it; and one
    # known by nothing.
    assigned, _ = account("assigned", "guest")
    share(client, alex, assigned["id"], "list", world["clients"]["id"], "edit")
    filer, filer_h = account("filer", "guest")
    share(client, alex, filer["id"], "list", world["clients"]["id"], "edit")
    post("/items", {"list_id": world["clients"]["id"], "title": "Filed"}, filer_h)
    r = client.patch(
        f"{API}/items/{world['renewal']['id']}",
        json={"assignees": ["assigned", "member"]},
        headers=alex,
    )
    assert r.status_code == 200, r.text
    account("stranger", "guest")
    for s in client.get(f"{API}/shares", headers=alex).json():
        if s["account_id"] in (assigned["id"], filer["id"]):
            assert client.delete(f"{API}/shares/{s['id']}", headers=alex).status_code == 204
    everyone = list(db.scalars(select(Account.id)))
    limited = _token(client, alex, _me(client, alex), limit={"list_ids": [world["clients"]["id"]]})
    for h in (guest_h, member_h, limited):
        _read_as(db, h)
        whole = access.participant_ids(db)
        assert whole and whole < set(everyone)
        for one in everyone:
            assert access.participant_ids(db, [one]) == whole & {one}
        assert access.participant_ids(db, everyone) == whole
        assert access.participant_ids(db, []) == set()
    assert {assigned["id"], filer["id"], owned["id"]} <= whole
