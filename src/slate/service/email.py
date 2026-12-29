"""Email notifications: what an account would be pushed, emailed only if it stays unseen.

Mail goes only to an address its owner confirmed: `confirmation()` mails a six-digit code and
`confirm()` takes it back, or the address is the account's proven sign-in email. The server keeps
the confirmed one in `email_to_confirmed`, which no caller can set (`accounts.set_prefs`).

An account opts in with two prefs: `email_to` (one address) and `email_reasons` (inbox
reasons, the same words as `push_reasons`; default `DEFAULT_REASONS` once an address is
set). The shared attention stream releases alerts after quiet hours and agent turns.
Email sends eligible releases after five unseen minutes. The inbox entry, card or chat must
still be unread. Due releases for one account go out together under its current access.

Receipts are bookkeeping (`core.BOOKKEEPING_MODELS`): queueing and sending write no event.
"""

from __future__ import annotations

import hmac
import html
import logging
import secrets
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from slate.models import (
    Account,
    AccountKind,
    AttentionAlert,
    ChannelRead,
    EmailDelivery,
    Event,
    InboxMark,
    InboxState,
    ItemRead,
    utcnow,
)
from slate.service import access, accounts, attention, cursors
from slate.service.accounts import hash_token
from slate.service.core import Actor, apply_change, one_change
from slate.service.errors import Forbidden, Gone
from slate.settings import settings

log = logging.getLogger(__name__)

CURSOR = "email"
UNSEEN_DELAY = timedelta(minutes=5)
DELIVERY_WINDOW = timedelta(days=1)
MAX_ATTEMPTS = 4
RETRY_DELAY = timedelta(minutes=5)
DEFAULT_REASONS = ("mention", "waiting")
MAX_PER_EMAIL = 20

# (to, subject, text, html) -> None on success, else an error
Sender = Callable[[str, str, str, str], str | None]


def address(account: Account) -> str | None:
    """Where the account's mail goes: its `email_to`, once confirmed."""
    prefs = account.prefs_json or {}
    to = prefs.get("email_to")
    return to if isinstance(to, str) and to and to == prefs.get("email_to_confirmed") else None


CODE_LIFE = timedelta(minutes=15)
CODE_TRIES = 5


@dataclass
class _Code:
    to: str
    digest: str
    expires_at: datetime
    tries: int = CODE_TRIES


# The code each account was last mailed. In memory: a restart only means asking for a new one.
_codes: dict[str, _Code] = {}


def confirmation(account: Account, send: Sender) -> str | None:
    """Mail a code to the account's `email_to`; None when the server accepted it. The message
    holds nothing the caller wrote, since nobody has agreed to receive it yet."""
    to = (account.prefs_json or {}).get("email_to")
    if not to:
        return "set an email address first"
    code = f"{secrets.randbelow(10**6):06d}"
    _codes[account.id] = _Code(to, hash_token(code), utcnow() + CODE_LIFE)
    minutes = int(CODE_LIFE.total_seconds() // 60)
    text = (
        f"Your Slate confirmation code is {code} (valid for {minutes} minutes).\n\n"
        "Someone asked Slate to send their notifications to this address. If it was not you, "
        "ignore this email and nothing more will come."
    )
    return send(to, "Confirm your email address for Slate", text, f"<p>{html.escape(text)}</p>")


@one_change
def confirm(session: Session, actor: Actor, code: str) -> dict[str, Any]:
    """Take back the mailed code; from now on the account's mail goes to that address."""
    account = accounts.get_account(session, actor.account_id)
    held = _codes.get(account.id)
    prefs = accounts.get_prefs(account)
    if held is None or held.expires_at <= utcnow() or held.to != prefs.get("email_to"):
        raise Gone("That code has run out. Send a new one.")
    if not hmac.compare_digest(held.digest, hash_token(code.strip())):
        held.tries -= 1
        if held.tries <= 0:
            del _codes[account.id]
        raise Forbidden("That is not the code we sent.")
    del _codes[account.id]
    prefs["email_to_confirmed"] = held.to
    with apply_change(session, actor) as cx:
        cx.set(account, "prefs_json", prefs, "account.prefs_changed")
    return prefs


def reasons_for(account: Account) -> frozenset[str]:
    chosen = (account.prefs_json or {}).get("email_reasons")
    return frozenset(chosen if isinstance(chosen, list) else DEFAULT_REASONS)


def _recipients(session: Session) -> dict[str, Account]:
    return {
        a.id: a
        for a in session.scalars(select(Account).where(Account.disabled_at.is_(None)))
        if a.kind == AccountKind.person and address(a) and reasons_for(a)
    }


def seen_by(account_id: Any) -> Any:
    """SQL: the account (an id, or the `accounts.id` column) has seen the event on the board
    since it happened."""
    exposed = func.json_each(ChannelRead.exposed_ids).table_valued("value")
    return or_(
        exists().where(InboxState.account_id == account_id, InboxState.read_through >= Event.id),
        exists().where(InboxMark.account_id == account_id, InboxMark.event_id == Event.id),
        exists().where(
            ItemRead.account_id == account_id,
            ItemRead.item_id == Event.item_id,
            ItemRead.read_at >= Event.at,
        ),
        and_(
            Event.type.startswith("message."),
            exists().where(
                ChannelRead.account_id == account_id,
                ChannelRead.channel == func.json_extract(Event.after_json, "$.channel"),
                or_(
                    ChannelRead.read_through >= Event.subject_id,
                    Event.subject_id.in_(select(exposed.c.value)),
                ),
            ),
        ),
    )


def seen(session: Session, account: Account, ev: Event) -> bool:
    """Whether the account has seen `ev` on the board since it happened."""
    # Unfiltered: an event the account can no longer reach is not one it has not seen.
    with access.unrestricted(session):
        return bool(session.scalar(select(seen_by(account.id)).where(Event.id == ev.id)))


def process(session: Session, send: Sender | None, now: datetime | None = None) -> int:
    """Queue releases eligible for email, then send what is due."""
    now = now or utcnow()
    attention.release(session, now)
    for aid, account in _recipients(session).items():
        reasons = reasons_for(account)
        queued = set(
            session.scalars(select(EmailDelivery.event_id).where(EmailDelivery.account_id == aid))
        )
        for alert in attention.released(
            session, account, since=now - DELIVERY_WINDOW, render=False
        ):
            event_id = alert["event_id"]
            expires = alert["source_at"] + DELIVERY_WINDOW
            if (
                alert["loudness"] < 3
                or alert["reason"] not in reasons
                or expires <= now
                or event_id in queued
            ):
                continue
            session.add(
                EmailDelivery(
                    account_id=aid,
                    event_id=event_id,
                    attempts=0,
                    state="pending",
                    send_after=max(alert["source_at"] + UNSEEN_DELAY, alert["released_at"]),
                    expires_at=expires,
                )
            )
    cursors.follow(
        session, CURSOR, now=now, window=DELIVERY_WINDOW, handle=lambda _: (), active=False
    )
    session.commit()
    return _drain(session, send, now) if send is not None else 0


def _link(url: str) -> str:
    base = settings.public_url.rstrip("/")
    return f"{base}{url}" if base else url


UNREAD_FOOT = "You get this because it is still unread in Slate. Change it under Notifications."


def compose(notes: list[dict[str, Any]], foot: str = UNREAD_FOOT) -> tuple[str, str, str]:
    """(subject, text, html) for one account's due notes, newest last."""
    subject = notes[0]["title"] if len(notes) == 1 else f"{len(notes)} things in Slate need you"
    lines, items = [], []
    for n in notes[:MAX_PER_EMAIL]:
        link = _link(n["url"])
        lines.append(f"{n['title']}\n{n['body']}\n{link}\n")
        items.append(
            '<li style="margin:0 0 14px">'
            f'<a href="{html.escape(link)}" style="font-weight:600;color:#2563eb;'
            f'text-decoration:none">{html.escape(n["title"])}</a>'
            f'<div style="color:#444;margin-top:2px">{html.escape(n["body"])}</div></li>'
        )
    more = len(notes) - MAX_PER_EMAIL
    if more > 0:
        lines.append(f"...and {more} more in your Slate inbox.")
        items.append(f'<li style="color:#666">…and {more} more in your Slate inbox.</li>')
    inbox_link = _link("/#/inbox")
    text = "\n".join(lines) + f"\nInbox: {inbox_link}\n\n{foot}\n"
    body = (
        '<div style="font-family:system-ui,sans-serif;font-size:14px;line-height:1.4">'
        f'<ul style="list-style:none;padding:0;margin:0">{"".join(items)}</ul>'
        f'<p style="margin-top:18px"><a href="{html.escape(inbox_link)}">Open your inbox</a></p>'
        f'<p style="color:#888;font-size:12px">{html.escape(foot)}</p></div>'
    )
    # A title or display name may hold a line break; a mail header may not.
    return " ".join(subject.split())[:150], text, body


def _drain(session: Session, send: Sender, now: datetime) -> int:
    rows = list(
        session.scalars(
            select(EmailDelivery)
            .where(EmailDelivery.state == "pending", EmailDelivery.send_after <= now)
            .order_by(EmailDelivery.send_after, EmailDelivery.event_id)
            .limit(500)
        )
    )
    by_account: dict[str, list[EmailDelivery]] = defaultdict(list)
    for row in rows:
        by_account[row.account_id].append(row)
    sent = 0
    for aid, group in by_account.items():
        session.expire_all()
        account = session.get(Account, aid)
        to = address(account) if account and not account.disabled_at else None
        notes, sending = [], []
        for row in group:
            ev = session.get(Event, row.event_id)
            try:
                release = session.get(AttentionAlert, (aid, row.event_id))
                if release is not None and release.cursor is None and now < row.expires_at:
                    continue
                note = None
                if (
                    to
                    and ev
                    and release
                    and release.loudness >= 3
                    and release.reason in reasons_for(account)
                    and now < row.expires_at
                    and not seen(session, account, ev)
                ):
                    alerts = attention.released(session, account, event_id=row.event_id, limit=1)
                    note = alerts[0] if alerts else None
            except SQLAlchemyError:
                raise  # the database, not this row: the engine retries the step
            except Exception:
                # A note that cannot be built never will be: fail this row, keep the others.
                log.exception("email: event %s could not be rendered", row.event_id)
                row.state, row.send_after = "failed", None
                continue
            if note is None:
                row.state, row.send_after = "dropped", None
                continue
            notes.append(note)
            sending.append(row)
        session.commit()
        if not notes or to is None:
            continue
        subject, text, body = compose(notes)
        try:
            error = send(to, subject, text, body)
        except Exception as exc:  # noqa: BLE001  # one account's failure is that account's only
            error = f"{type(exc).__name__}: {exc}"[:300]
        for row in sending:
            row.attempts += 1
            if error is None:
                row.state, row.send_after = "sent", None
            elif row.attempts < MAX_ATTEMPTS and now + RETRY_DELAY < row.expires_at:
                row.send_after = now + RETRY_DELAY
            else:
                row.state, row.send_after = "failed", None
        if error:
            log.warning("email to account %s failed: %s", aid, error)
        else:
            sent += 1
        session.commit()
    expired = list(
        session.scalars(select(EmailDelivery).where(EmailDelivery.expires_at <= now).limit(500))
    )
    for row in expired:
        session.delete(row)
    if expired:
        session.commit()
    return sent


def send_test(account: Account, send: Sender) -> str | None:
    """Email the account a test message now; None when the server accepted it."""
    to = address(account)
    if to is None:
        chosen = (account.prefs_json or {}).get("email_to")
        return "confirm your email address first" if chosen else "set an email address first"
    note = {
        "title": "Slate email notifications are on",
        "body": "Slate emails you when something you chose is still unread after "
        f"{int(UNSEEN_DELAY.total_seconds() // 60)} minutes.",
        "url": "/#/inbox",
    }
    subject, text, body = compose([note], "You get this because you asked Slate for a test email.")
    return send(to, subject, text, body)
