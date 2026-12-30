"""Whom an event may concern, worked out once for every connected agent.

Working out what an event means to an agent (`checkin.why`, `work.is_takeable`) is far too much
work to repeat for each connected agent on each change. `recent` reads every new event once for
the whole process and keeps the newest of them, each with the accounts tied to its task. The agent
stream (live and catching up) and the long-polls ask it which events an account has to look at;
nothing else decides that.

It only ever says "this cannot concern you". Whatever is not clear (a type not listed here, a task
event without a task, an account it does not know) is looked at in full by everyone, because an
agent that looks once too often costs a little and one that is not woken never does its work.

It is a copy of the log and never a source: it is filled from committed rows, empty after a restart,
and a reader further behind than it reaches reads the log for itself.
"""

from __future__ import annotations

import asyncio
import json
import threading
from bisect import bisect_right
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from weakref import WeakKeyDictionary

import anyio
from sqlalchemy import literal, select, union_all
from sqlalchemy.orm import Session

from slate import db
from slate.db import PAGE_CHARS, one_of, page_within
from slate.models import (
    Account,
    AgentThread,
    Comment,
    Event,
    Item,
    ItemAssignee,
    Role,
    Watcher,
)
from slate.service.core import EVENT_SIZE

KEEP = 5000  # events kept (and at most PAGE_CHARS of their text)

# An event of these types concerns only the accounts it names and those tied to its task
# (`_ties`), so everyone else can pass over it. Any other type, a new one included, is always
# looked at in full: add one here only after deciding that this holds for it
# (`tests/test_agent_fanout.py` asks).
SKIPPABLE_TYPES = frozenset(
    [
        "channel.read",
        "checklist.created",
        "checklist.deleted",
        "checklist.entry_added",
        "checklist.entry_checked",
        "checklist.entry_removed",
        "checklist.entry_unchecked",
        "checklist.entry_updated",
        "checklist.updated",
        "comment.answered",
        "comment.assigned",
        "comment.deleted",
        "comment.edited",
        "comment.reacted",
        "comment.resolved",
        "comment.seen",
        "comment.unreacted",
        "doc.agent_turn",
        "doc.comment_assigned",
        "doc.comment_edited",
        "doc.comment_resolved",
        "doc.commented",
        "doc.mentioned",
        "doc.mentioned_agent",
        "doc.updated",
        "inbox.cleared",
        "inbox.read",
        "item.approval_decided",
        "item.archived",
        "item.assigned",
        "item.attachment_added",
        "item.attachment_removed",
        "item.blocked",
        "item.commented",
        "item.created",
        "item.custom_field_updated",
        "item.deleted",
        "item.due",
        "item.due_realigned",
        "item.due_soon",
        "item.late_result_retained",
        "item.linked",
        "item.mentioned",
        "item.moved",
        "item.overdue",
        "item.purged",
        "item.read",
        "item.reminder",
        "item.reminder_removed",
        "item.reminder_set",
        "item.reported",
        "item.restored",
        "item.retries_paused",
        "item.retries_resumed",
        "item.run_failed",
        "item.run_requested",
        "item.split",
        "item.stalled",
        "item.status_changed",
        "item.stop_requested",
        "item.trashed",
        "item.unarchived",
        "item.unblocked",
        "item.unlinked",
        "item.unparked",
        "item.unwatched",
        "item.updated",
        "item.watched",
        "item.work_finished",
        "item.work_started",
        "message.agent_turn",
        "message.deleted",
        "message.edited",
        "message.mentioned_agent",
        "message.posted",
        "message.reacted",
        "message.task_created",
        "message.unreacted",
    ]
)


@dataclass(frozen=True, slots=True)
class Listener:
    """An account that waits for news. `pool`: it also takes tasks nobody is assigned to."""

    account_id: str
    pool: bool


@dataclass(frozen=True, slots=True)
class Heard:
    """The events after a cursor that an account has to look at, and how far that goes."""

    ids: list[str]
    upto: str


@dataclass(frozen=True, slots=True)
class Note:
    """What is kept of one event."""

    id: str
    item_id: str | None
    everyone: bool  # looked at by all, whatever the rest says
    text: str  # an account the event names has its id or its handle in here
    tied: Collection[str] = ()  # accounts tied to its task when the event was read
    free: bool = False  # nobody was assigned to its task then


@dataclass(frozen=True, slots=True)
class _Kept:
    """The kept events, replaced as a whole: a reader needs no lock."""

    floor: str = ""  # every event after this id is in `notes`
    notes: Sequence[Note] = ()
    newest: str = ""
    chars: int = 0
    handles: Mapping[str, str] = field(default_factory=dict)  # by account id
    guests: frozenset[str] = frozenset()  # guests, and agents of their own

    def after(self, since: str) -> Sequence[Note]:
        return self.notes[bisect_right(self.notes, since, key=lambda n: n.id) :]

    def may_concern(self, note: Note, who: Listener, tied: Collection[str], free: bool) -> bool:
        """`tied` and `free` as `_ties` finds them for the event's task."""
        me = who.account_id
        handle = self.handles.get(me)
        return (
            handle is None
            or note.everyone
            or me in tied
            or me in note.text
            or handle in note.text
            # A guest, or its own agent, is not shown a workspace agent's assignment
            # (`access._guest_criteria`), so any task may look free to it.
            or bool(who.pool and note.item_id and (free or me in self.guests))
        )


def _note(*, id: str, type: str, item_id: str | None, **said: Any) -> Note:
    """From an event's payload, or as much of it as can name an account."""
    # A task's event names its task; chat, pages and read marks have none.
    taskless = item_id is None and type.startswith(("item.", "comment.", "checklist."))
    if type not in SKIPPABLE_TYPES or taskless:
        return Note(id, item_id, True, "")
    return Note(id, item_id, False, json.dumps(said, ensure_ascii=False))


def _ties(
    session: Session, notes: Iterable[Note], account_id: str | None = None
) -> tuple[dict[str, set[str]], set[str]]:
    """Who is tied to each task of `notes`, and the tasks nobody is assigned to. With `account_id`
    only that account's ties count; the assignees are still all there.

    Tied is everyone `checkin.why`, `work.eligible` and the agent stream's `closed` hint could
    answer for: a task's assignees, its watchers, who it waits on, who has an open Ask on it and
    who keeps a thread on it. A new way in there goes here too. Call it on a session with no caller
    bound: a tie the caller may not read is still a tie."""
    tasks = {n.item_id for n in notes if n.item_id and not n.everyone}
    tied: dict[str, set[str]] = {}
    if not tasks:
        return tied, set()
    ids = one_of(tasks)
    ways = [
        select(literal(0), Watcher.item_id, Watcher.account_id).where(Watcher.item_id.in_(ids)),
        select(literal(0), Item.id, Item.waiting_on_account_id).where(
            Item.id.in_(ids), Item.waiting_on_account_id.is_not(None)
        ),
        select(literal(0), Comment.item_id, Comment.assignee_id).where(
            Comment.item_id.in_(ids),
            Comment.assignee_id.is_not(None),
            Comment.resolved_at.is_(None),
        ),
        select(literal(0), AgentThread.item_id, AgentThread.account_id).where(
            AgentThread.item_id.in_(ids)
        ),
    ]
    if account_id is not None:
        ways = [way.where(way.selected_columns[2] == account_id) for way in ways]
    assigned = select(literal(1), ItemAssignee.item_id, ItemAssignee.account_id).where(
        ItemAssignee.item_id.in_(ids)
    )
    taken = set()
    for assignee, item_id, account in session.execute(union_all(assigned, *ways)):
        tied.setdefault(item_id, set()).add(account)
        if assignee:
            taken.add(item_id)
    return tied, tasks - taken


# The shared read runs beside the ordinary requests, never in the threads those need.
_READER = anyio.CapacityLimiter(1)


class Recent:
    """The newest events and whom each may concern. `reach`, `quiet` and `any_for` run on the event
    loop and touch no database but for the one shared read; `catch_up`, `missed` and `sift` read it
    and belong in a thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reading: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Task] = (
            WeakKeyDictionary()
        )
        self.clear()

    def clear(self) -> None:
        self._kept = _Kept()

    def catch_up(self) -> None:
        """Read what was committed since the last read."""
        with self._lock, db.SessionLocal() as session:
            kept = self._kept
            newer = select(Event).where(Event.id > kept.newest)
            rows, gap = page_within(session, newer, Event.id, EVENT_SIZE, KEEP, newest=True)
            if not rows:
                return
            fresh = [
                _note(
                    id=ev.id,
                    type=ev.type,
                    item_id=ev.item_id,
                    actor_id=ev.actor_id,
                    subject_id=ev.subject_id,
                    field=ev.field,
                    session_ref=ev.session_ref,
                    before=ev.before_json,
                    after=ev.after_json,
                )
                for ev in reversed(rows)
            ]
            # Read after the events, so a tie that came with one of them is seen.
            tied, free = _ties(session, fresh)
            fresh = [
                replace(n, tied=tied.get(n.item_id, ()), free=n.item_id in free) for n in fresh
            ]
            accounts = session.execute(
                select(Account.id, Account.handle, Account.role, Account.owner_account_id)
            ).all()
            # `gap`: more came than is kept, so what was there no longer joins up with it.
            notes = fresh if gap else [*kept.notes, *fresh]
            floor, drop = kept.floor, 1 if gap else 0
            chars = sum(len(n.text) for n in fresh[drop:]) + (0 if gap else kept.chars)
            while len(notes) - drop > KEEP or (chars > PAGE_CHARS and drop < len(notes)):
                chars -= len(notes[drop].text)
                drop += 1
            if drop:
                floor = notes[drop - 1].id
            guests = {a.id for a in accounts if a.role == Role.guest}
            self._kept = _Kept(
                floor=floor,
                notes=notes[drop:],
                newest=fresh[-1].id,
                chars=chars,
                handles={a.id: a.handle for a in accounts},
                guests=frozenset(
                    a.id for a in accounts if a.id in guests or a.owner_account_id in guests
                ),
            )

    async def reach(self, event_id: str) -> bool:
        """Whether everything up to `event_id` has been read, reading it now if need be: once,
        however many wait for it. False when the log does not hold that event."""
        loop = asyncio.get_running_loop()
        for _ in range(2):  # a read already under way may have begun before the event was written
            if self._kept.newest >= event_id:
                return True
            reading = self._reading.get(loop)
            if reading is None or reading.done():
                reading = self._reading[loop] = loop.create_task(
                    anyio.to_thread.run_sync(self.catch_up, limiter=_READER)
                )
            await asyncio.shield(reading)  # one waiter that goes away does not end it for all
        return self._kept.newest >= event_id

    def quiet(self, since: str, who: Listener) -> str | None:
        """The newest event read, when nothing after `since` up to it may concern `who`; None
        when something may, or when `since` is further back than what is kept."""
        kept = self._kept
        if since < kept.floor or any(
            kept.may_concern(n, who, n.tied, n.free) for n in kept.after(since)
        ):
            return None
        return max(since, kept.newest)

    def any_for(self, ids: Collection[str], who: Listener) -> bool:
        """Whether one of these events may concern `who`, or is not kept."""
        kept = self._kept
        before = min(ids)[:-1]  # a shorter id sorts before every longer one it begins
        found = [n for n in kept.after(before) if n.id in ids]
        return len(found) < len(ids) or any(kept.may_concern(n, who, n.tied, n.free) for n in found)

    def missed(self, since: str, who: Listener) -> Heard | None:
        """The events after `since` that may concern `who`, by its ties as they are now: it may have
        been given a task after most of them. None when `since` is further back than what is kept:
        read the log then, and `sift` it."""
        self.catch_up()
        kept = self._kept
        if since < kept.floor:
            return None
        notes = kept.after(since)
        return Heard(self._pick(kept, notes, who), notes[-1].id if notes else since)

    def sift(self, payloads: list[dict[str, Any]], who: Listener) -> list[dict[str, Any]]:
        """The ones of these events, as `who` may read them, that may concern it."""
        ids = set(self._pick(self._kept, [_note(**p) for p in payloads], who))
        return [p for p in payloads if p["id"] in ids]

    def _pick(self, kept: _Kept, notes: Sequence[Note], who: Listener) -> list[str]:
        with db.SessionLocal() as session:
            tied, free = _ties(session, notes, who.account_id)
        return [
            n.id
            for n in notes
            if kept.may_concern(n, who, tied.get(n.item_id, ()), n.item_id in free)
        ]


recent = Recent()
