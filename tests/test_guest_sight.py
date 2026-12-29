"""What a guest, a member outside a private project or a limited token is shown stays inside what
they were given, live and in history alike (`test_guest_boundary.py` walks the GET routes)."""

from __future__ import annotations

import pytest

from conftest import API, item_events, raw_write
from slate.db import SessionLocal
from slate.models import Account, Event
from slate.service import access, push
from slate.service.core import event_payload
from test_guest_boundary import SECRET, _account, _leaks, _ok, world  # noqa: F401


def _gate(session, account_id: str) -> access.EventGate:
    gate = access.EventGate(account_id)
    gate.load(session)
    return gate


def _live(session, account_id: str, ev: Event) -> dict | None:
    with access.unrestricted(session):
        payload = event_payload(ev)
    return _gate(session, account_id).project(session, payload)


# --- Live updates and history ----------------------------------------------------------------


@pytest.mark.parametrize("who", ["guest", "other-agent"])
def test_the_live_stream_shows_a_guest_nothing_history_does_not(world, who):  # noqa: F811
    agent = world["agent"]
    with SessionLocal() as s:
        reader = s.query(Account).filter_by(handle=who).one()
        events = s.query(Event).order_by(Event.id).all()
        stored = {}
        with access.reading_as(s, reader):
            stored = {i for (i,) in s.query(Event.id)}
        assert any(SECRET in str((e.before_json, e.after_json)) for e in events)
        for ev in events:
            seen = _live(s, reader.id, ev)
            if seen is None or access.is_personal(ev.type):  # the guest's own token and the like
                continue
            assert _leaks(str(seen), agent) == [], (ev.type, seen)
            # Only the agent's plain edits come through live alone, with nobody's name on them.
            assert ev.id in stored or (ev.actor_id == agent["id"] and seen["actor_id"] is None), (
                ev.type,
                seen,
            )


def test_a_message_hidden_by_an_edit_is_hidden_on_an_open_stream(client, alex, world):  # noqa: F811
    channel = f"{API}/channels/section:{world['ids']['section_id'][0]}/messages"
    said = _ok(client.post(channel, json={"body_md": "For all"}, headers=alex))
    with SessionLocal() as s:
        guest = s.query(Account).filter_by(handle="guest").one()
        gate = _gate(s, guest.id)
        posted = s.query(Event).filter_by(type="message.posted", subject_id=said["id"]).one()
        assert gate.project(s, event_payload(posted)) is not None
        body = {"body_md": f"@my-agent {SECRET}"}
        _ok(client.patch(f"{API}/messages/{said['id']}", json=body, headers=alex))
        s.rollback()
        edited = s.query(Event).filter_by(type="message.edited", subject_id=said["id"]).one()
        assert gate.project(s, event_payload(edited)) is None


def test_a_deleted_agents_comment_leaves_a_guest_no_trace(client, alex, world):  # noqa: F811
    """Its row is gone, so only its `comment.deleted` event still says whose it was."""
    url = f"{API}/items/{world['ids']['item_id'][0]}/comments"
    agents = {"body_md": SECRET, "assignee": "my-agent"}
    asked = _ok(client.post(url, json=agents, headers=alex))["id"]
    plain = _ok(client.post(url, json={"body_md": "For all"}, headers=alex))["id"]
    for comment in (asked, plain):
        _ok(client.post(f"{API}/comments/{comment}/reactions", json={"emoji": "👍"}, headers=alex))
        _ok(client.delete(f"{API}/comments/{comment}", headers=alex), 200, 204)
    with SessionLocal() as s:
        reader = s.query(Account).filter_by(handle="guest").one()
        about = {
            c: [e for e in s.query(Event).order_by(Event.id) if c in (e.subject_id, _named(e))]
            for c in (asked, plain)
        }
        assert all(len(events) >= 3 for events in about.values())
        with access.reading_as(s, reader):
            history = {i for (i,) in s.query(Event.id)}
        for comment, events in about.items():
            ids = {e.id for e in events}
            shown = ids if comment == plain else set()
            assert ids & history == shown
            assert access.shown_to_guest(s, ids) == shown
            assert {e.id for e in events if _live(s, reader.id, e)} == shown


def _named(ev: Event) -> str | None:
    said = ev.after_json
    return said.get("comment_id") if isinstance(said, dict) else None


def test_a_deleted_message_is_gone_for_everyone_but_admins(client, alex, world):  # noqa: F811
    channel = f"{API}/channels/section:{world['ids']['section_id'][0]}/messages"
    said = _ok(client.post(channel, json={"body_md": "a password"}, headers=alex))
    _ok(client.delete(f"{API}/messages/{said['id']}", headers=alex), 200, 204)
    guest = client.get(f"{API}/events?limit=500", headers=world["guests"]["guest"]).text
    assert "a password" not in guest and said["id"] in guest
    assert "a password" in client.get(f"{API}/events?limit=500", headers=alex).text
    with SessionLocal() as s:
        reader = s.query(Account).filter_by(handle="guest").one()
        for ev in s.query(Event).filter_by(subject_id=said["id"]):
            assert "a password" not in str(_live(s, reader.id, ev))


def test_a_link_to_a_task_out_of_sight_does_not_give_its_id(client, alex, world):  # noqa: F811
    card, elsewhere = world["ids"]["item_id"][1], world["elsewhere_card"]
    seen = client.get(f"{API}/items/{card}/events", headers=world["guests"]["guest"])
    types = {e["type"] for e in _ok(seen)}
    assert {"item.linked", "item.blocked"} <= types and elsewhere not in seen.text
    assert elsewhere in client.get(f"{API}/items/{card}/events", headers=alex).text
    with SessionLocal() as s:
        reader = s.query(Account).filter_by(handle="guest").one()
        for ev in s.query(Event).filter(Event.item_id == card, Event.type.like("item.%link%")):
            assert elsewhere not in str(_live(s, reader.id, ev))


def test_an_event_of_a_purged_private_page_reaches_no_outsider(client, alex, world):  # noqa: F811
    page = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": world["ids"]["list_id"][0], "title": "Gone", "body_md": SECRET},
            headers=alex,
        )
    )
    member, _ = _account(client, alex, "alex-member", "person", "member")
    with SessionLocal() as s:
        created = s.query(Event).filter_by(type="doc.created", subject_id=page["id"]).one()
        gate = _gate(s, member["id"])
        payload = event_payload(created)
        assert gate.project(s, payload) is None
        _ok(client.delete(f"{API}/docs/{page['id']}?purge=true", headers=alex), 200, 204, 404, 422)
        raw_write("DELETE FROM doc_versions WHERE doc_id = :i", {"i": page["id"]})
        raw_write("DELETE FROM docs WHERE id = :i", {"i": page["id"]})
        s.expire_all()
        assert _gate(s, member["id"]).project(s, payload) is None


# --- Whose chat, whose role ------------------------------------------------------------------


def test_disabling_a_project_agent_opens_its_chat_to_nobody_new(client, alex, world):  # noqa: F811
    helper = world["ids"]["account_id"][1]
    _, member = _account(client, alex, "alex-member", "person", "member")
    url = f"{API}/channels/agent:{helper}/messages"
    _ok(client.post(url, json={"body_md": SECRET}, headers=alex))
    assert client.get(url, headers=member).status_code == 404
    _ok(client.patch(f"{API}/accounts/{helper}", json={"disabled": True}, headers=alex))
    assert client.get(url, headers=member).status_code == 404
    assert SECRET not in client.get(f"{API}/events?limit=500", headers=member).text
    assert client.get(url, headers=alex).status_code == 200


def test_a_member_made_a_guest_keeps_no_agent_that_sees_more(client, alex, world):  # noqa: F811
    person, headers = _account(client, alex, "alex-member", "person", "member")
    share = {"scope_kind": "section", "scope_id": world["ids"]["section_id"][0], "level": "edit"}
    _ok(client.put(f"{API}/shares", json={"account_id": person["id"], **share}, headers=alex))
    bot = _ok(
        client.post(
            f"{API}/me/agents", json={"handle": "alex-agent", "display_name": "A"}, headers=headers
        )
    )
    tok = _ok(
        client.post(
            f"{API}/accounts/{bot['id']}/tokens", json={"scopes": ["write"]}, headers=headers
        )
    )
    own = {"Authorization": f"Bearer {tok['token']}"}
    card = f"{API}/items/{world['ids']['item_id'][0]}/comments"
    assert SECRET not in client.get(card, headers=own).text
    assert "On it" in client.get(card, headers=own).text
    _ok(client.put(f"{API}/accounts/{person['id']}/role", json={"role": "guest"}, headers=alex))
    assert client.get(card, headers=own).status_code == 401
    _ok(client.patch(f"{API}/accounts/{bot['id']}", json={"disabled": False}, headers=alex))
    assert "On it" not in client.get(card, headers=own).text


# --- Other doors ------------------------------------------------------------------------------


def test_undoing_an_assignment_names_nobody_hidden(client, alex, world):  # noqa: F811
    url = f"{API}/items/{world['ids']['item_id'][0]}"
    _ok(client.patch(url, json={"assignees": ["guest"]}, headers=alex))
    ev = item_events(client, alex, world["ids"]["item_id"][0], "item.assigned")[-1]
    r = client.post(f"{API}/events/{ev['id']}/revert", headers=world["guests"]["guest"])
    assert r.status_code == 403 and _leaks(r.text, world["agent"]) == [], r.text


def test_a_file_import_does_not_say_who_else_exists(client, alex, world):  # noqa: F811
    _account(client, alex, "alex-outside", "person", "member")
    url = f"{API}/lists/{world['ids']['list_id'][0]}/import/csv/preview"
    body = {"csv": "title,assignee\nA,alex-outside\nB,nobody-here\nC,guest\n"}
    r = _ok(client.post(url, json=body, headers=world["guests"]["guest"]))
    unknown = [e["message"] for e in r["errors"]]
    assert unknown == ["unknown assignee 'alex-outside'", "unknown assignee 'nobody-here'"]


def test_an_export_names_nobody_outside_the_project(client, alex, world):  # noqa: F811
    outside, _ = _account(client, alex, "alex-outside", "person", "member")
    url = f"{API}/items/{world['ids']['item_id'][0]}"
    _ok(client.patch(url, json={"waiting_on_account_id": outside["id"]}, headers=alex))
    params = {"list_id": world["ids"]["list_id"][0], "format": "csv"}
    path = f"{API}/export"
    guest = client.get(path, params=params, headers=world["guests"]["guest"])
    assert guest.status_code == 200 and "alex-outside" not in guest.text
    assert "alex-outside" in client.get(path, params=params, headers=alex).text


def test_a_notification_names_no_hidden_agent(world):  # noqa: F811
    with SessionLocal() as s:
        guest = s.query(Account).filter_by(handle="guest").one()
        ev = Event(
            type="item.run_requested",
            item_id=world["ids"]["item_id"][0],
            actor_id=guest.id,
            source="api",
            after_json={
                "for": [world["ids"]["account_id"][1]],
                "nudge": [{"id": world["agent"]["id"], "name": "The agent"}],
            },
        )
        with access.reading_as(s, guest):
            note = push.notification_for(s, ev, "nudge")
    assert "The agent" not in str(note)


def test_a_limited_token_reaches_no_template(client, alex, world):  # noqa: F811
    me = _ok(client.get(f"{API}/me", headers=alex))["account"]
    todo = world["ids"]["list_id"][0]
    made = _ok(
        client.post(
            f"{API}/templates/from-item/{world['elsewhere_card']}",
            json={"shared": True},
            headers=alex,
        )
    )
    tok = _ok(
        client.post(
            f"{API}/accounts/{me['id']}/tokens",
            json={"scopes": ["write"], "limit": {"list_ids": [todo]}},
            headers=alex,
        )
    )
    limited = {"Authorization": f"Bearer {tok['token']}"}
    assert _ok(client.get(f"{API}/templates", headers=limited)) == []
    assert client.get(f"{API}/templates/{made['id']}", headers=limited).status_code == 404
    save = f"{API}/templates/from-item/{world['ids']['item_id'][0]}"
    assert client.post(save, json={"shared": True}, headers=limited).status_code == 403


def test_a_task_from_a_hidden_message_keeps_its_words_back(client, alex, world):  # noqa: F811
    channel = f"{API}/channels/section:{world['ids']['section_id'][0]}/messages"
    said = _ok(client.post(channel, json={"body_md": f"@my-agent {SECRET}"}, headers=alex))
    url = f"{API}/messages/{said['id']}/task"
    where = {"list_id": world["ids"]["list_id"][0]}
    assert client.post(url, json=where, headers=alex).status_code == 422
    # The board offers the first line; it is the message's words too.
    offered = {**where, "title": f"@my-agent {SECRET}"}
    refused = client.post(url, json=offered, headers=alex)
    assert refused.status_code == 422 and "title of its own" in refused.text
    made = _ok(client.post(url, json={**where, "title": "Check the totals"}, headers=alex))
    seen = _ok(client.get(f"{API}/items/{made['id']}", headers=world["guests"]["guest"]))
    assert seen["title"] == "Check the totals" and SECRET not in str(seen)
    assert said["id"] not in str(seen) and seen["source_chat"] is None
    own = _ok(client.get(f"{API}/items/{made['id']}", headers=alex))
    assert own["source_chat"]["message_id"] == said["id"]


def test_a_private_lists_files_and_pages_stay_in_it(client, alex, world):  # noqa: F811
    section = world["ids"]["section_id"][0]
    private = _ok(
        client.post(f"{API}/lists", json={"section_id": section, "name": "Private"}, headers=alex)
    )
    _ok(client.patch(f"{API}/lists/{private['id']}", json={"private": True}, headers=alex))
    item = _ok(
        client.post(f"{API}/items", json={"list_id": private["id"], "title": "T"}, headers=alex)
    )
    att = _ok(
        client.post(
            f"{API}/items/{item['id']}/attachments",
            params={"filename": "a.txt"},
            content=b"x",
            headers={**alex, "content-type": "text/plain"},
        )
    )
    doc = _ok(client.post(f"{API}/attachments/{att['id']}/promote", json={}, headers=alex))
    assert doc["list_id"] == private["id"]
    page = _ok(
        client.post(f"{API}/docs", json={"list_id": private["id"], "title": "P"}, headers=alex)
    )
    r = client.post(f"{API}/docs/{page['id']}/to-drawer", headers=alex)
    assert r.status_code == 422 and "private list" in r.text, r.text
