"""A tick opens a change, with the write lock, only for a repeat rule that has something to do."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, func, select

from conftest import raw_write
from slate import db as slate_db
from slate.models import Account, Event, Item, Recurrence, Source
from slate.service import accounts, items, lists, permissions, recurrences, sections
from slate.service.core import Actor

NOW = datetime(2026, 11, 10, 18, tzinfo=UTC)


@pytest.fixture
def actor(db) -> Actor:
    account, _, _ = accounts.bootstrap(db, handle="alex", display_name="Alex")
    return Actor(account_id=account.id, source=Source.api)


@pytest.fixture
def chores(db, actor):
    section = sections.create_section(db, actor, name="Home", audience="personal")
    return lists.create_list(db, actor, section_id=section.id, name="Chores")


def _rule(db, actor, lst, now=NOW, **fields):
    fields = {"title_template": "Sweep", "rrule": "FREQ=DAILY", "lead_days": 0, **fields}
    fields.setdefault("dtstart", "2026-11-20")
    return recurrences.create_recurrence(db, actor, list_id=lst.id, now=now, **fields)


def _member(db, actor, *shared):
    """A member who reaches the lists, now private, only through their shares."""
    member = accounts.create_account(db, actor, handle="sam", display_name="Sam", kind="person")
    by = accounts.Principal(db.get(Account, actor.account_id), frozenset({"admin"}), "")
    for lst in shared:
        where = {"by": by, "scope_kind": "list", "scope_id": lst.id}
        permissions.set_private(db, actor, private=True, **where)
        permissions.share(db, actor, account_id=member.id, level="edit", **where)

    def share(lst, level):
        where = {"by": by, "scope_kind": "list", "scope_id": lst.id}
        permissions.share(db, actor, account_id=member.id, level=level, **where)

    return Actor(account_id=member.id, source=Source.api), share


def _titles(db):
    return list(
        db.scalars(select(Item.title).where(Item.recurrence_id.is_not(None)).order_by(Item.id))
    )


def _paused(db):
    db.expire_all()
    return set(db.scalars(select(Recurrence.id).where(Recurrence.paused_at.is_not(None))))


@contextmanager
def _counted(monkeypatch):
    """`[statements, changes opened]` while the block runs."""
    seen, real = [0, 0], recurrences.apply_change

    def on_exec(*_):
        seen[0] += 1

    def change(*args):
        seen[1] += 1
        return real(*args)

    event.listen(slate_db.engine, "before_cursor_execute", on_exec)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(recurrences, "apply_change", change)
            yield seen
    finally:
        event.remove(slate_db.engine, "before_cursor_execute", on_exec)


@pytest.mark.parametrize("trigger", ["schedule", "on_done"])
def test_rules_waiting_for_their_day_cost_a_tick_nothing(db, actor, chores, monkeypatch, trigger):
    member, _ = _member(db, actor, chores)
    counts = []
    for more in (2, 20):
        for n in range(more):
            _rule(db, [actor, member][n % 2], chores, trigger=trigger)
        db.expunge_all()
        with _counted(monkeypatch) as seen:
            assert recurrences.materialize(db, NOW) == []
        counts.append(seen)
    assert counts[0] == counts[1]  # one read of the rules and one of each creator's rights
    assert counts[1][1] == 0


def test_only_the_rule_that_is_due_opens_a_change(db, actor, chores, monkeypatch):
    for _ in range(5):
        _rule(db, actor, chores)
    _rule(db, actor, chores, title_template="Due", dtstart="2026-11-10")
    with _counted(monkeypatch) as seen:
        assert [i.title for i in recurrences.materialize(db, NOW)] == ["Due"]
    assert seen[1] == 1


# (zone, a day after its clocks change, lead): the change falls inside the lead.
CLOCKS = [
    ("America/Chicago", date(2026, 11, 2), 2),  # back an hour
    ("America/Chicago", date(2026, 3, 9), 2),  # forward
    ("Europe/Paris", date(2026, 10, 26), 7),
    ("Australia/Lord_Howe", date(2026, 10, 5), 3),  # half an hour
    ("Asia/Kathmandu", date(2026, 6, 10), 14),  # no change, an odd offset
    ("Pacific/Kiritimati", date(2027, 1, 1), 1),
    ("UTC", date(2028, 2, 29), 0),
]


@pytest.mark.parametrize(("zone", "day", "lead"), CLOCKS)
@pytest.mark.parametrize("wall", ["00:00", "17:30"])
def test_a_card_appears_at_the_same_minute_in_every_zone(db, actor, chores, zone, day, lead, wall):
    tz = ZoneInfo(zone)
    at = datetime.combine(day, time.fromisoformat(wall))
    appears = (at - timedelta(days=lead)).replace(tzinfo=tz).astimezone(UTC)
    _rule(
        db,
        actor,
        chores,
        appears - timedelta(days=1),
        dtstart=at.isoformat(),
        timezone=zone,
        lead_days=lead,
        rrule="FREQ=WEEKLY",
    )
    assert recurrences.materialize(db, appears - timedelta(minutes=1)) == []
    [card] = recurrences.materialize(db, appears)
    assert card.occurrence_at == at.replace(tzinfo=tz).astimezone(UTC)


SHAPES = [
    {"rrule": "FREQ=DAILY", "timezone": "America/New_York", "lead_days": 1},
    {"rrule": "FREQ=WEEKLY;BYDAY=MO,TH", "timezone": "Europe/Paris", "lead_days": 7},
    {"rrule": "FREQ=DAILY;COUNT=4", "timezone": "Asia/Tokyo", "lead_days": 2},
    {"rrule": "FREQ=DAILY", "timezone": "Australia/Lord_Howe", "skip_weekends": True},
    {"rrule": "FREQ=WEEKLY", "missed_policy": "skip_if_open", "lead_days": 7},
    {"rrule": "FREQ=DAILY", "missed_policy": "roll_forward", "dtstart": "2026-10-24T09:15"},
    {"rrule": "FREQ=WEEKLY", "trigger": "on_done", "lead_days": 3, "dtstart": "2026-10-29"},
]


def test_a_rule_passed_over_had_nothing_to_do(db, actor, chores):
    """After every tick each rule is put through a change of its own, as if none were passed
    over: it must find nothing. Three weeks, over the days when clocks change."""
    start = datetime(2026, 10, 22, 0, 0, tzinfo=UTC)
    for shape in SHAPES:
        _rule(db, actor, chores, start, **{"dtstart": "2026-10-23", **shape})
    rules = [(r.id, r.created_by) for r in db.scalars(select(Recurrence))]

    def log():
        return db.scalar(select(func.count()).select_from(Event))

    for step in range(21 * 8):
        now = start + timedelta(hours=3 * step, minutes=[0, 59, 1][step % 3])
        assert recurrences.materialize(db, now).errors == []
        before = log()
        for rule_id, creator in rules:
            doer = Actor(creator, Source.system)
            assert recurrences._materialize_rule(db, doer, rule_id, now) == []
        assert log() == before, now
    assert len(_titles(db)) > 40


def test_an_on_done_rule_with_a_task_loses_its_date_at_once(db, actor, chores):
    """Only the first task comes from the schedule. A date left beside one (an older row) goes on
    the next tick, however far off it is."""
    rule = _rule(db, actor, chores, trigger="on_done")
    card = items.create_item(db, actor, list_id=chores.id, title="By hand")
    raw_write(
        "UPDATE items SET recurrence_id = :rule, occurrence_at = '2026-11-01T06:00:00.000000Z' "
        "WHERE id = :card",
        {"rule": rule.id, "card": card.id},
    )
    db.expire_all()
    assert recurrences.materialize(db, NOW) == []
    db.expire_all()
    assert db.get(Recurrence, rule.id).next_run_at is None


@pytest.mark.parametrize("lost", ["disabled", "share removed", "view only", "list moved on"])
def test_a_waiting_rule_pauses_on_the_next_tick_once_its_creator_may_not_file(
    db, actor, chores, lost
):
    other = lists.create_list(db, actor, section_id=chores.section_id, name="Other")
    member, share = _member(db, actor, chores)
    rule = _rule(db, member, chores)
    kept = _rule(db, actor, chores)
    assert recurrences.materialize(db, NOW) == [] and _paused(db) == set()
    if lost == "disabled":
        raw_write(
            "UPDATE accounts SET disabled_at = '2026-11-10T00:00:00.000000Z' WHERE id = :id",
            {"id": member.account_id},
        )
    elif lost == "list moved on":
        permissions.set_private(
            db,
            actor,
            by=accounts.Principal(db.get(Account, actor.account_id), frozenset({"admin"}), ""),
            scope_kind="list",
            scope_id=other.id,
            private=True,
        )
        raw_write(
            "UPDATE recurrences SET list_id = :to WHERE id = :id", {"to": other.id, "id": rule.id}
        )
    else:
        share(chores, {"share removed": None, "view only": "view"}[lost])
    db.expire_all()
    assert recurrences.materialize(db, NOW + timedelta(minutes=1)) == []
    assert _paused(db) == {rule.id}
    [paused] = db.scalars(select(Event).where(Event.type == "recurrence.paused"))
    assert (paused.actor_id, paused.source) == (member.account_id, Source.system)
    assert paused.session_ref == f"recurrence:{rule.id}"
    assert kept.id not in _paused(db)


def _between(monkeypatch, rule_id, act):
    """Run `act` after the tick has read the rules, just before it opens `rule_id`'s change."""
    real = recurrences._materialize_rule

    def materialize_rule(session, actor, opened, now):
        if opened == rule_id:
            act()
        return real(session, actor, opened, now)

    monkeypatch.setattr(recurrences, "_materialize_rule", materialize_rule)


@pytest.mark.parametrize(
    ("change", "filed"),
    [
        ({"title_template": "Renamed"}, ["Renamed"]),
        ({"dtstart": "2026-12-24"}, []),
        ("pause", []),
        ("end", []),
        ("disable", []),
    ],
)
def test_a_rule_edited_while_the_tick_runs_is_filed_as_it_is_then(
    db, actor, chores, monkeypatch, change, filed
):
    member, _ = _member(db, actor, chores)
    rule = _rule(db, member, chores, dtstart="2026-11-10")
    rule_id = rule.id

    def edit():
        with slate_db.SessionLocal() as s:
            if change == "pause":
                recurrences.pause_recurrence(s, actor, rule_id, now=NOW)
            elif change == "end":
                recurrences.end_recurrence(s, actor, rule_id, now=NOW)
            elif change == "disable":
                raw_write(
                    "UPDATE accounts SET disabled_at = '2026-11-10T00:00:00.000000Z' "
                    "WHERE id = :id",
                    {"id": member.account_id},
                )
            else:
                recurrences.update_recurrence(s, actor, rule_id, change, now=NOW)

    _between(monkeypatch, rule_id, edit)
    assert [i.title for i in recurrences.materialize(db, NOW)] == filed
    assert _titles(db) == filed
    assert _paused(db) == ({rule_id} if change in ("pause", "disable") else set())


def test_a_waiting_rule_made_due_while_the_tick_runs_is_filed_on_the_next(
    db, actor, chores, monkeypatch
):
    waits = _rule(db, actor, chores, title_template="Moved up")
    due = _rule(db, actor, chores, title_template="Due", dtstart="2026-11-10")
    waits_id = waits.id

    def edit():
        with slate_db.SessionLocal() as s:
            recurrences.update_recurrence(s, actor, waits_id, {"dtstart": "2026-11-10"}, now=NOW)

    _between(monkeypatch, due.id, edit)
    assert [i.title for i in recurrences.materialize(db, NOW)] == ["Due"]
    [card] = recurrences.materialize(db, NOW + timedelta(minutes=1))
    assert card.title == "Moved up"


def test_a_rule_whose_zone_is_gone_is_reported_and_holds_up_no_other(db, actor, chores):
    broken = _rule(db, actor, chores)
    _rule(db, actor, chores, title_template="Due", dtstart="2026-11-10")
    raw_write(
        "UPDATE recurrences SET timezone = 'Nowhere/Gone', next_run_at = "
        "'2026-11-10T00:00:00.000000Z' WHERE id = :id",
        {"id": broken.id},
    )
    db.expire_all()
    made = recurrences.materialize(db, NOW)
    assert [i.title for i in made] == ["Due"]
    assert len(made.errors) == 1 and broken.id in made.errors[0]
