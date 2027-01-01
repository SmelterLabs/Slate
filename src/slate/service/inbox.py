"""The notifications inbox: what happened that an account should hear about, read from `events`.

Nothing is copied into a notifications table. An entry is an event, chosen for one account by
`reason_for()`:

- `mention`  — an explicit @mention, or a task Ask addressed to the account (no watch needed)
- `reply`    — a reply in a chat thread, task discussion, or doc thread the account joined
- `assigned` — the account was added to an item's assignees
- `waiting`  — an item was marked waiting on the account, or an agent asked the account
  again (`item.reported` with `after.waiting_on` and `after.again`: the first time, the
  `waiting_on_account_id` change is the entry). An ask's own Ask (`comment.assigned` with
  `after.ask`) is not also a `mention`.
- `failed`   — Slate gave up running a card after its agent's run failed three times in a row
  (`item.run_failed`, `after.notify`: the card's person assignees and watchers, else the
  owners). A `failed` report before that is nobody's news, and neither is the take that
  retries it.
- `stalled`  — a card's agent stopped without finishing twice (it answered, Slate ran it
  again, it answered again: `item.stalled`). Told to the card's enabled person assignees and
  watchers who can see it now, else the workspace owners (`person_recipients`).
- `closed`   — an agent closed the account's own card: one assigned to it, or one it filed that
  nobody is assigned to (`Follows.closes`; in place of `status`)
- `due`      — a due or overdue nudge on an item assigned to the account
- `unblocked` — an open item assigned to the account no longer waits on anything
- `nudge`    — a task is due for (or Run now was pressed on) an agent no runner wakes (`wake`
  pull or manual): its owner is told to go and start it (`item.run_requested` `after.notify`)
- `reminder` — a reminder set for the account came due (service/reminders.py)
- `digest`   — the account's daily digest (no item)
- `health`   — a background poller kept failing, or works again (`health.alert` /
  `health.recovered`, service/health.py); owners and admins only, no item
- `access`   — a guest's browser session ends in three days (`session.expiring`,
  service/sessions.py): told to the guest and to whoever invited them, no item
- `comment`, `status`, `update`, `archived`, `moved` — something changed on an item the
  account follows (assigned to it or watching it)
- `watching` — someone added the account as a watcher by hand (or removed it: a watch
  never ends silently), or any other activity on an item it watches (description, tags,
  assignees, checklists, files, links, subtasks, an agent's report, ...): ClickUp's
  "anything on a task you watch". Creating, being assigned to
  or commenting on an item auto-watches it for people (service/watchers.py), so this is how
  the creator hears about their task. A run of description saves by one author on one item
  shows as its newest entry only.

The account's own changes are never news. Read and cleared state lives in `inbox_state` (a
read-through / cleared-through cursor) and `inbox_marks` (one entry at a time); changing it is
an `inbox.read` / `inbox.cleared` event whose `subject_id` is the account, so every board the
account has open updates its unread count live.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from slate.db import one_of
from slate.ids import event_id_floor
from slate.models import (
    Account,
    AccountKind,
    Comment,
    DocComment,
    Event,
    InboxMark,
    InboxState,
    Item,
    ItemAssignee,
    List,
    Message,
    Role,
    Section,
    Status,
    Watcher,
    WorkLease,
    utcnow,
)
from slate.service import access, attention
from slate.service.core import Actor, apply_change, event_payload
from slate.service.errors import Invalid
from slate.service.lists import CLOSED_KINDS, LIVE_WORK_LIST

WINDOW = timedelta(days=30)
MAX_ENTRIES = 500
# The most candidates read per query; the inbox pages on until it has its entries or the window
# ends.
PAGE = 500

MENTION_TYPES = (
    "item.commented",
    "item.mentioned",
    "message.posted",
    "message.edited",
    "doc.mentioned",
)
# Chat entries: read with their message (service/chat.py `read_check`).
CHAT_TYPES = ("message.posted", "message.edited")
DUE_TYPES = ("item.due", "item.overdue")
# Told to the item's assignees only (like due nudges), not to watchers.
ASSIGNEE_TYPES = (*DUE_TYPES, "item.unblocked")
HEALTH_TYPES = ("health.alert", "health.recovered")
FOLLOW_TYPES = (
    "item.commented",
    "item.status_changed",
    "item.updated",
    "item.archived",
    "item.trashed",
    "item.moved",
)
# item.updated fields worth a notification; the rest (position, body edits mid-typing) are noise,
# and completed_at always comes with an item.status_changed.
NEWS_FIELDS = frozenset({"due_at", "priority", "title", "start_at"})
# Activity a watcher hears about on top of FOLLOW_TYPES (reason `watching`).
WATCH_TYPES = (
    "item.watched",
    "item.assigned",
    "item.unarchived",
    "item.restored",
    "item.split",
    "item.linked",
    "item.unlinked",
    "item.attachment_added",
    "item.attachment_removed",
    "item.reported",
    "checklist.created",
    "checklist.deleted",
    "checklist.entry_added",
    "checklist.entry_checked",
    "checklist.entry_unchecked",
    "checklist.entry_removed",
)
# item.updated fields that are bookkeeping, never activity (completed_at rides with a status).
QUIET_FIELDS = frozenset({"position", "completed_at", "due_date_only"})


@dataclass(frozen=True)
class Follows:
    """The items an account hears about: assigned (also due nudges) or watching. Creating an
    item does not follow it: what you filed yourself is not news to you."""

    assigned: frozenset[str]
    followed: frozenset[str]
    watched: frozenset[str] = frozenset()
    due_suppressed: frozenset[str] = frozenset()
    # Cards whose stall (`item.stalled`, in the window) this account is told about.
    stalls: frozenset[str] = frozenset()
    # Events (not cards) in which an agent closed a card that is this account's own.
    closes: frozenset[str] = frozenset()


def _agent_closes(session: Session, *where: Any) -> dict[str, set[str]]:
    """By account, the status changes among `where` in which an agent closed its own card: one
    assigned to it, or one it filed that nobody is assigned to."""
    was, now = aliased(Status), aliased(Status)
    out: dict[str, set[str]] = defaultdict(set)
    for event_id, filer, assignee in session.execute(
        select(Event.id, Item.created_by, ItemAssignee.account_id)
        .join(Item, Item.id == Event.item_id)
        .join(Account, Account.id == Event.actor_id)
        .join(now, now.id == func.json_extract(Event.after_json, "$"))
        .outerjoin(was, was.id == func.json_extract(Event.before_json, "$"))
        .outerjoin(ItemAssignee, ItemAssignee.item_id == Event.item_id)
        .where(
            Event.type == "item.status_changed",
            Account.kind == AccountKind.agent,
            now.kind.in_(CLOSED_KINDS),
            or_(was.id.is_(None), was.kind.not_in(CLOSED_KINDS)),
            *where,
        )
    ):
        out[assignee or filer].add(event_id)
    return out


def follows(session: Session, account_id: str) -> Follows:
    can_alert_due = LIVE_WORK_LIST & Item.parked_until.is_(None)
    assignments = session.execute(
        select(ItemAssignee.item_id, can_alert_due)
        .join(Item, Item.id == ItemAssignee.item_id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .where(ItemAssignee.account_id == account_id)
    ).all()
    assigned = frozenset(item_id for item_id, _ in assignments)
    watching = frozenset(
        session.scalars(select(Watcher.item_id).where(Watcher.account_id == account_id))
    )
    stalled = session.scalars(
        select(Event.item_id)
        .where(Event.type == "item.stalled", Event.at >= utcnow() - WINDOW)
        .distinct()
    ).all()
    stalls = frozenset(i for i in stalled if account_id in person_recipients(session, i))
    suppressed_fallback = session.scalars(
        select(Event.item_id)
        .join(Item, Item.id == Event.item_id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .where(
            Event.type.in_(DUE_TYPES),
            Event.at >= utcnow() - WINDOW,
            ~can_alert_due,
            _in_after("$.notify", account_id),
        )
        .distinct()
    )
    closes = _agent_closes(
        session,
        Event.at >= utcnow() - WINDOW,
        or_(
            Event.item_id.in_(
                select(ItemAssignee.item_id).where(ItemAssignee.account_id == account_id)
            ),
            Item.created_by == account_id,
        ),
    )
    return Follows(
        assigned=assigned,
        followed=assigned | watching,
        watched=watching,
        stalls=stalls,
        closes=frozenset(closes[account_id]),
        due_suppressed=frozenset(item_id for item_id, can_alert in assignments if not can_alert)
        | frozenset(suppressed_fallback),
    )


def follows_among(
    session: Session, account_ids: Iterable[str], events: Sequence[Event]
) -> dict[str, Follows]:
    """`follows` for every account at once, narrowed to the items these events are about."""
    items = {ev.item_id for ev in events if ev.item_id}
    items |= {p for ev in events if ev.type == "item.created" and (p := _parent_of(ev))}
    assigned: dict[str, set[str]] = defaultdict(set)
    watching: dict[str, set[str]] = defaultdict(set)
    stalls: dict[str, set[str]] = defaultdict(set)
    for table, found in ((ItemAssignee, assigned), (Watcher, watching)):
        for account_id, item_id in session.execute(
            select(table.account_id, table.item_id).where(table.item_id.in_(one_of(items)))
        ):
            found[account_id].add(item_id)
    for item_id in {ev.item_id for ev in events if ev.type == "item.stalled" and ev.item_id}:
        for account_id in person_recipients(session, item_id):
            stalls[account_id].add(item_id)
    closes: dict[str, set[str]] = defaultdict(set)
    if moved := [ev.id for ev in events if ev.type == "item.status_changed"]:
        closes = _agent_closes(session, Event.id.in_(one_of(moved)))
    due_suppressed: frozenset[str] = frozenset()
    if due := {ev.item_id for ev in events if ev.type in DUE_TYPES and ev.item_id}:
        due_suppressed = frozenset(
            session.scalars(
                select(Item.id)
                .join(List, List.id == Item.list_id)
                .join(Section, Section.id == List.section_id)
                .where(Item.id.in_(one_of(due)), ~(LIVE_WORK_LIST & Item.parked_until.is_(None)))
            )
        )
    return {
        a: Follows(
            assigned=frozenset(assigned[a]),
            followed=frozenset(assigned[a] | watching[a]),
            watched=frozenset(watching[a]),
            due_suppressed=due_suppressed,
            stalls=frozenset(stalls[a]),
            closes=frozenset(closes[a]),
        )
        for a in account_ids
    }


def person_recipients(session: Session, item_id: str) -> set[str]:
    """People to notify about a card: enabled assignees and watchers who can see it
    now (a revoked share counts for nothing), else the enabled workspace owners."""
    from slate.service import access  # noqa: PLC0415 (access imports this module's peers)

    with access.unrestricted(session):
        item = session.get(Item, item_id)
        if item is None:
            return set()
        people = session.scalars(
            select(Account).where(
                Account.kind == AccountKind.person,
                Account.disabled_at.is_(None),
                or_(
                    Account.id.in_(
                        select(ItemAssignee.account_id).where(ItemAssignee.item_id == item_id)
                    ),
                    Account.id.in_(select(Watcher.account_id).where(Watcher.item_id == item_id)),
                ),
            )
        ).all()
        told = set()
        for person in people:
            reach = access.compute(session, person)
            if reach.lists is None or reach.lists.get(item.list_id, 0) >= access.VIEW:
                told.add(person.id)
        return told or set(
            session.scalars(
                select(Account.id).where(Account.role == Role.owner, Account.disabled_at.is_(None))
            )
        )


def _handles(value: Any) -> list[str]:
    if isinstance(value, dict):
        value = value.get("mentions")
    return [str(v) for v in value] if isinstance(value, list) else []


def _parent_of(ev: Event) -> str | None:
    """The item a new subtask was filed under."""
    return ev.after_json.get("parent_id") if isinstance(ev.after_json, dict) else None


def _sees_health(account: Account) -> bool:
    return Role(account.role or Role.member) in (Role.owner, Role.admin)


def reason_for(ev: Event, account: Account, f: Follows) -> str | None:
    """Why `account` should hear about `ev`, or None."""
    if ev.type == "inbox.escalated":
        return (ev.after_json or {}).get("reason") if ev.subject_id == account.id else None
    if ev.type == "item.reminder":
        # Reminders you set for yourself are news too: that is their point.
        return "reminder" if (ev.after_json or {}).get("account_id") == account.id else None
    if ev.type == "item.unparked":
        return "reminder" if account.id in ((ev.after_json or {}).get("notify") or []) else None
    if ev.type == "account.digest":
        return "digest" if ev.subject_id == account.id else None
    if ev.type in HEALTH_TYPES:
        return "health" if _sees_health(account) else None
    if ev.type == "session.expiring":
        return "access" if ev.subject_id == account.id else None
    if ev.actor_id == account.id:
        return None
    if ev.type == "item.run_requested":
        return "nudge" if account.id in ((ev.after_json or {}).get("notify") or []) else None
    if ev.type == "item.run_failed":
        return "failed" if account.id in ((ev.after_json or {}).get("notify") or []) else None
    if ev.type == "item.stalled":
        return "stalled" if ev.item_id in f.stalls else None
    if ev.type == "comment.assigned":
        after = ev.after_json or {}
        # An agent's ask is told as `waiting` (its wait), not also as a mention.
        return (
            "mention" if after.get("assignee_id") == account.id and not after.get("ask") else None
        )
    if ev.type in MENTION_TYPES and account.handle in _handles(ev.after_json):
        return "mention"
    if ev.type == "item.commented" and account.id in ((ev.after_json or {}).get("reply_to") or []):
        return "reply"
    if ev.type == "doc.mentioned" and account.id in ((ev.after_json or {}).get("reply_to") or []):
        return "reply"
    if ev.type == "message.posted":
        followers = (ev.after_json or {}).get("thread_followers") or []
        return "reply" if account.id in followers else "chat"
    if ev.type == "item.assigned":
        before = set(_handles(ev.before_json))
        if account.handle in _handles(ev.after_json) and account.handle not in before:
            return "assigned"
    if ev.field == "waiting_on_account_id" and ev.after_json == account.id:
        return "waiting"
    if ev.type == "item.reported":
        after = ev.after_json if isinstance(ev.after_json, dict) else {}
        if after.get("waiting_on") == account.id and after.get("again"):
            return "waiting"
        if "failed" in (after.get("state"), (ev.before_json or {}).get("state")):
            return None  # a failed run and its retry are quiet; `item.run_failed` tells people
        if after.get("reason") == "stale":
            return None  # Slate clearing a badge nothing was running behind
        # Otherwise only a watcher hears about it (below, a change of state).
    if ev.type in DUE_TYPES:
        if ev.item_id not in f.due_suppressed and (
            ev.item_id in f.assigned or account.id in ((ev.after_json or {}).get("notify") or [])
        ):
            return "due"
        return None
    if ev.type == "item.unblocked":
        still_open = (ev.after_json or {}).get("open", True)
        return "unblocked" if ev.item_id in f.assigned and still_open else None
    if ev.type == "item.watched":
        # Added by someone else, by hand (an auto-watch rides with being assigned: no news).
        added = ev.after_json == account.id and ev.field != "auto"
        return "watching" if added else None
    if ev.type == "item.unwatched":
        # Removed by someone else (your own unwatch is not news: the actor check above).
        return "watching" if ev.before_json == account.id else None
    if ev.type == "item.created":
        # A subtask filed under an item the account watches.
        return "watching" if _parent_of(ev) in f.watched else None
    if ev.id in f.closes:
        return "closed"
    if ev.item_id not in f.followed:
        return None
    if ev.type == "item.commented":
        return "comment"
    if ev.type == "item.status_changed":
        return "status"
    if ev.type == "item.updated" and ev.field in NEWS_FIELDS:
        return "update"
    if ev.type in ("item.archived", "item.trashed"):
        return "archived"
    if ev.type == "item.moved":
        return "moved"
    if ev.item_id in f.watched and _watch_news(ev):
        return "watching"
    return None


def _watch_news(ev: Event) -> bool:
    """Activity a watcher hears about beyond the follow reasons above."""
    if ev.type == "item.updated":
        return ev.field not in QUIET_FIELDS
    if ev.type == "item.reported":
        # A state change (working, blocked, review, done), not every progress tick.
        before = ev.before_json if isinstance(ev.before_json, dict) else {}
        after = ev.after_json if isinstance(ev.after_json, dict) else {}
        return before.get("state") != after.get("state")
    return ev.type in WATCH_TYPES and ev.type != "item.watched"


# Reasons about a followed item. When the same actor's change on that item also made it wait
# on the account (an agent's blocked reply: a comment, a report and the waiting_on change),
# the `waiting` entry says it all and these are dropped (`waiting_covers`).
FOLLOW_REASONS = frozenset({"comment", "status", "update", "archived", "moved", "watching"})
# Every reason `reason_for()` gives (the module docstring says what each means). The API's
# `Reason` repeats it; `tests/test_state_vocabularies.py` keeps the three in step.
REASONS = (
    "mention",
    "chat",
    "reply",
    "assigned",
    "waiting",
    "due",
    "unblocked",
    "nudge",
    "reminder",
    "digest",
    "health",
    "access",
    "failed",
    "stalled",
    "closed",
    *sorted(FOLLOW_REASONS),
)
SAME_CHANGE = timedelta(seconds=2)


def made_wait(account_id: str) -> Any:
    """SQL: the event says its item waits on the account."""
    return or_(
        (Event.field == "waiting_on_account_id")
        & (func.json_extract(Event.after_json, "$") == account_id),
        (Event.type == "item.reported")
        & (func.json_extract(Event.after_json, "$.waiting_on") == account_id),
    )


def waits_among(session: Session, events: Sequence[Event]) -> dict[str, list[tuple]]:
    """By account, the (actor, item, at) of each change that made one of these events' items wait
    on it around then: what `waiting_covers` judges the events by."""
    when = [ev.at for ev in events]
    waits_on = case(
        (Event.field == "waiting_on_account_id", func.json_extract(Event.after_json, "$")),
        else_=func.json_extract(Event.after_json, "$.waiting_on"),
    )
    out: dict[str, list[tuple]] = defaultdict(list)
    for account_id, *wait in session.execute(
        select(waits_on, Event.actor_id, Event.item_id, Event.at).where(
            Event.item_id.in_(one_of({ev.item_id for ev in events if ev.item_id})),
            Event.at.between(min(when) - SAME_CHANGE, max(when) + SAME_CHANGE),
            or_(Event.field == "waiting_on_account_id", Event.type == "item.reported"),
        )
    ):
        if account_id:
            out[account_id].append(tuple(wait))
    return out


def waiting_covers(ev: Event, why: str | None, waited: Sequence[tuple]) -> bool:
    """Whether `ev`'s follow entry is part of a change already told as `waiting`."""
    if why not in FOLLOW_REASONS:
        return False
    return any(
        actor == ev.actor_id and item == ev.item_id and abs(at - ev.at) <= SAME_CHANGE
        for actor, item, at in waited
    )


def runs_behind(
    session: Session, event_ids: Iterable[str], now: datetime
) -> dict[str, tuple[str, bool]]:
    """Of these events, the ones an agent wrote during a run of the card: `{event id: (the
    run's work-start event, whether its lease is still live)}`."""
    start, begun, finish = aliased(Event), aliased(Event), aliased(Event)
    newest_start = (
        select(func.max(start.id))
        .where(
            start.item_id == Event.item_id,
            start.type == "item.work_started",
            start.id <= Event.id,
        )
        .scalar_subquery()
    )
    live = (
        (WorkLease.account_id == Event.actor_id)
        & (WorkLease.claimed_at <= Event.at)
        & (WorkLease.until >= now)
    )
    rows = session.execute(
        select(Event.id, begun.id, live)
        .select_from(Event)
        .join(begun, begun.id == newest_start)
        .join(Account, Account.id == Event.actor_id)
        .outerjoin(WorkLease, WorkLease.item_id == Event.item_id)
        .where(
            Event.id.in_(one_of(event_ids)),
            Account.kind == AccountKind.agent,
            begun.actor_id == Event.actor_id,
            ~exists().where(
                finish.item_id == Event.item_id,
                finish.type == "item.work_finished",
                finish.id > begun.id,
                finish.id <= Event.id,
            ),
        )
    )
    return {event_id: (run, bool(is_live)) for event_id, run, is_live in rows}


def _state(session: Session, account_id: str) -> InboxState | None:
    return session.get(InboxState, account_id)


def entries(
    session: Session,
    account: Account,
    *,
    limit: int = 100,
    unread_only: bool = False,
    reason: str | None = None,
) -> list[dict[str, Any]]:
    """The account's inbox, newest first, each entry the event plus why and whether it is read."""
    f = follows(session, account.id)
    state = _state(session, account.id)
    marks = {
        m.event_id: m.cleared
        for m in session.scalars(select(InboxMark).where(InboxMark.account_id == account.id))
    }
    read_through = state.read_through if state else None
    q = _candidates(
        account,
        f,
        state,
        unread_only=unread_only,
        now=utcnow(),
        include_chat=reason == "chat",
    )
    out: list[dict[str, Any]] = []
    edits: set[tuple[str | None, str]] = set()
    chat_read: Callable[[str | None, str], bool] | None = None
    want = min(limit, MAX_ENTRIES)
    # Most candidates are entries, so a first page near the asked size is usually enough.
    size, older = min(PAGE, 2 * want), q
    while len(out) < want and (page := session.scalars(older.limit(size)).all()):
        waited = waits_among(session, page).get(account.id, ())
        for ev in page:
            why = reason_for(ev, account, f)
            if why is None or marks.get(ev.id) is True or waiting_covers(ev, why, waited):
                continue
            if why == "watching" and ev.field == "body_md":
                # Description autosaves: one entry per author and item, the newest.
                if (ev.item_id, ev.actor_id) in edits:
                    continue
                edits.add((ev.item_id, ev.actor_id))
            if reason and why != reason:
                continue
            read = ev.id in marks or (read_through is not None and ev.id <= read_through)
            if not read and ev.type in CHAT_TYPES and ev.subject_id:
                # A chat mention or reply is read when its message is: the channel's read
                # state is the one record, whichever device or path read it.
                if chat_read is None:
                    from slate.service.chat import read_check  # noqa: PLC0415

                    chat_read = read_check(session, account)
                read = chat_read((ev.after_json or {}).get("channel"), ev.subject_id)
            display = ev
            if ev.type == "inbox.escalated":
                display = attention.original_event(session, ev, account)
                if display is None:
                    continue
                read = read or not attention.pending(session, display, account, why)
            if unread_only and read:
                continue
            view = event_payload(ev)
            if display is not ev:
                view["item_id"] = display.item_id
            out.append({"event": view, "reason": why, "read": read, "_ev": ev, "_display": display})
            if len(out) >= want:
                break
        if len(page) < size:
            break
        size, older = PAGE, q.where(Event.id < page[-1].id)
    _finish(session, account, out)
    return out


def entry_view(session: Session, account: Account, ev: Event, reason: str) -> dict | None:
    """Shape an alert's source entry in the same format as the inbox."""
    display = attention.original_event(session, ev, account) if ev.type == "inbox.escalated" else ev
    if display is None:
        return None
    view = event_payload(ev)
    if display is not ev:
        view["item_id"] = display.item_id
    state = _state(session, account.id)
    mark = session.get(InboxMark, (account.id, ev.id))
    read = bool(
        mark
        or (state and state.read_through and ev.id <= state.read_through)
        or (display is not ev and not attention.pending(session, display, account, reason))
    )
    if not read and ev.type in CHAT_TYPES and ev.subject_id:
        from slate.service.chat import read_check

        read = read_check(session, account)((ev.after_json or {}).get("channel"), ev.subject_id)
    out = {
        "event": view,
        "reason": reason,
        "read": read,
        "_ev": ev,
        "_display": display,
    }
    _finish(session, account, [out])
    return out


def _in_after(path: str, value: str) -> Any:
    """SQL: the JSON array at `path` in the event's `after` holds `value`."""
    each = func.json_each(Event.after_json, path).table_valued("value")
    return select(each.c.value).where(each.c.value == value).exists()


def _candidates(
    account: Account,
    f: Follows,
    state: InboxState | None,
    *,
    unread_only: bool,
    now: datetime,
    include_chat: bool,
):
    """The events `reason_for` could say yes to for this account, newest first.

    Every condition names the account (its handle, its id, an item it follows), so other
    people's traffic never fills the page; `reason_for` stays the judge. The window is also a
    primary-key range (event ids are time-ordered), so the scan stops at the window's start.
    """
    since = now - WINDOW
    me = account.id

    def after(path: str) -> Any:
        return func.json_extract(Event.after_json, path)

    conds = [
        (Event.type == "item.reminder") & (after("$.account_id") == me),
        (Event.type == "item.unparked") & _in_after("$.notify", me),
        (Event.type == "account.digest") & (Event.subject_id == me),
        (Event.type == "session.expiring") & (Event.subject_id == me),
        Event.type.in_(MENTION_TYPES) & _in_after("$.mentions", account.handle),
        Event.type.in_(MENTION_TYPES) & _in_after("$", account.handle),
        Event.type.in_(("item.commented", "doc.mentioned")) & _in_after("$.reply_to", me),
        (Event.type == "message.posted") & _in_after("$.thread_followers", me),
        (Event.type == "inbox.escalated") & (Event.subject_id == me),
        Event.type.in_(DUE_TYPES) & _in_after("$.notify", me),
        (Event.type == "item.assigned") & _in_after("$", account.handle),
        (Event.type == "comment.assigned") & (after("$.assignee_id") == me),
        made_wait(me),
        (Event.type == "item.run_requested") & _in_after("$.notify", me),
        (Event.type == "item.run_failed") & _in_after("$.notify", me),
        (Event.type == "item.watched") & Event.field.is_(None) & (after("$") == me),
        (Event.type == "item.unwatched") & (func.json_extract(Event.before_json, "$") == me),
    ]
    if include_chat:
        conds.append(Event.type == "message.posted")
    if _sees_health(account):
        conds.append(Event.type.in_(HEALTH_TYPES))
    if f.stalls:
        conds.append((Event.type == "item.stalled") & Event.item_id.in_(f.stalls))
    if f.closes:
        conds.append(Event.id.in_(f.closes))
    if f.followed:
        conds.append(Event.item_id.in_(f.followed) & Event.type.in_(FOLLOW_TYPES + ASSIGNEE_TYPES))
    if f.watched:
        conds.append(Event.item_id.in_(f.watched) & Event.type.in_(WATCH_TYPES))
        conds.append((Event.type == "item.created") & after("$.parent_id").in_(f.watched))
    from slate.service.comments import not_about_deleted_comment  # noqa: PLC0415

    # A day's slack on the id bound: `at` stays the exact test.
    floor = event_id_floor(since - timedelta(days=1))
    if state and state.cleared_through:
        floor = max(floor, state.cleared_through)
    if unread_only and state and state.read_through:
        # Read through the cursor is never unread; marks past it are checked in Python.
        floor = max(floor, state.read_through)
    return (
        select(Event)
        .where(
            Event.id > floor,
            Event.at >= since,
            Event.actor_id != me,
            not_about_deleted_comment(),
            or_(*conds),
        )
        .order_by(Event.id.desc())
    )


def _finish(session: Session, account: Account, out: list[dict[str, Any]]) -> None:
    """Give each entry its loudness, excerpt, and what it is about, read in batches."""
    if not out:
        return
    ids = {e["event"]["item_id"] for e in out if e["event"]["item_id"]}
    rows = {i.id: i for i in session.scalars(select(Item).where(Item.id.in_(ids)))}
    # Held until the end, so that `event_level` finds each card and author in the session.
    _authors = session.scalars(
        select(Account).where(Account.id.in_({e["_ev"].actor_id for e in out}))
    ).all()

    # Batch-load visible comments, doc comments, and chat messages on the scoped session so
    # guests never see excerpts from hidden workspace-agent rows.
    comment_ids: set[str] = set()
    doc_comment_ids: set[str] = set()
    message_ids: set[str] = set()
    wait_item_ids: set[str] = set()
    for e in out:
        display = e["_display"]
        after = display.after_json if isinstance(display.after_json, dict) else {}
        if display.type in (
            "item.commented",
            "item.mentioned",
            "comment.assigned",
            "comment.edited",
        ):
            cid = display.subject_id or after.get("comment_id")
            if isinstance(cid, str):
                comment_ids.add(cid)
        elif display.type in CHAT_TYPES and display.subject_id:
            message_ids.add(display.subject_id)
        elif display.type == "doc.mentioned":
            dcid = after.get("comment_id")
            if isinstance(dcid, str):
                doc_comment_ids.add(dcid)
        elif e["reason"] == "waiting" and display.item_id:
            wait_item_ids.add(display.item_id)

    comments_by_id = (
        {
            c.id: c
            for c in session.scalars(select(Comment).where(Comment.id.in_(one_of(comment_ids))))
        }
        if comment_ids
        else {}
    )
    messages_by_id = (
        {
            m.id: m
            for m in session.scalars(
                select(Message).where(
                    Message.id.in_(one_of(message_ids)), Message.deleted_at.is_(None)
                )
            )
        }
        if message_ids
        else {}
    )
    doc_comments_by_id = (
        {
            dc.id: dc
            for dc in session.scalars(
                select(DocComment).where(DocComment.id.in_(one_of(doc_comment_ids)))
            )
        }
        if doc_comment_ids
        else {}
    )
    wait_ask_by_item: dict[str, Comment] = {}
    if wait_item_ids:
        for c in session.scalars(
            select(Comment)
            .where(
                Comment.item_id.in_(one_of(wait_item_ids)),
                Comment.assignee_id == account.id,
                Comment.resolved_at.is_(None),
            )
            .order_by(Comment.created_at.desc(), Comment.id.desc())
        ):
            wait_ask_by_item.setdefault(c.item_id, c)

    from slate.service.comments import ask_headline  # noqa: PLC0415

    for e in out:
        display = e.pop("_display")
        e["loudness"] = attention.event_level(session, e.pop("_ev"), e["reason"], account)
        item = rows.get(e["event"]["item_id"] or "")
        e["item_title"] = item.title if item else None
        e["list_id"] = item.list_id if item else None
        e["channel"] = None
        e["doc_id"] = None
        e["excerpt"] = None
        after_raw = display.after_json if isinstance(display.after_json, dict) else {}
        if display.type in (
            "item.commented",
            "item.mentioned",
            "comment.assigned",
            "comment.edited",
        ):
            cid = display.subject_id or after_raw.get("comment_id")
            c = comments_by_id.get(cid) if isinstance(cid, str) else None
            if c is not None:
                raw_text = (
                    c.body_md
                    if (c.body_md or "").strip()
                    else (ask_headline(c.ask_json) if c.ask_json is not None else "")
                )
                e["excerpt"] = access.scrub_excerpt(
                    session,
                    raw_text,
                    author_id=c.author_id,
                    shared=c.shared_by_id is not None,
                )
        elif display.type in CHAT_TYPES and display.subject_id:
            msg = messages_by_id.get(display.subject_id)
            if msg is not None:
                e["excerpt"] = access.scrub_excerpt(session, msg.body_md, author_id=msg.author_id)
        elif display.type == "doc.mentioned":
            dcid = after_raw.get("comment_id")
            dc = doc_comments_by_id.get(dcid) if isinstance(dcid, str) else None
            if dc is not None:
                e["excerpt"] = access.scrub_excerpt(session, dc.body_md, author_id=dc.author_id)
            else:
                after_view = e["event"]["after"] if isinstance(e["event"]["after"], dict) else {}
                e["excerpt"] = access.scrub_excerpt(
                    session, after_view.get("excerpt"), author_id=display.actor_id
                )
        elif e["reason"] == "waiting" and display.item_id:
            c = wait_ask_by_item.get(display.item_id)
            if c is not None:
                raw_text = ask_headline(c.ask_json) if c.ask_json is not None else (c.body_md or "")
                e["excerpt"] = access.scrub_excerpt(
                    session,
                    raw_text,
                    author_id=c.author_id,
                    shared=c.shared_by_id is not None,
                )
        if e["event"]["type"] == "item.unparked":
            after = e["event"]["after"] or {}
            note = after.get("note") or ""
            title = item.title if item else "Slate"
            e["item_title"] = (
                f"Back today: {title} (was waiting on {note})" if note else f"Back today: {title}"
            )
        if e["event"]["type"] == "session.expiring":
            after = e["event"]["after"] or {}
            e["item_title"] = f"Access to {after.get('section') or 'the project'}"
        if display.type == "doc.mentioned":
            # A doc page: the entry is about the page (its title as it was then).
            after = display.after_json or {}
            e["doc_id"] = after.get("doc_id")
            e["item_title"] = after.get("title") or "A doc"
        if display.type.startswith("message."):
            # A chat message: the entry is about its channel, not an item.
            after = display.after_json or {}
            e["channel"] = after.get("channel")
            from slate.service.chat import place  # noqa: PLC0415 (chat imports this module's peers)

            e["item_title"] = place(after.get("channel"), after.get("channel_name"))
        if e["event"]["type"] == "inbox.escalated":
            from slate.service.push import notification_for

            wording = notification_for(session, display, e["reason"])
            if wording:
                e["item_title"] = f"Still waiting: {wording['title']}"

    # Resolve `#<12-char item id>` links inside excerpts to `#<card title>` using only items
    # visible on this scoped session (so raw card IDs never show when the card is readable).
    from slate.service.chat import HASH_REF_RE  # noqa: PLC0415

    ref_ids = {
        m.group(1)
        for e in out
        if isinstance(e.get("excerpt"), str)
        for m in HASH_REF_RE.finditer(e["excerpt"])
    }
    if ref_ids:
        missing = ref_ids - set(rows)
        titles = {iid: it.title for iid, it in rows.items()}
        if missing:
            for iid, title in session.execute(
                select(Item.id, Item.title).where(Item.id.in_(one_of(missing)))
            ):
                titles[iid] = title
        if titles:
            for e in out:
                excerpt = e.get("excerpt")
                if isinstance(excerpt, str):
                    resolved = HASH_REF_RE.sub(
                        lambda m: f"#{titles[m.group(1)]}" if m.group(1) in titles else m.group(0),
                        excerpt,
                    )
                    if resolved != excerpt:
                        e["excerpt"] = (
                            resolved if len(resolved) <= 140 else resolved[:139].rstrip() + "…"
                        )


def unread_count(session: Session, account: Account) -> int:
    return len(entries(session, account, limit=MAX_ENTRIES, unread_only=True))


def _known(session: Session, event_ids: Iterable[str]) -> list[str]:
    ids = sorted(set(event_ids))
    if not ids:
        return []
    found = set(session.scalars(select(Event.id).where(Event.id.in_(ids))))
    missing = [i for i in ids if i not in found]
    if missing:
        raise Invalid(f"unknown event ids: {', '.join(missing[:5])}")
    return ids


def _item_event_ids(session: Session, account: Account, item_id: str) -> list[str]:
    return [
        e["event"]["id"]
        for e in entries(session, account, limit=MAX_ENTRIES)
        if e["event"]["item_id"] == item_id
    ]


def _newest(session: Session) -> str | None:
    return session.scalar(select(Event.id).order_by(Event.id.desc()).limit(1))


def mark(
    session: Session,
    actor: Actor,
    *,
    cleared: bool,
    event_ids: Sequence[str] = (),
    item_id: str | None = None,
    everything: bool = False,
) -> dict[str, Any]:
    """Mark entries read (or clear them): by event id, every entry for one item, or all.

    One `inbox.read` / `inbox.cleared` event records what was marked.
    """
    account = session.get(Account, actor.account_id)
    assert account is not None
    if not (event_ids or item_id or everything):
        raise Invalid("name event_ids, an item_id, or all")
    if len(event_ids) > MAX_ENTRIES:
        raise Invalid(f"name at most {MAX_ENTRIES} event_ids at once")
    kind = "inbox.cleared" if cleared else "inbox.read"
    with apply_change(session, actor) as cx:
        if everything:
            through = _newest(session)
            state = _state(session, account.id)
            if state is None:
                state = InboxState(account_id=account.id)
                session.add(state)
            state.read_through = through
            if cleared:
                state.cleared_through = through
            cx.record(kind, subject_id=account.id, after={"through": through}, covers=[state])
            return {"through": through}
        ids = list(event_ids) if event_ids else _item_event_ids(session, account, item_id or "")
        ids = _known(session, ids)
        # One query for the marks already there: a `session.get` per id would autoflush the
        # marks added so far before their event is recorded, which the write guard refuses.
        existing = {
            m.event_id: m
            for m in session.scalars(
                select(InboxMark).where(
                    InboxMark.account_id == account.id, InboxMark.event_id.in_(ids)
                )
            )
        }
        touched = []
        for eid in dict.fromkeys(ids):
            m = existing.get(eid)
            if m is None:
                m = InboxMark(account_id=account.id, event_id=eid, cleared=cleared)
                session.add(m)
                touched.append(m)
            elif cleared and not m.cleared:
                m.cleared = True
                touched.append(m)
        if touched:
            cx.record(
                kind,
                subject_id=account.id,
                after={"event_ids": [m.event_id for m in touched]},
                covers=touched,
            )
        return {"event_ids": [m.event_id for m in touched]}
