"""The audit log: every event, newest first, with who did it (person or agent), through which
door, and what it touched, filterable and exportable as CSV.

It reads the same append-only `events` table as everything else, through the caller's
permissions (service/access.py): an owner or admin sees the whole log; anyone else sees
events on the lists they can read plus their own actions.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from slate.db import page_within
from slate.models import (
    Account,
    AccountKind,
    EmailDelivery,
    Event,
    Item,
    List,
    PushDelivery,
    Section,
    Source,
    WebhookOutbox,
)
from slate.service import access, agent_rules, guests, revert
from slate.service.access import event_snapshots
from slate.service.core import EVENT_SIZE, jsonable
from slate.service.errors import Invalid
from slate.service.export import csv_cell

MAX_PAGE = 500
EXPORT_MAX = 50_000
EXPORT_CHARS = 50_000_000  # an export also ends here; narrow the filter for the rest


@dataclass(frozen=True)
class AuditFilter:
    actor: str | None = None  # handle or id
    actor_kind: str | None = None  # person | agent
    source: str | None = None  # ui | api | mcp | system
    types: tuple[str, ...] = ()  # exact types or prefixes ending in "." (e.g. "share.")
    item_id: str | None = None
    list_id: str | None = None
    section_id: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    q: str | None = None  # text in the item title or session_ref


def _query(session: Session, f: AuditFilter) -> Any:
    q = select(Event)
    if f.actor:
        ref = f.actor.strip()
        q = q.where(
            Event.actor_id.in_(
                select(Account.id).where(or_(Account.id == ref, Account.handle == ref.lower()))
            )
        )
    if f.actor_kind:
        try:
            kind = AccountKind(f.actor_kind)
        except ValueError:
            raise Invalid("actor_kind must be person or agent") from None
        q = q.where(Event.actor_id.in_(select(Account.id).where(Account.kind == kind)))
    if f.source:
        try:
            q = q.where(Event.source == Source(f.source))
        except ValueError:
            raise Invalid("source must be ui, api, mcp or system") from None
    if f.types:
        exact = [t for t in f.types if not t.endswith(".")]
        prefixes = [t for t in f.types if t.endswith(".")]
        conds = [Event.type.in_(exact)] if exact else []
        conds += [Event.type.startswith(p) for p in prefixes]
        q = q.where(or_(*conds))
    if f.item_id:
        q = q.where(Event.item_id == f.item_id)
    if f.list_id or f.section_id:
        lists: Any = (
            [f.list_id] if f.list_id else select(List.id).where(List.section_id == f.section_id)
        )
        q = q.where(
            or_(
                Event.item_id.in_(select(Item.id).where(Item.list_id.in_(lists))),
                Event.subject_id.in_(lists),
                Event.subject_id == (f.section_id or f.list_id),
            )
        )
    if f.since:
        q = q.where(Event.at >= f.since)
    if f.until:
        q = q.where(Event.at < f.until)
    if f.q:
        needle = f"%{f.q.strip()}%"
        q = q.where(
            or_(
                Event.item_id.in_(select(Item.id).where(Item.title.ilike(needle))),
                Event.session_ref.ilike(needle),
                Event.type.ilike(needle),
            )
        )
    return q


VERBS = {
    "item.created": "created",
    "item.updated": "changed {field} on",
    "item.custom_field_updated": "changed a custom field on",
    "item.status_changed": "changed the status of",
    "item.assigned": "changed who is on",
    "item.commented": "commented on",
    "item.mentioned": "mentioned someone on",
    "item.archived": "archived",
    "item.unarchived": "unarchived",
    "item.trashed": "moved to the trash",
    "item.restored": "restored",
    "item.purged": "deleted for good",
    "item.deleted": "deleted",
    "item.moved": "moved",
    "item.split": "split",
    "item.reported": "reported on",
    "item.late_result_retained": "retained a late result on",
    "item.retries_paused": "paused retries on",
    "item.retries_resumed": "resumed retries on",
    "comment.answered": "answered a question on",
    "comment.edited": "edited a comment on",
    "comment.deleted": "deleted a comment on",
    "comment.shared": "shared an answer with guests on",
    "comment.unshared": "hid a shared answer from guests on",
    "share.granted": "shared {scope} with {who}",
    "share.changed": "changed {who}'s access to {scope}",
    "share.revoked": "stopped sharing {scope} with {who}",
    "account.prefs_changed": "changed their settings",
    "account.role_changed": "made {subject} {after}",
    "account.created": "added {subject}",
    "account.updated": "changed {field} of {subject}",
    "account.disabled": "disabled {subject}",
    "account.enabled": "enabled {subject}",
    "token.created": "issued a token",
    "settings.changed": "changed what agents may not do",
    "token.revoked": "revoked a token",
    "list.created": "created the list {scope}",
    "list.updated": "changed {field} of the list {scope}",
    "list.custom_field_created": "added a custom field to {scope}",
    "list.custom_field_updated": "updated a custom field on {scope}",
    "list.custom_field_reordered": "reordered custom fields on {scope}",
    "list.custom_field_deleted": "deleted a custom field from {scope}",
    "list.archived": "archived the list {scope}",
    "section.created": "created the section {scope}",
    "section.updated": "changed {field} of the section {scope}",
    "section.archived": "archived the section {scope}",
    "message.posted": "posted in chat",
    "message.edited": "edited a chat message",
    "message.deleted": "deleted a chat message",
}


@dataclass
class _Names:
    accounts: dict[str, str]
    scopes: dict[str, str]


def _field(name: str) -> str:
    """A column's name in words: `body_md` is "body"."""
    if name == "waiting_on_account_id":
        return "who it waits for"
    for end in ("_md", "_json", "_at", "_id"):
        name = name.removesuffix(end)
    return name.replace("_", " ")


def _describe(ev: Event, item: dict | None, names: _Names, *, before: Any, after: Any) -> str:
    """One short line in words: "changed title on “Buy milk”", "shared Work with alex"."""
    row = after if isinstance(after, dict) else (before or {})
    if not isinstance(row, dict):
        row = {}
    scope_id = row.get("scope_id") or ev.subject_id
    if ev.field == "private" and ev.type in ("list.updated", "section.updated"):
        kind = ev.type.split(".")[0]
        name = names.scopes.get(ev.subject_id or "", f"a {kind}")
        return f"made the {kind} {name} {'private' if after else 'public'}"
    verb = VERBS.get(ev.type)
    if verb is None:
        verb = ev.type.replace(".", " ").replace("_", " ")
        if ev.field:
            verb = f"{verb} ({_field(ev.field)})"
    else:
        verb = verb.format(
            field=_field(ev.field or "something"),
            scope=names.scopes.get(scope_id or "", "a list"),
            who=names.accounts.get(row.get("account_id") or "", "someone"),
            subject=names.accounts.get(ev.subject_id or "", "an account"),
            after=after if isinstance(after, str) else "",
        ).strip()
    if item:
        return f"{verb} “{item['title']}”"
    return verb


def external_effects_of(session: Session, event_ids: Collection[str]) -> dict[str, list[str]]:
    """Outbound channels (`webhook`, `email`, `push`) already queued or sent for each event id.

    Never exposes URLs, endpoints or addresses, and returns nothing for guest viewers so
    workspace automations and notifications remain private."""
    ids = [eid for eid in event_ids if eid]
    if not ids or guests.viewer_is_guest(session):
        return {}
    found: dict[str, set[str]] = {}
    with access.unrestricted(session):
        for eid in session.scalars(
            select(WebhookOutbox.event_id)
            .where(
                WebhookOutbox.event_id.in_(ids),
                WebhookOutbox.state.in_(("pending", "sent", "uncertain")),
            )
            .distinct()
        ):
            if eid:
                found.setdefault(eid, set()).add("webhook")
        for eid in session.scalars(
            select(EmailDelivery.event_id)
            .where(EmailDelivery.event_id.in_(ids), EmailDelivery.state == "sent")
            .distinct()
        ):
            if eid:
                found.setdefault(eid, set()).add("email")
        for eid in session.scalars(
            select(PushDelivery.event_id)
            .where(PushDelivery.event_id.in_(ids), PushDelivery.state == "sent")
            .distinct()
        ):
            if eid:
                found.setdefault(eid, set()).add("push")
    order = ("webhook", "email", "push")
    return {eid: [k for k in order if k in kinds] for eid, kinds in found.items()}


def _work_runs_of(
    session: Session, events: list[Event], actors: dict[str, dict[str, Any]]
) -> dict[str, tuple[str, str]]:
    """Map event.id -> (run_key, run_label) for agent events without a `session_ref` that fall
    inside an `item.work_started` .. `item.work_finished` attempt window."""
    candidates = [
        ev
        for ev in events
        if not ev.session_ref
        and ev.item_id
        and actors.get(ev.actor_id, {}).get("kind") == AccountKind.agent
        and actors.get(ev.actor_id, {}).get("handle") != "slate"
    ]
    if not candidates:
        return {}
    item_ids = {ev.item_id for ev in candidates if ev.item_id}
    max_id = max(ev.id for ev in candidates)
    markers = list(
        session.scalars(
            select(Event)
            .where(
                Event.item_id.in_(item_ids),
                Event.type.in_(("item.work_started", "item.work_finished")),
                Event.id <= max_id,
            )
            .order_by(Event.id.asc())
        )
    )
    windows: dict[tuple[str, str], list[tuple[str, str | None]]] = {}
    open_start: dict[tuple[str, str], str] = {}
    for m in markers:
        if not m.item_id:
            continue
        if m.type == "item.work_started":
            key = (m.item_id, m.actor_id)
            if key in open_start:
                windows.setdefault(key, []).append((open_start[key], m.id))
            open_start[key] = m.id
        else:
            after = m.after_json if isinstance(m.after_json, dict) else {}
            who = str(after.get("agent_id") or m.actor_id)
            key = (m.item_id, who)
            start_id = open_start.pop(key, None)
            if start_id is not None:
                windows.setdefault(key, []).append((start_id, m.id))
    for key, start_id in open_start.items():
        windows.setdefault(key, []).append((start_id, None))
    out: dict[str, tuple[str, str]] = {}
    for ev in candidates:
        for start_id, end_id in reversed(windows.get((ev.item_id or "", ev.actor_id), ())):
            if ev.id >= start_id and (end_id is None or ev.id <= end_id):
                out[ev.id] = (f"work:{start_id}", f"Run {start_id[-6:]}")
                break
    return out


def _rows(session: Session, events: list[Event]) -> list[dict[str, Any]]:
    actor_ids = {e.actor_id for e in events}
    actors = {
        a.id: {"id": a.id, "handle": a.handle, "display_name": a.display_name, "kind": a.kind}
        for a in session.scalars(select(Account).where(Account.id.in_(actor_ids)))
    }
    item_ids = {e.item_id for e in events if e.item_id}
    items = {
        i.id: {"id": i.id, "title": i.title, "list_id": i.list_id}
        for i in session.scalars(select(Item).where(Item.id.in_(item_ids)))
    }
    scopes = dict(session.execute(select(List.id, List.name)).all())
    scopes.update(dict(session.execute(select(Section.id, Section.name)).all()))
    for i in items.values():
        i["list_name"] = scopes.get(i["list_id"])
    accounts_q = select(Account)
    if guests.viewer_is_guest(session):
        accounts_q = accounts_q.where(Account.id.not_in(guests.workspace_agents()))
    names = _Names(accounts={a.id: a.handle for a in session.scalars(accounts_q)}, scopes=scopes)
    effects_by_id = external_effects_of(session, [e.id for e in events])
    work_runs = _work_runs_of(session, events, actors)
    out = []
    for ev in events:
        item = items.get(ev.item_id) if ev.item_id else None
        before, after = event_snapshots(session, ev)
        run_key: str | None = None
        run_label: str | None = None
        if ev.session_ref and not ev.session_ref.startswith("revert:"):
            run_key = f"session:{ev.actor_id}:{ev.session_ref}"
            run_label = ev.session_ref
        elif ev.id in work_runs:
            run_key, run_label = work_runs[ev.id]
        effects = list(effects_by_id.get(ev.id, ()))
        if (
            ev.type == "account.digest"
            and "email" not in effects
            and not guests.viewer_is_guest(session)
        ):
            effects.append("email")
        if effects:
            reversibility = "external_irreversible"
        elif revert.is_reversible_event(ev):
            reversibility = "reversible"
        else:
            reversibility = "not_reversible"
        out.append(
            {
                "id": ev.id,
                "at": ev.at,
                "type": ev.type,
                "field": ev.field,
                "before": before,
                "after": after,
                "source": jsonable(ev.source),
                "session_ref": ev.session_ref,
                "run_key": run_key,
                "run_label": run_label,
                "reversibility": reversibility,
                "external_effects": effects,
                "actor": actors.get(ev.actor_id)
                or {"id": ev.actor_id, "handle": None, "display_name": None, "kind": None},
                "item_id": ev.item_id,
                "subject_id": ev.subject_id,
                "item": item,
                "summary": _describe(ev, item, names, before=before, after=after),
            }
        )
    return out


def page(
    session: Session, f: AuditFilter, *, before: str | None = None, limit: int = 100
) -> dict[str, Any]:
    """One page, newest first. Pass `next_before` back as `before` for the next (older) page."""
    limit = max(1, min(limit, MAX_PAGE))
    q = _query(session, f)
    if before:
        q = q.where(Event.id < before)
    events, more = page_within(session, q, Event.id, EVENT_SIZE, limit, newest=True)
    return {
        "entries": _rows(session, events),
        "next_before": events[-1].id if more else None,
        "has_more": more,
    }


def facets(session: Session) -> dict[str, Any]:
    """What the filter menus offer: event types seen and the accounts that acted."""
    # From each type straight to the next one in the index: DISTINCT would read every event.
    seen = select(func.min(Event.type).label("type")).cte("seen", recursive=True)
    following = select(func.min(Event.type)).where(Event.type > seen.c.type).scalar_subquery()
    seen = seen.union_all(select(following).where(seen.c.type.is_not(None)))
    types = list(session.scalars(select(seen.c.type).where(seen.c.type.is_not(None))))
    actors = [
        {"id": a.id, "handle": a.handle, "display_name": a.display_name, "kind": a.kind}
        for a in session.scalars(
            select(Account)
            .where(exists().where(Event.actor_id == Account.id))
            .order_by(Account.handle)
        )
    ]
    sections = [
        {"id": s.id, "name": s.name}
        for s in session.scalars(select(Section).order_by(Section.position, Section.name))
    ]
    return {"types": types, "actors": actors, "sections": sections}


CSV_COLUMNS = (
    "id",
    "at",
    "actor",
    "actor_kind",
    "source",
    "type",
    "field",
    "item_id",
    "item_title",
    "list",
    "subject_id",
    "before",
    "after",
    "session_ref",
)


def export_csv(session: Session, f: AuditFilter) -> str:
    """The filtered log as CSV, newest first, up to `EXPORT_MAX` rows or `EXPORT_CHARS`."""
    agent_rules.check_read(session, "export")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    before: str | None = None
    sent = 0
    while sent < EXPORT_MAX and buf.tell() < EXPORT_CHARS:
        chunk = page(session, f, before=before, limit=MAX_PAGE)
        for r in chunk["entries"]:
            item = r["item"] or {}
            writer.writerow(
                csv_cell(c)  # a title like =HYPERLINK(...) stays text in a spreadsheet
                for c in [
                    r["id"],
                    jsonable(r["at"]),
                    r["actor"]["handle"] or r["actor"]["id"],
                    jsonable(r["actor"]["kind"]) or "",
                    r["source"],
                    r["type"],
                    r["field"] or "",
                    r["item_id"] or "",
                    item.get("title", ""),
                    item.get("list_name") or "",
                    r["subject_id"] or "",
                    "" if r["before"] is None else json.dumps(r["before"], ensure_ascii=False),
                    "" if r["after"] is None else json.dumps(r["after"], ensure_ascii=False),
                    r["session_ref"] or "",
                ]
            )
            sent += 1
        if not chunk["has_more"]:
            break
        before = chunk["next_before"]
    return buf.getvalue()
