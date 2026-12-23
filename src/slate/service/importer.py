"""Basic CSV task import with preview, validation, and bounded file/row limits."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.dates import parse_when
from slate.models import Account, Priority
from slate.service import access, items, lists
from slate.service.core import Actor, apply_change
from slate.service.errors import Invalid

MAX_CSV_BYTES = 1_000_000  # 1 MiB
MAX_CSV_ROWS = 500
PREVIEW_LIMIT = 10
MAX_PER_CELL = 50  # tags or assignees named in one cell
MAX_ERRORS = 200  # reported; past that the file has one thing wrong with it, not two hundred

_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("title", "name", "task", "summary"),
    "description": ("description", "body", "body_md", "notes"),
    "status": ("status", "column", "state"),
    "due_date": ("due_date", "due", "due_at", "deadline"),
    "priority": ("priority",),
    "tags": ("tags", "labels"),
    "assignee": ("assignee", "assignees", "owner"),
}
_VALID_PRIORITIES = {p.value for p in Priority}


def _map_headers(fieldnames: list[str] | None) -> dict[str, str]:
    if not fieldnames:
        raise Invalid("CSV must include a header row with a 'title' column")
    norm = {h.strip().lower().lstrip("\ufeff"): h for h in fieldnames if h and h.strip()}
    mapped: dict[str, str] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            if alias in norm:
                mapped[canonical] = norm[alias]
                break
    if "title" not in mapped:
        raise Invalid("CSV header must include a 'title' column (or name/task/summary)")
    return mapped


def _records(reader: csv.DictReader) -> Iterator[dict[str, Any]]:
    try:
        yield from reader
    except csv.Error as exc:  # a cell longer than the reader takes, a stray NUL
        raise Invalid(f"the CSV cannot be read: {exc}") from None


def _parse_rows(
    session: Session, *, list_id: str, csv_text: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise Invalid("CSV content is empty")
    raw_bytes = csv_text.encode("utf-8")
    if len(raw_bytes) > MAX_CSV_BYTES:
        raise Invalid(f"CSV exceeds the {MAX_CSV_BYTES} byte limit")

    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    cols = _map_headers(list(reader.fieldnames) if reader.fieldnames else None)

    statuses = {st.name.lower(): st.name for st in lists.statuses_of(session, list_id)}
    # Only the accounts the caller reaches: the answer must not tell which other handles exist.
    reach = access.participant_ids(session)
    accts_by_handle = {
        a.handle.lower(): a.handle
        for a in session.scalars(select(Account).where(Account.disabled_at.is_(None)))
        if reach is None or a.id in reach
    }

    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    total = 0

    for idx, raw in enumerate(_records(reader), start=2):
        # Skip completely blank lines
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue
        total += 1
        if total > MAX_CSV_ROWS:
            raise Invalid(f"CSV exceeds the {MAX_CSV_ROWS} row limit")

        def cell(key: str, _raw: dict[str, Any] = raw) -> str:
            col = cols.get(key)
            if not col:
                return ""
            val = _raw.get(col)
            return val.strip() if isinstance(val, str) else ""

        row_errors: list[dict[str, Any]] = []
        title = cell("title")
        if not title:
            row_errors.append({"row": idx, "field": "title", "message": "title is required"})
        elif len(title) > 500:
            row_errors.append(
                {"row": idx, "field": "title", "message": "title must be at most 500 characters"}
            )

        desc = cell("description") or None

        raw_status = cell("status")
        status_name: str | None = None
        if raw_status:
            matched = statuses.get(raw_status.lower())
            if matched is None:
                row_errors.append(
                    {
                        "row": idx,
                        "field": "status",
                        "message": f"unknown status '{raw_status}' on this list",
                    }
                )
            else:
                status_name = matched

        raw_due = cell("due_date")
        due_str: str | None = None
        if raw_due:
            try:
                parse_when(raw_due)
                due_str = raw_due
            except Invalid as exc:
                row_errors.append({"row": idx, "field": "due_date", "message": str(exc)})

        raw_priority = cell("priority").lower()
        priority_val: str | None = None
        if raw_priority and raw_priority != "none":
            if raw_priority not in _VALID_PRIORITIES:
                row_errors.append(
                    {
                        "row": idx,
                        "field": "priority",
                        "message": f"invalid priority '{raw_priority}'",
                    }
                )
            else:
                priority_val = raw_priority

        names: dict[str, list[str]] = {}
        for key in ("tags", "assignee"):
            found = [p.strip() for p in cell(key).replace(";", ",").split(",") if p.strip()]
            if len(found) > MAX_PER_CELL:
                message = f"names {len(found)}; at most {MAX_PER_CELL} fit one task"
                row_errors.append({"row": idx, "field": key, "message": message})
                found = []
            names[key] = found
        tags = names["tags"]
        assignees: list[str] = []
        for part in names["assignee"]:
            resolved = accts_by_handle.get(part.lstrip("@").lower())
            if resolved is None:
                row_errors.append(
                    {"row": idx, "field": "assignee", "message": f"unknown assignee '{part}'"}
                )
            elif resolved not in assignees:
                assignees.append(resolved)

        if row_errors:
            errors.extend(row_errors[: MAX_ERRORS - len(errors)])
        else:
            parsed.append(
                {
                    "row": idx,
                    "title": title,
                    "description": desc,
                    "status": status_name,
                    "due_date": due_str,
                    "priority": priority_val,
                    "tags": tags,
                    "assignees": assignees,
                }
            )

    return parsed, errors, total


def preview_csv(session: Session, *, list_id: str, csv_text: str) -> dict[str, Any]:
    """Validate and preview a CSV import without creating any tasks."""
    lists.get_list(session, list_id)
    access.require_list_level(session, list_id, access.EDIT, "import tasks into this list")
    parsed, errors, total = _parse_rows(session, list_id=list_id, csv_text=csv_text)
    return {
        "list_id": list_id,
        "total_rows": total,
        "valid_rows": len(parsed),
        "errors": errors,
        "sample": parsed[:PREVIEW_LIMIT],
    }


def import_csv(
    session: Session,
    actor: Actor,
    *,
    list_id: str,
    csv_text: str,
    skip_invalid: bool = False,
) -> dict[str, Any]:
    """Import tasks from a CSV string into an authorized target list."""
    lists.get_list(session, list_id)
    access.require_list_level(session, list_id, access.EDIT, "import tasks into this list")
    parsed, errors, total = _parse_rows(session, list_id=list_id, csv_text=csv_text)
    if errors and not skip_invalid:
        first = errors[0]
        raise Invalid(
            f"CSV has {len(errors)} validation error(s); "
            f"row {first['row']} ({first['field']}): {first['message']}"
        )
    created_ids: list[str] = []
    with apply_change(session, actor):
        for row in parsed:
            item = items.create_item(
                session,
                actor,
                list_id=list_id,
                title=row["title"],
                body_md=row["description"],
                status=row["status"],
                due_at=row["due_date"],
                priority=row["priority"],
                tags=row["tags"] or None,
                assignees=row["assignees"] or None,
            )
            created_ids.append(item.id)
    return {
        "list_id": list_id,
        "total_rows": total,
        "created": len(created_ids),
        "skipped": total - len(created_ids),
        "item_ids": created_ids,
        "errors": errors,
    }
