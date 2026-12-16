"""Reusable task and list templates (`templates` table).

A template captures either a task structure (title, description, priority, tags, checklists,
subtasks) or a list structure (name, note, default tags, reference flag, statuses, items with
checklists). Templates obey workspace and project-section access boundaries (Rule 12) and record
`template.created`, `template.updated`, and `template.deleted` events through `apply_change()`
(Rule 3).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.models import (
    Item,
    ItemTag,
    Priority,
    StatusKind,
    Tag,
    Template,
    TemplateKind,
    utcnow,
)
from slate.service import access, checklists, items, lists, sections
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Invalid, NotFound

MAX_DATA_BYTES = 131_072
MAX_TEMPLATE_ITEMS = 100
MAX_TEMPLATE_CHECKLISTS = 20
MAX_TEMPLATE_SUBTASKS = 50


def _clean_name(value: str | None) -> str:
    name = (value or "").strip()
    if not name:
        raise Invalid("template name is required")
    if len(name) > 200:
        raise Invalid("template name is limited to 200 characters")
    return name


def _clean_priority(value: Any) -> str | None:
    if value is None or value == "":
        return None
    try:
        return Priority(str(value)).value
    except ValueError:
        raise Invalid(f"unknown priority '{value}'") from None


def _clean_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise Invalid("tags must be a list of strings")
    seen: list[str] = []
    for tag in raw:
        name = tag.strip()
        if name and name not in seen:
            seen.append(name)
    return seen[:50]


def _clean_checklists(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Invalid("checklists must be a list")
    out: list[dict[str, Any]] = []
    for entry in raw[:MAX_TEMPLATE_CHECKLISTS]:
        if not isinstance(entry, dict):
            raise Invalid("each checklist must be an object with name and items")
        name = str(entry.get("name") or "Checklist").strip()[:200] or "Checklist"
        raw_items = entry.get("items") or []
        if not isinstance(raw_items, list) or not all(isinstance(t, str) for t in raw_items):
            raise Invalid("checklist items must be a list of strings")
        entries = [t.strip()[:500] for t in raw_items if t.strip()]
        out.append({"name": name, "items": entries})
    return out


def _validate_data(kind: TemplateKind, data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise Invalid("template data must be a JSON object")
    if len(json.dumps(data)) > MAX_DATA_BYTES:
        raise Invalid(f"template data is limited to {MAX_DATA_BYTES} bytes")
    if kind == TemplateKind.task:
        title = str(data.get("title") or "").strip()
        if not title:
            raise Invalid("task template data requires a non-empty title")
        raw_subtasks = data.get("subtasks") or []
        if not isinstance(raw_subtasks, list):
            raise Invalid("subtasks must be a list")
        subtasks = []
        for sub in raw_subtasks[:MAX_TEMPLATE_SUBTASKS]:
            if not isinstance(sub, dict) or not str(sub.get("title") or "").strip():
                raise Invalid("each template subtask requires a non-empty title")
            subtasks.append(
                {
                    "title": str(sub["title"]).strip()[:500],
                    "body_md": sub.get("body_md") or sub.get("description_md") or None,
                    "priority": _clean_priority(sub.get("priority")),
                    "tags": _clean_tags(sub.get("tags")),
                }
            )
        return {
            "title": title[:500],
            "body_md": data.get("body_md") or data.get("description_md") or None,
            "priority": _clean_priority(data.get("priority")),
            "tags": _clean_tags(data.get("tags")),
            "checklists": _clean_checklists(data.get("checklists")),
            "subtasks": subtasks,
        }

    # list template
    name = str(data.get("name") or "").strip()
    if not name:
        raise Invalid("list template data requires a non-empty name")
    raw_statuses = data.get("statuses")
    cleaned_statuses: list[dict[str, Any]] = []
    if raw_statuses is not None:
        if not isinstance(raw_statuses, list) or not raw_statuses:
            raise Invalid("statuses must be a non-empty list")
        for st in raw_statuses:
            if not isinstance(st, dict) or not str(st.get("name") or "").strip():
                raise Invalid("each status requires a name")
            st_kind = StatusKind(str(st.get("kind") or "open")).value
            cleaned_statuses.append(
                {
                    "name": str(st["name"]).strip()[:60],
                    "kind": st_kind,
                    "color": st.get("color") or None,
                }
            )
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list):
        raise Invalid("items must be a list")
    cleaned_items: list[dict[str, Any]] = []
    for it in raw_items[:MAX_TEMPLATE_ITEMS]:
        if not isinstance(it, dict) or not str(it.get("title") or "").strip():
            raise Invalid("each template item requires a non-empty title")
        cleaned_items.append(
            {
                "title": str(it["title"]).strip()[:500],
                "body_md": it.get("body_md") or it.get("description_md") or None,
                "priority": _clean_priority(it.get("priority")),
                "status_name": str(it["status_name"]).strip() if it.get("status_name") else None,
                "tags": _clean_tags(it.get("tags")),
                "checklists": _clean_checklists(it.get("checklists")),
            }
        )
    return {
        "name": name[:120],
        "note_md": data.get("note_md") or None,
        "default_tags": _clean_tags(data.get("default_tags")),
        "reference": bool(data.get("reference", False)),
        "statuses": cleaned_statuses or None,
        "items": cleaned_items,
    }


def _require_section_edit(session: Session, section_id: str, action: str) -> None:
    cur = access.current(session)
    if cur is not None and cur.section_level(section_id) < access.EDIT:
        raise Forbidden(f"you need edit access to {action}")


def _check_template_scope(session: Session, *, section_id: str | None, shared: bool) -> str | None:
    if section_id is not None:
        sections.get_section(session, section_id)
        _require_section_edit(session, section_id, "create templates in this section")
        return section_id
    cur = access.current(session)
    if cur is not None and shared and not cur.general:
        raise Forbidden("guests and limited tokens cannot create workspace-wide shared templates")
    return None


def _item_tag_names(session: Session, item_id: str) -> list[str]:
    return list(
        session.scalars(
            select(Tag.name)
            .join(ItemTag, ItemTag.tag_id == Tag.id)
            .where(ItemTag.item_id == item_id)
            .order_by(Tag.name)
        )
    )


def _item_checklists_snapshot(session: Session, item_id: str) -> list[dict[str, Any]]:
    return [
        {"name": cl["name"], "items": [e["title"] for e in cl["items"]]}
        for cl in checklists.checklists_of(session, item_id)
    ]


# --- Reads ---------------------------------------------------------------------------------


def list_templates(
    session: Session, *, kind: str | None = None, section_id: str | None = None
) -> list[Template]:
    q = select(Template).order_by(Template.name, Template.created_at)
    if kind is not None:
        try:
            q = q.where(Template.kind == TemplateKind(kind))
        except ValueError:
            raise Invalid("kind must be 'task' or 'list'") from None
    if section_id is not None:
        q = q.where(Template.section_id == section_id)
    return list(session.scalars(q))


def get_template(session: Session, template_id: str) -> Template:
    tpl = session.get(Template, template_id)
    if tpl is None:
        raise NotFound(f"template {template_id} not found")
    return tpl


def template_view(session: Session, tpl: Template) -> dict[str, Any]:
    return access.scrub(
        session,
        {
            "id": tpl.id,
            "name": tpl.name,
            "kind": tpl.kind.value if hasattr(tpl.kind, "value") else str(tpl.kind),
            "description": tpl.description,
            "owner_id": tpl.owner_id,
            "section_id": tpl.section_id,
            "shared": tpl.shared,
            "data": tpl.data_json,
            "created_at": tpl.created_at,
            "updated_at": tpl.updated_at,
        },
    )


# --- Writes --------------------------------------------------------------------------------


def create_template(
    session: Session,
    actor: Actor,
    *,
    name: str,
    kind: str,
    data: dict[str, Any],
    description: str | None = None,
    section_id: str | None = None,
    shared: bool = True,
) -> Template:
    try:
        tpl_kind = TemplateKind(kind)
    except ValueError:
        raise Invalid("kind must be 'task' or 'list'") from None
    cleaned_name = _clean_name(name)
    cleaned_data = _validate_data(tpl_kind, data)
    checked_section = _check_template_scope(session, section_id=section_id, shared=shared)
    desc = (description or "").strip() or None
    if desc and len(desc) > 1000:
        raise Invalid("description is limited to 1000 characters")
    with apply_change(session, actor) as cx:
        return cx.create(
            Template(
                name=cleaned_name,
                kind=tpl_kind,
                description=desc,
                owner_id=actor.account_id,
                section_id=checked_section,
                shared=shared,
                data_json=cleaned_data,
            ),
            "template.created",
        )


def save_item_as_template(
    session: Session,
    actor: Actor,
    *,
    item_id: str,
    name: str | None = None,
    description: str | None = None,
    section_id: str | None = None,
    shared: bool = True,
) -> Template:
    """Capture an existing task (and its checklists and direct subtasks) as a reusable template."""
    item = items.get_item(session, item_id)
    lst = lists.get_list(session, item.list_id)
    cur = access.current(session)
    if section_id is None and cur is not None and not cur.general:
        # Guests and limited tokens scope templates to the item's project section.
        section_id = lst.section_id
    subtasks = list(
        session.scalars(
            select(Item)
            .where(Item.parent_id == item.id, Item.archived_at.is_(None))
            .order_by(Item.position, Item.created_at)
        )
    )
    data = {
        "title": item.title,
        "body_md": item.body_md,
        "priority": item.priority.value if item.priority else None,
        "tags": _item_tag_names(session, item.id),
        "checklists": _item_checklists_snapshot(session, item.id),
        "subtasks": [
            {
                "title": sub.title,
                "body_md": sub.body_md,
                "priority": sub.priority.value if sub.priority else None,
                "tags": _item_tag_names(session, sub.id),
            }
            for sub in subtasks[:MAX_TEMPLATE_SUBTASKS]
        ],
    }
    return create_template(
        session,
        actor,
        name=name or item.title,
        kind=TemplateKind.task.value,
        data=data,
        description=description,
        section_id=section_id,
        shared=shared,
    )


def save_list_as_template(
    session: Session,
    actor: Actor,
    *,
    list_id: str,
    name: str | None = None,
    description: str | None = None,
    section_id: str | None = None,
    shared: bool = True,
    include_items: bool = True,
) -> Template:
    """Capture an existing task list (statuses, defaults, and open items) as a template."""
    lst = lists.require_tasks(lists.get_list(session, list_id))
    cur = access.current(session)
    if section_id is None and cur is not None and not cur.general:
        section_id = lst.section_id
    statuses = lists.statuses_of(session, lst.id)
    status_by_id = {st.id: st.name for st in statuses}
    template_items: list[dict[str, Any]] = []
    if include_items:
        rows = list(
            session.scalars(
                select(Item)
                .where(
                    Item.list_id == lst.id,
                    Item.parent_id.is_(None),
                    Item.archived_at.is_(None),
                )
                .order_by(Item.position, Item.created_at)
            )
        )
        for row in rows[:MAX_TEMPLATE_ITEMS]:
            template_items.append(
                {
                    "title": row.title,
                    "body_md": row.body_md,
                    "priority": row.priority.value if row.priority else None,
                    "status_name": status_by_id.get(row.status_id) if row.status_id else None,
                    "tags": _item_tag_names(session, row.id),
                    "checklists": _item_checklists_snapshot(session, row.id),
                }
            )
    data = {
        "name": lst.name,
        "note_md": lst.note_md,
        "default_tags": list(lst.default_tags or []),
        "reference": bool(lst.reference),
        "statuses": [
            {"name": st.name, "kind": st.kind.value, "color": st.color} for st in statuses
        ],
        "items": template_items,
    }
    return create_template(
        session,
        actor,
        name=name or lst.name,
        kind=TemplateKind.list.value,
        data=data,
        description=description,
        section_id=section_id,
        shared=shared,
    )


def _require_owner_or_admin(session: Session, actor: Actor, tpl: Template) -> None:
    caller = access.caller(session)
    if tpl.owner_id == actor.account_id:
        return
    if caller is not None and caller.is_admin:
        return
    if caller is None:
        return
    raise Forbidden("only the template owner or an admin can change this template")


def update_template(
    session: Session,
    actor: Actor,
    template_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    shared: bool | None = None,
    data: dict[str, Any] | None = None,
) -> Template:
    tpl = get_template(session, template_id)
    _require_owner_or_admin(session, actor, tpl)
    new_name = _clean_name(name) if name is not None else None
    new_data = _validate_data(tpl.kind, data) if data is not None else None
    if shared is True and tpl.section_id is None:
        cur = access.current(session)
        if cur is not None and not cur.general:
            raise Forbidden("guests and limited tokens cannot share workspace templates")
    with apply_change(session, actor) as cx:
        changed = False
        if new_name is not None:
            changed |= cx.set(tpl, "name", new_name, "template.updated")
        if description is not None:
            desc = description.strip() or None
            if desc and len(desc) > 1000:
                raise Invalid("description is limited to 1000 characters")
            changed |= cx.set(tpl, "description", desc, "template.updated")
        if shared is not None:
            changed |= cx.set(tpl, "shared", shared, "template.updated")
        if new_data is not None:
            changed |= cx.set(tpl, "data_json", new_data, "template.updated")
        if changed:
            cx.set(tpl, "updated_at", utcnow(), "template.updated")
    return tpl


def delete_template(session: Session, actor: Actor, template_id: str) -> None:
    tpl = get_template(session, template_id)
    _require_owner_or_admin(session, actor, tpl)
    with apply_change(session, actor) as cx:
        cx.delete(tpl, "template.deleted")


def apply_template(
    session: Session,
    actor: Actor,
    template_id: str,
    *,
    list_id: str | None = None,
    section_id: str | None = None,
    title: str | None = None,
    name: str | None = None,
    status_id: str | None = None,
    due_at: str | None = None,
    assignees: list[str] | None = None,
    include_subtasks: bool = True,
    include_items: bool = True,
) -> dict[str, Any]:
    """Instantiate a task template into a list, or a list template into a section."""
    tpl = get_template(session, template_id)
    data = tpl.data_json or {}
    if tpl.kind == TemplateKind.task:
        if not list_id:
            raise Invalid("list_id is required when applying a task template")
        access.require_list_level(
            session, list_id, access.EDIT, "create tasks from a template in this list"
        )
        with apply_change(session, actor):
            item = items.create_item(
                session,
                actor,
                list_id=list_id,
                title=(title or data.get("title") or tpl.name).strip(),
                body_md=data.get("body_md") or data.get("description_md"),
                status=status_id,
                priority=data.get("priority"),
                due_at=due_at,
                assignees=assignees or (),
                tags=data.get("tags") or (),
            )
            for cl in data.get("checklists") or []:
                checklists.create_checklist(
                    session,
                    actor,
                    item.id,
                    name=cl.get("name") or "Checklist",
                    items=cl.get("items") or (),
                )
            subtask_ids: list[str] = []
            if include_subtasks:
                for sub in data.get("subtasks") or []:
                    created_sub = items.create_item(
                        session,
                        actor,
                        list_id=list_id,
                        parent_id=item.id,
                        title=sub["title"],
                        body_md=sub.get("body_md") or sub.get("description_md"),
                        priority=sub.get("priority"),
                        tags=sub.get("tags") or (),
                    )
                    subtask_ids.append(created_sub.id)
        return {"kind": "task", "item_id": item.id, "subtask_ids": subtask_ids}

    # list template
    if not section_id:
        raise Invalid("section_id is required when applying a list template")
    _require_section_edit(session, section_id, "create lists from a template in this section")
    list_name = (name or data.get("name") or tpl.name).strip()
    filing: dict[str, Any] = {}
    if data.get("note_md") is not None:
        filing["note_md"] = data["note_md"]
    if data.get("default_tags"):
        filing["default_tags"] = list(data["default_tags"])
    if data.get("reference"):
        filing["reference"] = True
    with apply_change(session, actor):
        lst = lists.create_list(
            session,
            actor,
            section_id=section_id,
            name=list_name,
            statuses=data.get("statuses"),
            filing=filing or None,
        )
        statuses = lists.statuses_of(session, lst.id)
        status_by_name = {st.name.lower(): st.id for st in statuses}
        created_ids: list[str] = []
        if include_items:
            for spec in data.get("items") or []:
                st_name = (spec.get("status_name") or "").lower()
                st_id = status_by_name.get(st_name) if st_name else None
                created = items.create_item(
                    session,
                    actor,
                    list_id=lst.id,
                    title=spec["title"],
                    body_md=spec.get("body_md") or spec.get("description_md"),
                    status=st_id,
                    priority=spec.get("priority"),
                    tags=spec.get("tags") or (),
                )
                for cl in spec.get("checklists") or []:
                    checklists.create_checklist(
                        session,
                        actor,
                        created.id,
                        name=cl.get("name") or "Checklist",
                        items=cl.get("items") or (),
                    )
                created_ids.append(created.id)
    return {"kind": "list", "list_id": lst.id, "item_ids": created_ids}
