"""Workspace schedule settings: workspace timezone, default due time, and agent start time."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from slate import dates
from slate.api.schemas import ItemIn
from slate.service import accounts, workspace_settings
from slate.settings import Settings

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
    assert dates.early_date_only_due(datetime(2026, 11, 10, 8, 0, tzinfo=UTC)) is None
    assert dates.early_date_only_due(datetime(2026, 11, 10, 8, 15, tzinfo=UTC)) == due_dt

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
