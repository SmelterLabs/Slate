"""Workspace schedule settings: workspace timezone, default due time, and agent start time.

Stored in `workspace_settings` under `workspace.schedule`. Defaults are `SLATE_TIMEZONE` (UTC
unless configured on the server), `17:00` for date-only due dates, and `06:00` for date-only
agent starts and parked-card returns. First-run setup saves its chosen timezone here unless
the server already configured `SLATE_TIMEZONE`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from slate import dates
from slate.models import Account, AccountKind, Role, WorkspaceSetting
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
    row = session.get(WorkspaceSetting, KEY)
    before = dict(row.value_json) if row is not None and isinstance(row.value_json, dict) else {}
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

    resolved = _resolved(after)
    with apply_change(session, actor) as cx:
        if row is None:
            row = WorkspaceSetting(key=KEY, value_json=after)
            session.add(row)
        else:
            row.value_json = after
        cx.record(
            "settings.changed",
            field=KEY,
            before=_resolved(before),
            after=resolved,
            covers=[row],
        )

    dates.configure_workspace(
        timezone=resolved["timezone"],
        default_due_time=resolved["default_due_time"],
        agent_start_time=resolved["agent_start_time"],
    )
    return resolved
