"""Date input rules shared by REST and MCP.

`due_at` (and `start_at`) accept ISO 8601 or a date-only `YYYY-MM-DD`, which means the
workspace's default due time (17:00 by default) that day. A naive ISO datetime is read in the
workspace timezone too (from workspace settings or `SLATE_TIMEZONE`), never as UTC. Everything
is stored as aware UTC.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from slate.service.errors import Invalid
from slate.settings import settings

DEFAULT_DATE_ONLY_AT = time(17, 0)
DEFAULT_AGENT_RUN_AT = time(6, 0)

LOCAL = ZoneInfo(settings.timezone)
DATE_ONLY_AT = DEFAULT_DATE_ONLY_AT
# An agent's task with a date-only due date runs at this local time that morning (06:00 by
# default), so "due today" means done by the time you look. A due date with a time runs at that
# time. Parked cards also return at this local time.
AGENT_RUN_AT = DEFAULT_AGENT_RUN_AT
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HHMM = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


# The last year a date may fall in: one year short of datetime's limit, so the day, week and
# reminder arithmetic done on a stored date never overflows.
MAX_YEAR = 9998


def validate_hhmm(value: str, label: str = "time") -> time:
    """Validate a 24-hour HH:MM string (00:00 to 23:59) and return a `time`."""
    cleaned = value.strip() if isinstance(value, str) else ""
    if not _HHMM.match(cleaned):
        raise Invalid(f"{label} must be in 24-hour HH:MM format (00:00 to 23:59)")
    hour, minute = cleaned.split(":")
    return time(int(hour), int(minute))


def format_hhmm(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


def workspace_zone() -> ZoneInfo:
    return LOCAL


def workspace_timezone() -> str:
    return LOCAL.key


def default_due_time() -> time:
    return DATE_ONLY_AT


def agent_start_time() -> time:
    return AGENT_RUN_AT


def configure_workspace(
    *,
    timezone: str | None = None,
    default_due_time: str | time | None = None,
    agent_start_time: str | time | None = None,
) -> None:
    """Update the process-wide workspace timezone and default clock times."""
    global LOCAL, DATE_ONLY_AT, AGENT_RUN_AT
    if timezone is not None:
        cleaned = validate_timezone(timezone)
        LOCAL = ZoneInfo(cleaned or settings.timezone)
    if default_due_time is not None:
        DATE_ONLY_AT = (
            default_due_time
            if isinstance(default_due_time, time)
            else validate_hhmm(default_due_time, "default_due_time")
        )
    if agent_start_time is not None:
        AGENT_RUN_AT = (
            agent_start_time
            if isinstance(agent_start_time, time)
            else validate_hhmm(agent_start_time, "agent_start_time")
        )


def reset_workspace_defaults() -> None:
    """Restore module defaults from `settings.timezone`, 17:00, and 06:00."""
    global LOCAL, DATE_ONLY_AT, AGENT_RUN_AT
    LOCAL = ZoneInfo(settings.timezone)
    DATE_ONLY_AT = DEFAULT_DATE_ONLY_AT
    AGENT_RUN_AT = DEFAULT_AGENT_RUN_AT


def parse_when(value: str | datetime | None) -> datetime | None:
    """ISO 8601 or date-only string -> aware UTC datetime. None passes through. Anything else,
    or a date outside years 1-9998, is `Invalid`."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            if _DATE_ONLY.match(text):
                dt = datetime.combine(date.fromisoformat(text), DATE_ONLY_AT)
            else:
                dt = datetime.fromisoformat(text)
        except ValueError:
            raise _not_a_date(value) from None
    else:
        raise _not_a_date(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL)
    try:
        out = dt.astimezone(UTC)
    except OverflowError:
        out = None
    if out is None or out.year > MAX_YEAR:
        raise Invalid(f"'{value}' is out of range: dates run from year 1 to {MAX_YEAR}")
    return out


def _not_a_date(value: object) -> Invalid:
    return Invalid(
        f"'{value}' is not a date: use ISO 8601 (2026-10-23T17:00:00-05:00) "
        f"or a date-only YYYY-MM-DD (means {format_hhmm(DATE_ONLY_AT)} workspace time)"
    )


def validate_timezone(tz_name: str | None) -> str | None:
    """Validate an optional IANA timezone name; None or blank clears it."""
    if tz_name is None:
        return None
    cleaned = tz_name.strip()
    if not cleaned:
        return None
    if len(cleaned) > 64:
        raise Invalid("timezone name must be at most 64 characters")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        raise Invalid(f"unknown IANA timezone '{cleaned}'") from None
    return cleaned


def zone_for(tz_name: str | None) -> ZoneInfo:
    """Resolve an optional IANA timezone name, falling back to the workspace `LOCAL` zone."""
    if not tz_name:
        return LOCAL
    try:
        return ZoneInfo(tz_name.strip())
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return LOCAL


def local_today(now: datetime | None = None, tz: ZoneInfo | None = None) -> date:
    """The calendar day containing `now` in `tz` (default: workspace timezone)."""
    return (now or datetime.now(UTC)).astimezone(tz or LOCAL).date()


def local_day_bounds(now: datetime, tz: ZoneInfo | None = None) -> tuple[datetime, datetime]:
    """[start, end) of the calendar day containing `now` in `tz` (default: workspace), in UTC."""
    zone = tz or LOCAL
    local = now.astimezone(zone).date()
    start = datetime.combine(local, time(0), tzinfo=zone)
    end = datetime.combine(local + timedelta(days=1), time(0), tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def is_date_only_input(value: object) -> bool:
    """Was this due value given without a time (a bare `YYYY-MM-DD`)? Sets `due_date_only`."""
    return isinstance(value, str) and bool(_DATE_ONLY.match(value.strip()))


def run_at(due_at: datetime, date_only: bool) -> datetime:
    """When an agent's task with this due date runs by itself: `AGENT_RUN_AT` workspace time on
    the due day for a date-only due date (`items.due_date_only`), else the due time itself."""
    if not date_only:
        return due_at
    day = due_at.astimezone(LOCAL).date()
    return datetime.combine(day, AGENT_RUN_AT, tzinfo=LOCAL).astimezone(UTC)


def overdue_at(due_at: datetime, date_only: bool) -> datetime:
    """When a task becomes overdue: midnight at the end of the due day (start of the next
    workspace day) for a date-only due date (`items.due_date_only`), else `due_at`."""
    if not date_only:
        return due_at
    day = due_at.astimezone(LOCAL).date()
    return datetime.combine(day + timedelta(days=1), time(0), tzinfo=LOCAL).astimezone(UTC)


def early_date_only_due(now: datetime) -> datetime | None:
    """The one date-only due instant (`DATE_ONLY_AT` workspace time) whose run time
    (`AGENT_RUN_AT` the same day) has come although the due time has not: today's `DATE_ONLY_AT`
    between `AGENT_RUN_AT` and `DATE_ONLY_AT`, else None. Lets SQL test "run time has come" as
    `due_at <= now OR (due_date_only AND due_at == this)` without a timezone function."""
    local = now.astimezone(LOCAL)
    if not AGENT_RUN_AT <= local.time() < DATE_ONLY_AT:
        return None
    return datetime.combine(local.date(), DATE_ONLY_AT, tzinfo=LOCAL).astimezone(UTC)
