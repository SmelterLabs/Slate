"""Basic CSV import routes (preview and commit)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field

from slate.api.auth import DbSession, WriteAuth
from slate.service import importer

router = APIRouter(tags=["import"])


class CsvImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv: str = Field(
        min_length=1,
        max_length=importer.MAX_CSV_BYTES,
        description="UTF-8 CSV text with a header row (title required; optional description, "
        "status, due_date, priority, tags, assignee)",
    )
    skip_invalid: bool = Field(
        default=False,
        description="When true, import valid rows and report invalid rows instead of rejecting all",
    )


class CsvRowErrorOut(BaseModel):
    row: int
    field: str
    message: str


class CsvPreviewOut(BaseModel):
    list_id: str
    total_rows: int
    valid_rows: int
    errors: list[CsvRowErrorOut] = Field(default_factory=list)
    sample: list[dict[str, Any]] = Field(default_factory=list)


class CsvImportOut(BaseModel):
    list_id: str
    total_rows: int
    created: int
    skipped: int
    item_ids: list[str] = Field(default_factory=list)
    errors: list[CsvRowErrorOut] = Field(default_factory=list)


@router.post("/lists/{list_id}/import/csv/preview", response_model=CsvPreviewOut)
def preview_csv_import(
    list_id: str, body: CsvImportIn, _: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Validate and preview a CSV task import into `list_id` without creating any tasks."""
    return importer.preview_csv(session, list_id=list_id, csv_text=body.csv)


@router.post(
    "/lists/{list_id}/import/csv",
    status_code=status.HTTP_201_CREATED,
    response_model=CsvImportOut,
)
def import_csv_tasks(
    list_id: str, body: CsvImportIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Import tasks from CSV into an authorized target list (bounded by size and row count)."""
    return importer.import_csv(
        session,
        auth.actor,
        list_id=list_id,
        csv_text=body.csv,
        skip_invalid=body.skip_invalid,
    )
