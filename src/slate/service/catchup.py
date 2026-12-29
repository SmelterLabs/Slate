"""What a board that was away must fetch again: which cards changed, not every step they took.

`missed()` walks the events after a reader's cursor once and names the cards whose view, as that
reader has it, may differ now: those the events are about, and those whose view names one of them
(its parent's subtask count, the cards it is linked to) or a renamed tag. The board then reads
them as they are now (`GET /items?ids=`), so a week away costs the cards that changed.

What a reader is told is what its open stream would have told it, never more: `_told` keeps the
rules of `access.EventGate`. When its own reach changed meanwhile the ids would say what lies on
the other side, so it is told to load the board again instead (docs/live-stream.md).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from itertools import batched
from typing import Any

from sqlalchemy import and_, case, not_, or_, select
from sqlalchemy.orm import Session

from slate.models import Event, Item, ItemLink, ItemTag, List, Role, Share
from slate.service import access, guests
from slate.service.item_cache import ITEM_SCOPED, NO_EFFECT

CHUNK = 500  # ids in one IN list
GONE = ("item.deleted", "item.purged")
REACH_FIELDS = ("private", "section_id")


def changes_card() -> Any:
    """SQL: the event is about one card and may change how it looks (what `item_cache` drops a
    view for). Every other event is replayed as it is."""
    quiet = [p for p in NO_EFFECT if p.startswith(ITEM_SCOPED)]
    return and_(
        Event.item_id.is_not(None),
        or_(*(Event.type.startswith(p) for p in ITEM_SCOPED)),
        not_(or_(*(Event.type.startswith(p) for p in quiet))),
    )


@dataclass(frozen=True)
class Missed:
    ids: list[str] | None  # the cards to fetch again; None: load the board again
    until: str  # the newest event this covers


@dataclass
class _Step:
    """One missed change to a card."""

    event_id: str
    item_id: str
    lists: tuple[str, ...] = ()  # where a moved or deleted card was and went
    parent_id: str | None = None  # of a deleted one: its row is gone


def missed(session: Session, since: str) -> Missed:
    """The cards the session's caller (`access.attach`) must fetch again after `since`."""
    reader = access.caller(session)
    steps: list[_Step] = []
    tags: set[str] = set()
    until, reload = since, False
    # Whose changes to a list or a section a guest's stream passes on but its replay leaves out.
    agents = guests.workspace_agent_ids(session) if reader.role == Role.guest else set()
    placed = or_(
        Event.field == "list_id",
        Event.type.in_(GONE),
        Event.field.in_(REACH_FIELDS),
        Event.type.startswith("share."),
    )
    query = (
        select(
            Event.id,
            Event.type,
            Event.item_id,
            Event.subject_id,
            Event.actor_id,
            Event.field,
            changes_card().label("card"),
            case((placed, Event.before_json)).label("before"),
            case((placed, Event.after_json)).label("after"),
        )
        # In id order and by id alone: asked for the types, SQLite reads a whole index instead of
        # the missed end of the log.
        .where(Event.id > since)
        .order_by(Event.id)
        .execution_options(yield_per=1000)
    )
    with access.unrestricted(session):
        for ev in session.execute(query):
            until = ev.id
            if ev.card:
                step = _Step(ev.id, ev.item_id)
                if ev.type in GONE and isinstance(ev.before, dict):
                    step.lists = (ev.before.get("list_id"),)
                    step.parent_id = ev.before.get("parent_id")
                elif ev.field == "list_id":
                    step.lists = (ev.before, ev.after)
                steps.append(step)
            elif ev.type == "tag.updated" and ev.field == "name":
                tags.add(ev.subject_id)
            elif ev.actor_id in agents and ev.type.startswith(("list.", "section.")):
                seen = reader.list_level(ev.subject_id) or reader.section_level(ev.subject_id)
                reload = reload or seen > 0
            reload = reload or _changes_reach(session, reader, ev)
    if reload:
        return Missed(None, until)
    with access.unrestricted(session):
        rows = _places(session, {s.item_id for s in steps})
        told = _told(session, reader, steps, {i: list_id for i, list_id, _ in rows})
        names = {parent for i, _, parent in rows if i in told and parent}
        names |= {s.parent_id for s in steps if s.item_id in told and s.parent_id}
        names |= _linked(session, told)
        for some in batched(tags, CHUNK):
            names |= set(session.scalars(select(ItemTag.item_id).where(ItemTag.tag_id.in_(some))))
    # Read as the caller: a card that names one of these is only news to who can see it.
    near = {i for i, _, _ in _places(session, names - told.keys())}
    return Missed([*told, *sorted(near)], until)


def _places(session: Session, ids: Iterable[str]) -> list[Any]:
    """`(id, list, parent)` of the cards that still exist."""
    out: list[Any] = []
    for some in batched(ids, CHUNK):
        out += session.execute(
            select(Item.id, Item.list_id, Item.parent_id).where(Item.id.in_(some))
        ).all()
    return out


def _linked(session: Session, ids: Collection[str]) -> set[str]:
    out: set[str] = set()
    for some in batched(ids, CHUNK):
        for mine, other in (
            (ItemLink.from_item_id, ItemLink.to_item_id),
            (ItemLink.to_item_id, ItemLink.from_item_id),
        ):
            out |= set(session.scalars(select(other).where(mine.in_(some))))
    return out


def _told(
    session: Session, reader: access.Access, steps: list[_Step], list_of: dict[str, str]
) -> dict[str, None]:
    """The cards, in order, of the steps the reader's open stream would have passed on: in a list
    it sees now, or moved or deleted out of one."""
    if reader.lists is not None:
        steps = [
            s
            for s in steps
            if any(reader.list_level(i) for i in (s.lists or (list_of.get(s.item_id),)))
        ]
    if reader.role == Role.guest:
        shown: set[str] = set()
        for some in batched((s.event_id for s in steps), CHUNK):
            shown |= access.shown_to_guest(session, some)
        steps = [s for s in steps if s.event_id in shown]
    return dict.fromkeys(s.item_id for s in steps)


def _changes_reach(session: Session, reader: access.Access, ev: Any) -> bool:
    """Whether the event may have changed which cards `reader` sees."""
    if ev.type.startswith("account."):
        return ev.subject_id == reader.account_id and (
            ev.type == "account.role_changed" or ev.field == "scope_json"
        )
    if ev.type.startswith("share."):
        return not reader.unrestricted and _share_account(session, ev) == reader.account_id
    if reader.is_admin or ev.field not in REACH_FIELDS:
        return False
    if ev.type == "section.updated":  # a member saw it before it was private; a guest did not
        return reader.role != Role.guest or reader.section_level(ev.subject_id) > 0
    if ev.type != "list.updated":
        return False
    places = {session.scalar(select(List.section_id).where(List.id == ev.subject_id))}
    if ev.field == "section_id":
        places |= {ev.before, ev.after}
    return reader.list_level(ev.subject_id) > 0 or any(reader.section_level(p) for p in places)


def _share_account(session: Session, ev: Any) -> str | None:
    """Whose share the event is about: its snapshot says, or for a new level the share itself (one
    revoked since has an event of its own)."""
    snap = ev.after or ev.before
    if isinstance(snap, dict):
        return snap.get("account_id")
    return session.scalar(select(Share.account_id).where(Share.id == ev.subject_id))
