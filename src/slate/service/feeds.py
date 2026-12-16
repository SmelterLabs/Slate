"""Per-account revocable read-only ICS calendar feeds (RFC 5545).

Each feed token is formatted `slate_ics_<id>_<secret>`. Only `sha256(plaintext)` is stored
(`calendar_feed_tokens.token_hash`). The plaintext is returned once on creation and never again.
Reading a feed runs under `access.reading_as(session, account)`, so guests and restricted accounts
only ever see dated tasks they are authorized to read.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import (
    Account,
    CalendarFeedToken,
    Item,
    ItemAssignee,
    List,
    Priority,
    Section,
    Status,
    StatusKind,
    utcnow,
)
from slate.service import access, accounts
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Invalid, NotFound
from slate.service.lists import WORK_LIST

MAX_TOKENS_PER_ACCOUNT = 10
MAX_ICS_ITEMS = 1000
_LAST_USED_RESOLUTION = timedelta(seconds=60)
_PRIORITY_MAP = {
    Priority.urgent: 1,
    Priority.high: 3,
    Priority.normal: 5,
    Priority.low: 9,
}


def list_feed_tokens(
    session: Session, account_id: str, *, include_revoked: bool = False
) -> list[CalendarFeedToken]:
    q = select(CalendarFeedToken).where(CalendarFeedToken.account_id == account_id)
    if not include_revoked:
        q = q.where(CalendarFeedToken.revoked_at.is_(None))
    return list(
        session.scalars(
            q.order_by(CalendarFeedToken.created_at.desc(), CalendarFeedToken.id.desc())
        )
    )


def create_feed_token(
    session: Session,
    actor: Actor,
    *,
    account_id: str | None = None,
    label: str | None = None,
) -> tuple[CalendarFeedToken, str]:
    target_id = account_id or actor.account_id
    if target_id != actor.account_id:
        caller = access.caller(session)
        if caller is not None and not caller.is_admin:
            raise Forbidden("only an admin can create a calendar feed for another account")
    accounts.get_account(session, target_id)
    active_count = len(list_feed_tokens(session, target_id, include_revoked=False))
    if active_count >= MAX_TOKENS_PER_ACCOUNT:
        raise Invalid(f"an account keeps at most {MAX_TOKENS_PER_ACCOUNT} active calendar feeds")
    cleaned_label = (label or "").strip() or None
    if cleaned_label and len(cleaned_label) > 100:
        raise Invalid("label is limited to 100 characters")
    fid = new_id()
    plaintext = f"slate_ics_{fid}_{secrets.token_urlsafe(24)}"
    row = CalendarFeedToken(
        id=fid,
        account_id=target_id,
        token_hash=accounts.hash_token(plaintext),
        label=cleaned_label,
    )
    with apply_change(session, actor) as cx:
        cx.create(row, "feed.created")
    return row, plaintext


def revoke_feed_token(session: Session, actor: Actor, feed_id: str) -> CalendarFeedToken:
    row = session.get(CalendarFeedToken, feed_id)
    if row is None:
        raise NotFound(f"calendar feed {feed_id} not found")
    caller = access.caller(session)
    if row.account_id != actor.account_id and not (caller is None or caller.is_admin):
        raise Forbidden("only the feed owner or an admin can revoke a calendar feed")
    if row.revoked_at is None:
        with apply_change(session, actor) as cx:
            cx.set(row, "revoked_at", utcnow(), "feed.revoked")
    return row


def _resolve_feed_account(session: Session, plaintext_token: str) -> Account:
    if not plaintext_token or not plaintext_token.startswith("slate_ics_"):
        raise NotFound("calendar feed not found")
    token_hash = accounts.hash_token(plaintext_token)
    row = session.scalar(
        select(CalendarFeedToken).where(
            CalendarFeedToken.token_hash == token_hash,
            CalendarFeedToken.revoked_at.is_(None),
        )
    )
    if row is None:
        raise NotFound("calendar feed not found")
    account = session.get(Account, row.account_id)
    if account is None or account.disabled_at is not None:
        raise NotFound("calendar feed not found")
    now = utcnow()
    if row.last_used_at is None or now - row.last_used_at >= _LAST_USED_RESOLUTION:
        row.last_used_at = now
        session.commit()
    return account


def _ics_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _fold_ics_line(line: str) -> str:
    """RFC 5545 section 3.1: fold lines to at most 75 UTF-8 octets using CRLF + space."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    parts: list[str] = []
    cur = bytearray()
    limit = 75
    for ch in line:
        ch_bytes = ch.encode("utf-8")
        if len(cur) + len(ch_bytes) > limit:
            parts.append(cur.decode("utf-8"))
            cur = bytearray(b" ")
            limit = 75
        cur.extend(ch_bytes)
    if cur:
        parts.append(cur.decode("utf-8"))
    return "\r\n".join(parts)


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def render_ics_feed(
    session: Session,
    plaintext_token: str,
    *,
    assigned_only: bool = False,
    now: datetime | None = None,
) -> str:
    """Render an RFC 5545 iCalendar feed of dated open tasks visible to the token's account."""
    account = _resolve_feed_account(session, plaintext_token)
    now = now or utcnow()
    tz = accounts.account_tz(account)
    tz_name = getattr(tz, "key", None) or "UTC"

    with access.reading_as(session, account):
        q = (
            select(Item)
            .join(List, List.id == Item.list_id)
            .join(Section, Section.id == List.section_id)
            .outerjoin(Status, Status.id == Item.status_id)
            .where(
                Item.due_at.is_not(None),
                Item.archived_at.is_(None),
                List.archived_at.is_(None),
                Section.archived_at.is_(None),
                WORK_LIST,
                or_(
                    Status.id.is_(None),
                    Status.kind.not_in([StatusKind.done, StatusKind.cancelled]),
                ),
            )
            .order_by(Item.due_at.asc(), Item.id.asc())
            .limit(MAX_ICS_ITEMS)
        )
        if assigned_only:
            q = q.where(
                or_(
                    Item.waiting_on_account_id == account.id,
                    Item.id.in_(
                        select(ItemAssignee.item_id).where(ItemAssignee.account_id == account.id)
                    ),
                )
            )
        rows = list(session.scalars(q))

    dtstamp = _fmt_utc(now)
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Slate//Calendar Feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Slate Tasks",
        f"X-WR-TIMEZONE:{_ics_escape(tz_name)}",
    ]

    for item in rows:
        assert item.due_at is not None
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{item.id}@slate")
        lines.append(f"DTSTAMP:{dtstamp}")
        if item.due_date_only:
            local_day = item.due_at.astimezone(tz).date()
            next_day = local_day + timedelta(days=1)
            lines.append(f"DTSTART;VALUE=DATE:{local_day.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}")
        else:
            lines.append(f"DTSTART:{_fmt_utc(item.due_at)}")
            lines.append(f"DTEND:{_fmt_utc(item.due_at + timedelta(minutes=30))}")
        lines.append(f"SUMMARY:{_ics_escape(item.title)}")
        if item.body_md:
            desc = item.body_md.strip()[:2000]
            if desc:
                lines.append(f"DESCRIPTION:{_ics_escape(desc)}")
        lines.append("STATUS:CONFIRMED")
        if item.priority in _PRIORITY_MAP:
            lines.append(f"PRIORITY:{_PRIORITY_MAP[item.priority]}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold_ics_line(line) for line in lines) + "\r\n"


def feed_token_view(row: CalendarFeedToken) -> dict[str, Any]:
    return {
        "id": row.id,
        "account_id": row.account_id,
        "label": row.label,
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "revoked_at": row.revoked_at,
    }
