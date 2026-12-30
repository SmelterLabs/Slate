"""Lightweight list-scoped custom fields (Short text, Dropdown, Number, Checkbox) and their
per-item values.

Custom fields belong to one task list (`list_custom_fields`) and carry no cross-list schema.
Item values (`item_custom_field_values`) are validated strictly against their field's type and
options; null clears a value by removing the row. Moving an item to another list cleans up any
stored values whose fields do not belong to the destination list.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.db import one_of
from slate.ids import new_id
from slate.models import CustomFieldType, Item, ItemCustomFieldValue, ListCustomField, utcnow
from slate.service import access
from slate.service import items as items_svc
from slate.service import lists as lists_svc
from slate.service.core import Actor, Change, apply_change, one_change
from slate.service.errors import Conflict, Invalid, NotFound

MAX_FIELDS_PER_LIST = 50
FIELD_NAME_MAX = 100
MAX_OPTIONS = 100
OPTION_MAX = 100
TEXT_VALUE_MAX = 2000


class _Unset:
    pass


_UNSET = _Unset()


def _clean_name(value: Any) -> str:
    if not isinstance(value, str):
        raise Invalid("field name must be a string")
    name = value.strip()
    if not name:
        raise Invalid("field name is required")
    if len(name) > FIELD_NAME_MAX:
        raise Invalid(f"field name must be at most {FIELD_NAME_MAX} characters")
    return name


def _clean_type(value: Any) -> CustomFieldType:
    if isinstance(value, CustomFieldType):
        return value
    if not isinstance(value, str):
        raise Invalid(f"field_type must be one of {[t.value for t in CustomFieldType]}")
    try:
        return CustomFieldType(value.strip())
    except ValueError:
        raise Invalid(f"field_type must be one of {[t.value for t in CustomFieldType]}") from None


def _clean_options(field_type: CustomFieldType, options: Any) -> list[str] | None:
    if field_type != CustomFieldType.dropdown:
        if options is not None and options != []:
            raise Invalid("only dropdown custom fields can define options")
        return None
    if not isinstance(options, Sequence) or isinstance(options, str | bytes):
        raise Invalid("dropdown custom fields require a list of options")
    if not options:
        raise Invalid("dropdown custom fields require at least one option")
    if len(options) > MAX_OPTIONS:
        raise Invalid(f"a dropdown custom field can have at most {MAX_OPTIONS} options")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in options:
        if not isinstance(raw, str):
            raise Invalid("each dropdown option must be a string")
        opt = raw.strip()
        if not opt:
            raise Invalid("dropdown options cannot be empty")
        if len(opt) > OPTION_MAX:
            raise Invalid(f"dropdown option must be at most {OPTION_MAX} characters")
        key = opt.lower()
        if key in seen:
            raise Invalid(f"dropdown option '{opt}' appears twice")
        seen.add(key)
        cleaned.append(opt)
    return cleaned


def _validate_value(field: ListCustomField, value: Any) -> Any:
    if value is None:
        return None
    ftype = CustomFieldType(field.field_type)
    if ftype == CustomFieldType.text:
        if not isinstance(value, str):
            raise Invalid(f"'{field.name}' expects a text string or null")
        if len(value) > TEXT_VALUE_MAX:
            raise Invalid(f"'{field.name}' must be at most {TEXT_VALUE_MAX} characters")
        return value
    if ftype == CustomFieldType.dropdown:
        allowed = field.options_json or []
        if not isinstance(value, str) or value not in allowed:
            raise Invalid(f"'{field.name}' must be one of {', '.join(allowed)} or null")
        return value
    if ftype == CustomFieldType.number:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise Invalid(f"'{field.name}' expects a number or null")
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            raise Invalid(f"'{field.name}' must be a finite number")
        return value
    if ftype == CustomFieldType.checkbox:
        if not isinstance(value, bool):
            raise Invalid(f"'{field.name}' expects a boolean (true/false) or null")
        return value
    raise Invalid(f"unsupported custom field type '{ftype}'")


def _same_value(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


# --- Reads ---------------------------------------------------------------------------------


def field_view(field: ListCustomField) -> dict[str, Any]:
    return {
        "id": field.id,
        "list_id": field.list_id,
        "name": field.name,
        "field_type": CustomFieldType(field.field_type).value,
        "options": list(field.options_json) if field.options_json is not None else None,
        "position": field.position,
        "created_at": field.created_at,
        "updated_at": field.updated_at,
    }


def get_field(session: Session, field_id: str) -> ListCustomField:
    row = session.scalar(select(ListCustomField).where(ListCustomField.id == field_id))
    if row is None:
        raise NotFound(f"custom field {field_id} not found")
    return row


def fields_by_list(session: Session, list_ids: Iterable[str]) -> dict[str, list[ListCustomField]]:
    """Each list's custom field definitions, in display order."""
    found: dict[str, list[ListCustomField]] = {list_id: [] for list_id in list_ids}
    if not found:
        return found
    for row in session.scalars(
        select(ListCustomField)
        .where(ListCustomField.list_id.in_(one_of(found)))
        .order_by(ListCustomField.position, ListCustomField.created_at, ListCustomField.id)
    ):
        found[row.list_id].append(row)
    return found


def list_fields(session: Session, list_id: str) -> list[ListCustomField]:
    lists_svc.get_list(session, list_id)
    return fields_by_list(session, [list_id])[list_id]


def values_for_items(session: Session, item_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Batched custom field values (`{item_id: {field_id: value}}`), scoped strictly to each
    item's own list so values can never leak across lists."""
    found: dict[str, dict[str, Any]] = {item_id: {} for item_id in item_ids}
    if not found:
        return found
    rows = session.execute(
        select(
            ItemCustomFieldValue.item_id,
            ItemCustomFieldValue.field_id,
            ItemCustomFieldValue.value_json,
        )
        .join(Item, Item.id == ItemCustomFieldValue.item_id)
        .join(ListCustomField, ListCustomField.id == ItemCustomFieldValue.field_id)
        .where(
            ItemCustomFieldValue.item_id.in_(one_of(found)),
            ListCustomField.list_id == Item.list_id,
        )
        .order_by(ListCustomField.position, ListCustomField.created_at, ListCustomField.id)
    ).all()
    for item_id, field_id, value in rows:
        found[item_id][field_id] = value
    return access.scrub(session, found)


def item_values(session: Session, item_id: str) -> dict[str, Any]:
    item = items_svc.get_item(session, item_id)
    return values_for_items(session, [item.id])[item.id]


# --- Writes --------------------------------------------------------------------------------


@one_change
def create_field(
    session: Session,
    actor: Actor,
    list_id: str,
    *,
    name: str,
    field_type: str | CustomFieldType,
    options: Sequence[str] | None = None,
    position: int | None = None,
) -> ListCustomField:
    """Create a custom field on a task list."""
    lst = lists_svc.require_tasks(lists_svc.get_list(session, list_id))
    clean_name = _clean_name(name)
    kind = _clean_type(field_type)
    clean_opts = _clean_options(kind, options)
    existing = list_fields(session, lst.id)
    if len(existing) >= MAX_FIELDS_PER_LIST:
        raise Invalid(f"a list can have at most {MAX_FIELDS_PER_LIST} custom fields")
    if any(f.name.lower() == clean_name.lower() for f in existing):
        raise Conflict(f"list already has a custom field named '{clean_name}'")
    pos = (
        (max((f.position for f in existing), default=-1) + 1) if position is None else int(position)
    )
    now = utcnow()
    with apply_change(session, actor) as cx:
        row = ListCustomField(
            id=new_id(),
            list_id=lst.id,
            name=clean_name,
            field_type=kind,
            options_json=clean_opts,
            position=pos,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        cx.record(
            "list.custom_field_created",
            subject_id=lst.id,
            field="custom_fields",
            after=field_view(row),
            covers=[row],
        )
    return row


@one_change
def update_field(
    session: Session,
    actor: Actor,
    field_id: str,
    *,
    name: str | None = None,
    options: Sequence[str] | None | _Unset = _UNSET,
    position: int | None = None,
) -> ListCustomField:
    """Rename, reposition, or update dropdown options of a list custom field. Removing a
    dropdown option clears stored values on items that selected it."""
    row = get_field(session, field_id)
    before = field_view(row)
    new_name = row.name
    if name is not None:
        new_name = _clean_name(name)
        siblings = list_fields(session, row.list_id)
        if any(f.id != row.id and f.name.lower() == new_name.lower() for f in siblings):
            raise Conflict(f"list already has a custom field named '{new_name}'")
    new_opts = row.options_json
    if not isinstance(options, _Unset):
        new_opts = _clean_options(CustomFieldType(row.field_type), options)
    new_pos = row.position if position is None else int(position)
    if new_name == row.name and new_opts == row.options_json and new_pos == row.position:
        return row
    stale_values: list[ItemCustomFieldValue] = []
    if (
        not isinstance(options, _Unset)
        and CustomFieldType(row.field_type) == CustomFieldType.dropdown
    ):
        allowed = set(new_opts or ())
        stale_values = [
            v
            for v in session.scalars(
                select(ItemCustomFieldValue).where(ItemCustomFieldValue.field_id == row.id)
            )
            if v.value_json not in allowed
        ]
    with apply_change(session, actor) as cx:
        row.name = new_name
        row.options_json = new_opts
        row.position = new_pos
        row.updated_at = utcnow()
        cx.record(
            "list.custom_field_updated",
            subject_id=row.list_id,
            field="custom_fields",
            before=before,
            after=field_view(row),
            covers=[row],
        )
        for val in stale_values:
            old_val = val.value_json
            session.delete(val)
            cx.record(
                "item.custom_field_updated",
                item_id=val.item_id,
                subject_id=val.item_id,
                field=row.id,
                before=old_val,
                after=None,
                covers=[val],
            )
    return row


@one_change
def reorder_fields(
    session: Session, actor: Actor, list_id: str, field_ids: Sequence[str]
) -> list[ListCustomField]:
    """Reorder all custom fields of `list_id` to match `field_ids`."""
    lst = lists_svc.require_tasks(lists_svc.get_list(session, list_id))
    current = list_fields(session, lst.id)
    wanted = list(field_ids)
    if len(set(wanted)) != len(wanted) or set(wanted) != {f.id for f in current}:
        raise Invalid("field_ids must name every custom field of this list exactly once")
    before = [f.id for f in current]
    if before == wanted and all(f.position == idx for idx, f in enumerate(current)):
        return current
    by_id = {f.id: f for f in current}
    ordered = [by_id[fid] for fid in wanted]
    now = utcnow()
    with apply_change(session, actor) as cx:
        for pos, row in enumerate(ordered):
            if row.position != pos:
                row.position = pos
                row.updated_at = now
        cx.record(
            "list.custom_field_reordered",
            subject_id=lst.id,
            field="custom_fields",
            before=before,
            after=wanted,
            covers=ordered,
        )
    return ordered


@one_change
def delete_field(session: Session, actor: Actor, field_id: str) -> None:
    """Delete a list custom field and all stored item values for it."""
    row = get_field(session, field_id)
    before = field_view(row)
    existing_values = list(
        session.scalars(select(ItemCustomFieldValue).where(ItemCustomFieldValue.field_id == row.id))
    )
    with apply_change(session, actor) as cx:
        cx.record(
            "list.custom_field_deleted",
            subject_id=row.list_id,
            field="custom_fields",
            before=before,
            covers=[row, *existing_values],
        )
        for val in existing_values:
            session.delete(val)
        session.flush()
        session.delete(row)


@one_change
def set_item_values(
    session: Session, actor: Actor, item_id: str, values: Mapping[str, Any]
) -> dict[str, Any]:
    """Set or clear (via `None`) one or more custom field values on `item_id`."""
    item = items_svc.get_item(session, item_id)
    if not values:
        return values_for_items(session, [item.id])[item.id]
    defs = {f.id: f for f in list_fields(session, item.list_id)}
    cleaned: dict[str, Any] = {}
    for field_id, raw_val in values.items():
        field = defs.get(field_id)
        if field is None:
            raise Invalid(f"custom field {field_id} does not belong to list {item.list_id}")
        cleaned[field_id] = _validate_value(field, raw_val)
    existing = {
        v.field_id: v
        for v in session.scalars(
            select(ItemCustomFieldValue).where(
                ItemCustomFieldValue.item_id == item.id,
                ItemCustomFieldValue.field_id.in_(list(cleaned)),
            )
        )
    }
    now = utcnow()
    with apply_change(session, actor) as cx:
        for field_id, new_val in cleaned.items():
            current = existing.get(field_id)
            old_val = current.value_json if current is not None else None
            if new_val is None:
                if current is None:
                    continue
                session.delete(current)
                cx.record(
                    "item.custom_field_updated",
                    item_id=item.id,
                    subject_id=item.id,
                    field=field_id,
                    before=old_val,
                    after=None,
                    covers=[current],
                )
            elif current is None:
                row = ItemCustomFieldValue(
                    item_id=item.id,
                    field_id=field_id,
                    value_json=new_val,
                    updated_at=now,
                )
                session.add(row)
                cx.record(
                    "item.custom_field_updated",
                    item_id=item.id,
                    subject_id=item.id,
                    field=field_id,
                    before=None,
                    after=new_val,
                    covers=[row],
                )
            elif not _same_value(old_val, new_val):
                current.value_json = new_val
                current.updated_at = now
                cx.record(
                    "item.custom_field_updated",
                    item_id=item.id,
                    subject_id=item.id,
                    field=field_id,
                    before=old_val,
                    after=new_val,
                    covers=[current],
                )
    return values_for_items(session, [item.id])[item.id]


def set_item_value(
    session: Session, actor: Actor, item_id: str, field_id: str, value: Any
) -> dict[str, Any]:
    """Set or clear (`None`) a single custom field value on `item_id`."""
    return set_item_values(session, actor, item_id, {field_id: value})


def cleanup_item_values(cx: Change, item: Item, target_list_id: str) -> None:
    """Remove stored custom field values on `item` whose field definitions do not belong to
    `target_list_id`. Runs inside the item-move change."""
    target_fields = select(ListCustomField.id).where(ListCustomField.list_id == target_list_id)
    stale = list(
        cx.session.scalars(
            select(ItemCustomFieldValue).where(
                ItemCustomFieldValue.item_id == item.id,
                ItemCustomFieldValue.field_id.not_in(target_fields),
            )
        )
    )
    for row in stale:
        before = row.value_json
        cx.session.delete(row)
        cx.record(
            "item.custom_field_updated",
            item_id=item.id,
            subject_id=item.id,
            field=row.field_id,
            before=before,
            after=None,
            covers=[row],
        )
