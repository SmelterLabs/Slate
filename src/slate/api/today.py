"""/today: the caller's overdue, due-today and waiting-on-me items."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import select

from slate.api.auth import DbSession, ReadAuth
from slate.api.items import JSON, parse_fields
from slate.api.schemas import ItemOut, TodayOut
from slate.models import Item
from slate.service import item_cache, items, today

router = APIRouter(tags=["today"])
GROUPS = ("overdue", "today", "waiting", "asked")
_ITEM = TypeAdapter(ItemOut)
_ITEMS = TypeAdapter(list[ItemOut])
_TIME = TypeAdapter(datetime)


@router.get("/today", response_model=TodayOut)
def get_today(
    auth: ReadAuth,
    session: DbSession,
    fields: Annotated[
        str | None,
        Query(description="Comma-separated item fields to return (id always); default all"),
    ] = None,
    scope: Annotated[
        Literal["mine", "all"],
        Query(
            description="mine (default): tasks assigned to you, unassigned tasks you created, "
            "and tasks waiting on you; all: every visible workspace task due today or overdue"
        ),
    ] = "mine",
) -> Response:
    """Open items for the caller's Agenda: overdue, due by midnight in the caller's timezone (or
    workspace timezone when unset; date-only items keep their calendar day), waiting on
    the caller, and `asked` (an open Ask addressed to the caller, oldest first). Defaults to
    `scope=mine` (assigned to you, or unassigned and created by you, plus waiting/asked); pass
    `scope=all` for the whole visible workspace. The first three are sorted by priority, then
    due. `fields=id` is the cheap way to count them (the board's sidebar does that)."""
    wanted = parse_fields(fields)
    token = item_cache.cache.begin(session)
    view = today.today(session, auth.account.id, keys_only=True, scope=scope)
    ids = [[row.id for row in view[g]] for g in GROUPS]
    if wanted is None:  # whole items, from the item cache
        groups = [
            b"[" + b",".join(item_cache.render(session, g, items.views, _ITEM, token)) + b"]"
            for g in ids
        ]
    elif wanted == {"id"}:
        groups = [json.dumps([{"id": i} for i in g]).encode() for g in ids]
    else:
        groups = []
        for g in ids:
            found = {i.id: i for i in session.scalars(select(Item).where(Item.id.in_(g)))}
            rows = _ITEMS.validate_python(items.views(session, [found[i] for i in g]))
            groups.append(_ITEMS.dump_json(rows, include={"__all__": wanted}))
    body = b'{"now":%s,"day_ends_at":%s,"overdue":%s,"today":%s,"waiting":%s,"asked":%s}' % (
        _TIME.dump_json(view["now"]),
        _TIME.dump_json(view["day_ends_at"]),
        *groups,
    )
    return Response(body, media_type=JSON)


@router.get("/today/sweep", response_model=list[ItemOut])
def get_sweep(auth: ReadAuth, session: DbSession) -> list[dict]:
    """The caller's stale cards (open, assigned, not later, not parked, more than 14 days
    overdue), oldest due date first."""
    return items.views(session, today.sweep(session, auth.account.id))


class WaitingEntryOut(BaseModel):
    kind: Literal["question", "waiting"]
    item_id: str
    item_title: str
    list_id: str
    list_name: str
    comment_id: str | None = None
    text: str | None = Field(default=None, description="First words of the open question, if any")
    since: datetime


class WaitingPersonOut(BaseModel):
    person_id: str
    person_handle: str
    person_name: str
    entries: list[WaitingEntryOut]


@router.get("/today/waiting", response_model=list[WaitingPersonOut])
def get_waiting(auth: ReadAuth, session: DbSession) -> list[dict]:
    """Open person-to-person questions you asked and open cards waiting on other people,
    grouped by person, oldest first. Adds no notifications or badges."""
    return today.waiting_on_others(session, auth.account.id)
