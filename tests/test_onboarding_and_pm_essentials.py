"""Tests for G4 Step 1b: per-account timezones, starter workspace seed, saveable templates,
basic CSV import, read-only ICS calendar feeds, and opt-in Caddy HTTPS packaging."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import API
from slate import db
from slate.models import Account
from slate.service import attention, reminders, today


def _account(client: TestClient, alex: dict[str, str], handle: str, kind: str, role: str):
    r = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": kind, "role": role},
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


# --- 1. Per-account timezone ---------------------------------------------------------------


def test_per_account_timezone_affects_me_today_digest_and_quiet_hours(
    client: TestClient, alex: dict[str, str], todo: dict
) -> None:
    # Default /me timezone falls back to workspace SLATE_TIMEZONE (America/Chicago in tests)
    me0 = client.get(f"{API}/me", headers=alex).json()
    assert me0["account"]["timezone"] is None
    assert me0["timezone"] == "America/Chicago"

    # Invalid timezone refused with 422
    bad = client.put(f"{API}/me/timezone", json={"timezone": "Mars/Olympus"}, headers=alex)
    assert bad.status_code == 422

    # Set account timezone to Asia/Tokyo (UTC+9)
    ok = client.put(f"{API}/me/timezone", json={"timezone": "Asia/Tokyo"}, headers=alex)
    assert ok.status_code == 200, ok.text
    assert ok.json()["timezone"] == "Asia/Tokyo"

    me1 = client.get(f"{API}/me", headers=alex).json()
    assert me1["account"]["timezone"] == "Asia/Tokyo"
    assert me1["timezone"] == "Asia/Tokyo"

    # Quiet hours 22:00-07:00 in Asia/Tokyo: 14:30 UTC is 23:30 JST (inside quiet hours!)
    # whereas in America/Chicago (UTC-5/6) it would be 08:30/09:30 (outside quiet hours).
    client.patch(
        f"{API}/me/prefs",
        json={"quiet_hours": {"from": "22:00", "to": "07:00"}, "digest": True, "digest_hour": 8},
        headers=alex,
    )
    with db.SessionLocal() as session:
        acct = session.get(Account, me1["account"]["id"])
        assert acct is not None
        at_2330_jst = datetime(2026, 7, 10, 14, 30, tzinfo=UTC)
        until = attention.quiet_until(acct, at_2330_jst)
        assert until == datetime(2026, 7, 10, 22, 0, tzinfo=UTC)  # 07:00 JST next morning

        # Today day_ends_at uses Asia/Tokyo midnight (15:00 UTC), not Chicago midnight
        day = today.today(session, acct.id, now=at_2330_jst)
        assert day["day_ends_at"] == datetime(2026, 7, 10, 15, 0, tzinfo=UTC)

        # Create a task due today so digest has content
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Tokyo morning task",
            "due_at": "2026-07-11T01:00:00+00:00",
        },
        headers=alex,
    )
    with db.SessionLocal() as session:
        # 23:30 UTC on July 10 is 08:30 JST on July 11 (>= digest_hour 8)
        sent = reminders.send_digests(session, now=datetime(2026, 7, 10, 23, 30, tzinfo=UTC))
        assert sent == 1

    # Clearing timezone returns to workspace default
    cleared = client.put(f"{API}/me/timezone", json={"timezone": None}, headers=alex)
    assert cleared.status_code == 200
    assert cleared.json()["timezone"] is None
    assert client.get(f"{API}/me", headers=alex).json()["timezone"] == "America/Chicago"


# --- 2. Starter workspace seed -------------------------------------------------------------


def test_bootstrap_seeds_starter_workspace_by_default_and_can_opt_out(client: TestClient) -> None:
    r = client.post(
        f"{API}/bootstrap",
        json={"handle": "alex", "display_name": "Alex", "timezone": "UTC"},
    )
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    assert r.json()["account"]["timezone"] == "UTC"

    sections = client.get(f"{API}/sections", headers=headers).json()
    assert len(sections) == 1
    assert sections[0]["name"] == "Getting Started"

    lists = client.get(f"{API}/lists", headers=headers).json()
    assert len(lists) == 1
    assert lists[0]["name"] == "My First List"

    items = client.get(f"{API}/items", params={"list_id": lists[0]["id"]}, headers=headers).json()
    assert len(items) == 3
    assert {i["title"] for i in items} >= {"Welcome to Slate"}


# --- 3. Saveable task & list templates (with guest boundary) -------------------------------


def test_save_and_apply_task_and_list_templates_and_guest_boundary(
    client: TestClient, alex: dict[str, str], todo: dict
) -> None:
    # Create a rich source task with priority, tag, and checklist
    src = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Release checklist",
            "body_md": "Run release verification.",
            "priority": "high",
            "tags": ["release"],
        },
        headers=alex,
    ).json()
    client.post(
        f"{API}/items/{src['id']}/checklists",
        json={"name": "Steps", "items": ["Run tests", "Tag release"]},
        headers=alex,
    )

    # Save task template (shared)
    tpl = client.post(
        f"{API}/templates/from-item/{src['id']}",
        json={"name": "Release Task", "shared": True},
        headers=alex,
    )
    assert tpl.status_code == 201, tpl.text
    tpl_id = tpl.json()["id"]
    assert tpl.json()["kind"] == "task"
    assert tpl.json()["payload"]["tags"] == ["release"]
    assert len(tpl.json()["payload"]["checklists"]) == 1

    # Apply task template into todo list
    applied = client.post(
        f"{API}/templates/{tpl_id}/apply",
        json={"list_id": todo["id"], "name": "Release v1.0"},
        headers=alex,
    )
    assert applied.status_code == 201, applied.text
    new_item_id = applied.json()["item_id"]
    new_item = client.get(f"{API}/items/{new_item_id}", headers=alex).json()
    assert new_item["title"] == "Release v1.0"
    assert new_item["priority"] == "high"
    assert len(new_item["checklists"]) == 1
    assert [e["title"] for e in new_item["checklists"][0]["items"]] == ["Run tests", "Tag release"]

    # Save list template and apply it into a section
    ltpl = client.post(
        f"{API}/templates/from-list/{todo['id']}",
        json={"name": "Sprint List", "shared": True, "include_tasks": True},
        headers=alex,
    )
    assert ltpl.status_code == 201, ltpl.text
    sec_id = todo["section_id"]
    applied_list = client.post(
        f"{API}/templates/{ltpl.json()['id']}/apply",
        json={"section_id": sec_id, "name": "Sprint 2"},
        headers=alex,
    )
    assert applied_list.status_code == 201, applied_list.text
    assert len(applied_list.json()["item_ids"]) == 2

    # Guest boundary: guest cannot see shared workspace templates or create shared templates
    guest, gh = _account(client, alex, "guest", "person", "guest")
    assert client.get(f"{API}/templates", headers=gh).json() == []
    assert client.get(f"{API}/templates/{tpl_id}", headers=gh).status_code == 404
    assert (
        client.post(
            f"{API}/templates/{tpl_id}/apply", json={"list_id": todo["id"]}, headers=gh
        ).status_code
        == 404
    )

    # Share a project with the guest so guest can save a private (non-shared) template
    proj = client.post(
        f"{API}/sections", json={"name": "Client", "audience": "work"}, headers=alex
    ).json()
    client.patch(f"{API}/sections/{proj['id']}", json={"private": True}, headers=alex)
    plist = client.post(
        f"{API}/lists", json={"section_id": proj["id"], "name": "Tasks"}, headers=alex
    ).json()
    client.put(
        f"{API}/shares",
        json={
            "account_id": guest["id"],
            "scope_kind": "section",
            "scope_id": proj["id"],
            "level": "edit",
        },
        headers=alex,
    )
    gitem = client.post(
        f"{API}/items", json={"list_id": plist["id"], "title": "Guest task"}, headers=gh
    ).json()
    # Guest cannot create a shared template
    assert (
        client.post(
            f"{API}/templates/from-item/{gitem['id']}",
            json={"name": "Bad Shared", "shared": True},
            headers=gh,
        ).status_code
        == 403
    )
    # Guest can create and delete their own private template
    gtpl = client.post(
        f"{API}/templates/from-item/{gitem['id']}",
        json={"name": "My Private", "shared": False},
        headers=gh,
    )
    assert gtpl.status_code == 201
    assert len(client.get(f"{API}/templates", headers=gh).json()) == 1
    assert client.delete(f"{API}/templates/{gtpl.json()['id']}", headers=gh).status_code == 204


# --- 4. Basic CSV import -------------------------------------------------------------------


def test_csv_import_preview_commit_validation_and_access(
    client: TestClient, alex: dict[str, str], todo: dict
) -> None:
    csv_ok = (
        "title,description,status,due_date,priority,tags,assignee\n"
        'Ship docs,"Write setup guide",In progress,2026-12-20,high,"docs, launch",alex\n'
        "Fix bug,Edge case,,2026-12-22,normal,backend,\n"
    )
    prev = client.post(
        f"{API}/lists/{todo['id']}/import/csv/preview",
        json={"csv": csv_ok},
        headers=alex,
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["total_rows"] == 2
    assert prev.json()["valid_rows"] == 2
    assert prev.json()["errors"] == []

    # Commit import
    imp = client.post(
        f"{API}/lists/{todo['id']}/import/csv",
        json={"csv": csv_ok},
        headers=alex,
    )
    assert imp.status_code == 201, imp.text
    assert imp.json()["created"] == 2
    assert imp.json()["skipped"] == 0
    items = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    by_title = {i["title"]: i for i in items}
    assert by_title["Ship docs"]["priority"] == "high"
    assert by_title["Ship docs"]["status"]["name"] == "In progress"
    assert set(by_title["Ship docs"]["tags"]) == {"docs", "launch"}

    # Invalid row rejected when skip_invalid=False, skipped when skip_invalid=True
    csv_bad = "title,priority,due_date\nGood row,low,2026-12-25\nBad row,invalid-prio,not-a-date\n"
    assert (
        client.post(
            f"{API}/lists/{todo['id']}/import/csv",
            json={"csv": csv_bad, "skip_invalid": False},
            headers=alex,
        ).status_code
        == 422
    )
    imp_skip = client.post(
        f"{API}/lists/{todo['id']}/import/csv",
        json={"csv": csv_bad, "skip_invalid": True},
        headers=alex,
    )
    assert imp_skip.status_code == 201, imp_skip.text
    assert imp_skip.json()["created"] == 1
    assert imp_skip.json()["skipped"] == 1
    assert len(imp_skip.json()["errors"]) == 2

    # Unauthorized guest cannot import into alex's list
    _, gh = _account(client, alex, "guest", "person", "guest")
    assert (
        client.post(
            f"{API}/lists/{todo['id']}/import/csv",
            json={"csv": csv_ok},
            headers=gh,
        ).status_code
        == 404
    )


# --- 5. Read-only ICS calendar feed (with guest boundary) ----------------------------------


def test_ics_calendar_feed_lifecycle_and_guest_isolation(
    client: TestClient, alex: dict[str, str], todo: dict
) -> None:
    # Initially inactive
    st0 = client.get(f"{API}/me/calendar-feed", headers=alex).json()
    assert st0["active"] is False

    # Create a dated task in alex's private list
    client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Board review, Q4; urgent",
            "body_md": "Prepare slides\nLine 2",
            "due_at": "2026-12-20",
        },
        headers=alex,
    )

    # Create feed URL
    created = client.post(f"{API}/me/calendar-feed", headers=alex)
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    assert token.startswith("cal_")

    # Fetch ICS without auth header
    ics_resp = client.get(f"{API}/feeds/ics/{token}")
    assert ics_resp.status_code == 200, ics_resp.text
    assert "text/calendar" in ics_resp.headers["content-type"]
    body = ics_resp.text
    assert "BEGIN:VCALENDAR\r\n" in body
    assert "BEGIN:VEVENT\r\n" in body
    assert "DTSTART;VALUE=DATE:20261220\r\n" in body
    assert "SUMMARY:Board review\\, Q4\\; urgent\r\n" in body
    assert "END:VCALENDAR\r\n" in body

    # Guest feed never leaks alex's tasks or workspace agents
    guest, gh = _account(client, alex, "guest", "person", "guest")
    gfeed = client.post(f"{API}/me/calendar-feed", headers=gh)
    assert gfeed.status_code == 201
    g_ics = client.get(f"{API}/feeds/ics/{gfeed.json()['token']}")
    assert g_ics.status_code == 200
    assert "Board review" not in g_ics.text

    # Revoking feed invalidates the token immediately
    assert client.delete(f"{API}/me/calendar-feed", headers=alex).status_code == 204
    assert client.get(f"{API}/feeds/ics/{token}").status_code == 404
    assert client.get(f"{API}/me/calendar-feed", headers=alex).json()["active"] is False


# --- 6. Opt-in Caddy HTTPS compose profile -------------------------------------------------


def test_compose_has_env_file_and_opt_in_https_caddy_profile() -> None:
    root = Path(__file__).resolve().parents[1]
    compose = (root / "compose.yaml").read_text(encoding="utf-8")
    caddyfile = (root / "deploy" / "server" / "Caddyfile").read_text(encoding="utf-8")
    assert "env_file:" in compose
    assert "127.0.0.1:${SLATE_PORT:-8000}:8000" in compose
    assert 'profiles: ["https"]' in compose
    assert "caddy:2-alpine" in compose
    assert "flush_interval -1" in caddyfile
    assert "{$SLATE_DOMAIN}" in caddyfile


def test_csv_import_and_list_template_apply_are_atomic(
    client: TestClient, alex: dict[str, str], todo: dict, monkeypatch
) -> None:
    from slate.service import items as items_svc
    from slate.service.errors import Invalid

    # 1. CSV import rolls back earlier rows if a later row fails during create_item
    orig_create = items_svc.create_item
    calls = 0

    def fail_on_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise Invalid("simulated mid-import failure")
        return orig_create(*args, **kwargs)

    monkeypatch.setattr(items_svc, "create_item", fail_on_second)
    r_csv = client.post(
        f"{API}/lists/{todo['id']}/import/csv",
        json={"csv": "title\nRow one\nRow two\n"},
        headers=alex,
    )
    assert r_csv.status_code == 422
    assert client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json() == []

    # 2. List template apply rolls back the created list and earlier tasks on mid-apply failure
    monkeypatch.setattr(items_svc, "create_item", orig_create)
    client.post(f"{API}/items", json={"list_id": todo["id"], "title": "T1"}, headers=alex)
    client.post(f"{API}/items", json={"list_id": todo["id"], "title": "T2"}, headers=alex)
    tpl = client.post(
        f"{API}/templates/from-list/{todo['id']}",
        json={"name": "Atomic List", "include_tasks": True},
        headers=alex,
    ).json()

    lists_before = len(client.get(f"{API}/lists", headers=alex).json())
    calls = 0
    monkeypatch.setattr(items_svc, "create_item", fail_on_second)
    r_apply = client.post(
        f"{API}/templates/{tpl['id']}/apply",
        json={"section_id": todo["section_id"], "name": "Should Roll Back"},
        headers=alex,
    )
    assert r_apply.status_code == 422
    assert len(client.get(f"{API}/lists", headers=alex).json()) == lists_before
