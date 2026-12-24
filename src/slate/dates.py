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


# The years a date may fall in, well inside datetime's own limits at both ends, so the day, week
# and reminder arithmetic done on a stored date never overflows.
MIN_YEAR = 1970
MAX_YEAR = 9998
EARLIEST = datetime(MIN_YEAR, 1, 1, tzinfo=UTC)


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


def parse_when(value: str | datetime | None, tz: ZoneInfo | None = None) -> datetime | None:
    """ISO 8601 or date-only string -> aware UTC datetime. None passes through. Anything else,
    or a date outside MIN_YEAR-MAX_YEAR, is `Invalid`. A time with no zone is in `tz` (default:
    workspace); a date-only one is always on the workspace's calendar."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            if _DATE_ONLY.match(text):
                dt = datetime.combine(date.fromisoformat(text), DATE_ONLY_AT, tzinfo=LOCAL)
            else:
                dt = datetime.fromisoformat(text)
        except ValueError:
            raise _not_a_date(value) from None
    else:
        raise _not_a_date(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz or LOCAL)
    try:
        out = dt.astimezone(UTC)
    except OverflowError:
        out = None
    if out is None or not MIN_YEAR <= out.year <= MAX_YEAR:
        raise Invalid(f"'{value}' is out of range: dates run from {MIN_YEAR} to {MAX_YEAR}")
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


def day_bounds(day: date, tz: ZoneInfo | None = None) -> tuple[datetime, datetime]:
    """[start, end) of a calendar day in `tz` (default: workspace), in UTC."""
    zone = tz or LOCAL
    start = datetime.combine(day, time(0), tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def local_day_bounds(now: datetime, tz: ZoneInfo | None = None) -> tuple[datetime, datetime]:
    """[start, end) of the calendar day containing `now` in `tz` (default: workspace), in UTC."""
    return day_bounds(local_today(now, tz), tz)


def date_only_at(day: date) -> datetime:
    """The instant a date with no time is stored at: the workspace's default due time that day."""
    return datetime.combine(day, DATE_ONLY_AT, tzinfo=LOCAL).astimezone(UTC)


def day_named(at: datetime, date_only: bool | None, tz: ZoneInfo) -> date:
    """The calendar day a stored date names to someone in `tz`. One with no time is a day on the
    workspace's calendar, the same for everyone; a time falls on the day it is in `tz`.
    `date_only` None (a start date, which has no flag): the default due time, to the second,
    reads as no time."""
    local = at.astimezone(LOCAL)
    if date_only is None:
        date_only = local.time() == DATE_ONLY_AT
    return local.date() if date_only else at.astimezone(tz).date()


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


def date_only_run_cutoff(now: datetime) -> datetime:
    """A date-only due date's run time has come when its `due_at` is before this instant: the
    end of today (workspace time) once `AGENT_RUN_AT` has passed, else the start of today. The
    same answer as `run_at(due_at, True) <= now`, so SQL can test it as
    `due_date_only AND due_at < this` without a timezone function."""
    start, end = local_day_bounds(now)
    return end if now.astimezone(LOCAL).time() >= AGENT_RUN_AT else start
