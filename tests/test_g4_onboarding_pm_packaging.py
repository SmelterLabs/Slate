"""Tests for per-account timezones, starter workspace seed, templates, CSV import,
revocable ICS calendar feeds, and opt-in Caddy HTTPS packaging."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from conftest import API
from slate.models import Account, Source
from slate.service import accounts, attention, reminders, today
from slate.service.core import Actor

ROOT = Path(__file__).resolve().parents[1]


def _make_guest(client, alex, section_id: str, handle: str = "guest1", level: str = "edit"):
    acct = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()
    r = client.put(
        f"{API}/shares",
        json={
            "account_id": acct["id"],
            "scope_kind": "section",
            "scope_id": section_id,
            "level": level,
        },
        headers=alex,
    )
    assert r.status_code in (200, 201), r.text
    return acct, {"Authorization": f"Bearer {tok['token']}"}


# --- 1. Per-account timezone ---------------------------------------------------------------


def test_account_timezone_crud_and_validation(client, alex):
    # Initially inherits workspace timezone (America/Chicago in tests).
    me = client.get(f"{API}/me", headers=alex).json()
    assert me["account"]["timezone"] is None
    assert me["timezone"] == "America/Chicago"

    # Set own timezone via PATCH /me/prefs.
    r = client.patch(f"{API}/me/prefs", json={"timezone": "Asia/Tokyo"}, headers=alex)
    assert r.status_code == 200, r.text
    me = client.get(f"{API}/me", headers=alex).json()
    assert me["account"]["timezone"] == "Asia/Tokyo"
    assert me["timezone"] == "Asia/Tokyo"

    # Invalid IANA timezone is rejected.
    bad = client.patch(f"{API}/me/prefs", json={"timezone": "Mars/Olympus_Mons"}, headers=alex)
    assert bad.status_code == 422

    # Clearing via null falls back to workspace timezone.
    r = client.patch(f"{API}/me/prefs", json={"timezone": None}, headers=alex)
    assert r.status_code == 200, r.text
    me = client.get(f"{API}/me", headers=alex).json()
    assert me["account"]["timezone"] is None
    assert me["timezone"] == "America/Chicago"

    # Admin can create and update another account's timezone.
    created = client.post(
        f"{API}/accounts",
        json={
            "handle": "dev1",
            "display_name": "Dev One",
            "kind": "person",
            "timezone": "Europe/London",
        },
        headers=alex,
    )
    assert created.status_code == 201, created.text
    assert created.json()["timezone"] == "Europe/London"

    patched = client.patch(
        f"{API}/accounts/{created.json()['id']}",
        json={"timezone": "Pacific/Auckland"},
        headers=alex,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["timezone"] == "Pacific/Auckland"


def test_account_timezone_today_buckets_digest_and_quiet_hours(client, alex, todo, db):
    # Create two users: Tokyo (+09:00) and Los Angeles (-07:00 in Oct).
    tokyo_acct = client.post(
        f"{API}/accounts",
        json={
            "handle": "tokyo_u",
            "display_name": "Tokyo User",
            "kind": "person",
            "timezone": "Asia/Tokyo",
        },
        headers=alex,
    ).json()
    la_acct = client.post(
        f"{API}/accounts",
        json={
            "handle": "la_u",
            "display_name": "LA User",
            "kind": "person",
            "timezone": "America/Los_Angeles",
        },
        headers=alex,
    ).json()

    # At now = 2026-10-22T22:00:00Z, due_at = 2026-10-23T10:00:00Z:
    # - Tokyo (+09:00): now is Oct 23 07:00, due is Oct 23 19:00 -> TODAY
    # - LA (-07:00): now is Oct 22 15:00, due is Oct 23 03:00 -> TOMORROW (not in today)
    item = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Cross-tz task",
            "due_at": "2026-10-23T10:00:00Z",
            "assignees": ["tokyo_u", "la_u"],
        },
        headers=alex,
    ).json()

    now = datetime(2026, 10, 22, 22, 0, tzinfo=UTC)
    tokyo_day = today.today(db, tokyo_acct["id"], now=now)
    la_day = today.today(db, la_acct["id"], now=now)

    assert [i.id for i in tokyo_day["today"]] == [item["id"]]
    assert la_day["today"] == []

    # Digest at 2026-10-22T22:00:00Z:
    # - Tokyo is 07:00 on 2026-10-23 (matches default digest_hour=7) -> fires!
    # - LA is 15:00 on 2026-10-22, but has no tasks due on Oct 22 -> empty.
    tokyo_row = db.get(Account, tokyo_acct["id"])
    la_row = db.get(Account, la_acct["id"])
    assert tokyo_row is not None and la_row is not None
    tokyo_digest = reminders.digest_for(db, tokyo_row, now=now)
    la_digest = reminders.digest_for(db, la_row, now=now)
    assert tokyo_digest["date"] == "2026-10-23"
    assert tokyo_digest["counts"]["today"] == 1
    assert la_digest["date"] == "2026-10-22"
    assert la_digest["counts"]["today"] == 0

    # Quiet hours: 22:00-07:00.
    # At 2026-10-22T15:00:00Z:
    # - Tokyo (+09:00) is 00:00 (inside quiet hours -> held until 2026-10-22T22:00:00Z)
    # - LA (-07:00) is 08:00 (outside quiet hours -> None)
    accounts.set_prefs(
        db,
        Actor(tokyo_row.id, Source.api),
        {"quiet_hours": {"from": "22:00", "to": "07:00"}},
    )
    accounts.set_prefs(
        db,
        Actor(la_row.id, Source.api),
        {"quiet_hours": {"from": "22:00", "to": "07:00"}},
    )
    db.refresh(tokyo_row)
    db.refresh(la_row)
    check_at = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
    assert attention.quiet_until(tokyo_row, check_at) == datetime(2026, 10, 22, 22, 0, tzinfo=UTC)
    assert attention.quiet_until(la_row, check_at) is None


# --- 2. Starter workspace seed -------------------------------------------------------------


def test_bootstrap_seeds_starter_workspace_by_default(client):
    r = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}

    sections = client.get(f"{API}/sections", headers=headers).json()
    assert len(sections) == 1
    assert sections[0]["name"] == "Getting Started"

    lists_out = client.get(f"{API}/lists", headers=headers).json()
    assert len(lists_out) == 1
    assert lists_out[0]["name"] == "Onboarding"

    items_out = client.get(f"{API}/items", headers=headers).json()
    assert len(items_out) == 3


def test_bootstrap_can_opt_out_of_starter_seed(client):
    r = client.post(
        f"{API}/bootstrap",
        json={"handle": "alex", "display_name": "Alex", "seed_starter": False},
    )
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}

    assert client.get(f"{API}/sections", headers=headers).json() == []
    assert client.get(f"{API}/lists", headers=headers).json() == []
    assert client.get(f"{API}/items", headers=headers).json() == []


# --- 3. Saveable templates -----------------------------------------------------------------


def test_save_and_apply_task_and_list_templates(client, alex, todo):
    # Create a task with tags, checklist, and subtask.
    task = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Release checklist",
            "body_md": "Standard release steps",
            "priority": "high",
            "tags": ["release", "ops"],
        },
        headers=alex,
    ).json()
    client.post(
        f"{API}/items/{task['id']}/checklists",
        json={"name": "Pre-flight", "items": ["Run tests", "Tag version"]},
        headers=alex,
    )
    client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "parent_id": task["id"], "title": "Update changelog"},
        headers=alex,
    )

    # Save task as template.
    tpl = client.post(
        f"{API}/templates/from-item/{task['id']}",
        json={"name": "Release Template", "description": "Use for every release"},
        headers=alex,
    )
    assert tpl.status_code == 201, tpl.text
    tpl_data = tpl.json()
    assert tpl_data["kind"] == "task"
    assert tpl_data["data"]["priority"] == "high"
    assert set(tpl_data["data"]["tags"]) == {"release", "ops"}
    assert len(tpl_data["data"]["checklists"]) == 1
    assert len(tpl_data["data"]["subtasks"]) == 1

    # Apply task template to the same list with a custom title.
    applied = client.post(
        f"{API}/templates/{tpl_data['id']}/apply",
        json={"list_id": todo["id"], "title": "Release v1.0"},
        headers=alex,
    )
    assert applied.status_code == 201, applied.text
    out = applied.json()
    assert out["kind"] == "task"
    assert out["item_id"] is not None
    assert len(out["subtask_ids"]) == 1

    new_item = client.get(f"{API}/items/{out['item_id']}", headers=alex).json()
    assert new_item["title"] == "Release v1.0"
    assert new_item["priority"] == "high"
    cls = client.get(f"{API}/items/{out['item_id']}/checklists", headers=alex).json()
    assert len(cls) == 1
    assert [e["title"] for e in cls[0]["items"]] == ["Run tests", "Tag version"]

    # Save list as template and apply into a new section.
    list_tpl = client.post(
        f"{API}/templates/from-list/{todo['id']}",
        json={"name": "Sprint List Template"},
        headers=alex,
    )
    assert list_tpl.status_code == 201, list_tpl.text
    assert list_tpl.json()["kind"] == "list"

    sec2 = client.post(
        f"{API}/sections", json={"name": "Projects", "audience": "work"}, headers=alex
    ).json()
    applied_list = client.post(
        f"{API}/templates/{list_tpl.json()['id']}/apply",
        json={"section_id": sec2["id"], "name": "Sprint 42"},
        headers=alex,
    )
    assert applied_list.status_code == 201, applied_list.text
    assert applied_list.json()["kind"] == "list"
    assert applied_list.json()["list_id"] is not None
    assert len(applied_list.json()["item_ids"]) >= 1

    # Update and delete template.
    upd = client.patch(
        f"{API}/templates/{tpl_data['id']}", json={"name": "Renamed Template"}, headers=alex
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Renamed Template"

    deleted = client.delete(f"{API}/templates/{tpl_data['id']}", headers=alex)
    assert deleted.status_code == 204
    assert client.get(f"{API}/templates/{tpl_data['id']}", headers=alex).status_code == 404


def test_templates_enforce_guest_boundary(client, alex, todo):
    # Workspace-level template created by admin.
    ws_tpl = client.post(
        f"{API}/templates",
        json={
            "name": "Internal Playbook",
            "kind": "task",
            "data": {"title": "Secret internal task"},
        },
        headers=alex,
    ).json()

    # Private project section with a guest.
    proj = client.post(
        f"{API}/sections", json={"name": "Client Project", "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{proj['id']}", json={"private": True}, headers=alex)
    proj_list = client.post(
        f"{API}/lists", json={"section_id": proj["id"], "name": "Tasks"}, headers=alex
    ).json()
    _, gh = _make_guest(client, alex, proj["id"])

    # Guest cannot see workspace template.
    visible = client.get(f"{API}/templates", headers=gh).json()
    assert all(t["id"] != ws_tpl["id"] for t in visible)
    assert client.get(f"{API}/templates/{ws_tpl['id']}", headers=gh).status_code == 404

    # Guest cannot create a workspace-wide shared template.
    forbidden = client.post(
        f"{API}/templates",
        json={
            "name": "Guest Global",
            "kind": "task",
            "shared": True,
            "data": {"title": "Should fail"},
        },
        headers=gh,
    )
    assert forbidden.status_code == 403

    # Guest CAN save a task from their shared project as a section-scoped template and apply it.
    card = client.post(
        f"{API}/items", json={"list_id": proj_list["id"], "title": "Guest task"}, headers=gh
    ).json()
    gtpl = client.post(
        f"{API}/templates/from-item/{card['id']}", json={"name": "Guest Template"}, headers=gh
    )
    assert gtpl.status_code == 201, gtpl.text
    assert gtpl.json()["section_id"] == proj["id"]

    applied = client.post(
        f"{API}/templates/{gtpl.json()['id']}/apply",
        json={"list_id": proj_list["id"]},
        headers=gh,
    )
    assert applied.status_code == 201, applied.text


# --- 4. CSV import -------------------------------------------------------------------------


def test_csv_import_preview_validation_and_commit(client, alex, todo):
    csv_text = (
        "title,description,status,due_date,priority,tags,assignee\n"
        'Write spec,Draft v1,To Do,2026-11-01,high,"docs,planning",alex\n'
        "Ship build,Deploy release,In Progress,2026-11-05,urgent,release,alex\n"
        ",Missing title,To Do,not-a-date,bogus,,nobody\n"
    )
    prev = client.post(
        f"{API}/lists/{todo['id']}/import/csv/preview",
        json={"csv": csv_text},
        headers=alex,
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["total_rows"] == 3
    assert p["valid_rows"] == 2
    assert p["error_count"] == 4
    assert len(p["rows"]) == 3
    assert p["rows"][0]["valid"] is True
    assert p["rows"][2]["valid"] is False

    # Atomic refusal when skip_invalid=False.
    fail = client.post(
        f"{API}/lists/{todo['id']}/import/csv",
        json={"csv": csv_text, "skip_invalid": False},
        headers=alex,
    )
    assert fail.status_code == 422
    assert client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json() == []

    # Commit with skip_invalid=True imports the 2 valid rows.
    ok = client.post(
        f"{API}/lists/{todo['id']}/import/csv",
        json={"csv": csv_text, "skip_invalid": True},
        headers=alex,
    )
    assert ok.status_code == 201, ok.text
    res = ok.json()
    assert res["created_count"] == 2
    assert res["skipped_count"] == 1
    assert len(res["item_ids"]) == 2

    created = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    titles = {i["title"] for i in created}
    assert titles == {"Write spec", "Ship build"}


def test_csv_import_bounds_and_access(client, alex, todo):
    # Row cap (> 500 rows) is rejected.
    too_many = "title\n" + "\n".join(f"Task {i}" for i in range(501))
    r = client.post(
        f"{API}/lists/{todo['id']}/import/csv/preview", json={"csv": too_many}, headers=alex
    )
    assert r.status_code == 422

    # Guest with view-only access cannot import, and cannot assign a workspace agent.
    proj = client.post(
        f"{API}/sections", json={"name": "Shared", "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{proj['id']}", json={"private": True}, headers=alex)
    proj_list = client.post(
        f"{API}/lists", json={"section_id": proj["id"], "name": "Board"}, headers=alex
    ).json()
    _, viewer_h = _make_guest(client, alex, proj["id"], handle="viewer1", level="view")
    r_view = client.post(
        f"{API}/lists/{proj_list['id']}/import/csv",
        json={"csv": "title\nNope\n"},
        headers=viewer_h,
    )
    assert r_view.status_code == 403

    # Workspace agent must not be discoverable/assignable by a guest editor via CSV.
    client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "My Agent", "kind": "agent", "role": "member"},
        headers=alex,
    )
    _, editor_h = _make_guest(client, alex, proj["id"], handle="editor1", level="edit")
    prev_agent = client.post(
        f"{API}/lists/{proj_list['id']}/import/csv/preview",
        json={"csv": "title,assignee\nTask,my-agent\n"},
        headers=editor_h,
    )
    assert prev_agent.status_code == 200
    assert prev_agent.json()["valid_rows"] == 0
    assert prev_agent.json()["error_count"] == 1


# --- 5. Read-only ICS calendar feed --------------------------------------------------------


def test_ics_feed_lifecycle_rfc5545_and_guest_boundary(client, alex, todo):
    # Create dated tasks: one date-only, one timed, one undated.
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Submit report, Q4; final",
            "body_md": "Line one\nLine two",
            "due_at": "2026-11-10",
            "priority": "urgent",
            "assignees": ["alex"],
        },
        headers=alex,
    )
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Demo call",
            "due_at": "2026-11-11T15:30:00Z",
            "priority": "normal",
        },
        headers=alex,
    )
    client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Undated backlog"},
        headers=alex,
    )

    # Create revocable feed token.
    created = client.post(
        f"{API}/me/calendar-feeds", json={"label": "Phone Calendar"}, headers=alex
    )
    assert created.status_code == 201, created.text
    feed = created.json()
    assert feed["token"].startswith("slate_ics_")
    assert feed["url"].endswith(".ics")

    # Listing feeds never returns the secret token.
    listed = client.get(f"{API}/me/calendar-feeds", headers=alex).json()
    assert len(listed) == 1
    assert "token" not in listed[0]
    assert listed[0]["label"] == "Phone Calendar"

    # Fetch ICS without auth header.
    ics_resp = client.get(feed["url"])
    assert ics_resp.status_code == 200
    assert "text/calendar" in ics_resp.headers["content-type"]
    body = ics_resp.text
    assert "\r\n" in body
    assert "BEGIN:VCALENDAR\r\n" in body
    assert "VERSION:2.0\r\n" in body
    assert "END:VCALENDAR\r\n" in body
    assert "DTSTART;VALUE=DATE:20261110\r\n" in body
    assert "DTEND;VALUE=DATE:20261111\r\n" in body
    assert "DTSTART:20261111T153000Z\r\n" in body
    assert "DTEND:20261111T160000Z\r\n" in body
    assert r"SUMMARY:Submit report\, Q4\; final" in body
    assert "PRIORITY:1\r\n" in body
    assert "Undated backlog" not in body
    # RFC 5545 line length <= 75 octets.
    for line in body.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75

    # assigned_only=true filters to alex's assigned task only.
    mine_resp = client.get(f"{feed['url']}?assigned_only=true")
    assert mine_resp.status_code == 200
    assert "Submit report" in mine_resp.text
    assert "Demo call" not in mine_resp.text

    # Revoking stops the feed immediately.
    rev = client.delete(f"{API}/me/calendar-feeds/{feed['id']}", headers=alex)
    assert rev.status_code == 204
    assert client.get(feed["url"]).status_code == 404

    # Guest boundary: guest's ICS feed only includes tasks from their shared project.
    proj = client.post(
        f"{API}/sections", json={"name": "Guest Proj", "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{proj['id']}", json={"private": True}, headers=alex)
    proj_list = client.post(
        f"{API}/lists", json={"section_id": proj["id"], "name": "Deliverables"}, headers=alex
    ).json()
    client.post(
        f"{API}/items",
        json={"list_id": proj_list["id"], "title": "Guest deliverable", "due_at": "2026-11-12"},
        headers=alex,
    )
    _, gh = _make_guest(client, alex, proj["id"], handle="ics_guest")
    gfeed = client.post(f"{API}/me/calendar-feeds", json={}, headers=gh).json()
    gics = client.get(gfeed["url"])
    assert gics.status_code == 200
    assert "Guest deliverable" in gics.text
    assert "Submit report" not in gics.text
    assert "Demo call" not in gics.text


# --- 6. Opt-in HTTPS Compose profile -------------------------------------------------------


def test_compose_has_env_file_loopback_default_and_https_caddy_profile():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "env_file:" in compose
    assert "127.0.0.1:${SLATE_PORT:-8000}:8000" in compose
    assert 'profiles: ["https"]' in compose
    assert "caddy:2-alpine" in compose
    assert "./deploy/server/Caddyfile:/etc/caddy/Caddyfile:ro" in compose

    caddyfile = (ROOT / "deploy" / "server" / "Caddyfile").read_text(encoding="utf-8")
    assert "{$SLATE_DOMAIN}" in caddyfile
    assert "reverse_proxy slate:8000" in caddyfile
    assert "flush_interval -1" in caddyfile
