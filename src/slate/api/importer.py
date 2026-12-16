"""Basic CSV task import with preview and validation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from slate.api.auth import DbSession, WriteAuth
from slate.service import importer

router = APIRouter(tags=["import"])


class CsvImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv: str = Field(
        min_length=1,
        max_length=importer.MAX_CSV_BYTES,
        description="UTF-8 CSV text with a header row (title required; optional description, "
        "status, due_date, priority, tags, assignee). Limited to 1 MB and 500 rows.",
    )
    skip_invalid: StrictBool = Field(
        default=False,
        description="When true, import valid rows and skip invalid rows; when false, fail "
        "atomically on any validation error.",
    )


class CsvErrorOut(BaseModel):
    row: int
    field: str
    message: str


class CsvPreviewRowOut(BaseModel):
    row: int
    valid: bool
    title: str | None = None
    description: str | None = None
    status: str | None = None
    due_date: str | None = None
    priority: str | None = None
    tags: list[str] = Field(default_factory=list)
    assignees: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class CsvPreviewOut(BaseModel):
    total_rows: int
    valid_rows: int
    error_count: int
    columns_detected: list[str]
    rows: list[CsvPreviewRowOut]
    errors: list[CsvErrorOut]


class CsvImportOut(BaseModel):
    created_count: int
    skipped_count: int
    item_ids: list[str]
    errors: list[CsvErrorOut]


@router.post("/lists/{list_id}/import/csv/preview", response_model=CsvPreviewOut)
def preview_csv_import(
    list_id: str, body: CsvImportIn, _: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Validate a CSV against the target list and return up to 50 preview rows without writing."""
    return importer.preview_csv(session, list_id, body.csv)


@router.post(
    "/lists/{list_id}/import/csv",
    status_code=status.HTTP_201_CREATED,
    response_model=CsvImportOut,
)
def run_csv_import(
    list_id: str, body: CsvImportIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Import tasks from a CSV into `list_id` (requires edit access on the list)."""
    return importer.import_csv(
        session, auth.actor, list_id, body.csv, skip_invalid=body.skip_invalid
    )
