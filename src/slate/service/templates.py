"""Saveable task and list templates.

A user can save an existing task (title, description, priority, tags, checklists) or list
(name, description, statuses, and optional starter tasks) as a reusable template, then create
new tasks or lists from it. Guests see only templates they own and cannot create shared
workspace templates.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate.models import Item, ItemTag, Role, Tag, Template
from slate.service import access, accounts, checklists, items, lists
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Invalid, NotFound

VALID_KINDS = ("task", "list")
MAX_TEMPLATE_TASKS = 100
MAX_TEMPLATE_CHARS = 1_000_000  # everything one template holds
MAX_TEMPLATES = 200  # one account's own


def _is_guest(session: Session) -> bool:
    caller = access.caller(session)
    return caller is not None and caller.role == Role.guest


def _confined(session: Session) -> bool:
    """A token limited to some lists. A template is a copy of tasks from lists it may not reach."""
    caller = access.caller(session)
    return (
        caller is not None and caller.role != Role.guest and caller.limited and not caller.general
    )


def _refuse_save(session: Session, shared: bool) -> None:
    if _confined(session):
        raise Forbidden("a token limited to some lists cannot use templates")
    if shared and _is_guest(session):
        raise Forbidden("guests cannot create shared workspace templates")


def _can_see(session: Session, tpl: Template) -> bool:
    caller = access.caller(session)
    if caller is None:
        return True
    if _confined(session):
        return False
    if tpl.owner_id == caller.account_id:
        return True
    return bool(tpl.shared and caller.role != Role.guest)


def template_view(session: Session, tpl: Template) -> dict[str, Any]:
    return access.scrub(
        session,
        {
            "id": tpl.id,
            "name": tpl.name,
            "kind": tpl.kind,
            "description": tpl.description,
            "payload": tpl.payload_json,
            "owner_id": tpl.owner_id,
            "shared": bool(tpl.shared),
            "created_at": tpl.created_at,
            "updated_at": tpl.updated_at,
        },
    )


def list_templates(session: Session, *, kind: str | None = None) -> list[dict[str, Any]]:
    """Templates visible to the caller (own templates plus workspace-shared for non-guests)."""
    if kind is not None and kind not in VALID_KINDS:
        raise Invalid("kind must be 'task' or 'list'")
    if _confined(session):
        return []
    q = select(Template)
    if kind is not None:
        q = q.where(Template.kind == kind)
    caller = access.caller(session)
    if caller is not None:
        if caller.role == Role.guest:
            q = q.where(Template.owner_id == caller.account_id)
        else:
            q = q.where(or_(Template.owner_id == caller.account_id, Template.shared.is_(True)))
    rows = list(session.scalars(q.order_by(Template.created_at.desc(), Template.id.desc())))
    return [template_view(session, r) for r in rows]


def get_template(session: Session, template_id: str) -> Template:
    tpl = session.get(Template, template_id)
    if tpl is None or not _can_see(session, tpl):
        raise NotFound(f"template {template_id} not found")
    return tpl


def _snapshot_task(session: Session, item: Item) -> dict[str, Any]:
    tag_names = list(
        session.scalars(
            select(Tag.name)
            .join(ItemTag, ItemTag.tag_id == Tag.id)
            .where(ItemTag.item_id == item.id)
            .order_by(Tag.name)
        )
    )
    cls = [
        {"name": cl["name"], "items": [e["title"] for e in cl["items"]]}
        for cl in checklists.checklists_of(session, item.id)
    ]
    return {
        "title": item.title,
        "body_md": item.body_md,
        "priority": item.priority.value if item.priority else None,
        "tags": tag_names,
        "checklists": cls,
    }


def _save(session: Session, actor: Actor, tpl: Template) -> Template:
    own = select(func.count()).select_from(Template).where(Template.owner_id == actor.account_id)
    if session.scalar(own) >= MAX_TEMPLATES:
        raise Invalid(f"you have {MAX_TEMPLATES} templates, the most one account keeps")
    if len(json.dumps(tpl.payload_json, ensure_ascii=False)) > MAX_TEMPLATE_CHARS:
        raise Invalid(
            f"this is too much text for one template (at most {MAX_TEMPLATE_CHARS:,} characters)"
        )
    with apply_change(session, actor) as cx:
        return cx.create(tpl, "template.created", after=_summary(tpl))


def _summary(tpl: Template) -> dict[str, Any]:
    """What history records of a template: which one, never the copy of the tasks it holds."""
    return {"name": tpl.name, "kind": tpl.kind, "owner_id": tpl.owner_id, "shared": tpl.shared}


def _clean_name(value: str | None, fallback: str) -> str:
    cleaned = (value if value is not None else fallback).strip()
    if not cleaned:
        raise Invalid("template name is required")
    if len(cleaned) > 100:
        raise Invalid("template name must be at most 100 characters")
    return cleaned


def save_task_template(
    session: Session,
    actor: Actor,
    *,
    item_id: str,
    name: str | None = None,
    description: str | None = None,
    shared: bool = False,
) -> Template:
    """Save an existing visible task as a reusable task template."""
    _refuse_save(session, shared)
    item = items.get_item(session, item_id)
    tpl_name = _clean_name(name, item.title)
    desc = (description or "").strip()[:500] or None
    payload = _snapshot_task(session, item)
    return _save(
        session,
        actor,
        Template(
            name=tpl_name,
            kind="task",
            description=desc,
            payload_json=payload,
            owner_id=actor.account_id,
            shared=bool(shared),
        ),
    )


def save_list_template(
    session: Session,
    actor: Actor,
    *,
    list_id: str,
    name: str | None = None,
    description: str | None = None,
    shared: bool = False,
    include_tasks: bool = True,
) -> Template:
    """Save an existing visible list (statuses and optional active tasks) as a list template."""
    _refuse_save(session, shared)
    lst = lists.get_list(session, list_id)
    tpl_name = _clean_name(name, lst.name)
    desc = (description or "").strip()[:500] or None
    statuses = [
        {"name": st.name, "kind": st.kind.value, "color": st.color}
        for st in lists.statuses_of(session, lst.id)
    ]
    tasks: list[dict[str, Any]] = []
    if include_tasks:
        rows = list(
            session.scalars(
                select(Item)
                .where(
                    Item.list_id == lst.id,
                    Item.parent_id.is_(None),
                    Item.archived_at.is_(None),
                )
                .order_by(Item.position, Item.created_at)
                .limit(MAX_TEMPLATE_TASKS)
            )
        )
        tasks = [_snapshot_task(session, row) for row in rows]
    payload = {
        "name": lst.name,
        "statuses": statuses,
        "tasks": tasks,
    }
    return _save(
        session,
        actor,
        Template(
            name=tpl_name,
            kind="list",
            description=desc,
            payload_json=payload,
            owner_id=actor.account_id,
            shared=bool(shared),
        ),
    )


def _materialize_task(
    session: Session,
    actor: Actor,
    *,
    list_id: str,
    spec: dict[str, Any],
    title_override: str | None = None,
    status: str | None = None,
    due_at: str | None = None,
) -> Item:
    title = (title_override or spec.get("title") or "").strip()
    if not title:
        raise Invalid("template task is missing a title")
    item = items.create_item(
        session,
        actor,
        list_id=list_id,
        title=title,
        body_md=spec.get("body_md"),
        priority=spec.get("priority"),
        status=status,
        due_at=due_at,
        tags=list(spec.get("tags") or []) or None,
    )
    for cl in spec.get("checklists") or []:
        cl_name = str(cl.get("name") or "Checklist").strip() or "Checklist"
        cl_items = [str(x).strip() for x in (cl.get("items") or []) if str(x).strip()]
        checklists.create_checklist(session, actor, item.id, name=cl_name, items=cl_items)
    return item


def apply_template(
    session: Session,
    actor: Actor,
    template_id: str,
    *,
    list_id: str | None = None,
    section_id: str | None = None,
    name: str | None = None,
    status: str | None = None,
    due_at: str | None = None,
) -> dict[str, Any]:
    """Create a new task (for kind='task') or list (for kind='list') from a visible template."""
    tpl = get_template(session, template_id)
    payload = tpl.payload_json or {}
    if tpl.kind == "task":
        if not list_id:
            raise Invalid("list_id is required when applying a task template")
        access.require_list_level(session, list_id, access.EDIT, "create a task from a template")
        with apply_change(session, actor):
            item = _materialize_task(
                session,
                actor,
                list_id=list_id,
                spec=payload,
                title_override=name,
                status=status,
                due_at=due_at,
            )
        return {"kind": "task", "item_id": item.id, "list_id": item.list_id, "item_ids": [item.id]}
    if tpl.kind == "list":
        if not section_id:
            raise Invalid("section_id is required when applying a list template")
        caller = access.caller(session)
        if caller is not None and caller.section_level(section_id) < access.EDIT:
            raise Forbidden("edit access on the target section is required")
        list_name = (name or payload.get("name") or tpl.name).strip()
        statuses = payload.get("statuses") or None
        created_ids: list[str] = []
        with apply_change(session, actor):
            lst = lists.create_list(
                session,
                actor,
                section_id=section_id,
                name=list_name,
                statuses=statuses,
            )
            for spec in (payload.get("tasks") or [])[:MAX_TEMPLATE_TASKS]:
                created = _materialize_task(session, actor, list_id=lst.id, spec=spec)
                created_ids.append(created.id)
        return {"kind": "list", "list_id": lst.id, "item_ids": created_ids}
    raise Invalid(f"unsupported template kind '{tpl.kind}'")


def delete_template(
    session: Session, actor: Actor, template_id: str, *, by: accounts.Principal
) -> None:
    """Delete a template (owner or admin)."""
    tpl = get_template(session, template_id)
    if tpl.owner_id != by.account.id and not by.is_admin:
        raise Forbidden("only the template owner or an admin can delete this template")
    with apply_change(session, actor) as cx:
        cx.record("template.deleted", subject_id=tpl.id, before=_summary(tpl), covers=[tpl])
        session.delete(tpl)
