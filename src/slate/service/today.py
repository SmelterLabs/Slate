"""Today and plate predicates: what is on a person's plate today.

This module owns the three predicates that decide whether an open card belongs on a person's
plate right now, shared by Today, the daily digest, due alerts, agent work eligibility, project
next-step selection, and item views:

- **later**: open, and either `start_at` is after today in the viewer's timezone, or it has no
  `start_at` and `due_at` is more than the viewer's `lead_days` away (account pref; default 14;
  0 turns the rule off). A `start_at` later today keeps the card on today's board and plate
  while `service/work.py` still holds agent pickup until the exact `start_at` instant.
- **parked**: `parked_until` is set (waiting on an outside party until that workspace date).
- **stale**: open, not later, not parked, and `due_at` is more than 14 days overdue.

Cards in a reference list (`list.reference`) are excluded from all work views.

`today()` returns four groups of open, non-later, non-parked, non-reference items:

- `overdue`: due before now.
- `today`: due between now and the end of the viewer's today. A date with no time counts by the
  day it names (`dates.day_named`), here and in `overdue`.
- `waiting`: `waiting_on_account_id` is the caller (any due date, or none).
- `asked`: open items with an open Ask (assigned comment) addressed to the caller, oldest first.

`sweep()` returns the caller's stale cards (assigned to them), oldest `due_at` first.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from slate.dates import day_bounds, day_named, local_day_bounds, local_today, workspace_zone
from slate.models import (
    Account,
    AccountKind,
    Comment,
    Event,
    Item,
    ItemAssignee,
    List,
    Section,
    Status,
    StatusKind,
    Watcher,
    utcnow,
)
from slate.service import access
from slate.service.errors import Invalid

TodayScope = Literal["mine", "all"]

DEFAULT_LEAD_DAYS = 14
DEFAULT_SWEEP_WEEKDAY = 4  # Friday (Monday = 0)
STALE_DAYS = 14


def lead_days_for(account: Account | None) -> int:
    """The viewer's `lead_days` pref (default 14; 0 turns the due-date lead rule off)."""
    if account is None:
        return DEFAULT_LEAD_DAYS
    val = (account.prefs_json or {}).get("lead_days")
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    return DEFAULT_LEAD_DAYS


def sweep_weekday_for(account: Account | None) -> int:
    """The viewer's weekly sweep weekday (0 = Monday .. 6 = Sunday; default 4, Friday)."""
    if account is None:
        return DEFAULT_SWEEP_WEEKDAY
    val = (account.prefs_json or {}).get("sweep_weekday")
    if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= 6:
        return val
    return DEFAULT_SWEEP_WEEKDAY


def is_parked(item: Any) -> bool:
    """Whether the card is parked waiting on someone outside."""
    return getattr(item, "parked_until", None) is not None


def is_later(
    item: Any,
    *,
    now: datetime,
    lead_days: int = DEFAULT_LEAD_DAYS,
    is_open: bool = True,
    tz: ZoneInfo | None = None,
) -> bool:
    """Whether the card is far enough out to stay in Later."""
    if not is_open:
        return False
    start_at = getattr(item, "start_at", None)
    if start_at is not None:
        return day_named(start_at, None, tz or workspace_zone()) > local_today(now, tz)
    due_at = getattr(item, "due_at", None)
    if lead_days > 0 and due_at is not None:
        return due_at > now + timedelta(days=lead_days)
    return False


def is_stale(
    item: Any,
    *,
    now: datetime,
    lead_days: int = DEFAULT_LEAD_DAYS,
    is_open: bool = True,
    tz: ZoneInfo | None = None,
) -> bool:
    """Whether the card is open, not later, not parked, and more than 14 days overdue."""
    if not is_open or is_parked(item) or is_later(item, now=now, lead_days=lead_days, tz=tz):
        return False
    due_at = getattr(item, "due_at", None)
    return due_at is not None and (now - due_at) > timedelta(days=STALE_DAYS)


def today(
    session: Session,
    account_id: str,
    *,
    now: datetime | None = None,
    keys_only: bool = False,
    scope: TodayScope = "mine",
) -> dict[str, Any]:
    """`keys_only`: each group holds rows of the few columns used here instead of items, so the
    caller can take the views from the item cache.

    `scope="mine"` (default) limits `overdue` and `today` to tasks assigned to `account_id` or
    unassigned tasks created by `account_id` (while always keeping tasks `waiting_on` the caller).
    `scope="all"` returns every visible workspace task due today or overdue."""
    from slate.service.lists import WORK_LIST

    if scope not in ("mine", "all"):
        raise Invalid("scope must be 'mine' or 'all'")
    now = now or utcnow()
    acct = session.get(Account, account_id)
    from slate.service import accounts as accounts_svc

    tz = accounts_svc.timezone_of(acct)
    _, end = local_day_bounds(now, tz)
    # A date with no time is a day on the workspace's calendar: the viewer's today, over there.
    day_start, day_end = day_bounds(local_today(now, tz))
    due_by_today = or_(
        and_(Item.due_date_only, Item.due_at < day_end),
        and_(~Item.due_date_only, Item.due_at < end),
    )
    lead_days = lead_days_for(acct)
    cols = (
        (Item.id, Item.priority, Item.due_at, Item.start_at, Item.due_date_only, Item.created_at)
        if keys_only
        else (Item,)
    )
    open_where = (
        Item.archived_at.is_(None),
        Item.parked_until.is_(None),
        List.archived_at.is_(None),
        Section.archived_at.is_(None),
        WORK_LIST,
        or_(Status.kind.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
    )
    if scope == "mine":
        assigned_to_me = Item.id.in_(
            select(ItemAssignee.item_id).where(ItemAssignee.account_id == account_id)
        )
        has_any_assignee = Item.id.in_(select(ItemAssignee.item_id))
        mine_cond = or_(
            assigned_to_me,
            and_(Item.created_by == account_id, ~has_any_assignee),
        )
        plate_where = or_(
            and_(due_by_today, mine_cond),
            Item.waiting_on_account_id == account_id,
        )
    else:
        plate_where = or_(due_by_today, Item.waiting_on_account_id == account_id)
    rows = session.execute(
        select(*cols)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(*open_where, plate_where)
    )
    groups: dict[str, list[Any]] = {"overdue": [], "today": [], "waiting": []}
    for item in rows if keys_only else (r[0] for r in rows):
        if is_later(item, now=now, lead_days=lead_days, tz=tz):
            continue
        if item.due_at is not None and (
            item.due_at < day_start if item.due_date_only else item.due_at < now
        ):
            groups["overdue"].append(item)
        elif item.due_at is not None and item.due_at < (day_end if item.due_date_only else end):
            groups["today"].append(item)
        else:
            groups["waiting"].append(item)
    # items imports lists, which imports sections, which imports this module.
    from slate.service.items import priority_sort_key

    for group in groups.values():
        # Equals oldest first, not in the order SQLite happened to find them.
        group.sort(key=lambda item: (*priority_sort_key(item), item.created_at, item.id))
    first_ask = (
        select(Comment.item_id, func.min(Comment.created_at).label("asked_at"))
        .where(Comment.assignee_id == account_id, Comment.resolved_at.is_(None))
        .group_by(Comment.item_id)
        .subquery()
    )
    asked = session.execute(
        select(*cols)
        .join(first_ask, first_ask.c.item_id == Item.id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(*open_where)
        .order_by(first_ask.c.asked_at, Item.id)
    )
    groups["asked"] = [
        item
        for item in (asked if keys_only else (r[0] for r in asked))
        if not is_later(item, now=now, lead_days=lead_days, tz=tz)
    ]
    return {"now": now, "day_ends_at": end, **groups}


def sweep(session: Session, account_id: str, *, now: datetime | None = None) -> list[Item]:
    """The caller's stale cards (open, assigned, not later, not parked, >14 days overdue),
    oldest `due_at` first."""
    from slate.service import accounts as accounts_svc
    from slate.service.lists import WORK_LIST

    now = now or utcnow()
    acct = session.get(Account, account_id)
    lead_days = lead_days_for(acct)
    tz = accounts_svc.timezone_of(acct)
    cutoff = now - timedelta(days=STALE_DAYS)
    rows = session.scalars(
        select(Item)
        .join(ItemAssignee, ItemAssignee.item_id == Item.id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(
            ItemAssignee.account_id == account_id,
            Item.archived_at.is_(None),
            Item.parked_until.is_(None),
            Item.due_at.is_not(None),
            Item.due_at < cutoff,
            List.archived_at.is_(None),
            Section.archived_at.is_(None),
            WORK_LIST,
            or_(Status.kind.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
        )
        .order_by(Item.due_at.asc(), Item.id.asc())
    ).all()
    return [item for item in rows if is_stale(item, now=now, lead_days=lead_days, tz=tz)]


def waiting_on_others(session: Session, account_id: str) -> list[dict[str, Any]]:
    """Open person-to-person questions asked by `account_id` and open cards waiting on other
    people, grouped by person, oldest first. Never includes agents or triggers notifications."""
    from slate.service.lists import WORK_LIST

    open_where = (
        Item.archived_at.is_(None),
        Item.parked_until.is_(None),
        List.archived_at.is_(None),
        Section.archived_at.is_(None),
        WORK_LIST,
        or_(Status.kind.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
    )
    # 1. Open person-to-person questions asked by the caller.
    q_rows = session.execute(
        select(Comment, Item, Account, List.name)
        .join(Item, Item.id == Comment.item_id)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .join(Account, Account.id == Comment.assignee_id)
        .where(
            *open_where,
            Comment.author_id == account_id,
            Comment.assignee_id.is_not(None),
            Comment.assignee_id != account_id,
            Comment.resolved_at.is_(None),
            func.json_extract(Comment.ask_json, "$.questions").is_(None),
            Account.kind == AccountKind.person,
            Account.disabled_at.is_(None),
        )
        .order_by(Comment.created_at.asc(), Comment.id.asc())
    ).all()

    by_person: dict[str, dict[str, Any]] = {}
    covered: set[tuple[str, str]] = set()
    for c, item, person, list_name in q_rows:
        group = by_person.setdefault(
            person.id,
            {
                "person_id": person.id,
                "person_handle": person.handle,
                "person_name": person.display_name,
                "entries": [],
            },
        )
        group["entries"].append(
            {
                "kind": "question",
                "item_id": item.id,
                "item_title": item.title,
                "list_id": item.list_id,
                "list_name": list_name,
                "comment_id": c.id,
                "text": access.scrub_excerpt(
                    session, c.body_md, author_id=c.author_id, shared=c.shared_by_id is not None
                ),
                "since": c.created_at,
            }
        )
        covered.add((person.id, item.id))

    # 2. Open cards waiting on another person where the caller is involved (created, assigned,
    # watching, or set the wait).
    assigned_to_me = Item.id.in_(
        select(ItemAssignee.item_id).where(ItemAssignee.account_id == account_id)
    )
    watched_by_me = Item.id.in_(select(Watcher.item_id).where(Watcher.account_id == account_id))
    waited_by_me = Item.id.in_(
        select(Event.item_id).where(
            Event.field == "waiting_on_account_id", Event.actor_id == account_id
        )
    )
    w_rows = session.execute(
        select(Item, Account, List.name)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .join(Account, Account.id == Item.waiting_on_account_id)
        .where(
            *open_where,
            Item.waiting_on_account_id.is_not(None),
            Item.waiting_on_account_id != account_id,
            Account.kind == AccountKind.person,
            Account.disabled_at.is_(None),
            or_(Item.created_by == account_id, assigned_to_me, watched_by_me, waited_by_me),
        )
    ).all()

    wait_item_ids = [item.id for item, person, _ in w_rows if (person.id, item.id) not in covered]
    wait_since: dict[str, datetime] = {}
    if wait_item_ids:
        for ev_item_id, ev_at in session.execute(
            select(Event.item_id, Event.at)
            .where(
                Event.item_id.in_(wait_item_ids),
                or_(Event.field == "waiting_on_account_id", Event.type == "item.reported"),
            )
            .order_by(Event.id.desc())
        ):
            if ev_item_id and ev_item_id not in wait_since:
                wait_since[ev_item_id] = ev_at

    for item, person, list_name in w_rows:
        if (person.id, item.id) in covered:
            continue
        group = by_person.setdefault(
            person.id,
            {
                "person_id": person.id,
                "person_handle": person.handle,
                "person_name": person.display_name,
                "entries": [],
            },
        )
        group["entries"].append(
            {
                "kind": "waiting",
                "item_id": item.id,
                "item_title": item.title,
                "list_id": item.list_id,
                "list_name": list_name,
                "comment_id": None,
                "text": None,
                "since": wait_since.get(item.id, item.updated_at),
            }
        )

    groups = list(by_person.values())
    for g in groups:
        g["entries"].sort(key=lambda e: (e["since"], e["item_id"], e["comment_id"] or ""))
    groups.sort(key=lambda g: (g["entries"][0]["since"], g["person_name"].lower(), g["person_id"]))
    return groups
