"""Notification loudness, quiet hours and the scheduler's one-time climb."""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, time, timedelta
from functools import cached_property
from typing import Any

from sqlalchemy import case, exists, func, select, true
from sqlalchemy.orm import Session, load_only

from slate.db import one_of
from slate.ids import event_id_floor, new_event_id, seed_event_clock
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    AttentionAlert,
    Comment,
    Event,
    InboxMark,
    InboxState,
    Item,
    Message,
    Priority,
)
from slate.service import access, comments, cursors
from slate.service.core import apply_change, event_payload, jsonable

PANEL_ONLY = frozenset({"no_next_step", "decide"})
BASE = {
    "waiting": (3, 3),
    "mention": (3, 2),
    "chat": (1, 1),
    "reply": (2, 1),
    "comment": (2, 1),
    "assigned": (2, 1),
    "reminder": (3, 3),
    "due": (2, 2),
    "failed": (2, 2),
    "stalled": (2, 2),
    "closed": (2, 2),
    "unblocked": (2, 2),
    "nudge": (2, 2),
    "access": (2, 2),
    "health": (3, 3),
    "digest": (1, 1),
    "status": (1, 1),
    "update": (1, 1),
    "watching": (1, 1),
}
DEFAULT_ESCALATE_MINUTES = 120
ALERT_WINDOW = timedelta(days=1)
AGENT_CHAT_WINDOW = timedelta(days=1)
_RELEASE_LOCK = threading.Lock()


def loudness(reason: str, actor_kind: str | None, *, urgent: bool = False) -> int:
    """Level shared by all notification channels."""
    if reason in PANEL_ONLY:
        return 0
    return min(4, BASE.get(reason, (0, 0))[actor_kind != AccountKind.person] + urgent)


def _is_muted_chat(account: Account, ev: Event, reason: str) -> bool:
    if ev.type != "message.posted" or reason not in ("chat", "reply"):
        return False
    channel = (ev.after_json or {}).get("channel")
    if not isinstance(channel, str):
        return False
    muted = (account.prefs_json or {}).get("muted_channels")
    return isinstance(muted, list) and channel in muted


def _in_agent_chat(session: Session, channel: str, account: Account | None, ev: Event) -> bool:
    if account is None:
        return False
    followers = (ev.after_json or {}).get("thread_followers") or []
    if account.id in followers:
        return True
    since = ev.at - AGENT_CHAT_WINDOW
    return (
        session.scalar(
            select(Message.id)
            .where(
                Message.channel == channel,
                Message.author_id == account.id,
                Message.deleted_at.is_(None),
                Message.created_at >= since,
                Message.created_at <= ev.at,
            )
            .order_by(Message.id.desc())
            .limit(1)
        )
        is not None
    )


def event_level(session: Session, ev: Event, reason: str, account: Account | None = None) -> int:
    if ev.type == "inbox.escalated":
        return 4
    if ev.type == "item.reported" and (ev.after_json or {}).get("state") == "working":
        return 0
    actor = session.get(Account, ev.actor_id) if ev.actor_id else None
    actor_kind = actor.kind if actor else None
    if ev.type == "message.posted":
        channel = (ev.after_json or {}).get("channel") or ""
        if (
            channel.startswith("agent:")
            and reason in ("chat", "reply")
            and (reason == "reply" or _in_agent_chat(session, channel, account, ev))
        ):
            return 3
        if reason == "reply":
            return 3 if actor_kind == AccountKind.person else 2
    item = session.get(Item, ev.item_id) if ev.item_id else None
    return loudness(
        reason,
        actor_kind,
        urgent=bool(item and item.priority == Priority.urgent),
    )


def quiet_until(account: Account, at: datetime) -> datetime | None:
    """The UTC end of the account-local (or workspace-local) quiet period containing `at`."""
    from slate.service import accounts as accounts_svc

    quiet = (account.prefs_json or {}).get("quiet_hours")
    if not quiet:
        return None
    tz = accounts_svc.timezone_of(account)
    begin, end = time.fromisoformat(quiet["from"]), time.fromisoformat(quiet["to"])
    local = at.astimezone(tz)
    wall = local.time()
    held = begin <= wall < end if begin < end else begin != end and (wall >= begin or wall < end)
    if not held:
        return None
    day = local.date() + timedelta(days=begin > end and wall >= begin)
    return datetime.combine(day, end, tz).replace(fold=1).astimezone(UTC)


def open_questions(session: Session, account_id: str, now: datetime) -> list[dict[str, Any]]:
    """Open task and document questions visible to the recipient, oldest first."""
    from slate.models import Doc, DocComment, List, Section, Status, StatusKind
    from slate.service import accounts, today
    from slate.service.lists import WORK_LIST

    acct = session.get(Account, account_id)
    lead_days = today.lead_days_for(acct)
    tz = accounts.timezone_of(acct)
    tasks = session.execute(
        select(Comment, Item)
        .join(Item, Item.id == Comment.item_id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(
            Comment.assignee_id == account_id,
            Comment.resolved_at.is_(None),
            Item.archived_at.is_(None),
            Item.completed_at.is_(None),
            Item.parked_until.is_(None),
            List.archived_at.is_(None),
            WORK_LIST,
            Section.archived_at.is_(None),
            (Status.id.is_(None)) | Status.kind.not_in((StatusKind.done, StatusKind.cancelled)),
        )
    )
    docs = session.execute(
        select(DocComment, Doc)
        .join(Doc, Doc.id == DocComment.doc_id)
        .where(
            DocComment.assignee_id == account_id,
            DocComment.resolved_at.is_(None),
            Doc.archived_at.is_(None),
        )
    )
    ordered = sorted(
        [
            (ask, obj)
            for ask, obj in tasks
            if not today.is_later(obj, now=now, lead_days=lead_days, tz=tz)
        ]
        + list(docs),
        key=lambda row: (row[0].created_at, row[0].id),
    )
    return [
        {
            "id": obj.id,
            "comment_id": ask.id,
            "title": obj.title,
            "question": comments.ask_headline(ask.ask_json)
            if isinstance(ask, Comment) and ask.ask_json is not None
            else ask.body_md,
            "at": jsonable(ask.created_at),
            "age_minutes": max(0, int((now - ask.created_at).total_seconds() // 60)),
            **({"doc_id": obj.id} if isinstance(obj, Doc) else {}),
        }
        for ask, obj in ordered
    ]


def pending(session: Session, ev: Event, account: Account, reason: str) -> bool:
    """Whether the original entry still warrants a raised alert."""
    from slate.models import Message
    from slate.service import email

    if reason == "waiting":
        # Columns, not a loaded row: under the change lock this must be what is true now.
        waits_on = session.scalar(select(Item.waiting_on_account_id).where(Item.id == ev.item_id))
        return waits_on == account.id and any(
            q["id"] == ev.item_id for q in open_questions(session, account.id, ev.at)
        )
    if ev.type.startswith("message."):
        live = session.scalar(
            select(Message.id).where(Message.id == ev.subject_id, Message.deleted_at.is_(None))
        )
        if live is None:
            return False
    return not email.seen(session, account, ev)


def original_event(session: Session, ev: Event, account: Account) -> Event | None:
    """Recheck visibility of the referenced event, even when the climb itself is visible."""
    original = session.scalar(
        select(Event).where(Event.id == (ev.after_json or {}).get("event_id"))
    )
    if original is None:
        return None
    gate = access.EventGate(account.id)
    gate.load(session)
    return original if gate.project(session, event_payload(original)) is not None else None


def escalate(session: Session, now: datetime) -> int:
    """Record a single recipient event for each overdue open question or unseen person entry.

    Starts from the few things that can climb, read for every account at once, so a tick costs
    neither the roster nor the history; only an account with one of them is looked at."""
    from slate.service import email, inbox
    from slate.service.due import system_actor

    release(session, now)
    longest = (now - datetime.min.replace(tzinfo=UTC)).total_seconds() / 60
    climbing: dict[str, tuple[Account, int]] = {}
    for account in session.scalars(
        select(Account).where(Account.disabled_at.is_(None), Account.handle != SYSTEM_HANDLE)
    ):
        minutes = (account.prefs_json or {}).get("escalate_after_minutes", DEFAULT_ESCALATE_MINUTES)
        if minutes and minutes <= longest:
            climbing[account.id] = (account, minutes)
    if not climbing:
        return 0
    latest = now - timedelta(minutes=min(minutes for _, minutes in climbing.values()))
    since = now - inbox.WINDOW
    # Event ids are time-ordered. A day's slack on the bound: `at` stays the exact test.
    floor = event_id_floor(since - timedelta(days=1))
    source = func.json_extract(Event.after_json, "$.event_id")
    climbed = {
        (aid, event_id)
        for aid, event_id in session.execute(
            select(Event.subject_id, source).where(
                Event.type == "inbox.escalated", Event.id > floor
            )
        )
    }

    # People's mentions the account has not seen.
    path = case((func.json_type(Event.after_json) == "array", "$"), else_="$.mentions")
    named = func.json_each(Event.after_json, path).table_valued("value")
    mentions = defaultdict(set)
    for aid, event_id, at in session.execute(
        select(Account.id, Event.id, Event.at)
        .select_from(Event)
        .join(named, true())
        .join(Account, Account.handle == named.c.value)
        .where(
            Event.actor_id.in_(select(Account.id).where(Account.kind == AccountKind.person)),
            Event.id > floor,
            Event.at.between(since, latest),
            # `|| ''` keeps SQLite off the type index: it walks what people did in the window
            # (`ix_events_actor_id_id`), not every comment and message ever written.
            (Event.type + "").in_(inbox.MENTION_TYPES),
            Event.actor_id != Account.id,
            comments.not_about_deleted_comment(),
            ~email.seen_by(Account.id),
        )
    ):
        if (
            aid in climbing
            and at <= now - timedelta(minutes=climbing[aid][1])
            and (aid, event_id) not in climbed
        ):
            mentions[aid].add(event_id)

    # Accounts with an unanswered question old enough, on a card that waits on them.
    asked = set(
        session.scalars(
            select(Item.waiting_on_account_id)
            .join(Comment, Comment.item_id == Item.id)
            .where(
                Item.waiting_on_account_id.in_(list(climbing)),
                Comment.assignee_id == Item.waiting_on_account_id,
                Comment.resolved_at.is_(None),
                Comment.created_at <= latest,
            )
            .distinct()
        )
    )

    sent = 0
    for aid, (account, minutes) in climbing.items():
        if aid not in mentions and aid not in asked:
            continue
        gate = access.EventGate(aid)
        gate.load(session)
        candidates: list[tuple[Event, str]] = []
        with access.reading_as(session, gate.reader):
            if aid in asked:
                overdue = [
                    q["id"]
                    for q in open_questions(session, aid, now)
                    if q["age_minutes"] >= minutes
                ]
                # A question climbs by its card's newest wait that is still in the inbox. That
                # reason names the account itself, whatever it follows.
                follows_nothing = inbox.Follows(frozenset(), frozenset())
                newest: dict[str, Event] = {}
                for ev in session.scalars(
                    select(Event)
                    .join(Item, Item.id == Event.item_id)
                    .where(
                        Event.item_id.in_(overdue),
                        Item.waiting_on_account_id == aid,
                        inbox.made_wait(aid),
                        Event.at >= since,
                        Event.actor_id != aid,
                        ~exists().where(
                            InboxState.account_id == aid, InboxState.cleared_through >= Event.id
                        ),
                        ~exists().where(
                            InboxMark.account_id == aid,
                            InboxMark.event_id == Event.id,
                            InboxMark.cleared,
                        ),
                    )
                    .order_by(Event.id.desc())
                ):
                    if inbox.reason_for(ev, account, follows_nothing) == "waiting":
                        newest.setdefault(ev.item_id, ev)
                candidates += [
                    (ev, "waiting")
                    for ev in newest.values()
                    if ev.at <= now - timedelta(minutes=minutes) and (aid, ev.id) not in climbed
                ]
            for event_id in mentions[aid]:
                # Asked again: another account's climb may have been written since the read above.
                ev = session.scalar(
                    select(Event).where(Event.id == event_id, comments.not_about_deleted_comment())
                )
                if ev is not None and pending(session, ev, account, "mention"):
                    candidates.append((ev, "mention"))
        candidates = [
            (ev, reason)
            for ev, reason in sorted(candidates, key=lambda c: c[0].id, reverse=True)
            if gate.project(session, event_payload(ev)) is not None
        ]
        if not candidates:
            continue
        with apply_change(session, system_actor(session)) as cx:
            already = set(
                session.scalars(
                    select(source).where(
                        Event.type == "inbox.escalated", Event.subject_id == account.id
                    )
                )
            )
            for ev, reason in candidates:
                with access.reading_as(session, account):
                    still_pending = ev.id not in already and pending(session, ev, account, reason)
                if still_pending:
                    age = int((now - ev.at).total_seconds() // 60)
                    cx.record(
                        "inbox.escalated",
                        subject_id=account.id,
                        after={"event_id": ev.id, "reason": reason, "minutes": age},
                    )
                    sent += 1
    if sent:
        release(session, now)
    return sent


class _Judge:
    """What each account is told about a batch of events. `read` loads what the batch needs for
    every account at once; an account's reach is worked out when it is first about to be told
    something."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.gates: dict[str, access.EventGate] = {}

    @cached_property
    def everyone(self) -> dict[str, Account]:
        return {a.id: a for a in self.session.scalars(select(Account))}

    @cached_property
    def accounts(self) -> dict[str, Account]:
        """The accounts that can be told anything."""
        return {
            aid: a
            for aid, a in self.everyone.items()
            if a.disabled_at is None and a.handle != SYSTEM_HANDLE
        }

    def read(self, events: Sequence[Event]) -> None:
        from slate.service import inbox

        self.follows = inbox.follows_among(self.session, self.accounts, events)
        # Kept, so that `event_level` finds each card (and author) in the session.
        self.cards = self.session.scalars(
            select(Item)
            .options(load_only(Item.priority))
            .where(Item.id.in_(one_of({ev.item_id for ev in events if ev.item_id})))
        ).all()

    def verdict(self, ev: Event, account: Account) -> tuple[str, int] | None:
        """(reason, level) of the alert this account gets for the event, or None."""
        from slate.service import inbox

        why = inbox.reason_for(ev, account, self.follows[account.id])
        if not why or _is_muted_chat(account, ev, why):
            return None
        level = event_level(self.session, ev, why, account)
        if not level:
            return None
        if account.id not in self.gates:
            self.gates[account.id] = access.EventGate(account.id)
            self.gates[account.id].load(self.session)
        if self.gates[account.id].project(self.session, event_payload(ev)) is None:
            return None
        return why, level

    def read_new(self, events: Sequence[Event]) -> None:
        """`read`, plus what `new_alerts` needs."""
        from slate.service import inbox

        self.read(events)
        self.waited = inbox.waits_among(self.session, events)
        ids = [ev.id for ev in events]
        self.known = {
            (account_id, event_id)
            for account_id, event_id in self.session.execute(
                select(AttentionAlert.account_id, AttentionAlert.event_id).where(
                    AttentionAlert.account_id.in_(list(self.everyone)),
                    AttentionAlert.event_id.between(min(ids), max(ids)),
                )
            )
        }

    def new_alerts(self, ev: Event) -> Iterator[AttentionAlert]:
        from slate.service import inbox

        for aid, account in self.accounts.items():
            found = self.verdict(ev, account)
            if (
                found
                and not inbox.waiting_covers(ev, found[0], self.waited.get(aid, ()))
                and (aid, ev.id) not in self.known
            ):
                yield AttentionAlert(account_id=aid, event_id=ev.id, source_at=ev.at)


def collect_event(session: Session, ev: Event) -> list[AttentionAlert]:
    """Collect `AttentionAlert` rows for one event (used when replaying a quarantined event)."""
    judge = _Judge(session)
    judge.read_new([ev])
    return list(judge.new_alerts(ev))


def release(session: Session, now: datetime) -> None:
    """Collect new account entries and release the eligible ones once for all channels.

    Runs every few seconds and after every change, so with nothing new and nothing held it is a
    handful of indexed reads. Each half reads and judges everything first and writes last, in one
    commit: a write holds SQLite's write lock until then."""
    from slate.service import inbox

    with _RELEASE_LOCK:
        session.expire_all()
        judge = _Judge(session)
        cursors.follow(
            session,
            "push",
            now=now,
            window=ALERT_WINDOW,
            prepare=judge.read_new,
            handle=judge.new_alerts,
        )
        held = session.execute(
            select(AttentionAlert, Event)
            .join(Event, Event.id == AttentionAlert.event_id)
            .where(
                # Named for the index, `(account_id, cursor)`: released rows stay for a month.
                AttentionAlert.account_id.in_(select(Account.id)),
                AttentionAlert.cursor.is_(None),
            )
            .order_by(AttentionAlert.event_id)
        ).all()
        done = list(
            session.scalars(
                select(AttentionAlert)
                .where(AttentionAlert.source_at < now - inbox.WINDOW)
                .limit(500)
            )
        )
        groups: dict[tuple, list[tuple[AttentionAlert, str, int]]] = {}
        if held:
            clock = cursors.engine_cursor(session, "alert_release")
            judge.read([ev for _, ev in held])
            due = []
            for row, ev in held:
                account = judge.accounts.get(row.account_id)
                found = judge.verdict(ev, account) if account else None
                if found is None or now >= row.source_at + ALERT_WINDOW:
                    done.append(row)
                    continue
                why, level = found
                quiet = None
                if level < 4:
                    quiet = quiet_until(account, now) or quiet_until(account, ev.at)
                if not quiet or quiet <= now:
                    # A person hears of an agent's run once, when it ends; a question at once.
                    by_run = account.kind == AccountKind.person and why != "waiting"
                    due.append((row, why, level, quiet, by_run))
            runs = inbox.runs_behind(session, {r.event_id for r, *_, by_run in due if by_run}, now)
            for row, why, level, quiet, by_run in due:
                run, live = runs.get(row.event_id, (None, False)) if by_run else (None, False)
                if not live:
                    group = (row.account_id, quiet or run or row.event_id)
                    groups.setdefault(group, []).append((row, why, level))
        if groups:
            seed_event_clock((clock.event_id,))
            for (_, group), batch in groups.items():
                batch.sort(key=lambda x: (x[2], x[0].event_id), reverse=True)
                winner, why, level = batch[0]
                winner.cursor = clock.event_id = new_event_id()
                winner.at, winner.reason, winner.loudness = now, why, level
                if isinstance(group, datetime):
                    winner.quiet_events = [
                        {"id": row.event_id, "reason": reason} for row, reason, _ in batch
                    ]
                done += [row for row, _, _ in batch[1:]]
            clock.updated_at = now
        for row in done:
            session.delete(row)
        session.commit()


def released(
    session: Session,
    account: Account,
    *,
    after: str = "0",
    limit: int | None = None,
    event_id: str | None = None,
    since: datetime | None = None,
    token_id: str | None = None,
    render: bool = True,
) -> list[dict[str, Any]]:
    """Read the same ordered, access-checked releases for every transport."""
    from slate.service import inbox, push

    q = (
        select(AttentionAlert)
        .where(AttentionAlert.account_id == account.id, AttentionAlert.cursor > after)
        .order_by(AttentionAlert.cursor)
    )
    if event_id:
        q = q.where(AttentionAlert.event_id == event_id)
    if since:
        q = q.where(AttentionAlert.at >= since)
    rows = session.scalars(q).all()
    if not render:
        return [
            {
                "event_id": row.event_id,
                "reason": row.reason,
                "loudness": row.loudness,
                "released_at": row.at,
                "source_at": row.source_at,
            }
            for row in rows
        ]
    if not rows:
        return []
    gate = access.EventGate(account.id, token_id)
    gate.load(session)
    out = []
    with access.reading_as(session, gate.access or account):
        for row in rows:
            notes = []
            for ref in row.quiet_events or [{"id": row.event_id, "reason": row.reason}]:
                ev = session.scalar(select(Event).where(Event.id == ref["id"]))
                if ev is None or _is_muted_chat(account, ev, ref["reason"]):
                    continue
                payload = event_payload(ev)
                projected = gate.project(session, payload)
                # The digest renderer uses the same recipient-scoped snapshot as projection.
                if projected is None or (
                    account.role == "guest" and ev.type != "account.digest" and projected != payload
                ):
                    continue
                note = push.notification_for(session, ev, ref["reason"])
                if note:
                    notes.append((ev, note, projected))
            if not notes:
                continue
            ev, note, projected = notes[0]
            entry = None
            if row.quiet_events:
                note.pop("question", None)
                note = {
                    **note,
                    "title": f"{len(notes)} things while you were away",
                    "body": "; ".join(n["title"] for _, n, _ in notes)[:240],
                    "tag": f"quiet:{row.cursor}",
                }
            elif token_id:
                entry = inbox.entry_view(session, account, ev, row.reason)
                if entry:
                    entry["event"] = {**projected, "item_id": entry["event"]["item_id"]}
            item_id = entry["event"]["item_id"] if entry else ev.item_id
            out.append(
                {
                    **note,
                    "cursor": row.cursor,
                    "at": jsonable(row.at),
                    "event_id": row.event_id,
                    "loudness": row.loudness,
                    "silent": row.loudness < 3,
                    "reason": row.reason,
                    "item_id": None if row.quiet_events else item_id,
                    "entry": entry,
                }
            )
            if limit is not None and len(out) >= limit:
                break
    return out


def latest_cursor(session: Session, account_id: str) -> str:
    """The starting point for a new alert reader."""
    return (
        session.scalar(
            select(AttentionAlert.cursor)
            .where(AttentionAlert.account_id == account_id, AttentionAlert.cursor.is_not(None))
            .order_by(AttentionAlert.cursor.desc())
            .limit(1)
        )
        or "0"
    )
