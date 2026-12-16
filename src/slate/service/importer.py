"""Basic CSV task import with preview, validation, and bounded file/row limits.

Supported columns (case-insensitive, spaces or underscores):
- `title` (required; aliases: `name`, `task`, `summary`)
- `description` (optional; aliases: `description_md`, `body`, `notes`, `details`)
- `status` (optional; matched case-insensitively against the target list's statuses)
- `due_date` (optional; aliases: `due`, `due_at`, `deadline`, `due date`)
- `priority` (optional; `urgent`, `high`, `normal`, `low`)
- `tags` (optional; comma- or semicolon-separated tag names)
- `assignee` (optional; aliases: `assignees`; comma- or semicolon-separated handles or ids)
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from slate.dates import parse_when
from slate.models import Priority, Role
from slate.service import access, guests, items, lists
from slate.service.core import Actor, apply_change
from slate.service.errors import Invalid, NotFound

MAX_CSV_BYTES = 1_000_000  # 1 MB
MAX_CSV_ROWS = 500
PREVIEW_LIMIT = 50
MAX_REPORTED_ERRORS = 100

_HEADER_ALIASES: dict[str, str] = {
    "title": "title",
    "name": "title",
    "task": "title",
    "summary": "title",
    "description": "description",
    "description_md": "description",
    "body": "description",
    "notes": "description",
    "details": "description",
    "status": "status",
    "column": "status",
    "due_date": "due_date",
    "due": "due_date",
    "due_at": "due_date",
    "deadline": "due_date",
    "priority": "priority",
    "tags": "tags",
    "tag": "tags",
    "labels": "tags",
    "assignee": "assignee",
    "assignees": "assignee",
    "owner": "assignee",
}

_SPLIT_RE = re.compile(r"[,;]")


@dataclass
class _ParsedRow:
    row_number: int
    title: str | None
    description_md: str | None
    status_id: str | None
    status_name: str | None
    due_at_raw: str | None
    priority: str | None
    tags: list[str]
    assignees: list[str]
    errors: list[dict[str, Any]]

    @property
    def valid(self) -> bool:
        return not self.errors

    def to_preview(self) -> dict[str, Any]:
        return {
            "row": self.row_number,
            "valid": self.valid,
            "title": self.title,
            "description": self.description_md,
            "status": self.status_name,
            "due_date": self.due_at_raw,
            "priority": self.priority,
            "tags": self.tags,
            "assignees": self.assignees,
            "errors": [e["message"] for e in self.errors],
        }


def _norm_header(raw: str) -> str:
    return re.sub(r"[\s\-]+", "_", raw.strip().lstrip("\ufeff").lower())


def _split_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in _SPLIT_RE.split(raw):
        val = part.strip()
        if val and val not in out:
            out.append(val)
    return out


def _parse_and_validate(
    session: Session, list_id: str, csv_text: str
) -> tuple[list[str], list[_ParsedRow], list[dict[str, Any]]]:
    if not isinstance(csv_text, str):
        raise Invalid("csv must be a UTF-8 string")
    raw_bytes = csv_text.encode("utf-8")
    if len(raw_bytes) > MAX_CSV_BYTES:
        raise Invalid(f"CSV input exceeds the {MAX_CSV_BYTES}-byte limit")
    cleaned = csv_text.lstrip("\ufeff")
    if not cleaned.strip():
        raise Invalid("CSV input is empty")

    lst = lists.require_tasks(lists.get_list(session, list_id))
    access.require_list_level(session, lst.id, access.EDIT, "import tasks into this list")
    statuses = lists.statuses_of(session, lst.id)
    status_by_name = {st.name.strip().lower(): st for st in statuses}

    cur = access.current(session)
    is_guest = cur is not None and cur.role == Role.guest
    hidden_agents = guests.workspace_agent_ids(session) if is_guest else frozenset()

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise Invalid("CSV input has no header row")

    col_map: dict[str, str] = {}
    detected: list[str] = []
    for raw_col in reader.fieldnames:
        if raw_col is None:
            continue
        canonical = _HEADER_ALIASES.get(_norm_header(raw_col))
        if canonical and canonical not in col_map.values():
            col_map[raw_col] = canonical
            detected.append(canonical)
    if "title" not in detected:
        raise Invalid("CSV header must include a 'title' column")

    parsed_rows: list[_ParsedRow] = []
    all_errors: list[dict[str, Any]] = []

    for row_number, raw_row in enumerate(reader, start=2):
        # Skip completely blank lines.
        if not any((v or "").strip() for v in raw_row.values() if isinstance(v, str)):
            continue
        if len(parsed_rows) >= MAX_CSV_ROWS:
            raise Invalid(f"CSV import is limited to {MAX_CSV_ROWS} rows per request")

        mapped: dict[str, str] = {}
        for raw_col, canonical in col_map.items():
            val = raw_row.get(raw_col)
            mapped[canonical] = val.strip() if isinstance(val, str) else ""

        row_errors: list[dict[str, Any]] = []

        def add_err(
            field: str,
            message: str,
            _row: int = row_number,
            _errs: list[dict[str, Any]] = row_errors,
        ) -> None:
            err = {"row": _row, "field": field, "message": message}
            _errs.append(err)
            if len(all_errors) < MAX_REPORTED_ERRORS:
                all_errors.append(err)

        title = mapped.get("title", "")
        if not title:
            add_err("title", "title is required")
        elif len(title) > 500:
            add_err("title", "title is limited to 500 characters")

        description_md = mapped.get("description") or None

        status_id: str | None = None
        status_name: str | None = None
        raw_status = mapped.get("status", "")
        if raw_status:
            st = status_by_name.get(raw_status.lower())
            if st is None:
                add_err("status", f"unknown status '{raw_status}' for this list")
            else:
                status_id = st.id
                status_name = st.name

        due_raw = mapped.get("due_date") or None
        if due_raw:
            try:
                parse_when(due_raw)
            except Invalid as exc:
                add_err("due_date", str(exc))

        priority_val: str | None = None
        raw_priority = mapped.get("priority", "")
        if raw_priority:
            try:
                priority_val = Priority(raw_priority.lower()).value
            except ValueError:
                add_err(
                    "priority",
                    f"unknown priority '{raw_priority}' (use urgent, high, normal, or low)",
                )

        tags = _split_list(mapped.get("tags"))

        assignees: list[str] = []
        for handle in _split_list(mapped.get("assignee")):
            try:
                acct = items.resolve_account(session, handle)
            except (NotFound, Invalid):
                add_err("assignee", f"unknown account '{handle}'")
                continue
            if is_guest and acct.id in hidden_agents:
                add_err("assignee", f"unknown account '{handle}'")
                continue
            if acct.handle not in assignees:
                assignees.append(acct.handle)

        parsed_rows.append(
            _ParsedRow(
                row_number=row_number,
                title=title or None,
                description_md=description_md,
                status_id=status_id,
                status_name=status_name,
                due_at_raw=due_raw,
                priority=priority_val,
                tags=tags,
                assignees=assignees,
                errors=row_errors,
            )
        )

    return detected, parsed_rows, all_errors


def preview_csv(session: Session, list_id: str, csv_text: str) -> dict[str, Any]:
    """Parse and validate a CSV against the target list without writing any tasks."""
    detected, rows, errors = _parse_and_validate(session, list_id, csv_text)
    valid_count = sum(1 for r in rows if r.valid)
    return {
        "total_rows": len(rows),
        "valid_rows": valid_count,
        "error_count": len(errors),
        "columns_detected": detected,
        "rows": [r.to_preview() for r in rows[:PREVIEW_LIMIT]],
        "errors": errors,
    }


def import_csv(
    session: Session,
    actor: Actor,
    list_id: str,
    csv_text: str,
    *,
    skip_invalid: bool = False,
) -> dict[str, Any]:
    """Import validated CSV rows into `list_id` atomically as ordinary tasks."""
    _, rows, errors = _parse_and_validate(session, list_id, csv_text)
    if errors and not skip_invalid:
        first = errors[0]
        raise Invalid(
            f"CSV has {len(errors)} validation error(s) "
            f"(first at row {first['row']} {first['field']}: {first['message']}); "
            "fix the CSV or set skip_invalid=true"
        )
    created_ids: list[str] = []
    skipped = 0
    with apply_change(session, actor):
        for row in rows:
            if not row.valid:
                skipped += 1
                continue
            assert row.title is not None
            item = items.create_item(
                session,
                actor,
                list_id=list_id,
                title=row.title,
                body_md=row.description_md,
                status=row.status_id,
                priority=row.priority,
                due_at=row.due_at_raw,
                assignees=row.assignees,
                tags=row.tags,
            )
            created_ids.append(item.id)
    return {
        "created_count": len(created_ids),
        "skipped_count": skipped,
        "item_ids": created_ids,
        "errors": errors,
    }
