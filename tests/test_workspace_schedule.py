"""Workspace schedule settings: workspace timezone, default due time, and agent start time."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from slate import dates
from slate.api.schemas import ItemIn
from slate.models import Event, Source
from slate.service import accounts, items, lists, sections, work, workspace_settings
from slate.service.core import Actor
from slate.settings import Settings

ROOT = Path(__file__).resolve().parents[1]

API = "/api/v1"


def test_workspace_schedule_defaults_and_updates(client, alex, make_account, todo, db):
    _, agent_headers = make_account("my-agent", ("admin",), kind="agent")
    # Defaults match 17:00 and 06:00.
    r = client.get(f"{API}/settings/schedule", headers=alex)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["default_due_time"] == "17:00"
    assert body["agent_start_time"] == "06:00"
    assert body["timezone"] == dates.workspace_timezone()

    # Non-admin / agent is refused.
    assert client.get(f"{API}/settings/schedule", headers=agent_headers).status_code == 403
    assert (
        client.put(
            f"{API}/settings/schedule",
            json={"default_due_time": "14:00"},
            headers=agent_headers,
        ).status_code
        == 403
    )

    # Invalid values are rejected.
    assert (
        client.put(
            f"{API}/settings/schedule",
            json={"default_due_time": "25:00"},
            headers=alex,
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"{API}/settings/schedule",
            json={"timezone": "Not/A_Zone"},
            headers=alex,
        ).status_code
        == 422
    )

    # Admin person updates default due time, agent start time, and timezone.
    r = client.put(
        f"{API}/settings/schedule",
        json={
            "timezone": "Europe/London",
            "default_due_time": "14:30",
            "agent_start_time": "08:15",
        },
        headers=alex,
    )
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["timezone"] == "Europe/London"
    assert updated["default_due_time"] == "14:30"
    assert updated["agent_start_time"] == "08:15"

    # /me exposes the new schedule defaults and workspace timezone.
    me = client.get(f"{API}/me", headers=alex).json()
    assert me["timezone"] == "Europe/London"
    assert me["default_due_time"] == "14:30"
    assert me["agent_start_time"] == "08:15"

    # Date-only due dates use the configured default_due_time in the configured workspace timezone.
    created = client.post(
        f"{API}/items",
        json={"title": "Check schedule", "list_id": todo["id"], "due_at": "2026-11-10"},
        headers=alex,
    ).json()
    assert created["due_date_only"] is True
    assert created["due_at"] == "2026-11-10T14:30:00Z"

    # Date-only agent start time uses the configured agent_start_time.
    due_dt = datetime(2026, 11, 10, 14, 30, tzinfo=UTC)
    assert dates.run_at(due_dt, True) == datetime(2026, 11, 10, 8, 15, tzinfo=UTC)
    assert due_dt >= dates.date_only_run_cutoff(datetime(2026, 11, 10, 8, 0, tzinfo=UTC))
    assert due_dt < dates.date_only_run_cutoff(datetime(2026, 11, 10, 8, 15, tzinfo=UTC))

    # Startup sync restores the saved schedule after a reset.
    dates.reset_workspace_defaults()
    workspace_settings.sync_from_db(db)
    assert dates.workspace_timezone() == "Europe/London"
    assert dates.format_hhmm(dates.default_due_time()) == "14:30"
    assert dates.format_hhmm(dates.agent_start_time()) == "08:15"


def test_due_at_schema_description_uses_workspace_time():
    desc = ItemIn.model_fields["due_at"].description or ""
    assert "CT" not in desc
    assert "workspace" in desc.lower()


def test_bootstrap_sets_workspace_timezone_when_server_uses_default(db, monkeypatch):
    # Server without explicit SLATE_TIMEZONE: first-run setup zone becomes workspace zone.
    monkeypatch.delenv("SLATE_TIMEZONE", raising=False)
    default_settings = Settings(_env_file=None)
    assert not default_settings.timezone_explicit
    monkeypatch.setattr(workspace_settings, "settings", default_settings)
    monkeypatch.setattr(dates, "settings", default_settings)
    dates.reset_workspace_defaults()

    account, _, _ = accounts.bootstrap(
        db,
        handle="alex",
        display_name="Alex",
        timezone="Europe/Berlin",
        seed_starter=False,
    )
    assert account.timezone == "Europe/Berlin"
    assert dates.workspace_timezone() == "Europe/Berlin"
    assert workspace_settings.get_schedule(db)["timezone"] == "Europe/Berlin"

    # Reloading from DB keeps the bootstrapped workspace timezone.
    dates.reset_workspace_defaults()
    workspace_settings.sync_from_db(db)
    assert dates.workspace_zone() == ZoneInfo("Europe/Berlin")


def test_bootstrap_keeps_explicit_server_timezone(db, monkeypatch):
    # Server with an explicit SLATE_TIMEZONE: bootstrap keeps it as the workspace zone.
    explicit_settings = Settings(_env_file=None, timezone="America/New_York")
    assert explicit_settings.timezone_explicit
    monkeypatch.setattr(workspace_settings, "settings", explicit_settings)
    monkeypatch.setattr(dates, "settings", explicit_settings)
    dates.reset_workspace_defaults()

    account, _, _ = accounts.bootstrap(
        db,
        handle="alex",
        display_name="Alex",
        timezone="Europe/Berlin",
        seed_starter=False,
    )
    assert account.timezone == "Europe/Berlin"
    assert dates.workspace_timezone() == "America/New_York"
    assert workspace_settings.get_schedule(db)["timezone"] == "America/New_York"


def test_a_blank_server_timezone_is_not_a_choice(monkeypatch):
    # Compose passes SLATE_TIMEZONE blank when .env names none: first-run setup still decides.
    monkeypatch.setenv("SLATE_TIMEZONE", "")
    blank = Settings(_env_file=None)
    assert blank.timezone == "UTC" and not blank.timezone_explicit
    monkeypatch.setenv("SLATE_TIMEZONE", "UTC")
    assert Settings(_env_file=None).timezone_explicit  # UTC named on purpose is kept


@pytest.mark.parametrize("name", ["compose.yaml", "env.example", "deploy/server/env.example"])
def test_the_shipped_setup_names_no_timezone(name):
    """The recommended install leaves the zone to first-run setup: no file it ships sets one."""
    set_lines = [
        line.strip()
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("SLATE_TIMEZONE")
    ]
    assert set_lines in ([], ["SLATE_TIMEZONE: ${SLATE_TIMEZONE:-}"])


def _agent_board(db):
    alex, _, _ = accounts.bootstrap(db, handle="alex", display_name="Alex", seed_starter=False)
    actor = Actor(account_id=alex.id, source=Source.api)
    agent = accounts.create_account(
        db, actor, handle="my-agent", display_name="Agent", kind="agent"
    )
    section = sections.create_section(db, actor, name="Ops", audience="ai")
    todo = lists.create_list(db, actor, section_id=section.id, name="Todo")

    def takeable(local: str) -> set[str]:
        now = datetime.fromisoformat(local).replace(tzinfo=dates.workspace_zone())
        q = work.eligible(db, agent.id, now=now.astimezone(UTC)).with_only_columns(work.Item.id)
        return set(db.scalars(q))

    return actor, todo, takeable


def test_a_new_default_due_time_keeps_the_day_and_the_agent_start(db):
    actor, todo, takeable = _agent_board(db)
    dated = items.create_item(
        db, actor, list_id=todo.id, title="Dated", due_at="2027-01-11", assignees=["my-agent"]
    )
    timed = items.create_item(db, actor, list_id=todo.id, title="Timed", due_at="2027-01-11T17:00")
    timed_due = timed.due_at
    assert takeable("2027-01-11T09:00") == {dated.id}

    workspace_settings.set_schedule(db, actor, default_due_time="14:30")
    db.refresh(dated)
    db.refresh(timed)
    local = dated.due_at.astimezone(dates.workspace_zone())
    assert (local.date().isoformat(), local.strftime("%H:%M")) == ("2027-01-11", "14:30")
    assert timed.due_at == timed_due  # a time given on purpose stays
    assert takeable("2027-01-11T05:59") == set()
    assert takeable("2027-01-11T09:00") == {dated.id}

    # Recorded as its own event, not an edit of the due date (no news, not "postponed").
    moved = db.scalars(select(Event).where(Event.item_id == dated.id, Event.field == "due_at"))
    assert [ev.type for ev in moved] == ["item.due_realigned"]


def test_a_new_workspace_zone_keeps_the_due_day(db):
    actor, todo, takeable = _agent_board(db)
    dated = items.create_item(
        db, actor, list_id=todo.id, title="Dated", due_at="2027-01-11", assignees=["my-agent"]
    )
    workspace_settings.set_schedule(db, actor, timezone="Asia/Tokyo")
    db.refresh(dated)
    assert dated.due_at == datetime(2027, 1, 11, 17, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    assert takeable("2027-01-11T05:59") == set()
    assert takeable("2027-01-11T06:00") == {dated.id}

    # Changing only the agent start time moves no due date.
    workspace_settings.set_schedule(db, actor, agent_start_time="08:00")
    realigned = select(Event).where(Event.type == "item.due_realigned")
    assert len(db.scalars(realigned).all()) == 1


def test_a_due_time_before_the_agent_start_does_not_open_early(db):
    actor, todo, takeable = _agent_board(db)
    workspace_settings.set_schedule(db, actor, default_due_time="05:00")
    dated = items.create_item(
        db, actor, list_id=todo.id, title="Dated", due_at="2027-01-11", assignees=["my-agent"]
    )
    assert takeable("2027-01-11T05:30") == set()
    assert takeable("2027-01-11T06:00") == {dated.id}


def test_the_board_reads_the_realigned_due_date(client, alex, todo):
    item = client.post(
        f"{API}/items",
        json={"title": "Dated", "list_id": todo["id"], "due_at": "2027-01-11"},
        headers=alex,
    ).json()
    client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex)  # warm the cache
    r = client.put(f"{API}/settings/schedule", json={"timezone": "Asia/Tokyo"}, headers=alex)
    assert r.status_code == 200, r.text
    listed = client.get(f"{API}/items", params={"list_id": todo["id"]}, headers=alex).json()
    rows = listed["items"] if isinstance(listed, dict) else listed
    assert [row["due_at"] for row in rows if row["id"] == item["id"]] == ["2027-01-11T08:00:00Z"]
