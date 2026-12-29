"""Where an event-log engine has read up to, and the walk all three engines share.

    engine_cursor(session, name)      the `engine_cursors` row, made at the newest event
    follow(session, name, now=, window=, handle=, prepare=, active=)

Automations, push and email each keep one `engine_cursors` row. A new row starts at the newest
event, so a new install never replays history. Bookkeeping, like deliveries: no events.

`follow` with a window is the notification walk: every event after the cursor up to the newest
one at the start, at most `window` old, page by page. `prepare(page)` reads what judging the page
needs, then `handle(ev)` returns the rows to queue for each event (or None). Nothing is written
until the whole page is judged, because a write holds SQLite's write lock until its commit: the
rows are added, and the cursor moves, in one commit per page, before any network I/O. Then the
cursor jumps to the newest event, so a quiet engine (no recipients, or `active=False`) never
builds a backlog. On the way it skips repeat description saves (`EDIT_QUIET`).

`window=None` follows the full history through to the end, including events written during the
walk, with no coalescing. The automation handler can return True to commit the cursor immediately
after a successful run. Otherwise the cursor is committed at the end of the page.

One event whose handler raises is logged and skipped, so it cannot hold up every event after
it; a database error is the whole step's failure (the engine loop reports and retries it).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import EngineCursor, Event, PoisonEvent, utcnow

log = logging.getLogger(__name__)

PAGE = 500
# Description autosaves: one notification per author and item until they pause this long.
EDIT_QUIET = timedelta(minutes=10)


def engine_cursor(session: Session, name: str) -> EngineCursor:
    """The cursor row `name`, created (and committed) at the newest event if it is missing."""
    row = session.get(EngineCursor, name)
    if row is None:
        row = EngineCursor(
            name=name, event_id=session.scalar(select(func.max(Event.id))), updated_at=utcnow()
        )
        session.add(row)
        session.commit()
    return row


def _repeat_edit(session: Session, ev: Event) -> bool:
    """A description save shortly after the same author's last one on the same item."""
    if ev.type != "item.updated" or ev.field != "body_md":
        return False
    prev = session.scalar(
        select(Event.at)
        .where(
            Event.item_id == ev.item_id,
            Event.type == "item.updated",
            Event.field == "body_md",
            Event.actor_id == ev.actor_id,
            Event.id < ev.id,
        )
        .order_by(Event.id.desc())
        .limit(1)
    )
    return prev is not None and ev.at - prev < EDIT_QUIET


def quarantine_event(session: Session, engine_name: str, event_id: str, error: str) -> PoisonEvent:
    """Persist or update a durable quarantine record for a poison event."""
    now = utcnow()
    row = session.scalar(
        select(PoisonEvent).where(
            PoisonEvent.engine == engine_name,
            PoisonEvent.event_id == event_id,
        )
    )
    if row is None:
        row = PoisonEvent(
            id=new_id(),
            engine=engine_name,
            event_id=event_id,
            error=error[:1000],
            attempts=1,
            quarantined_at=now,
            last_attempt_at=now,
            replayed_at=None,
        )
        session.add(row)
    else:
        row.error = error[:1000]
        row.attempts = (row.attempts or 0) + 1
        row.last_attempt_at = now
        row.replayed_at = None
    return row


def list_quarantined(
    session: Session, *, engine_name: str | None = None, include_replayed: bool = False
) -> list[PoisonEvent]:
    """Return quarantined poison events (unreplayed by default), newest first."""
    q = select(PoisonEvent)
    if engine_name is not None:
        q = q.where(PoisonEvent.engine == engine_name)
    if not include_replayed:
        q = q.where(PoisonEvent.replayed_at.is_(None))
    return list(session.scalars(q.order_by(PoisonEvent.last_attempt_at.desc())))


def replay_quarantined(
    session: Session,
    engine_name: str,
    handle: Callable[[Event], Iterable[Any] | bool | None],
    *,
    event_id: str | None = None,
) -> dict[str, int]:
    """Replay unreplayed quarantined events for `engine_name` through `handle`.

    Marks each succeeded event with `replayed_at`; failures stay quarantined with an updated
    attempt count and error message.
    """
    q = select(PoisonEvent).where(
        PoisonEvent.engine == engine_name,
        PoisonEvent.replayed_at.is_(None),
    )
    if event_id is not None:
        q = q.where(PoisonEvent.event_id == event_id)
    rows = list(session.scalars(q.order_by(PoisonEvent.quarantined_at)))
    replayed = failed = missing = 0
    for rec in rows:
        ev = session.get(Event, rec.event_id)
        if ev is None:
            rec.replayed_at = utcnow()
            rec.error = f"event {rec.event_id} no longer exists"
            session.commit()
            missing += 1
            continue
        try:
            result = handle(ev)
            if not isinstance(result, bool) and result:
                session.add_all(list(result))
        except SQLAlchemyError:
            raise
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            rec = session.get(PoisonEvent, rec.id) or rec
            rec.attempts = (rec.attempts or 0) + 1
            rec.error = f"{type(exc).__name__}: {exc}"[:1000]
            rec.last_attempt_at = utcnow()
            session.commit()
            failed += 1
        else:
            rec.replayed_at = utcnow()
            rec.last_attempt_at = rec.replayed_at
            session.commit()
            replayed += 1
    return {"replayed": replayed, "failed": failed, "missing": missing}


def follow(
    session: Session,
    name: str,
    *,
    now: datetime,
    window: timedelta | None,
    handle: Callable[[Event], Iterable[Any] | bool | None],
    prepare: Callable[[Sequence[Event]], None] | None = None,
    active: bool = True,
) -> None:
    cursor = engine_cursor(session, name)
    top = session.scalar(select(func.max(Event.id))) if window is not None or not active else None
    if top and cursor.event_id == top:
        return
    if active and (top or window is None):
        while True:
            q = select(Event)
            if window is not None:
                q = q.where(Event.id <= top, Event.at >= now - window)
            if cursor.event_id:
                q = q.where(Event.id > cursor.event_id)
            page = list(session.scalars(q.order_by(Event.id).limit(PAGE)))
            if not page:
                break
            if prepare is not None:
                prepare(page)
            rows: list[Any] = []
            failed: list[tuple[str, str]] = []
            for ev in page:
                if window is not None and _repeat_edit(session, ev):
                    continue
                checkpoint = False
                try:
                    result = handle(ev)
                    if isinstance(result, bool):
                        checkpoint = result
                    else:
                        rows += list(result or ())
                except SQLAlchemyError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    if window is None:
                        session.rollback()
                        cursor = engine_cursor(session, name)
                    log.exception(
                        "%s: quarantining poison event %s, which could not be handled", name, ev.id
                    )
                    failed.append((ev.id, f"{type(exc).__name__}: {exc}"))
                if window is None:
                    cursor.event_id, cursor.updated_at = ev.id, utcnow()
                    if checkpoint or failed:
                        _save(session, name, rows, failed)
            # Rows and the cursor are bookkeeping: one commit per page, before any send.
            if window is not None:
                cursor.event_id, cursor.updated_at = page[-1].id, now
            _save(session, name, rows, failed)
            if len(page) < PAGE:
                break
    if top and cursor.event_id != top:
        cursor.event_id, cursor.updated_at = top, utcnow() if window is None else now
        session.commit()


def _save(session: Session, name: str, rows: list[Any], failed: list[tuple[str, str]]) -> None:
    """Commit the cursor with what was queued and quarantined up to it."""
    for event_id, error in failed:
        quarantine_event(session, name, event_id, error)
    session.add_all(rows)
    session.commit()
    rows.clear()
    failed.clear()
