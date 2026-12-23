"""Revert from the log: undo one recorded item change by issuing its inverse as the caller.

    revert_event(session, actor, event_id) -> Item     # POST /events/{id}/revert, slate_item revert

The log is append-only (rule 3), so nothing is edited: the inverse goes through the same
service functions the original change used (`items.update_item`, `items.bulk_update` for a
move), as the caller, with the usual access checks, and writes its own event whose
`session_ref` is `revert:<event id>`. That event is the record; there is no `item.reverted`.

What can be reverted: `item.updated` on a plain field (title, priority, dates, waiting on,
acceptance, kind, external ref, position, the description, the tags),
`item.status_changed`, `item.assigned` and `item.moved`. The field's current value must still
be the event's `after`: if someone changed it again since, `Conflict` ("changed since") says so
and nothing is written. Anything else (a creation, a comment, a report...) is `Invalid`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from slate.models import Account, Event, Item, ItemAssignee, ItemTag, Tag
from slate.service import access
from slate.service import items as items_svc
from slate.service.core import Actor, apply_change, in_change, jsonable
from slate.service.errors import Conflict, Forbidden, Invalid, NotFound
from slate.service.reports import refuse_person_wait

# `item.updated` fields that are a plain `update_item` change (field -> change key).
FIELDS = {
    "title": "title",
    "priority": "priority",
    "start_at": "start_at",
    "due_at": "due_at",
    "due_date_only": "due_date_only",
    "waiting_on_account_id": "waiting_on_account_id",
    "acceptance_md": "acceptance_md",
    "kind": "kind",
    "external_ref": "external_ref",
    "position": "position",
    "body_md": "body_md",
    "tags": "tags",
}
TYPES = ("item.updated", "item.status_changed", "item.assigned", "item.moved")
# A due_at change records its due_date_only sibling in the same change, right after it.
SIBLING_WINDOW = timedelta(seconds=5)
MAX_RUN_EVENTS = 500


def is_reversible_event(ev: Event) -> bool:
    """Whether `ev` is an item mutation type that Slate knows how to invert on the board."""
    if (ev.session_ref or "").startswith("revert:") or ev.item_id is None:
        return False
    if ev.type not in TYPES:
        return False
    if ev.type == "item.updated":
        return bool(ev.field and ev.field in FIELDS)
    if ev.type == "item.status_changed":
        return ev.before_json is not None
    return True


def revert_event(session: Session, actor: Actor, event_id: str) -> Item:
    """Issue the inverse of `event_id` (module docstring) and return the item.

    The changed-since check and the inverse run in one change, under the write lock, so a
    change that lands in between can never be overwritten without the `Conflict`."""
    if in_change(session):
        # Its event carries its own session_ref (revert:<id>), so it cannot join a change
        # opened by someone else (an atomic batch).
        raise Invalid("revert cannot run inside an atomic batch; send it alone or atomic: false")
    by = replace(actor, session_ref=f"revert:{event_id}")
    session.rollback()  # end any read: what is checked below is read under the lock
    with apply_change(session, by):
        return _revert(session, by, event_id)


def _revert(session: Session, by: Actor, event_id: str) -> Item:
    ev = session.scalar(select(Event).where(Event.id == event_id))
    if ev is None:
        raise NotFound(f"event {event_id} not found")
    if ev.type not in TYPES or (ev.type == "item.updated" and ev.field not in FIELDS):
        what = f"{ev.type} on {ev.field}" if ev.field else ev.type
        raise Invalid(f"{what} cannot be reverted: only field changes, status, assignees and moves")
    if ev.item_id is None:
        raise Invalid(f"{ev.type} is not an item change")
    item = items_svc.get_item(session, ev.item_id)
    current = _current(session, item, ev)
    if jsonable(current) != ev.after_json:
        # The values go through the caller's scrub: a guest reads no workspace agent here.
        now, then = access.scrub(session, jsonable(current)), access.scrub(session, ev.after_json)
        raise Conflict(f"{_name(ev)} has changed since: it is now {_show(now)}, not {_show(then)}")
    before = ev.before_json
    if ev.type == "item.moved":
        items_svc.bulk_update(session, by, [item.id], {"list_id": before})
        return items_svc.get_item(session, item.id)
    if ev.type == "item.status_changed":
        if before is None:
            raise Invalid("it had no status before; pick one instead")
        return items_svc.update_item(session, by, item.id, {"status": before})
    _refuse_restore(session, by, ev, before)
    if ev.type == "item.assigned":
        return items_svc.update_item(session, by, item.id, {"assignees": list(before or [])})
    key = FIELDS[ev.field]
    changes: dict[str, Any] = {key: before}
    if ev.field == "due_at":
        flag = _sibling_flag(session, ev)
        if flag is not None:
            changes["due_date_only"] = flag
    elif ev.field == "due_date_only":
        changes = {"due_at": jsonable(item.due_at), "due_date_only": bool(before)}
    return items_svc.update_item(session, by, item.id, changes)


def _refuse_restore(session: Session, by: Actor, ev: Event, before: Any) -> None:
    """A guest cannot put back what they are not shown, and is not told what it was. An agent
    does not set a card waiting on a person this way either: it asks."""
    if ev.field == "waiting_on_account_id":
        refuse_person_wait(session, by, before)
    if access.scrub(session, before) != before:
        raise Forbidden("only the workspace's members can undo this change")


def _current(session: Session, item: Item, ev: Event) -> Any:
    if ev.type == "item.moved":
        return item.list_id
    if ev.type == "item.status_changed":
        return item.status_id
    if ev.type == "item.assigned":
        return sorted(
            session.scalars(
                select(Account.handle)
                .join(ItemAssignee, ItemAssignee.account_id == Account.id)
                .where(ItemAssignee.item_id == item.id)
            )
        )
    if ev.field == "tags":
        return sorted(
            session.scalars(
                select(Tag.name)
                .join(ItemTag, ItemTag.tag_id == Tag.id)
                .where(ItemTag.item_id == item.id)
            )
        )
    return getattr(item, ev.field)


def _sibling_flag(session: Session, ev: Event) -> bool | None:
    """The `before` of the `due_date_only` event recorded with a `due_at` change, if any."""
    sibling = session.scalar(
        select(Event)
        .where(
            Event.item_id == ev.item_id,
            Event.actor_id == ev.actor_id,
            Event.type == "item.updated",
            Event.field == "due_date_only",
            Event.id > ev.id,
            Event.at <= ev.at + SIBLING_WINDOW,
        )
        .order_by(Event.id)
        .limit(1)
    )
    return bool(sibling.before_json) if sibling is not None else None


def _name(ev: Event) -> str:
    return {
        "item.moved": "the list",
        "item.status_changed": "the status",
        "item.assigned": "the assignees",
    }.get(ev.type, ev.field or ev.type)


def _show(value: Any) -> str:
    if value is None or value == [] or value == "":
        return "empty"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _slot_of(ev: Event) -> str:
    if ev.type == "item.moved":
        return "list_id"
    if ev.type == "item.status_changed":
        return "status_id"
    if ev.type == "item.assigned":
        return "assignees"
    return ev.field or ev.type


def _resolve_run_events(
    session: Session,
    *,
    run_key: str | None = None,
    event_ids: list[str] | None = None,
) -> tuple[str, list[Event]]:
    """Return `(label_tag, events_newest_first)` for a run key or explicit event id list."""
    cleaned_ids = [eid.strip() for eid in (event_ids or []) if eid and eid.strip()]
    if len(cleaned_ids) > MAX_RUN_EVENTS:
        raise Invalid(f"at most {MAX_RUN_EVENTS} event_ids may be previewed or reverted at once")
    key = (run_key or "").strip() or None
    if not key and not cleaned_ids:
        raise Invalid("run_key or event_ids is required")
    if cleaned_ids:
        events = list(
            session.scalars(
                select(Event).where(Event.id.in_(cleaned_ids)).order_by(Event.id.desc())
            )
        )
        tag = key or cleaned_ids[0]
    elif key and key.startswith("session:"):
        parts = key.split(":", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            raise Invalid("invalid session run_key")
        _, actor_id, session_ref = parts
        if session_ref.startswith("revert:"):
            raise Invalid("revert runs cannot be reverted as a run")
        events = list(
            session.scalars(
                select(Event)
                .where(Event.actor_id == actor_id, Event.session_ref == session_ref)
                .order_by(Event.id.desc())
                .limit(MAX_RUN_EVENTS)
            )
        )
        tag = session_ref
    elif key and key.startswith("work:"):
        start_id = key.removeprefix("work:").strip()
        if not start_id:
            raise Invalid("invalid work run_key")
        start_ev = session.scalar(
            select(Event).where(Event.id == start_id, Event.type == "item.work_started")
        )
        if start_ev is None or start_ev.item_id is None:
            raise NotFound(f"run {key} not found")
        end_id = session.scalar(
            select(Event.id)
            .where(
                Event.item_id == start_ev.item_id,
                Event.type == "item.work_finished",
                Event.id > start_ev.id,
                or_(
                    Event.actor_id == start_ev.actor_id,
                    Event.after_json["agent_id"].as_string() == start_ev.actor_id,
                ),
            )
            .order_by(Event.id.asc())
            .limit(1)
        )
        q = select(Event).where(
            Event.item_id == start_ev.item_id,
            Event.actor_id == start_ev.actor_id,
            Event.id >= start_ev.id,
        )
        if end_id is not None:
            q = q.where(Event.id <= end_id)
        events = list(session.scalars(q.order_by(Event.id.desc()).limit(MAX_RUN_EVENTS)))
        tag = f"work:{start_id}"
    else:
        raise Invalid("run_key must start with 'session:' or 'work:'")
    if not events:
        raise NotFound("no events found for this run")
    return tag, events


def _plan_run(
    session: Session,
    *,
    run_key: str | None = None,
    event_ids: list[str] | None = None,
) -> tuple[str, dict[str, Any], list[tuple[Event, Item, bool | None]]]:
    """Inspect a run newest-to-oldest, chaining sequential edits to the same `(item_id, slot)`
    and flagging conflicts and external-irreversible side effects."""
    from slate.service import audit  # noqa: PLC0415

    tag, events = _resolve_run_events(session, run_key=run_key, event_ids=event_ids)
    effects_by_id = audit.external_effects_of(session, [e.id for e in events])
    rows_by_id = {r["id"]: r for r in audit._rows(session, events)}

    # Pair due_at events with their immediately-following due_date_only sibling in the same run
    # so the date-only flag is restored together with due_at instead of conflicting on its own.
    paired_date_only: dict[str, Event] = {}
    skipped_siblings: set[str] = set()
    chronological = list(reversed(events))
    for idx, ev in enumerate(chronological):
        if ev.type == "item.updated" and ev.field == "due_at" and ev.item_id:
            for nxt in chronological[idx + 1 :]:
                if nxt.at > ev.at + SIBLING_WINDOW:
                    break
                if (
                    nxt.item_id == ev.item_id
                    and nxt.actor_id == ev.actor_id
                    and nxt.type == "item.updated"
                    and nxt.field == "due_date_only"
                ):
                    paired_date_only[ev.id] = nxt
                    skipped_siblings.add(nxt.id)
                    break

    expected: dict[tuple[str, str], Any] = {}
    conflicted_slots: set[tuple[str, str]] = set()
    items_cache: dict[str, Item | None] = {}
    editable_cache: dict[str, str | None] = {}
    steps: list[dict[str, Any]] = []
    ready_ops: list[tuple[Event, Item, bool | None]] = []

    for ev in events:
        if ev.id in skipped_siblings:
            continue
        row = rows_by_id.get(ev.id, {})
        effects = list(effects_by_id.get(ev.id, ()))
        if ev.type == "account.digest" and "email" not in effects and row.get("external_effects"):
            effects = list(row["external_effects"])
        item: Item | None = None
        if ev.item_id:
            if ev.item_id not in items_cache:
                try:
                    items_cache[ev.item_id] = items_svc.get_item(session, ev.item_id)
                except (NotFound, Forbidden):
                    items_cache[ev.item_id] = None
            item = items_cache[ev.item_id]
        before_val = row.get("before")
        after_val = row.get("after")

        if not is_reversible_event(ev):
            status = "external_irreversible" if effects else "not_reversible"
            reason = (
                f"External {', '.join(effects)} delivery cannot be undone"
                if effects
                else "Recorded history event; not a reversible item field change"
            )
            steps.append(
                {
                    "event_id": ev.id,
                    "at": ev.at,
                    "type": ev.type,
                    "field": ev.field,
                    "item_id": ev.item_id,
                    "item_title": item.title if item is not None else None,
                    "summary": row.get("summary") or ev.type,
                    "status": status,
                    "board_reversible": False,
                    "before": before_val,
                    "after": after_val,
                    "current": None,
                    "external_effects": effects,
                    "reason": reason,
                }
            )
            continue

        assert ev.item_id is not None
        slot = (ev.item_id, _slot_of(ev))
        if item is None:
            conflicted_slots.add(slot)
            steps.append(
                {
                    "event_id": ev.id,
                    "at": ev.at,
                    "type": ev.type,
                    "field": ev.field,
                    "item_id": ev.item_id,
                    "item_title": None,
                    "summary": row.get("summary") or ev.type,
                    "status": "conflict",
                    "board_reversible": False,
                    "before": before_val,
                    "after": after_val,
                    "current": None,
                    "external_effects": effects,
                    "reason": "Item is no longer available",
                }
            )
            continue

        if item.list_id not in editable_cache:
            try:
                access.require_list_level(session, item.list_id, access.EDIT, "revert changes")
                if ev.type == "item.moved" and isinstance(ev.before_json, str):
                    access.require_list_level(
                        session, ev.before_json, access.EDIT, "move back to its previous list"
                    )
                editable_cache[item.list_id] = None
            except (Forbidden, NotFound) as exc:
                editable_cache[item.list_id] = str(exc)
        perm_err = editable_cache[item.list_id]
        if perm_err is None and ev.type == "item.moved" and isinstance(ev.before_json, str):
            try:
                access.require_list_level(
                    session, ev.before_json, access.EDIT, "move back to its previous list"
                )
            except (Forbidden, NotFound) as exc:
                perm_err = str(exc)

        actual_now = jsonable(_current(session, item, ev))
        expect_now = expected.get(slot, actual_now)
        scrubbed_now = access.scrub(session, actual_now)

        if perm_err is not None:
            conflicted_slots.add(slot)
            steps.append(
                {
                    "event_id": ev.id,
                    "at": ev.at,
                    "type": ev.type,
                    "field": ev.field,
                    "item_id": ev.item_id,
                    "item_title": item.title,
                    "summary": row.get("summary") or ev.type,
                    "status": "conflict",
                    "board_reversible": False,
                    "before": before_val,
                    "after": after_val,
                    "current": scrubbed_now,
                    "external_effects": effects,
                    "reason": perm_err,
                }
            )
            continue

        if slot in conflicted_slots or expect_now != ev.after_json:
            conflicted_slots.add(slot)
            then_scrubbed = access.scrub(session, ev.after_json)
            reason = (
                f"{_name(ev)} has changed since: it is now {_show(scrubbed_now)}, "
                f"not {_show(then_scrubbed)}"
            )
            steps.append(
                {
                    "event_id": ev.id,
                    "at": ev.at,
                    "type": ev.type,
                    "field": ev.field,
                    "item_id": ev.item_id,
                    "item_title": item.title,
                    "summary": row.get("summary") or ev.type,
                    "status": "conflict",
                    "board_reversible": False,
                    "before": before_val,
                    "after": after_val,
                    "current": scrubbed_now,
                    "external_effects": effects,
                    "reason": reason,
                }
            )
            continue

        expected[slot] = ev.before_json
        sibling = paired_date_only.get(ev.id)
        flag = bool(sibling.before_json) if sibling is not None else _sibling_flag(session, ev)
        ready_ops.append((ev, item, flag if ev.field == "due_at" else None))
        steps.append(
            {
                "event_id": ev.id,
                "at": ev.at,
                "type": ev.type,
                "field": ev.field,
                "item_id": ev.item_id,
                "item_title": item.title,
                "summary": row.get("summary") or ev.type,
                "status": "ready",
                "board_reversible": True,
                "before": before_val,
                "after": after_val,
                "current": scrubbed_now,
                "external_effects": effects,
                "reason": (
                    f"Board value can be restored; external {', '.join(effects)} delivery "
                    "already sent cannot be undone"
                    if effects
                    else None
                ),
            }
        )

    reversible_count = sum(1 for s in steps if s["status"] == "ready")
    conflict_count = sum(1 for s in steps if s["status"] == "conflict")
    external_irreversible_count = sum(1 for s in steps if s["external_effects"])
    not_reversible_count = sum(1 for s in steps if s["status"] == "not_reversible")
    preview = {
        "run_key": (run_key or "").strip() or None,
        "reversible_count": reversible_count,
        "conflict_count": conflict_count,
        "external_irreversible_count": external_irreversible_count,
        "not_reversible_count": not_reversible_count,
        "can_revert": reversible_count > 0 and conflict_count == 0,
        "can_revert_partial": reversible_count > 0 and conflict_count > 0,
        "steps": steps,
    }
    return tag, preview, ready_ops


def preview_run(
    session: Session,
    *,
    run_key: str | None = None,
    event_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Preview reverting an agent run or session: lists ready board inversions, conflicts
    where a field changed since, and external-irreversible deliveries that cannot be undone."""
    _, preview, _ = _plan_run(session, run_key=run_key, event_ids=event_ids)
    return preview


def revert_run(
    session: Session,
    actor: Actor,
    *,
    run_key: str | None = None,
    event_ids: list[str] | None = None,
    skip_conflicts: bool = False,
) -> dict[str, Any]:
    """Revert the reversible item changes of an agent run or session in newest-to-oldest order,
    inside one atomic change lock (`session_ref` `revert:<run>`). Raises `Conflict` if any
    field changed since unless `skip_conflicts=True`."""
    if in_change(session):
        raise Invalid("revert cannot run inside an atomic batch; send it alone or atomic: false")
    tag_hint = (run_key or "").strip() or ((event_ids or ["run"])[0] if event_ids else "run")
    by = replace(actor, session_ref=f"revert:{tag_hint}"[:200])
    session.rollback()
    with apply_change(session, by):
        _, preview, ready_ops = _plan_run(session, run_key=run_key, event_ids=event_ids)
        conflicts = [s for s in preview["steps"] if s["status"] == "conflict"]
        if conflicts and not skip_conflicts:
            raise Conflict(str(conflicts[0]["reason"] or "a field in this run has changed since"))
        if not ready_ops:
            if conflicts:
                raise Conflict(str(conflicts[0]["reason"] or "every change in this run conflicted"))
            raise Invalid("this run has no reversible board changes")
        touched: list[str] = []
        for ev, item, due_flag in ready_ops:
            before = ev.before_json
            _refuse_restore(session, by, ev, before)
            if ev.type == "item.moved":
                items_svc.bulk_update(session, by, [item.id], {"list_id": before})
            elif ev.type == "item.status_changed":
                items_svc.update_item(session, by, item.id, {"status": before})
            elif ev.type == "item.assigned":
                items_svc.update_item(session, by, item.id, {"assignees": list(before or [])})
            else:
                key = FIELDS[ev.field]
                changes: dict[str, Any] = {key: before}
                if ev.field == "due_at" and due_flag is not None:
                    changes["due_date_only"] = due_flag
                elif ev.field == "due_date_only":
                    fresh = items_svc.get_item(session, item.id)
                    changes = {"due_at": jsonable(fresh.due_at), "due_date_only": bool(before)}
                items_svc.update_item(session, by, item.id, changes)
            if item.id not in touched:
                touched.append(item.id)
        return {
            "reverted": len(ready_ops),
            "skipped_conflicts": len(conflicts),
            "external_irreversible_count": preview["external_irreversible_count"],
            "item_ids": touched,
        }
