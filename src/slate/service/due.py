"""Due events: `item.due_soon`, `item.due`, `item.overdue`, emitted by the scheduler.

Per item the stages, in time order, are:

    item.due_soon  at due_at - 24 h
    item.run_requested  at dates.run_at(...) (06:00 workspace time for a date-only due date,
                   else due_at), only when an agent is assigned: the agent's runner wakes and
                   the due gate in service/work.py opens. Actor `slate`, `after.reason` = `due`.
    item.due       at due_at
    item.overdue   at midnight at the end of the due day for a date-only due date, else due_at + 1 h

`items.last_due_event` holds the key of the last stage emitted (`soon:<hours>`, `due`,
`overdue`). A tick emits every stage whose time has come and that lies after the stored one,
so a restart, a repeated tick or a missed hour never repeats or skips a stage. `due_soon` is
dropped once `due_at` itself has passed (no "due soon" for something already due).

If `due_at` moves so that the stored stage now lies in the future, the item starts over for
the new date. Archived items (or items in archived lists/sections) and items in a done or
cancelled status emit nothing.

Retries (`retry_failed_runs`, on the same tick): a card whose agent's run ended `failed` is
offered to that agent again at its retry time (service/work.py `RETRY_AFTER`, from the
failed finish), by the same event: `item.run_requested` with `after.reason` = `retry`, which
also sets `run_requested_at` (Run now's mark) so the work loop hands the card out. Once per
failure: a card already asked again since its badge is not asked twice. After the failure that
told people, the wait is `SLOW_RETRY` each time, for as long as the card stays open.

Actor: the `slate` system agent (source `system`), created on first need. The event's `field`
is `due_at`; `after` is `{"due_at": ..., "lead_hours": 24}` for due_soon, `{"due_at": ...}`
otherwise. The column write uses a Core UPDATE so `items.updated_at` is not touched.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import exists, or_, select, update
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.attributes import set_committed_value

from slate import dates
from slate.ids import new_id
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    AgentState,
    Event,
    Item,
    ItemAssignee,
    List,
    Role,
    Section,
    Source,
    Status,
    StatusKind,
    WorkLease,
)
from slate.service.core import Actor, apply_change, in_change, jsonable
from slate.service.lists import WORK_LIST, on_work_list

DUE_SOON_HOURS = 24
OVERDUE_AFTER = timedelta(hours=1)
# Date-only overdue falls at midnight at the end of the due day (up to 25 h on a DST fall-back
# day when default_due_time is 00:00).
_OVERDUE_LOOKBACK = timedelta(hours=25)


@dataclass(frozen=True)
class Stage:
    at: datetime
    key: str
    type: str
    after: dict[str, Any]


SYSTEM_NAME = "Slate"


def system_actor(session: Session) -> Actor:
    """The `slate` agent account (created on first need, as its own actor) as a system actor.

    It is Slate's own account, not an agent anyone runs: if it was renamed or disabled before
    `update_account` refused that, it is put back here (recorded as its own events)."""
    account = session.scalar(select(Account).where(Account.handle == SYSTEM_HANDLE))
    if account is None:
        account = Account(
            id=new_id(), handle=SYSTEM_HANDLE, display_name=SYSTEM_NAME, kind=AccountKind.agent
        )
        with apply_change(session, Actor(account_id=account.id, source=Source.system)) as cx:
            cx.create(account, "account.created")
    elif (account.display_name != SYSTEM_NAME or account.disabled_at is not None) and not in_change(
        session
    ):  # inside another actor's change: the next call repairs it
        with apply_change(session, Actor(account_id=account.id, source=Source.system)) as cx:
            if account.display_name != SYSTEM_NAME:
                cx.set(account, "display_name", SYSTEM_NAME, "account.updated")
            if account.disabled_at is not None:
                cx.set(account, "disabled_at", None, "account.enabled")
    return Actor(account_id=account.id, source=Source.system)


RUN_LEAD = timedelta(hours=11)  # the earliest a run stage comes before due_at (06:00 vs 17:00)


def _threshold(key: str, due_at: datetime, date_only: bool = False) -> datetime | None:
    if key == "due":
        return due_at
    if key == "run":
        return dates.run_at(due_at, date_only) - timedelta(microseconds=1)
    if key == "overdue":
        return dates.overdue_at(due_at, True) if date_only else due_at + OVERDUE_AFTER
    if key.startswith("soon:") and key[5:].isdigit():
        return due_at - timedelta(hours=int(key[5:]))
    return None


def pending_stages(
    due_at: datetime,
    last: str | None,
    now: datetime,
    agents: list[str] | None = None,
    date_only: bool = False,
) -> list[Stage]:
    """The stages to emit now, oldest first. `agents`: the item's agent assignees (a run stage
    when there are any). `date_only`: the item's `due_date_only` (its run stage is 06:00)."""
    due_iso = jsonable(due_at)
    stages = [
        Stage(
            due_at - timedelta(hours=DUE_SOON_HOURS),
            f"soon:{DUE_SOON_HOURS}",
            "item.due_soon",
            {"due_at": due_iso, "lead_hours": DUE_SOON_HOURS},
        )
    ]
    if agents:
        # Sorted before `due` when both fall at due_at (a due date with a time).
        stages.append(
            Stage(
                dates.run_at(due_at, date_only) - timedelta(microseconds=1),
                "run",
                "item.run_requested",
                {"for": agents, "reason": "due", "due_at": due_iso},
            )
        )
    stages.append(Stage(due_at, "due", "item.due", {"due_at": due_iso}))
    overdue_at = dates.overdue_at(due_at, True) if date_only else due_at + OVERDUE_AFTER
    stages.append(Stage(overdue_at, "overdue", "item.overdue", {"due_at": due_iso}))
    stages.sort(key=lambda s: s.at)

    done_until = _threshold(last, due_at, date_only) if last else None
    if done_until is not None and done_until > now:
        done_until = None  # due_at moved later: a new deadline starts over
    out = [s for s in stages if s.at <= now and (done_until is None or s.at > done_until)]
    if now >= due_at:
        out = [s for s in out if s.type != "item.due_soon"]
    return out


def _skip_due_run(item: Item, run: Stage, now: datetime) -> bool:
    """Skip the scheduled due-run stage when an agent already ran it at or after the run time,
    or the card is in a state the work loop ignores on a scheduled wake (working, review,
    failed, waiting on someone else, blocked by another card, not started yet, or in its
    blocked pause)."""
    from slate.service.work import BLOCKED_PAUSE

    if (
        item.agent_state_by in run.after["for"]
        and item.agent_state_at is not None
        and item.agent_state_at >= run.at
    ):
        return True
    if item.blocked_since is not None:
        return True
    if item.start_at is not None and item.start_at > now:
        return True
    if (
        item.waiting_on_account_id is not None
        and item.waiting_on_account_id not in run.after["for"]
    ):
        return True
    if item.agent_state in (AgentState.working, AgentState.review, AgentState.failed):
        return True
    return (
        item.agent_state == AgentState.blocked
        and item.agent_state_by in run.after["for"]
        and item.agent_state_at is not None
        and item.agent_state_at > now - BLOCKED_PAUSE
    )


_DUE_ALERT_TYPES = frozenset({"item.due_soon", "item.due", "item.overdue"})


def _has_person_assignee(session: Session, item_id: str) -> bool:
    return (
        session.scalar(
            select(ItemAssignee.account_id)
            .join(Account, Account.id == ItemAssignee.account_id)
            .where(
                ItemAssignee.item_id == item_id,
                Account.kind == AccountKind.person,
                Account.disabled_at.is_(None),
            )
            .limit(1)
        )
        is not None
    )


def emit_due_events(session: Session, *, now: datetime) -> int:
    """One scheduler tick. Returns the number of events emitted."""
    from slate.service import today as today_svc

    candidates = list(
        session.scalars(
            select(Item)
            .join(List, List.id == Item.list_id)
            .join(Section, Section.id == List.section_id)
            .outerjoin(Status, Status.id == Item.status_id)
            .where(
                # A row from before `parse_when` had a floor would overflow the arithmetic below
                # and fail the pass for every other card.
                Item.due_at >= dates.EARLIEST,
                Item.due_at <= now + max(timedelta(hours=DUE_SOON_HOURS), RUN_LEAD),
                Item.parked_until.is_(None),
                Item.archived_at.is_(None),
                List.archived_at.is_(None),
                WORK_LIST,
                Section.archived_at.is_(None),
                or_(
                    Status.id.is_(None),
                    Status.kind.not_in([StatusKind.done, StatusKind.cancelled]),
                ),
                or_(
                    Item.last_due_event.is_(None),
                    Item.last_due_event != "overdue",
                    Item.due_at > now - _OVERDUE_LOOKBACK,
                ),
            )
            .order_by(Item.due_at, Item.id)
        )
    )
    actor: Actor | None = None
    emitted = 0
    from slate.service.work import agent_assignees, nudge_fields

    for item in candidates:
        todo = pending_stages(
            item.due_at,
            item.last_due_event,
            now,
            agent_assignees(session, item.id),
            item.due_date_only,
        )
        if not todo:
            continue
        if today_svc.is_stale(item, now=now) and _has_person_assignee(session, item.id):
            todo = [s for s in todo if s.type not in _DUE_ALERT_TYPES]
            if not todo:
                continue
        run = next((s for s in todo if s.key == "run"), None)
        if run and _skip_due_run(item, run, now):
            # One of its agents already took it after the run time, or the card is already
            # held/waiting/not runnable (review, failed, waiting on a person, blocked, not
            # started): asking again would only add a confusing request the runner ignores.
            todo = [s for s in todo if s is not run]
            run = None
            if not todo:
                continue
        actor = actor or system_actor(session)
        committed_stages: list[Any] = []
        with apply_change(session, actor) as cx:
            fresh = session.get(Item, item.id, populate_existing=True)
            if (
                fresh is None
                or fresh.archived_at is not None
                or fresh.parked_until is not None
                or fresh.due_at is None
                or not on_work_list(session, fresh.id)
            ):
                continue
            if fresh.status_id is not None:
                st = session.get(Status, fresh.status_id)
                if st is not None and st.kind in (StatusKind.done, StatusKind.cancelled):
                    continue
            # Revalidate every due decision against the fresh row under the write lock.
            todo = pending_stages(
                fresh.due_at,
                fresh.last_due_event,
                now,
                agent_assignees(session, fresh.id),
                fresh.due_date_only,
            )
            if not todo:
                continue
            if today_svc.is_stale(fresh, now=now) and _has_person_assignee(session, fresh.id):
                todo = [s for s in todo if s.type not in _DUE_ALERT_TYPES]
                if not todo:
                    continue
            run = next((s for s in todo if s.key == "run"), None)
            if run and _skip_due_run(fresh, run, now):
                todo = [s for s in todo if s is not run]
                run = None
                if not todo:
                    continue
            nudge = nudge_fields(session, run.after["for"]) if run else {}
            session.execute(
                update(Item)
                .where(Item.id == fresh.id)
                .values(last_due_event=todo[-1].key, updated_at=Item.updated_at)
                .execution_options(synchronize_session=False)
            )
            for stage in todo:
                if stage.key == "run":
                    # The same event as Run now, so one path wakes the agent (service/work.py).
                    after = {**stage.after, **nudge}
                    cx.record(stage.type, item_id=fresh.id, field="run_requested_at", after=after)
                else:
                    after = stage.after
                    if stage.key in ("due", "overdue") and not session.scalar(
                        select(Account.id)
                        .join(ItemAssignee, ItemAssignee.account_id == Account.id)
                        .where(
                            ItemAssignee.item_id == fresh.id,
                            Account.kind == AccountKind.person,
                        )
                        .limit(1)
                    ):
                        creator = session.get(Account, fresh.created_by)
                        recipient = (
                            creator.id
                            if creator and creator.kind == AccountKind.person
                            else session.scalar(
                                select(Account.id).where(Account.role == Role.owner)
                            )
                        )
                        if recipient:
                            after = {**after, "notify": [recipient]}
                    cx.record(stage.type, item_id=fresh.id, field="due_at", after=after)
            committed_stages = todo
        if committed_stages:
            set_committed_value(item, "last_due_event", committed_stages[-1].key)
            emitted += len(committed_stages)
    return emitted


def retry_failed_runs(session: Session, *, now: datetime) -> int:
    """Ask the agent of each failed run whose retry time has come to run the card again (module
    docstring). Returns how many were asked."""
    from slate.service.work import nudge_fields, retry_info

    failed = session.scalars(
        select(Item)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(
            Item.agent_state == AgentState.failed,
            or_(Item.run_requested_at.is_(None), Item.run_requested_at < Item.agent_state_at),
            Item.archived_at.is_(None),
            List.archived_at.is_(None),
            Section.archived_at.is_(None),
            or_(Status.id.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
        )
    ).all()
    info_by_id = retry_info(session, failed)
    actor: Actor | None = None
    asked = 0
    for item in failed:
        info = info_by_id.get(item.id)
        if (
            info is None
            or info["retries_paused"]
            or info["attempts"] < 1
            or info["next_retry_at"] is None
            or info["next_retry_at"] > now
        ):
            continue
        agent = item.agent_state_by
        failed_by = session.get(Account, agent)
        if failed_by is None or failed_by.kind != AccountKind.agent:
            continue  # nobody runs a person's work again for them
        actor = actor or system_actor(session)
        nudge = nudge_fields(session, [agent])
        with apply_change(session, actor) as cx:
            session.refresh(item)
            fresh_info = retry_info(session, [item]).get(item.id)
            if fresh_info is None or fresh_info["next_retry_at"] is None:
                continue
            before = item.run_requested_at
            item.run_requested_at = now
            cx.record(
                "item.run_requested",
                item_id=item.id,
                field="run_requested_at",
                before=before,
                after={"for": [agent], "reason": "retry", **nudge},
                covers=[item],
            )
        asked += 1
    return asked


def clear_stale_badges(session: Session, *, now: datetime) -> int:
    """Clear each `working` badge with no lease that no report refreshed for `STALE_AFTER`:
    nothing is running there. An `idle` report by `slate` (`after.reason` `stale`) that
    reaches nobody's inbox. Each candidate is read again under the write lock, so a take or a
    report that won the gap is left alone. Returns how many were cleared."""
    from slate.service.reports import flag_of
    from slate.service.work import STALE_AFTER

    def stale() -> Any:
        return select(Item.id).where(
            Item.agent_state == AgentState.working,
            Item.agent_state_at < now - STALE_AFTER,
            Item.id.not_in(select(WorkLease.item_id)),
        )

    actor: Actor | None = None
    cleared = 0
    for item_id in session.scalars(stale()).all():
        actor = actor or system_actor(session)
        with apply_change(session, actor) as cx:
            if session.scalar(stale().where(Item.id == item_id)) is None:
                continue
            item = session.get(Item, item_id, populate_existing=True)
            before = flag_of(item)
            item.agent_state = item.agent_state_by = item.agent_state_at = None
            item.agent_note = item.agent_progress = item.agent_url = None
            cx.record(
                "item.reported",
                item_id=item.id,
                field="agent_state",
                before=before,
                after={
                    "state": "idle",
                    "note": None,
                    "progress": None,
                    "by": actor.account_id,
                    "url": None,
                    "reason": "stale",
                },
                covers=[item],
            )
            cleared += 1
    return cleared


def poke_stalled(session: Session, *, now: datetime) -> int:
    """Ask the agent of each stalled card to run it again, once (docs/agents-work-loop.md,
    "Stalled cards"): open, waiting on nobody, no review, blocked or failed badge, not blocked
    by another card, no start or due time still to come, no lease, and an enabled agent
    assignee that may edit it whose newest finish there was `answered` at least `STALL_AFTER`
    ago with no Run now since. Records `item.run_requested` (`after.reason` `stalled`, `for`
    that one agent); the work loop hands the card to that agent once (`work._stall_poke`).
    Each candidate is read again under the write lock. Returns how many were poked."""
    from slate.service import access
    from slate.service.work import STALL_AFTER, agent_assignees, nudge_fields

    cutoff = now - STALL_AFTER

    def stalled() -> Any:
        return (
            select(Item.id)
            .join(List, List.id == Item.list_id)
            .join(Section, Section.id == List.section_id)
            .outerjoin(Status, Status.id == Item.status_id)
            .where(
                Item.archived_at.is_(None),
                List.archived_at.is_(None),
                WORK_LIST,
                Section.archived_at.is_(None),
                or_(
                    Status.id.is_(None),
                    Status.kind.not_in([StatusKind.done, StatusKind.cancelled]),
                ),
                Item.stalled_at.is_(None),
                Item.parked_until.is_(None),
                Item.waiting_on_account_id.is_(None),
                or_(
                    Item.agent_state.is_(None),
                    Item.agent_state.not_in(
                        [AgentState.review, AgentState.blocked, AgentState.failed]
                    ),
                ),
                Item.blocked_since.is_(None),
                or_(Item.start_at.is_(None), Item.start_at <= now),
                or_(Item.due_at.is_(None), Item.due_at <= now),
                Item.id.not_in(select(WorkLease.item_id)),
            )
        )

    def answered_long_ago(item_id: str, agent_id: str) -> bool:
        newest = session.scalar(
            select(Event)
            .where(
                Event.item_id == item_id,
                or_(
                    Event.type == "item.run_requested",
                    (Event.type == "item.work_finished") & (Event.actor_id == agent_id),
                ),
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
        return (
            newest is not None
            and newest.type == "item.work_finished"
            and (newest.after_json or {}).get("outcome") == "answered"
            and newest.at <= cutoff
        )

    access_cache: dict[str, access.Access | None] = {}

    def can_take(list_id: str, agent_id: str) -> bool:
        if agent_id not in access_cache:
            agent = session.get(Account, agent_id)
            if agent is None or agent.disabled_at is not None:
                access_cache[agent_id] = None
            else:
                access_cache[agent_id] = access.compute(session, agent)
        reach = access_cache[agent_id]
        if reach is None:
            return False
        level = access.EDIT if reach.lists is None else reach.lists.get(list_id, 0)
        return min(reach.cap, level) >= access.EDIT

    # Phase 1: read-only candidate discovery outside core.write_lock.
    newer_event = aliased(Event)
    candidate_rows = session.execute(
        stalled()
        .add_columns(Item.list_id, Account.id, Event.after_json)
        .join(ItemAssignee, ItemAssignee.item_id == Item.id)
        .join(Account, Account.id == ItemAssignee.account_id)
        .join(
            Event,
            (Event.item_id == Item.id)
            & (Event.type == "item.work_finished")
            & (Event.actor_id == Account.id)
            & (Event.at <= cutoff),
        )
        .where(
            Account.kind == AccountKind.agent,
            Account.disabled_at.is_(None),
            ~exists(
                select(1).where(
                    newer_event.item_id == Item.id,
                    newer_event.id > Event.id,
                    or_(
                        newer_event.type == "item.run_requested",
                        (newer_event.type == "item.work_finished")
                        & (newer_event.actor_id == Account.id),
                    ),
                )
            ),
        )
        .order_by(Item.id, ItemAssignee.account_id)
    ).all()

    candidates: list[str] = []
    seen_items: set[str] = set()
    for item_id, list_id, agent_id, after_json in candidate_rows:
        if item_id in seen_items:
            continue
        if (after_json or {}).get("outcome") != "answered":
            continue
        if can_take(list_id, agent_id) and answered_long_ago(item_id, agent_id):
            seen_items.add(item_id)
            candidates.append(item_id)

    # Phase 2: re-check and record under core.write_lock only for qualifying candidates.
    actor: Actor | None = None
    poked = 0
    for item_id in candidates:
        actor = actor or system_actor(session)
        with apply_change(session, actor) as cx:
            if session.scalar(stalled().where(Item.id == item_id)) is None:
                continue
            item = session.get(Item, item_id, populate_existing=True)
            agent = next(
                (
                    a
                    for a in agent_assignees(session, item.id)
                    if can_take(item.list_id, a) and answered_long_ago(item.id, a)
                ),
                None,
            )
            if agent is None:
                continue
            cx.record(
                "item.run_requested",
                item_id=item.id,
                field="run_requested_at",
                after={"for": [agent], "reason": "stalled", **nudge_fields(session, [agent])},
            )
            poked += 1
    return poked


def unpark_due(session: Session, *, now: datetime) -> int:
    """Clear `parked_until` / `parked_note` at 06:00 workspace time on `parked_until` and
    record `item.unparked` (`after: {"note", "notify"}`). Returns how many cards unparked."""
    from slate.service.inbox import person_recipients

    parked = session.scalars(
        select(Item)
        .join(List, List.id == Item.list_id)
        .join(Section, Section.id == List.section_id)
        .outerjoin(Status, Status.id == Item.status_id)
        .where(
            Item.parked_until.is_not(None),
            Item.archived_at.is_(None),
            List.archived_at.is_(None),
            Section.archived_at.is_(None),
            WORK_LIST,
            or_(Status.id.is_(None), Status.kind.not_in([StatusKind.done, StatusKind.cancelled])),
        )
        .order_by(Item.parked_until, Item.id)
    ).all()
    actor: Actor | None = None
    unparked = 0
    for item in parked:
        wake_at = datetime.combine(
            date.fromisoformat(item.parked_until), dates.AGENT_RUN_AT, tzinfo=dates.LOCAL
        ).astimezone(UTC)
        if wake_at > now:
            continue
        actor = actor or system_actor(session)
        with apply_change(session, actor) as cx:
            session.refresh(item)
            if (
                item.parked_until is None
                or item.archived_at is not None
                or not on_work_list(session, item.id)
            ):
                continue
            refreshed_wake = datetime.combine(
                date.fromisoformat(item.parked_until), dates.AGENT_RUN_AT, tzinfo=dates.LOCAL
            ).astimezone(UTC)
            if refreshed_wake > now:
                continue
            st = session.get(Status, item.status_id) if item.status_id else None
            if st is not None and st.kind in (StatusKind.done, StatusKind.cancelled):
                continue
            note = item.parked_note
            recipients = sorted(person_recipients(session, item.id))
            item.parked_until = None
            item.parked_note = None
            cx.record(
                "item.unparked",
                item_id=item.id,
                after={"note": note, "notify": recipients},
                covers=[item],
            )
        unparked += 1
    return unparked


def run_due_checks(session: Session, now: datetime) -> int:
    """Emit due events, retry runs, clear stale badges, poke stalled cards and unpark cards."""
    return (
        emit_due_events(session, now=now)
        + retry_failed_runs(session, now=now)
        + clear_stale_badges(session, now=now)
        + poke_stalled(session, now=now)
        + unpark_due(session, now=now)
    )
