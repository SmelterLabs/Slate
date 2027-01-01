"""/lists and their statuses."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import APIRouter, Response, status
from sqlalchemy.orm import Session

from slate.api.auth import DbSession, ReadAuth, WriteAuth
from slate.api.schemas import (
    CustomFieldIn,
    CustomFieldOrderIn,
    CustomFieldOut,
    CustomFieldPatch,
    ListIn,
    ListOut,
    ListPatch,
    StatusesPut,
    StatusOut,
)
from slate.models import List
from slate.service import custom_fields, guests, items, lists, permissions, tags
from slate.service.core import apply_change
from slate.service.errors import Invalid, NotFound

router = APIRouter(tags=["lists"])


def _filing_fields(session: Session, auth: WriteAuth, changes: dict) -> dict:
    fields = {name: changes.pop(name) for name in lists.FILING_FIELDS if name in changes}
    if fields.get("default_assignee_id") is not None:
        error = "the default assignee must be an enabled work account you can assign"
        try:
            account = items.resolve_account(session, fields["default_assignee_id"])
        except Invalid:
            raise Invalid(error) from None
        if not lists.valid_default_assignee(account) or not guests.may_reach(
            session, auth.actor.account_id, account
        ):
            raise Invalid(error)
        fields["default_assignee_id"] = account.id
    if "default_tags" in fields:
        fields["default_tags"] = list(
            dict.fromkeys(tags.normalize(tag) for tag in (fields["default_tags"] or []))
        )
    return fields


def list_out(session: Session, lst: List) -> ListOut:
    return lists_out(session, [lst])[0]


def lists_out(session: Session, found: Sequence[List]) -> list[ListOut]:
    list_ids = [lst.id for lst in found]
    statuses = lists.statuses_by_list(session, list_ids)
    fields_by_list = custom_fields.fields_by_list(session, list_ids)
    hidden = guests.workspace_agent_ids(session) if guests.viewer_is_guest(session) else ()
    out = []
    for lst in found:
        fields = {
            name: getattr(lst, name)
            for name in ListOut.model_fields
            if name not in ("statuses", "custom_fields")
        }
        if fields["default_assignee_id"] in hidden:
            fields["default_assignee_id"] = None
        columns = [StatusOut.model_validate(s) for s in statuses[lst.id]]
        defs = [
            CustomFieldOut.model_validate(custom_fields.field_view(f))
            for f in fields_by_list[lst.id]
        ]
        out.append(ListOut(**fields, statuses=columns, custom_fields=defs))
    return out


@router.get("/lists", response_model=list[ListOut])
def list_lists(
    _: ReadAuth,
    session: DbSession,
    section_id: str | None = None,
    include_archived: bool = False,
) -> list[ListOut]:
    found = lists.list_lists(session, section_id=section_id, include_archived=include_archived)
    return lists_out(session, found)


@router.get("/lists/{list_id}", response_model=ListOut)
def get_list(list_id: str, _: ReadAuth, session: DbSession) -> ListOut:
    return list_out(session, lists.get_list(session, list_id))


@router.post("/lists", status_code=status.HTTP_201_CREATED, response_model=ListOut)
def create_list(body: ListIn, auth: WriteAuth, session: DbSession) -> ListOut:
    """Create a list in a section. Without `statuses` it gets To do -> In progress -> Done."""
    filing = _filing_fields(session, auth, body.model_dump(exclude_unset=True))
    lst = lists.create_list(
        session,
        auth.actor,
        section_id=body.section_id,
        name=body.name,
        position=body.position,
        statuses=[s.model_dump() for s in body.statuses] if body.statuses is not None else None,
        kind=body.kind,
        filing=filing,
    )
    return list_out(session, lst)


@router.patch("/lists/{list_id}", response_model=ListOut)
def update_list(list_id: str, body: ListPatch, auth: WriteAuth, session: DbSession) -> ListOut:
    """Rename, reorder, move to another section, set filing defaults, change the note or
    reference flag, set the default status, archive (`archived: true`) / restore, or make it
    private (owner/admin; `private: true`). Setting `private: true` removes default access for
    workspace members and workspace agents who do not hold a direct share on this list (an
    assigned agent without a share will no longer be offered its cards); pass `keep_account_ids`
    to share with selected accounts and turn `private` on in one change."""
    changes = body.model_dump(exclude_unset=True)
    filing = _filing_fields(session, auth, changes)
    private = changes.pop("private", None)
    keep_account_ids = changes.pop("keep_account_ids", None)
    if keep_account_ids is not None and not private:
        raise Invalid("keep_account_ids only applies when turning private on")
    with apply_change(session, auth.actor):
        if private is not None:
            permissions.set_private(
                session,
                auth.actor,
                by=auth.principal,
                scope_kind="list",
                scope_id=list_id,
                private=private,
                keep_account_ids=keep_account_ids,
            )
        lst = (
            lists.update_list(session, auth.actor, list_id, filing=filing, **changes)
            if changes or filing
            else (lists.get_list(session, list_id))
        )
    return list_out(session, lst)


@router.put("/lists/{list_id}/statuses", response_model=ListOut)
def set_statuses(list_id: str, body: StatusesPut, auth: WriteAuth, session: DbSession) -> ListOut:
    """Replace the list's statuses, in order, in one change.

    An existing status is kept when its `id` is given, else when its name matches; the rest are
    removed and their items move to `fallback` (required if any item would be stranded).
    """
    lists.set_statuses(
        session,
        auth.actor,
        list_id,
        [s.model_dump() for s in body.statuses],
        fallback=body.fallback,
    )
    return list_out(session, lists.get_list(session, list_id))


def _field_out(row: object) -> CustomFieldOut:
    return CustomFieldOut.model_validate(custom_fields.field_view(row))  # type: ignore[arg-type]


@router.get("/lists/{list_id}/custom-fields", response_model=list[CustomFieldOut])
def list_custom_fields(list_id: str, _: ReadAuth, session: DbSession) -> list[CustomFieldOut]:
    """The list's custom field definitions, in display order."""
    return [_field_out(f) for f in custom_fields.list_fields(session, list_id)]


@router.post(
    "/lists/{list_id}/custom-fields",
    status_code=status.HTTP_201_CREATED,
    response_model=CustomFieldOut,
)
def create_custom_field(
    list_id: str, body: CustomFieldIn, auth: WriteAuth, session: DbSession
) -> CustomFieldOut:
    """Add a list-scoped custom field (`text`, `dropdown`, `number`, or `checkbox`)."""
    row = custom_fields.create_field(
        session,
        auth.actor,
        list_id,
        name=body.name,
        field_type=body.field_type,
        options=body.options,
        position=body.position,
    )
    return _field_out(row)


@router.put("/lists/{list_id}/custom-fields/order", response_model=list[CustomFieldOut])
def reorder_custom_fields(
    list_id: str, body: CustomFieldOrderIn, auth: WriteAuth, session: DbSession
) -> list[CustomFieldOut]:
    """Reorder every custom field of the list."""
    rows = custom_fields.reorder_fields(session, auth.actor, list_id, body.field_ids)
    return [_field_out(f) for f in rows]


@router.patch("/lists/{list_id}/custom-fields/{field_id}", response_model=CustomFieldOut)
def update_custom_field(
    list_id: str,
    field_id: str,
    body: CustomFieldPatch,
    auth: WriteAuth,
    session: DbSession,
) -> CustomFieldOut:
    """Rename, reposition, or replace dropdown choices for a list custom field."""
    existing = custom_fields.get_field(session, field_id)
    if existing.list_id != list_id:
        raise NotFound(f"custom field {field_id} not found")
    sent = body.model_dump(exclude_unset=True)
    if "name" in sent and sent["name"] is None:
        raise Invalid("field name is required")
    if "position" in sent and sent["position"] is None:
        raise Invalid("position cannot be null")
    kwargs: dict = {}
    if "name" in sent:
        kwargs["name"] = sent["name"]
    if "options" in sent:
        kwargs["options"] = sent["options"]
    if "position" in sent:
        kwargs["position"] = sent["position"]
    row = custom_fields.update_field(session, auth.actor, field_id, **kwargs)
    return _field_out(row)


@router.delete("/lists/{list_id}/custom-fields/{field_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_custom_field(
    list_id: str, field_id: str, auth: WriteAuth, session: DbSession
) -> Response:
    """Delete a list custom field and its stored item values."""
    existing = custom_fields.get_field(session, field_id)
    if existing.list_id != list_id:
        raise NotFound(f"custom field {field_id} not found")
    custom_fields.delete_field(session, auth.actor, field_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
