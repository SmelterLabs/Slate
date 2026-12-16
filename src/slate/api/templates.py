"""Reusable task and list templates."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from slate.api.auth import DbSession, ReadAuth, WriteAuth
from slate.service import templates

router = APIRouter(tags=["templates"])

TemplateKindLiteral = Literal["task", "list"]


class TemplateOut(BaseModel):
    id: str
    name: str
    kind: TemplateKindLiteral
    description: str | None = None
    owner_id: str | None = None
    section_id: str | None = None
    shared: bool
    data: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class TemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    kind: TemplateKindLiteral
    description: str | None = Field(default=None, max_length=1000)
    section_id: str | None = Field(
        default=None, description="Optional project section scope; null = workspace template"
    )
    shared: StrictBool = Field(
        default=True, description="Visible to everyone in scope (true) or only the owner (false)"
    )
    data: dict[str, Any]


class SaveAsTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    section_id: str | None = None
    shared: StrictBool = True
    include_items: StrictBool = Field(
        default=True, description="For list templates: copy open top-level tasks into the template"
    )


class TemplatePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    shared: StrictBool | None = None
    data: dict[str, Any] | None = None


class TemplateApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: str | None = Field(default=None, description="Target list id (task templates)")
    section_id: str | None = Field(default=None, description="Target section id (list templates)")
    title: str | None = Field(
        default=None, min_length=1, max_length=500, description="Optional title override (task)"
    )
    name: str | None = Field(
        default=None, min_length=1, max_length=120, description="Optional list name override (list)"
    )
    status_id: str | None = None
    due_at: str | None = None
    assignees: list[str] | None = None
    include_subtasks: StrictBool = True
    include_items: StrictBool = True


class TemplateApplyOut(BaseModel):
    kind: TemplateKindLiteral
    item_id: str | None = None
    subtask_ids: list[str] = Field(default_factory=list)
    list_id: str | None = None
    item_ids: list[str] = Field(default_factory=list)


@router.get("/templates", response_model=list[TemplateOut])
def list_templates(
    _: ReadAuth,
    session: DbSession,
    kind: TemplateKindLiteral | None = None,
    section_id: str | None = None,
) -> list[dict[str, Any]]:
    """List reusable task and list templates visible to the caller."""
    return [
        templates.template_view(session, t)
        for t in templates.list_templates(session, kind=kind, section_id=section_id)
    ]


@router.get("/templates/{template_id}", response_model=TemplateOut)
def get_template(template_id: str, _: ReadAuth, session: DbSession) -> dict[str, Any]:
    """Read one template."""
    return templates.template_view(session, templates.get_template(session, template_id))


@router.post("/templates", status_code=status.HTTP_201_CREATED, response_model=TemplateOut)
def create_template(body: TemplateIn, auth: WriteAuth, session: DbSession) -> dict[str, Any]:
    """Create a reusable task or list template from an explicit definition."""
    tpl = templates.create_template(
        session,
        auth.actor,
        name=body.name,
        kind=body.kind,
        data=body.data,
        description=body.description,
        section_id=body.section_id,
        shared=body.shared,
    )
    return templates.template_view(session, tpl)


@router.post(
    "/templates/from-item/{item_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateOut,
)
def save_item_as_template(
    item_id: str, body: SaveAsTemplateIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Save an existing task (its fields, tags, checklists and subtasks) as a reusable template."""
    tpl = templates.save_item_as_template(
        session,
        auth.actor,
        item_id=item_id,
        name=body.name,
        description=body.description,
        section_id=body.section_id,
        shared=body.shared,
    )
    return templates.template_view(session, tpl)


@router.post(
    "/templates/from-list/{list_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateOut,
)
def save_list_as_template(
    list_id: str, body: SaveAsTemplateIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Save an existing task list (statuses, defaults and open items) as a reusable template."""
    tpl = templates.save_list_as_template(
        session,
        auth.actor,
        list_id=list_id,
        name=body.name,
        description=body.description,
        section_id=body.section_id,
        shared=body.shared,
        include_items=body.include_items,
    )
    return templates.template_view(session, tpl)


@router.patch("/templates/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: str, body: TemplatePatch, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Update a template (owner or admin)."""
    tpl = templates.update_template(
        session, auth.actor, template_id, **body.model_dump(exclude_unset=True)
    )
    return templates.template_view(session, tpl)


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(template_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Delete a template (owner or admin)."""
    templates.delete_template(session, auth.actor, template_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/templates/{template_id}/apply",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateApplyOut,
)
def apply_template(
    template_id: str, body: TemplateApplyIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Create a new task (into `list_id`) or a new list (into `section_id`) from a template."""
    return templates.apply_template(
        session,
        auth.actor,
        template_id,
        list_id=body.list_id,
        section_id=body.section_id,
        title=body.title,
        name=body.name,
        status_id=body.status_id,
        due_at=body.due_at,
        assignees=body.assignees,
        include_subtasks=body.include_subtasks,
        include_items=body.include_items,
    )
