"""Reminders and the daily digest: Slate telling someone about something at a time.

Reminders (`reminders` table): one account, one item, either a fixed `remind_at` or
`before_minutes` before the item's due date. Setting one records `item.reminder_set`, removing
one `item.reminder_removed`. The scheduler hook `fire_reminders()` records `item.reminder`
(actor: the `slate` system agent; `after` names the account, the note and the due date) when
one comes due, for open items only (not done or cancelled, not archived). Each reminder fires
once per time it points at (`fired_for`), so a reminder before a due date fires again if the
date moves later and the time comes round again.

Alerts before the due date (the board's "Before due" toggles): any number per item, none by
default. Setting the same `before_minutes` for the same account twice returns the one already
there (no second alert, no event), so toggles and agent retries are safe. A date-only due date
counts back from its due time, 17:00 workspace time (when it turns overdue): "1 hour before"
is 16:00 that day, "1 day before" 17:00 the day before. A new instance of a recurring task gets
the previous instance's before-due alerts (`copy_due_alerts`); fixed-time reminders stay put.

The daily digest (`send_digests()`, also a scheduler hook): at the account's `digest_hour`
(workspace time; prefs `digest` and `digest_hour`, default on at 7 for people, off for agents)
one `account.digest` event per account per day, with what is overdue, due today and waiting on
it. Nothing is recorded on a day with nothing in it. Idempotent: the day is in the event.

Both kinds of event reach the account's inbox (reasons `reminder`, `digest`), its check-in
(`why` the same) and phone/desktop push (service/push.py).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate import dates
from slate.dates import EARLIEST, local_day_bounds, parse_when
from slate.ids import new_id
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    Event,
    Item,
    ItemAssignee,
    List,
    Reminder,
    Section,
    Status,
    StatusKind,
    utcnow,
)
from slate.service import access
from slate.service import items as items_svc
from slate.service import today as today_svc
from slate.service.core import Actor, apply_change, jsonable, one_change
from slate.service.errors import Forbidden, Invalid, NotFound
from slate.service.lists import WORK_LIST, on_work_list

MAX_PER_ITEM = 20  # for each account; ten times that for everyone together
MAX_BEFORE_MINUTES = 60 * 24 * 60  # 60 days
DEFAULT_DIGEST_HOUR = 7
DIGEST_ITEMS = 10  # per group, in the event
# An account whose digest came out empty is not checked again for this long (the same day):
# building a digest costs an access computation and three queries, every scheduler tick.
QUIET_RECHECK = timedelta(hours=1)
# account id -> (local date, when it was last found empty). Process-local; a restart checks
# everyone once more, which is harmless (an empty digest records nothing).
_quiet: dict[str, tuple[str, datetime]] = {}


# --- Reads ---------------------------------------------------------------------------------


def effective_at(reminder: Reminder, due_at: datetime | None) -> datetime | None:
    """When the reminder goes off now: its fixed time, or due minus the lead (None if undated)."""
    if reminder.remind_at is not None:
        return reminder.remind_at
    if reminder.before_minutes is None or due_at is None:
        return None
    return due_at - timedelta(minutes=reminder.before_minutes)


def reminder_view(session: Session, r: Reminder, item: Item | None = None) -> dict[str, Any]:
    item = item or session.get(Item, r.item_id)
    at = effective_at(r, item.due_at if item else None)
    account = session.get(Account, r.account_id)
    return access.scrub(
        session,
        {
            "id": r.id,
            "item_id": r.item_id,
            "item_title": item.title if item else None,
            "account_id": r.account_id,
            "account": account.handle if account else None,
            "remind_at": r.remind_at,
            "before_minutes": r.before_minutes,
            "at": at,
            "note": r.note,
            "fired": at is not None and r.fired_for == at,
            "created_by": r.created_by,
            "created_at": r.created_at,
        },
    )


def reminders_of(session: Session, item_id: str) -> list[dict[str, Any]]:
    item = items_svc.get_item(session, item_id)
    rows = session.scalars(
        select(Reminder).where(Reminder.item_id == item_id).order_by(Reminder.created_at)
    )
    return [reminder_view(session, r, item) for r in rows]


def upcoming(session: Session, account_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """The account's reminders that have not fired yet, soonest first (undated ones last)."""
    rows = session.execute(
        select(Reminder, Item)
        .join(Item, Item.id == Reminder.item_id)
        .where(Reminder.account_id == account_id, Item.archived_at.is_(None))
    ).all()
    views = [reminder_view(session, r, i) for r, i in rows]
    views = [v for v in views if not v["fired"]]
    far = datetime.max.replace(tzinfo=dates.workspace_zone())
    views.sort(key=lambda v: v["at"] or far)
    return views[:limit]


# --- Writes --------------------------------------------------------------------------------


@one_change
def add_reminder(
    session: Session,
    actor: Actor,
    item_id: str,
    *,
    at: str | datetime | None = None,
    before_minutes: int | None = None,
    account: str | None = None,
    note: str | None = None,
) -> Reminder:
    """Remind `account` (handle or id; default the caller) about the item, `at` a time
    (ISO 8601 or YYYY-MM-DD) or `before_minutes` before its due date (0 = at the due time).
    Reminding someone else needs edit on the item's list."""
    item = items_svc.get_item(session, item_id)
    if (at is None) == (before_minutes is None):
        raise Invalid("give `at` (a time) or `before_minutes` (before the due date), not both")
    remind_at = parse_when(at) if at is not None else None
    if before_minutes is not None:
        if isinstance(before_minutes, bool) or not 0 <= int(before_minutes) <= MAX_BEFORE_MINUTES:
            raise Invalid(f"before_minutes must be between 0 and {MAX_BEFORE_MINUTES}")
        if item.due_at is None:
            raise Invalid("this item has no due date; remind at a time instead")
    who = items_svc.resolve_account(session, account) if account else None
    account_id = who.id if who else actor.account_id
    if account_id != actor.account_id:
        access.require_list_level(
            session, item.list_id, access.EDIT, "set a reminder for someone else"
        )
    if before_minutes is not None:
        same = session.scalar(
            select(Reminder).where(
                Reminder.item_id == item.id,
                Reminder.account_id == account_id,
                Reminder.before_minutes == int(before_minutes),
            )
        )
        if same is not None:
            return same
    if note is not None and len(note) > 280:
        raise Invalid("note is limited to 280 characters")
    on_item = select(func.count()).select_from(Reminder).where(Reminder.item_id == item.id)
    # Each account has its own share, so nobody's reminders keep another from setting one.
    if session.scalar(on_item.where(Reminder.account_id == account_id)) >= MAX_PER_ITEM:
        raise Invalid(f"an account keeps at most {MAX_PER_ITEM} reminders on one item")
    if session.scalar(on_item) >= 10 * MAX_PER_ITEM:
        raise Invalid(f"an item keeps at most {10 * MAX_PER_ITEM} reminders")
    reminder = Reminder(
        id=new_id(),
        item_id=item.id,
        account_id=account_id,
        remind_at=remind_at,
        before_minutes=int(before_minutes) if before_minutes is not None else None,
        note=(note or "").strip() or None,
        created_by=actor.account_id,
    )
    with apply_change(session, actor) as cx:
        cx.create(reminder, "item.reminder_set")
    return reminder


def remove_reminder(session: Session, actor: Actor, reminder_id: str) -> None:
    """Its target, its creator, an owner or an admin may remove a reminder."""
    r = session.get(Reminder, reminder_id)
    if r is None:
        raise NotFound(f"reminder {reminder_id} not found")
    if actor.account_id not in (r.account_id, r.created_by) and not access.is_admin(
        session, actor.account_id
    ):
        raise Forbidden(
            "only the reminded account, whoever set it or an admin can remove a reminder"
        )
    with apply_change(session, actor) as cx:
        cx.delete(r, "item.reminder_removed")


def copy_due_alerts(cx: Any, source: Item, target: Item) -> None:
    """The source's before-due alerts onto the target (a recurring task's next instance), one
    `item.reminder_set` each. Fixed-time reminders belong to their moment and are not copied."""
    rows = cx.session.scalars(
        select(Reminder)
        .where(Reminder.item_id == source.id, Reminder.before_minutes.is_not(None))
        .order_by(Reminder.created_at)
    ).all()
    for r in rows[:MAX_PER_ITEM]:
        cx.create(
            Reminder(
                id=new_id(),
                item_id=target.id,
                account_id=r.account_id,
                before_minutes=r.before_minutes,
                note=r.note,
                created_by=r.created_by,
            ),
            "item.reminder_set",
        )


def _open_items_filter():
    return (
        Item.archived_at.is_(None),
        List.archived_at.is_(None),
        Section.archived_at.is_(None),
        or_(Status.id.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
    )


def fire_reminders(session: Session, now: datetime | None = None) -> int:
    """Scheduler hook: record `item.reminder` for every reminder whose time has come."""
    from slate.service.due import system_actor

    now = now or utcnow()
    rows = session.execute(
        select(Reminder, Item)
        .join(Item, Item.id == Reminder.item_id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(*_open_items_filter())
        .where(or_(WORK_LIST, Reminder.before_minutes.is_(None)))
        .where(or_(Item.due_at.is_(None), Item.due_at >= EARLIEST))
    ).all()
    fired = 0
    actor: Actor | None = None
    for r, item in rows:
        at = effective_at(r, item.due_at)
        if at is None or at > now or r.fired_for == at:
            continue
        actor = actor or system_actor(session)
        handle = session.scalar(select(Account.handle).where(Account.id == r.account_id))
        with apply_change(session, actor) as cx:
            if r.before_minutes is not None and not on_work_list(session, item.id):
                continue
            r.fired_for = at
            cx.record(
                "item.reminder",
                item_id=item.id,
                after={
                    "reminder_id": r.id,
                    "account_id": r.account_id,
                    "account": handle,
                    "note": r.note,
                    "at": jsonable(at),
                    "due_at": jsonable(item.due_at),
                },
                covers=[r],
            )
        fired += 1
    return fired


# --- Daily digest --------------------------------------------------------------------------


def digest_settings(account: Account) -> tuple[bool, int]:
    prefs = account.prefs_json or {}
    on = prefs.get("digest")
    if on is None:
        on = account.kind == AccountKind.person
    hour = prefs.get("digest_hour")
    return bool(on), int(hour) if isinstance(hour, int) else DEFAULT_DIGEST_HOUR


def _brief(items: list[Item]) -> list[dict[str, Any]]:
    return [
        {
            "id": i.id,
            "title": i.title,
            "due_at": jsonable(i.due_at),
            "priority": jsonable(i.priority),
        }
        for i in items[:DIGEST_ITEMS]
    ]


def digest_for(
    session: Session, account: Account, *, now: datetime | None = None
) -> dict[str, Any]:
    """What the account's digest says right now (also `GET /me/digest`)."""
    now = now or utcnow()
    from slate.service import accounts as accounts_svc
    from slate.service import agents as agents_svc  # agents reads work, which reads items
    from slate.service import attention
    from slate.service import sections as sections_svc

    tz = accounts_svc.timezone_of(account)
    lead_days = today_svc.lead_days_for(account)
    is_sweep_day = now.astimezone(tz).weekday() == today_svc.sweep_weekday_for(account)
    caller = access.caller(session)
    # Scheduler sessions are unrestricted. An assignment is not an access grant.
    with access.reading_as(session, caller if caller is not None else account) as effective:
        assigned = set(items_svc.query_items(session, assignee=account.id))
        day = today_svc.today(session, account.id, now=now)
        candidate_ids = [
            i.id
            for i in (*day["overdue"], *day["today"])
            if i not in assigned and i.created_by == account.id
        ]
        has_assignees = (
            set(
                session.scalars(
                    select(ItemAssignee.item_id)
                    .where(ItemAssignee.item_id.in_(candidate_ids))
                    .distinct()
                )
            )
            if candidate_ids
            else set()
        )
        questions = attention.open_questions(session, account.id, now)
        stale = today_svc.sweep(session, account.id, now=now) if is_sweep_day else []
        projects = sections_svc.list_projects(session, now=now, lead_days=lead_days, tz=tz)
        # Agents today: what each agent runs by the end of the day (the plan's rule).
        _, day_end = local_day_bounds(now, tz)
        crews = agents_svc.plan(session, now=now, until=day_end)
    # Today's view is everyone's; a digest is about what is yours (assigned to you, or
    # unassigned tasks you filed yourself). Stale cards stay out of overdue and appear only in
    # `decide` on the person's sweep day.
    mine = {
        "overdue": [
            i
            for i in day["overdue"]
            if (i in assigned or (i.created_by == account.id and i.id not in has_assignees))
            and not today_svc.is_stale(i, now=now, lead_days=lead_days, tz=tz)
        ],
        "today": [
            i
            for i in day["today"]
            if i in assigned or (i.created_by == account.id and i.id not in has_assignees)
        ],
    }
    body: dict[str, Any] = {
        "date": now.astimezone(tz).date().isoformat(),
        "counts": {
            "overdue": len(mine["overdue"]),
            "today": len(mine["today"]),
            "waiting": len(day["waiting"]),
        },
        "overdue": _brief(mine["overdue"]),
        "today": _brief(mine["today"]),
        "waiting": _brief(day["waiting"]),
    }
    if stale:
        body["decide"] = _brief(stale)
    missing_next = [
        {"id": p["id"], "name": p["name"]}
        for p in projects
        if p["next_step"] is None and effective.section_level(p["id"]) >= access.EDIT
    ]
    if missing_next:
        body["projects_without_next_step"] = missing_next
    agents_today = [
        {
            "id": a["id"],
            "handle": a["handle"],
            "display_name": a["display_name"],
            "next": [
                {
                    "item_id": n["item_id"],
                    "title": n["title"],
                    "list": n["list"],
                    "reason": n["reason"],
                    "at": jsonable(n["at"]),
                }
                for n in a["next"][:DIGEST_ITEMS]
            ],
        }
        for a in crews
        if a["next"]
    ]
    if questions:
        body["questions"] = questions
    if agents_today:
        body["agents"] = agents_today
    return body


def _sent_on(session: Session, account_id: str, date: str) -> bool:
    last = session.scalar(
        select(Event)
        .where(Event.type == "account.digest", Event.subject_id == account_id)
        .order_by(Event.id.desc())
        .limit(1)
    )
    return last is not None and (last.after_json or {}).get("date") == date


def send_digests(session: Session, now: datetime | None = None) -> int:
    """Scheduler hook: one `account.digest` per account per day, at its digest hour."""
    from slate.service import accounts as accounts_svc
    from slate.service.due import system_actor

    now = now or utcnow()
    sent = 0
    accounts = session.scalars(
        select(Account).where(Account.disabled_at.is_(None), Account.handle != SYSTEM_HANDLE)
    ).all()
    for account in accounts:
        local = now.astimezone(accounts_svc.timezone_of(account))
        on, hour = digest_settings(account)
        if not on or local.hour < hour:
            continue
        date = local.date().isoformat()
        quiet = _quiet.get(account.id)
        if quiet and quiet[0] == date and now - quiet[1] < QUIET_RECHECK:
            continue
        if _sent_on(session, account.id, date):
            continue
        body = digest_for(session, account, now=now)
        if (
            not any(body["counts"].values())
            and not body.get("agents")
            and not body.get("questions")
            and not body.get("decide")
            and not body.get("projects_without_next_step")
        ):
            _quiet[account.id] = (date, now)
            continue
        _quiet.pop(account.id, None)
        with apply_change(session, system_actor(session)) as cx:
            cx.record("account.digest", subject_id=account.id, after=body)
        sent += 1
    return sent
