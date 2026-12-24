"""Per-account revocable read-only ICS calendar feeds (RFC 5545)."""

from __future__ import annotations

import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from slate import dates
from slate.ids import new_id
from slate.models import (
    Account,
    CalendarFeed,
    Item,
    ItemAssignee,
    List,
    Role,
    Section,
    Status,
    StatusKind,
    Token,
    utcnow,
)
from slate.service import access, accounts
from slate.service.core import Actor, apply_change
from slate.service.errors import Invalid, NotFound
from slate.service.lists import WORK_LIST

FEED_RE = re.compile(r"^cal_([0-9A-Za-z]{12})_([A-Za-z0-9_-]{20,})$")
MAX_FEED_ITEMS = 1000
_TOUCH_INTERVAL = timedelta(seconds=60)


def _escape_ics(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _fold_ics_line(line: str) -> str:
    """Fold one RFC 5545 content line at 75 UTF-8 octets."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts: list[str] = []
    start, limit = 0, 75
    while start < len(raw):
        end = min(start + limit, len(raw))
        while end < len(raw) and raw[end] & 0xC0 == 0x80:
            end -= 1  # never inside a character
        parts.append(raw[start:end].decode("utf-8"))
        start, limit = end, 74  # account for leading space on continuation lines
    return "\r\n ".join(parts)


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def get_active_feed(session: Session, account_id: str) -> CalendarFeed | None:
    """Return the active (non-revoked) calendar feed metadata for `account_id`, or None."""
    accounts.get_account(session, account_id)
    return session.scalar(
        select(CalendarFeed)
        .where(CalendarFeed.account_id == account_id, CalendarFeed.revoked_at.is_(None))
        .order_by(CalendarFeed.created_at.desc(), CalendarFeed.id.desc())
        .limit(1)
    )


def create_or_rotate_feed(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    by: accounts.Principal,
) -> tuple[CalendarFeed, str]:
    """Create or rotate an account's revocable read-only ICS feed token (shown once)."""
    accounts.require_self_or_admin(by, account_id)
    account = accounts.get_account(session, account_id)
    accounts._require_outranks(by, account, "manage the calendar feed of")
    accounts.require_account_power(session, "make a calendar feed", token_id=by.token_id)
    if account.disabled_at is not None:
        raise Invalid("account is disabled")

    ident = new_id()
    plaintext = f"cal_{ident}_{secrets.token_urlsafe(32)}"
    now = utcnow()
    with apply_change(session, actor) as cx:
        existing = list(
            session.scalars(
                select(CalendarFeed).where(
                    CalendarFeed.account_id == account.id, CalendarFeed.revoked_at.is_(None)
                )
            )
        )
        for old in existing:
            cx.set(old, "revoked_at", now, "calendar_feed.revoked")
        feed = cx.create(
            CalendarFeed(
                id=ident,
                account_id=account.id,
                token_hash=accounts.hash_token(plaintext),
            ),
            "calendar_feed.created",
        )
    return feed, plaintext


def revoke_feed(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    by: accounts.Principal,
) -> int:
    """Revoke any active calendar feed for `account_id`. Returns count revoked."""
    accounts.require_self_or_admin(by, account_id)
    account = accounts.get_account(session, account_id)
    accounts._require_outranks(by, account, "revoke the calendar feed of")
    accounts.require_account_power(session, "revoke a calendar feed", token_id=by.token_id)
    active = list(
        session.scalars(
            select(CalendarFeed).where(
                CalendarFeed.account_id == account.id, CalendarFeed.revoked_at.is_(None)
            )
        )
    )
    if not active:
        return 0
    now = utcnow()
    with apply_change(session, actor) as cx:
        for feed in active:
            cx.set(feed, "revoked_at", now, "calendar_feed.revoked")
    return len(active)


def render_ics_for_token(
    session: Session,
    token: str,
    *,
    scope: str = "mine",
    now: datetime | None = None,
) -> str:
    """Resolve a feed token and render an RFC 5545 `.ics` calendar of visible dated tasks."""
    if scope not in ("mine", "all"):
        raise Invalid("scope must be 'mine' or 'all'")
    cleaned = (token or "").strip()
    match = FEED_RE.fullmatch(cleaned)
    if not match:
        raise NotFound("calendar feed not found")
    feed = session.get(CalendarFeed, match[1])
    if (
        feed is None
        or feed.revoked_at is not None
        or not hmac.compare_digest(feed.token_hash, accounts.hash_token(cleaned))
    ):
        raise NotFound("calendar feed not found")
    account = session.get(Account, feed.account_id)
    if account is None or account.disabled_at is not None:
        raise NotFound("calendar feed not found")

    now = now or utcnow()
    if account.role == Role.guest and not session.scalar(
        select(Token.id)
        .where(
            Token.account_id == account.id,
            Token.revoked_at.is_(None),
            or_(Token.expires_at.is_(None), Token.expires_at > now),
        )
        .limit(1)
    ):
        # A guest's access is a session with an end; their calendar does not outlive it.
        raise NotFound("calendar feed not found")
    if feed.last_used_at is None or now - feed.last_used_at >= _TOUCH_INTERVAL:
        feed.last_used_at = now
        session.commit()

    tz = accounts.timezone_of(account)
    tz_name = accounts.timezone_name(account)

    with access.reading_as(session, account):
        open_where = (
            Item.due_at.is_not(None),
            Item.archived_at.is_(None),
            List.archived_at.is_(None),
            Section.archived_at.is_(None),
            WORK_LIST,
            or_(
                Status.kind.is_(None),
                Status.kind.not_in([StatusKind.done, StatusKind.cancelled]),
            ),
        )
        q = (
            select(
                Item.id,
                Item.title,
                Item.due_at,
                Item.due_date_only,
                func.substr(Item.body_md, 1, 2000).label("body_md"),
            )
            .join(List, List.id == Item.list_id)
            .join(Section, Section.id == List.section_id)
            .outerjoin(Status, Status.id == Item.status_id)
            .where(*open_where)
        )
        if scope == "mine":
            assigned_to_me = Item.id.in_(
                select(ItemAssignee.item_id).where(ItemAssignee.account_id == account.id)
            )
            has_any_assignee = Item.id.in_(select(ItemAssignee.item_id))
            q = q.where(
                or_(
                    assigned_to_me,
                    and_(Item.created_by == account.id, ~has_any_assignee),
                )
            )
        rows = list(
            session.execute(q.order_by(Item.due_at.asc(), Item.id.asc()).limit(MAX_FEED_ITEMS))
        )

    dtstamp = _fmt_utc(now)
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Slate//Calendar Feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics(f'Slate Tasks ({account.handle})')}",
        f"X-WR-TIMEZONE:{_escape_ics(tz_name)}",
    ]
    for item in rows:
        assert item.due_at is not None
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{item.id}@slate")
        lines.append(f"DTSTAMP:{dtstamp}")
        if item.due_date_only:
            day = dates.day_named(item.due_at, True, tz)
            next_day = day + timedelta(days=1)
            lines.append(f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}")
        else:
            start_utc = item.due_at.astimezone(UTC)
            end_utc = start_utc + timedelta(hours=1)
            lines.append(f"DTSTART:{_fmt_utc(start_utc)}")
            lines.append(f"DTEND:{_fmt_utc(end_utc)}")
        lines.append(f"SUMMARY:{_escape_ics(item.title)}")
        if item.body_md:
            excerpt = item.body_md.strip()[:1000]
            if excerpt:
                lines.append(f"DESCRIPTION:{_escape_ics(excerpt)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold_ics_line(line) for line in lines) + "\r\n"
