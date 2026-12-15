"""The notifications inbox: mentions, assignments and changes on followed items, from events."""

from __future__ import annotations

API = "/api/v1"


def new_item(client, headers, todo, **extra):
    r = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Fix gutter", **extra},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


def inbox(client, headers, **params):
    r = client.get(f"{API}/inbox", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def count(client, headers):
    return client.get(f"{API}/inbox/count", headers=headers).json()["unread"]


def test_own_changes_are_not_news(client, alex, todo):
    item = new_item(client, alex, todo)
    client.post(f"{API}/items/{item['id']}/comments", json={"body_md": "note"}, headers=alex)
    assert inbox(client, alex) == []
    assert count(client, alex) == 0


def test_mention_assignment_and_followed_changes(client, alex, todo, make_account):
    _, agent = make_account("agent")
    item = new_item(client, alex, todo)
    client.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "On it @alex"}, headers=agent
    )
    client.patch(f"{API}/items/{item['id']}", json={"assignees": ["alex"]}, headers=agent)
    client.patch(f"{API}/items/{item['id']}", json={"due_at": "2026-11-01"}, headers=agent)
    client.patch(f"{API}/items/{item['id']}", json={"status": "Done"}, headers=agent)

    entries = inbox(client, alex)
    reasons = [e["reason"] for e in entries]
    assert reasons[0] == "status"
    assert set(reasons) >= {"mention", "assigned", "update", "status"}
    assert all(e["item_title"] == "Fix gutter" and not e["read"] for e in entries)
    assert all(e["event"]["actor_id"] != entries[0]["event"]["subject_id"] for e in entries)
    assert count(client, alex) == len(entries)
    assert [e["reason"] for e in inbox(client, alex, reason="mention")] == ["mention"]


def test_your_own_items_are_followed_until_you_unwatch(client, alex, todo, make_account):
    _, agent = make_account("agent")
    item = new_item(client, alex, todo)  # filed by alex: auto-watched (service/watchers.py)
    client.post(f"{API}/items/{item['id']}/comments", json={"body_md": "hi"}, headers=agent)
    assert [e["reason"] for e in inbox(client, alex)] == ["comment"]
    client.post(f"{API}/items/{item['id']}/unwatch", headers=alex)
    client.post(f"{API}/items/{item['id']}/comments", json={"body_md": "again"}, headers=agent)
    # Following is judged now, so unwatching also drops the item's recent history.
    assert inbox(client, alex) == []


def test_strangers_hear_only_about_mentions_and_assignments(client, alex, todo, make_account):
    _, agent = make_account("agent")
    _, agent2 = make_account("agent2")
    item = new_item(client, alex, todo)
    client.patch(f"{API}/items/{item['id']}", json={"title": "Fix the gutter"}, headers=alex)
    assert inbox(client, agent) == []
    client.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "@agent look"}, headers=agent2
    )
    assert [e["reason"] for e in inbox(client, agent)] == ["mention"]
    client.patch(f"{API}/items/{item['id']}", json={"assignees": ["agent"]}, headers=alex)
    # Assigned, agent now follows the item, so its recent history shows up too.
    assert [e["reason"] for e in inbox(client, agent)] == ["assigned", "mention", "update"]
    client.patch(f"{API}/items/{item['id']}", json={"priority": "high"}, headers=alex)
    assert inbox(client, agent)[0]["reason"] == "update"


def test_read_one_item_and_all(client, alex, todo, make_account):
    _, agent = make_account("agent")
    a = new_item(client, alex, todo)
    b = new_item(client, alex, todo, title="Pay water")
    for it in (a, b):
        client.post(f"{API}/items/{it['id']}/watch", headers=alex)
        client.post(f"{API}/items/{it['id']}/comments", json={"body_md": "hi"}, headers=agent)
    assert count(client, alex) == 2

    first = inbox(client, alex)[0]
    r = client.post(f"{API}/inbox/read", json={"event_ids": [first["event"]["id"]]}, headers=alex)
    assert r.status_code == 200, r.text
    assert count(client, alex) == 1
    assert inbox(client, alex, unread=True)[0]["item_title"] == "Fix gutter"

    client.post(f"{API}/inbox/read", json={"item_id": a["id"]}, headers=alex)
    assert count(client, alex) == 0
    assert len(inbox(client, alex)) == 2  # read, not cleared

    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "again"}, headers=agent)
    assert count(client, alex) == 1
    client.post(f"{API}/inbox/read", json={"all": True}, headers=alex)
    assert count(client, alex) == 0


def test_reading_an_item_marks_all_its_unread_entries(client, alex, todo, make_account):
    # Opening a task marks every entry for it read in one call. Two or more fresh marks must
    # not trip the write guard (a second lookup autoflushing the first mark before its event).
    _, agent = make_account("agent")
    a = new_item(client, alex, todo)
    client.post(f"{API}/items/{a['id']}/watch", headers=alex)
    for body in ("one", "two", "three"):
        client.post(f"{API}/items/{a['id']}/comments", json={"body_md": body}, headers=agent)
    assert count(client, alex) == 3

    r = client.post(f"{API}/inbox/read", json={"item_id": a["id"]}, headers=alex)
    assert r.status_code == 200, r.text
    assert len(r.json()["event_ids"]) == 3
    assert count(client, alex) == 0

    r = client.post(f"{API}/inbox/clear", json={"item_id": a["id"]}, headers=alex)
    assert r.status_code == 200, r.text
    assert inbox(client, alex) == []


def test_clear_removes_entries(client, alex, todo, make_account):
    _, agent = make_account("agent")
    a = new_item(client, alex, todo)
    client.post(f"{API}/items/{a['id']}/watch", headers=alex)
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "hi"}, headers=agent)
    client.post(f"{API}/inbox/clear", json={"item_id": a["id"]}, headers=alex)
    assert inbox(client, alex) == []
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "more"}, headers=agent)
    assert len(inbox(client, alex)) == 1
    client.post(f"{API}/inbox/clear", json={"all": True}, headers=alex)
    assert inbox(client, alex) == []


def test_marking_is_an_event_on_the_account(client, alex, todo, make_account):
    _, agent = make_account("agent")
    a = new_item(client, alex, todo)
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "hi"}, headers=agent)
    client.post(f"{API}/inbox/read", json={"all": True}, headers=alex)
    me = client.get(f"{API}/me", headers=alex).json()
    evs = client.get(f"{API}/events", params={"type": "inbox.read"}, headers=alex).json()
    rows = evs["events"] if isinstance(evs, dict) else evs
    assert rows and rows[-1]["subject_id"] == me["account"]["id"]


def test_bad_marks_are_refused(client, alex):
    assert client.post(f"{API}/inbox/read", json={}, headers=alex).status_code == 422
    r = client.post(f"{API}/inbox/read", json={"event_ids": ["nope"]}, headers=alex)
    assert r.status_code == 422


def test_mark_unread_overrides_read_through_and_read_all_clears_it(
    client, alex, todo, make_account
):
    _, agent = make_account("agent")
    a = new_item(client, alex, todo, title="OAuth token refresh")
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "Check retry"}, headers=agent)
    entry = inbox(client, alex)[0]
    ev_id = entry["event"]["id"]

    # Advance InboxState.read_through past this entry.
    r = client.post(f"{API}/inbox/read", json={"all": True}, headers=alex)
    assert r.status_code == 200, r.text
    assert count(client, alex) == 0
    assert inbox(client, alex)[0]["read"] is True

    # Mark unread below read_through: must appear unread in all, unread=True, and count.
    r = client.post(f"{API}/inbox/unread", json={"event_ids": [ev_id]}, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json()["event_ids"] == [ev_id]
    assert count(client, alex) == 1
    assert inbox(client, alex)[0]["read"] is False
    assert [e["event"]["id"] for e in inbox(client, alex, unread=True)] == [ev_id]

    me = client.get(f"{API}/me", headers=alex).json()
    evs = client.get(f"{API}/events", params={"type": "inbox.unread"}, headers=alex).json()
    rows = evs["events"] if isinstance(evs, dict) else evs
    assert rows and rows[-1]["subject_id"] == me["account"]["id"]

    # Mark all read must also clear explicit unread overrides.
    client.post(f"{API}/inbox/read", json={"all": True}, headers=alex)
    assert count(client, alex) == 0
    assert inbox(client, alex)[0]["read"] is True


def test_snooze_unsnooze_and_scheduler_wakeup(client, alex, todo, make_account):
    from datetime import UTC, datetime, timedelta

    from slate import scheduler

    _, agent = make_account("agent")
    a = new_item(client, alex, todo, title="Billing webhook retries")
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "Moved"}, headers=agent)
    ev_id = inbox(client, alex)[0]["event"]["id"]

    # Past snooze time is refused.
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    assert (
        client.post(
            f"{API}/inbox/snooze", json={"event_ids": [ev_id], "until": past}, headers=alex
        ).status_code
        == 422
    )

    # Mark read first so we can confirm scheduler wakeup restores unread=True (read=False).
    client.post(f"{API}/inbox/read", json={"event_ids": [ev_id]}, headers=alex)
    assert count(client, alex) == 0

    wake = datetime.now(UTC) + timedelta(hours=2)
    wake_iso = wake.isoformat().replace("+00:00", "Z")
    r = client.post(
        f"{API}/inbox/snooze", json={"event_ids": [ev_id], "until": wake_iso}, headers=alex
    )
    assert r.status_code == 200, r.text
    assert r.json()["event_ids"] == [ev_id]
    assert inbox(client, alex) == []
    snoozed = inbox(client, alex, state="snoozed")
    assert len(snoozed) == 1
    assert snoozed[0]["event"]["id"] == ev_id
    assert snoozed[0]["snoozed_until"] is not None

    # Immediate unsnooze returns it to active.
    r = client.post(f"{API}/inbox/snooze", json={"event_ids": [ev_id], "until": None}, headers=alex)
    assert r.status_code == 200, r.text
    assert inbox(client, alex, state="snoozed") == []
    assert len(inbox(client, alex)) == 1

    # Snooze again and let scheduler.tick() wake it when snoozed_until passes.
    client.post(f"{API}/inbox/snooze", json={"event_ids": [ev_id], "until": wake_iso}, headers=alex)
    assert inbox(client, alex) == []

    scheduler.tick(now=wake + timedelta(minutes=1))
    active = inbox(client, alex)
    assert len(active) == 1
    assert active[0]["event"]["id"] == ev_id
    assert active[0]["read"] is False
    assert active[0]["snoozed_until"] is None
    assert inbox(client, alex, state="snoozed") == []
    assert count(client, alex) == 1

    evs_before = client.get(
        f"{API}/events", params={"type": "inbox.unsnoozed"}, headers=alex
    ).json()
    rows_before = evs_before["events"] if isinstance(evs_before, dict) else evs_before
    # Running tick again is idempotent: no extra inbox.unsnoozed event.
    scheduler.tick(now=wake + timedelta(minutes=2))
    evs_after = client.get(f"{API}/events", params={"type": "inbox.unsnoozed"}, headers=alex).json()
    rows_after = evs_after["events"] if isinstance(evs_after, dict) else evs_after
    assert len(rows_after) == len(rows_before)


def test_clear_restore_and_bulk_clear_all_undo(client, alex, todo, make_account):
    _, agent = make_account("agent")
    a = new_item(client, alex, todo, title="Mobile nav spacing")
    b = new_item(client, alex, todo, title="Design tokens audit")
    client.post(f"{API}/items/{a['id']}/comments", json={"body_md": "one"}, headers=agent)
    client.post(f"{API}/items/{b['id']}/comments", json={"body_md": "two"}, headers=agent)

    all_entries = inbox(client, alex)
    assert len(all_entries) == 2
    ev_b = all_entries[0]["event"]["id"]
    ev_a = all_entries[1]["event"]["id"]

    # Single clear + Cleared tab + Restore.
    client.post(f"{API}/inbox/clear", json={"event_ids": [ev_a]}, headers=alex)
    assert [e["event"]["id"] for e in inbox(client, alex)] == [ev_b]
    cleared = inbox(client, alex, state="cleared")
    assert [e["event"]["id"] for e in cleared] == [ev_a]
    assert cleared[0]["cleared"] is True

    r = client.post(f"{API}/inbox/restore", json={"event_ids": [ev_a]}, headers=alex)
    assert r.status_code == 200, r.text
    assert len(inbox(client, alex)) == 2
    assert inbox(client, alex, state="cleared") == []

    # Bulk Clear all returns previous_cleared_through (None initially) for bulk undo.
    r = client.post(f"{API}/inbox/clear", json={"all": True}, headers=alex)
    assert r.status_code == 200, r.text
    prev_cursor = r.json()["previous_cleared_through"]
    assert prev_cursor is None
    assert inbox(client, alex) == []
    assert len(inbox(client, alex, state="cleared")) == 2

    # Restoring a single row below cleared_through brings just that row back to active.
    r = client.post(f"{API}/inbox/restore", json={"event_ids": [ev_a]}, headers=alex)
    assert r.status_code == 200, r.text
    assert [e["event"]["id"] for e in inbox(client, alex)] == [ev_a]
    assert [e["event"]["id"] for e in inbox(client, alex, state="cleared")] == [ev_b]

    # Bulk undo reverts cleared_through back to None, restoring the remaining row too.
    r = client.post(f"{API}/inbox/restore", json={"cleared_through": prev_cursor}, headers=alex)
    assert r.status_code == 200, r.text
    assert len(inbox(client, alex)) == 2
    assert inbox(client, alex, state="cleared") == []
