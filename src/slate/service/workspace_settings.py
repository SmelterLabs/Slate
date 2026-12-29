"""Workspace schedule settings: workspace timezone, default due time, and agent start time.

Stored in `workspace_settings` under `workspace.schedule`. Defaults are `SLATE_TIMEZONE` (UTC
unless configured on the server), `17:00` for date-only due dates, and `06:00` for date-only
agent starts and parked-card returns. First-run setup saves its chosen timezone here unless
the server already configured `SLATE_TIMEZONE`.

A date-only due date is stored as an instant: its day at the default due time in the workspace
zone. So a change to either moves every stored date-only due date with it (`_realign_date_only`),
and each task keeps the calendar day it was given.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate import dates
from slate.models import Account, AccountKind, Item, Role, WorkspaceSetting
from slate.service.core import Actor, Change, apply_change
from slate.service.errors import Forbidden
from slate.settings import settings

KEY = "workspace.schedule"
_UNSET: Any = object()


def _stored(session: Session) -> dict[str, Any]:
    row = session.get(WorkspaceSetting, KEY)
    if row is None or not isinstance(row.value_json, dict):
        return {}
    return dict(row.value_json)


def _resolved(raw: dict[str, Any]) -> dict[str, Any]:
    raw_tz = raw.get("timezone")
    tz = raw_tz if isinstance(raw_tz, str) and raw_tz else None
    due = (
        raw.get("default_due_time")
        if isinstance(raw.get("default_due_time"), str)
        else dates.format_hhmm(dates.DEFAULT_DATE_ONLY_AT)
    )
    start = (
        raw.get("agent_start_time")
        if isinstance(raw.get("agent_start_time"), str)
        else dates.format_hhmm(dates.DEFAULT_AGENT_RUN_AT)
    )
    return {
        "timezone": tz or settings.timezone,
        "timezone_from_env": settings.timezone_explicit,
        "default_due_time": due,
        "agent_start_time": start,
    }


def get_schedule(session: Session) -> dict[str, Any]:
    """Read the effective workspace timezone and default clock times."""
    return _resolved(_stored(session))


def sync_from_db(session: Session) -> dict[str, Any]:
    """Load saved workspace schedule settings into `slate.dates` (called at startup)."""
    resolved = get_schedule(session)
    dates.configure_workspace(
        timezone=resolved["timezone"],
        default_due_time=resolved["default_due_time"],
        agent_start_time=resolved["agent_start_time"],
    )
    return resolved


def apply_bootstrap_timezone(session: Session, cx: Change, timezone: str | None) -> None:
    """Save the first-run setup timezone as the workspace zone when the server has not already
    configured `SLATE_TIMEZONE`."""
    if not timezone or settings.timezone_explicit:
        return
    row = session.get(WorkspaceSetting, KEY)
    existing = dict(row.value_json) if row is not None and isinstance(row.value_json, dict) else {}
    if existing.get("timezone"):
        return
    new_val = {**existing, "timezone": timezone}
    if row is None:
        row = WorkspaceSetting(key=KEY, value_json=new_val)
        session.add(row)
        cx.record("settings.changed", field=KEY, before=None, after=new_val, covers=[row])
    else:
        before = dict(existing)
        row.value_json = new_val
        cx.record("settings.changed", field=KEY, before=before, after=new_val, covers=[row])
    dates.configure_workspace(timezone=timezone)


def _realign_date_only(
    session: Session, cx: Change, old_timezone: str, new: dict[str, Any]
) -> None:
    """Move every stored date-only due date to its same calendar day at the new default due
    time in the new zone. Recorded as `item.due_realigned`, which is not an edit of the due
    date: nobody is notified and the task does not count as postponed."""
    old_zone, new_zone = ZoneInfo(old_timezone), ZoneInfo(new["timezone"])
    at = dates.validate_hhmm(new["default_due_time"])
    items = session.scalars(select(Item).where(Item.due_date_only, Item.due_at.is_not(None)))
    for item in items.all():
        day = item.due_at.astimezone(old_zone).date()
        due = datetime.combine(day, at, tzinfo=new_zone).astimezone(UTC)
        if due != item.due_at:
            was = item.due_at
            cx.derive(item, "item.due_realigned", field="due_at", before=was, after=due, due_at=due)


def _require_admin_person(session: Session, actor: Actor) -> None:
    account = session.get(Account, actor.account_id)
    if (
        account is None
        or account.kind != AccountKind.person
        or account.role not in (Role.owner, Role.admin)
    ):
        raise Forbidden("only an owner or admin person may change workspace schedule settings")


def set_schedule(
    session: Session,
    actor: Actor,
    *,
    timezone: str | None = _UNSET,
    default_due_time: str | None = _UNSET,
    agent_start_time: str | None = _UNSET,
) -> dict[str, Any]:
    """Update workspace timezone, default due time, and/or agent start time (admin person only)."""
    _require_admin_person(session, actor)
    with apply_change(session, actor) as cx:
        row = session.get(WorkspaceSetting, KEY, populate_existing=True)
        before = (
            dict(row.value_json) if row is not None and isinstance(row.value_json, dict) else {}
        )
        after = dict(before)

        if timezone is not _UNSET:
            cleaned_tz = dates.validate_timezone(timezone)
            if cleaned_tz is None:
                after.pop("timezone", None)
            else:
                after["timezone"] = cleaned_tz

        if default_due_time is not _UNSET:
            if default_due_time is None:
                after.pop("default_due_time", None)
            else:
                after["default_due_time"] = dates.format_hhmm(
                    dates.validate_hhmm(default_due_time, "default_due_time")
                )

        if agent_start_time is not _UNSET:
            if agent_start_time is None:
                after.pop("agent_start_time", None)
            else:
                after["agent_start_time"] = dates.format_hhmm(
                    dates.validate_hhmm(agent_start_time, "agent_start_time")
                )

        was, resolved = _resolved(before), _resolved(after)
        if row is None:
            row = WorkspaceSetting(key=KEY, value_json=after)
            session.add(row)
        else:
            row.value_json = after
        cx.record(
            "settings.changed",
            field=KEY,
            before=was,
            after=resolved,
            covers=[row],
        )
        if (was["timezone"], was["default_due_time"]) != (
            resolved["timezone"],
            resolved["default_due_time"],
        ):
            _realign_date_only(session, cx, was["timezone"], resolved)

    dates.configure_workspace(
        timezone=resolved["timezone"],
        default_due_time=resolved["default_due_time"],
        agent_start_time=resolved["agent_start_time"],
    )
    return resolved
