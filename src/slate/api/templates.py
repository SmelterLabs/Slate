"""Saveable task and list template routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field

from slate.api.auth import DbSession, ReadAuth, WriteAuth
from slate.service import templates as templates_svc

router = APIRouter(tags=["templates"])


class TemplateOut(BaseModel):
    id: str
    name: str
    kind: Literal["task", "list"]
    description: str | None = None
    payload: dict[str, Any]
    owner_id: str
    shared: bool = False
    created_at: datetime
    updated_at: datetime


class SaveTaskTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    shared: bool = False


class SaveListTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    shared: bool = False
    include_tasks: bool = True


class ApplyTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: str | None = Field(default=None, min_length=12, max_length=12)
    section_id: str | None = Field(default=None, min_length=12, max_length=12)
    name: str | None = Field(default=None, min_length=1, max_length=500)
    status: str | None = Field(default=None, max_length=100)
    due_at: str | None = Field(default=None, max_length=64)


class ApplyTemplateOut(BaseModel):
    kind: Literal["task", "list"]
    list_id: str
    item_id: str | None = None
    item_ids: list[str] = Field(default_factory=list)


@router.get("/templates", response_model=list[TemplateOut])
def list_templates(
    _: ReadAuth, session: DbSession, kind: Literal["task", "list"] | None = None
) -> list[dict[str, Any]]:
    """List task and list templates visible to the caller."""
    return templates_svc.list_templates(session, kind=kind)


@router.get("/templates/{template_id}", response_model=TemplateOut)
def get_template(template_id: str, _: ReadAuth, session: DbSession) -> dict[str, Any]:
    """Read one visible template."""
    tpl = templates_svc.get_template(session, template_id)
    return templates_svc.template_view(session, tpl)


@router.post(
    "/templates/from-item/{item_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateOut,
)
def save_task_template(
    item_id: str, body: SaveTaskTemplateIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Save an existing visible task (title, body, priority, tags, checklists) as a template."""
    tpl = templates_svc.save_task_template(
        session,
        auth.actor,
        item_id=item_id,
        name=body.name,
        description=body.description,
        shared=body.shared,
    )
    return templates_svc.template_view(session, tpl)


@router.post(
    "/templates/from-list/{list_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateOut,
)
def save_list_template(
    list_id: str, body: SaveListTemplateIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Save an existing visible list (statuses and optional active tasks) as a template."""
    tpl = templates_svc.save_list_template(
        session,
        auth.actor,
        list_id=list_id,
        name=body.name,
        description=body.description,
        shared=body.shared,
        include_tasks=body.include_tasks,
    )
    return templates_svc.template_view(session, tpl)


@router.post(
    "/templates/{template_id}/apply",
    status_code=status.HTTP_201_CREATED,
    response_model=ApplyTemplateOut,
)
def apply_template(
    template_id: str, body: ApplyTemplateIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Create a new task (`list_id`) or list (`section_id`) from a visible template."""
    return templates_svc.apply_template(
        session,
        auth.actor,
        template_id,
        list_id=body.list_id,
        section_id=body.section_id,
        name=body.name,
        status=body.status,
        due_at=body.due_at,
    )


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(template_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Delete a template (owner or admin)."""
    templates_svc.delete_template(session, auth.actor, template_id, by=auth.principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
