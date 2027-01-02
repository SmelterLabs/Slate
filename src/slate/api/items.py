"""/items: create, read, query, update, archive, split, history, versions, undo-delete."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from slate.api.auth import DbSession, ReadAuth, WriteAuth
from slate.api.events import CURSOR_PATTERN
from slate.api.schemas import (
    ActivityOut,
    AssigneeOut,
    BulkChanges,
    EventOut,
    ItemDetailOut,
    ItemIn,
    ItemKind,
    ItemOut,
    ItemPatch,
    ReportIn,
    SplitIn,
    VersionOut,
    WatchersIn,
    WatchIn,
    When,
)
from slate.db import release
from slate.service import (
    access,
    activity,
    aiadd,
    comments,
    item_cache,
    items,
    reports,
    trash,
    watchers,
    work,
)
from slate.service import brief as brief_svc
from slate.service.core import Actor, event_payload, jsonable, snapshot

router = APIRouter(tags=["items"])
JSON = "application/json"


ITEM_FIELDS = tuple(ItemOut.model_fields)
ITEM_ADAPTER = TypeAdapter(ItemOut)


def parse_fields(fields: str | None, *extra: str) -> set[str] | None:
    """`fields=id,title,status` -> the set (id always included); None means every field. `extra`
    are names this read can add to an item's own."""
    if not fields:
        return None
    wanted = {f.strip() for f in fields.split(",") if f.strip()}
    known = (*ITEM_FIELDS, *extra)
    unknown = wanted - set(known)
    if unknown:
        raise HTTPException(
            422, detail=f"unknown field(s) {sorted(unknown)}; fields: {', '.join(known)}"
        )
    return wanted | {"id"}


def parse_ids(ids: str | None) -> list[str] | None:
    """`ids=a,b,c` -> the ids; None when the parameter was not given."""
    if ids is None:
        return None
    out = [i.strip() for i in ids.split(",") if i.strip()]
    if len(out) > 1000:
        raise HTTPException(422, detail="at most 1000 ids")
    return out


@router.get("/items", response_model=list[ItemOut])
def query_items(
    _: ReadAuth,
    session: DbSession,
    list_id: str | None = None,
    section_id: str | None = None,
    status: Annotated[str | None, Query(description="Status id or name")] = None,
    assignee: Annotated[str | None, Query(description="Account handle or id")] = None,
    tag: Annotated[str | None, Query(description="Tag name")] = None,
    external_ref: Annotated[
        str | None, Query(description="Exact match on the filer's own reference (unique)")
    ] = None,
    due_before: Annotated[
        When | None, Query(description="Exclusive; ISO 8601 or YYYY-MM-DD")
    ] = None,
    due_after: Annotated[
        When | None, Query(description="Exclusive; ISO 8601 or YYYY-MM-DD")
    ] = None,
    q: Annotated[str | None, Query(description="Substring of title or body")] = None,
    stale: Annotated[
        bool, Query(description="Due moved 3+ times, or open untouched 30+ days")
    ] = False,
    include_archived: bool = False,
    archived: Annotated[
        bool | None, Query(description="true: only archived (not trashed); false: not archived")
    ] = None,
    trashed: Annotated[bool, Query(description="Only items in the trash")] = False,
    closed: Annotated[
        bool | None, Query(description="true: only done/cancelled; false: only open/active")
    ] = None,
    order: Annotated[
        Literal["position", "completed", "archived", "trashed", "updated", "created"],
        Query(description="position (default), or newest first by that date"),
    ] = "position",
    kind: ItemKind | None = None,
    blocked: Annotated[
        bool | None, Query(description="true: waits on an open item; false: waits on none")
    ] = None,
    changed_since: Annotated[
        str | None,
        Query(
            pattern=CURSOR_PATTERN,
            description="Event id (e.g. a previous X-Slate-Cursor): only items changed after it",
        ),
    ] = None,
    fields: Annotated[
        str | None,
        Query(
            description="Comma-separated item fields to return (id always); default all. "
            "`has_body` and `latest_comment`, only when named here: whether the item has a "
            "description, and its newest visible comment snippet"
        ),
    ] = None,
    limit: Annotated[int | None, Query(ge=1, le=1000)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    ids: Annotated[
        str | None,
        Query(description="Comma-separated item ids (at most 1000): only these items"),
    ] = None,
    open_comment_for: Annotated[
        str | None,
        Query(description="Handle or id: only items with an open Ask addressed to them"),
    ] = None,
) -> Any:
    """Filters combine with AND. `status` is an id or name; `assignee` a handle; `tag` a name;
    due bounds are exclusive and accept ISO 8601 or YYYY-MM-DD; `q` matches title or body;
    `stale` = due date moved 3+ times, or open and untouched for 30+ days; `blocked` = waits
    on an open item (true) or on none (false).

    For agents: `fields=id,title,status,due_at` trims each item to what you need, and
    `has_body` among them says whether it has a description without sending the text;
    `limit`/`offset` page through; `changed_since=<cursor>` returns only items with a change
    after that event id (pair it with `include_archived=true` to also see archivals). Every
    response carries `X-Slate-Cursor` for the next `changed_since`. `ids=a,b,c`
    fetches several known items in one call (the board's refetch)."""
    wanted = parse_fields(fields, "has_body", "latest_comment")
    want_latest = wanted is not None and "latest_comment" in wanted
    cache_wanted = (wanted - {"latest_comment"}) if want_latest else wanted
    # Items come from the item cache (cut to `fields` after): only the matching ids are read.
    token = item_cache.cache.begin(session)
    found = items.query_items(
        session,
        list_id=list_id,
        section_id=section_id,
        open_comment_for=open_comment_for,
        status=status,
        assignee=assignee,
        tag=tag,
        external_ref=external_ref,
        due_before=due_before,
        due_after=due_after,
        q=q,
        kind=kind,
        include_archived=include_archived,
        archived=archived,
        trashed=trashed,
        closed=closed,
        order=order,
        stale=stale,
        blocked=blocked,
        changed_since=changed_since,
        limit=limit,
        offset=offset,
        ids=parse_ids(ids),
        only_ids=True,
    )
    parts = item_cache.render(session, found, items.views, ITEM_ADAPTER, token, wanted=cache_wanted)
    if want_latest and parts:
        decoded = [json.loads(p) for p in parts]
        latest = comments.latest_comments_of(session, [row["id"] for row in decoded])
        parts = [
            json.dumps(
                {**row, "latest_comment": jsonable(latest.get(row["id"]))},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
            for row in decoded
        ]
    return Response(b"[" + b",".join(parts) + b"]", media_type=JSON)


@router.post("/items", status_code=status.HTTP_201_CREATED, response_model=ItemOut)
def create_item(body: ItemIn, auth: WriteAuth, session: DbSession) -> dict:
    """Create exactly one item; never children. `parent_id` makes it a subtask; subtasks nest
    four deep under a top task. With neither a list nor a parent, the configured inbox list
    must be an active work list the caller can file in. Use `POST /items/{id}/split` to create
    several subtasks. An agent may not file a card already waiting on a person (422): it asks
    instead."""
    item = items.create_item(session, auth.actor, **body.model_dump(exclude_none=True))
    return items.views(session, [item])[0]


class AiItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: str | None = Field(
        default=None,
        description="Starting list id. Omit (or null) to default to the workspace inbox list and "
        "let AI route to the best matching list.",
    )
    text: str = Field(min_length=1, max_length=20000, description="The task in plain words")
    defaults: dict[str, Any] = Field(
        default_factory=dict,
        description="Fields the place implies (a column's status, due day, priority, assignee "
        "or tag): any POST /items field but title, body_md, list_id and parent_id",
    )
    route: bool | None = Field(
        default=None,
        description="Whether AI may choose the destination list from the caller's editable lists. "
        "Defaults to true when list_id is omitted and false when list_id is given.",
    )
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="IANA zone the days and times in the text are in; default the workspace's",
    )


def _commit_ai_item(
    session: DbSession, actor: Actor, ask: aiadd.Ask, parsed: dict[str, Any]
) -> dict:
    item = aiadd.commit(session, actor, ask, parsed)
    return items.views(session, [item])[0]


@router.post("/items/ai", status_code=status.HTTP_201_CREATED, response_model=ItemOut)
async def create_item_ai(
    body: AiItemIn, auth: WriteAuth, session: DbSession, response: Response
) -> dict:
    """AI add: parse plain words with the configured AI model (Anthropic Claude or Ollama) into
    one task — choosing the list (when routing is enabled), title, description, assignees, dates,
    recurrence, priority, status and tags — and file it once. Falls back to local parsing in the
    default list if the model is unreachable or times out (`X-Slate-AI-Fallback: 1`). 409 when AI
    add is off (`GET /me` `ai_add`)."""
    if not aiadd.enabled(session):
        raise HTTPException(status.HTTP_409_CONFLICT, "AI add is not set up on this server")
    extra = {k: v for k, v in body.defaults.items() if k not in AI_RESERVED}
    try:
        ItemIn.model_validate({"title": "x", "list_id": body.list_id or "placeholder", **extra})
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    allowed, retry_after, detail = aiadd.ai_limiter.take(auth.actor.account_id)
    if not allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
            headers={"Retry-After": str(retry_after)},
        )

    def _prepare() -> aiadd.Ask:
        ask = aiadd.prepare(
            session,
            auth.actor,
            body.list_id,
            body.text,
            extra,
            route=body.route,
            timezone=body.timezone,
        )
        release(session)
        return ask

    ask = await run_in_threadpool(_prepare)
    parsed, used_fallback = await aiadd.parse_async(ask)
    actor = (
        auth.actor
        if auth.actor.session_ref
        else Actor(auth.actor.account_id, auth.actor.source, aiadd.SESSION_REF)
    )
    view = await run_in_threadpool(_commit_ai_item, session, actor, ask, parsed)
    if used_fallback:
        response.headers["X-Slate-AI-Fallback"] = "1"
    return view


AI_RESERVED = frozenset({"title", "body_md", "list_id", "parent_id", "body_note"})


@router.get("/items/{item_id}", response_model=ItemDetailOut)
def get_item(item_id: str, _: ReadAuth, session: DbSession) -> dict:
    """The item with its subtasks, tags, assignees, comments and last 20 events."""
    return items.item_detail(session, item_id)


@router.patch("/items/{item_id}", response_model=ItemOut)
def update_item(item_id: str, body: ItemPatch, auth: WriteAuth, session: DbSession) -> dict:
    """Send only what changes; `null` clears a field. `status` by id or name; `assignees`
    (handles) and `tags` (names) replace the whole set. An agent may not set
    `waiting_on_account_id` to a person (422): it asks instead (finish `ask`)."""
    changes = body.model_dump(exclude_unset=True)
    reports.refuse_person_wait(session, auth.actor, changes.get("waiting_on_account_id"))
    item = items.update_item(session, auth.actor, item_id, changes)
    return items.views(session, [item])[0]


class BulkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(min_length=1, max_length=items.MAX_BULK, description="Item ids")
    changes: dict = Field(
        description=(
            "Any update field, plus add_tags, remove_tags, archive (bool), list_id (move),"
            " status_kind (each item's own list's first status of that kind)"
        )
    )

    # A plain object in the schema (a nested model would put a $ref in the MCP tool's input
    # schema), checked here with the same types as PATCH.
    @field_validator("changes")
    @classmethod
    def _typed(cls, value: dict) -> dict:
        try:
            return BulkChanges.model_validate(value).model_dump(exclude_unset=True)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(x) for x in e['loc']) or 'changes'}: {e['msg']}"
                for e in exc.errors()
            )
            raise ValueError(problems) from None


@router.post("/items/bulk", response_model=list[ItemOut])
def bulk_update(body: BulkIn, auth: WriteAuth, session: DbSession) -> list[dict]:
    """One change applied to many items: every PATCH field, plus add_tags, remove_tags,
    archive, trash (true/false, sent alone: to the trash and back), list_id (move to another
    list; subtasks follow their parent) and status_kind (each item gets its own list's first
    status of that kind, so one call works across lists). All or nothing; one event per item
    per changed field. An agent may not set `waiting_on_account_id` to a person (422)."""
    reports.refuse_person_wait(session, auth.actor, body.changes.get("waiting_on_account_id"))
    updated = items.bulk_update(session, auth.actor, body.ids, body.changes)
    return items.views(session, updated)


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Undo a create: only its creator, only within 10 minutes. Otherwise archive it."""
    items.delete_item(session, auth.actor, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/items/{item_id}/archive", response_model=ItemOut)
def archive_item(item_id: str, auth: WriteAuth, session: DbSession) -> dict:
    """Hide the item (and its subtasks). History, comments and versions stay."""
    return items.views(session, [items.archive_item(session, auth.actor, item_id)])[0]


@router.post("/items/{item_id}/unarchive", response_model=ItemOut)
def unarchive_item(item_id: str, auth: WriteAuth, session: DbSession) -> dict:
    return items.views(session, [items.unarchive_item(session, auth.actor, item_id)])[0]


@router.post("/items/{item_id}/trash", response_model=ItemOut)
def trash_item(item_id: str, auth: WriteAuth, session: DbSession) -> dict:
    """Move the item (and its subtasks) to the trash: hidden everywhere, restorable, deleted
    for good after the trash period (30 days by default)."""
    return items.views(session, [trash.trash_item(session, auth.actor, item_id)])[0]


@router.post("/items/{item_id}/restore", response_model=ItemOut)
def restore_item(item_id: str, auth: WriteAuth, session: DbSession) -> dict:
    """Take the item (and the subtasks trashed with it) out of the trash."""
    return items.views(session, [trash.restore_item(session, auth.actor, item_id)])[0]


@router.post("/items/{item_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
def purge_item(item_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Delete a trashed item for good, with its subtasks. Its history stays."""
    trash.purge_item(session, auth.actor, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/items/{item_id}/split", status_code=status.HTTP_201_CREATED, response_model=list[ItemOut]
)
def split_item(item_id: str, body: SplitIn, auth: WriteAuth, session: DbSession) -> list[dict]:
    """The only way to create several subtasks at once."""
    children = [c.model_dump(exclude_none=True) for c in body.children]
    return items.views(session, items.split(session, auth.actor, item_id, children))


@router.get("/items/{item_id}/events", response_model=list[EventOut])
def item_events(item_id: str, _: ReadAuth, session: DbSession) -> list[Any]:
    """The item's history, oldest first: the newest 1,000 events, fewer when they hold very long
    texts."""
    # A guest's copy is scrubbed of workspace agents in event_payload (service/guests.py).
    return [event_payload(e) for e in items.item_events(session, item_id)]


@router.get("/items/{item_id}/versions", response_model=list[VersionOut])
def item_versions(item_id: str, _: ReadAuth, session: DbSession) -> list[dict]:
    """Body versions, oldest first: the newest 1,000, fewer when they are very long."""
    return access.scrub(session, [snapshot(v) for v in items.body_versions(session, item_id)])


@router.get("/items/{item_id}/activity", response_model=list[ActivityOut])
def item_activity(
    item_id: str,
    _: ReadAuth,
    session: DbSession,
    include: Literal["all", "comments", "events"] = "all",
    limit: int | None = Query(default=None, ge=1, le=1000),
) -> list[dict]:
    """Comments and history in one list, oldest first: what the task window's right column
    shows. `limit` keeps the newest entries."""
    return activity.activity(session, item_id, include=include, limit=limit)


def _people(accounts: list) -> list[dict]:
    return [
        {"id": a.id, "handle": a.handle, "display_name": a.display_name, "kind": a.kind.value}
        for a in accounts
    ]


@router.get("/items/{item_id}/watchers", response_model=list[AssigneeOut])
def list_watchers(item_id: str, _: ReadAuth, session: DbSession) -> list[dict]:
    return _people(watchers.watchers_of(session, items.get_item(session, item_id).id))


@router.put("/items/{item_id}/watchers", response_model=list[AssigneeOut])
def set_watchers(item_id: str, body: WatchersIn, auth: WriteAuth, session: DbSession) -> list[dict]:
    """Replace who watches the item."""
    return _people(watchers.set_watchers(session, auth.actor, item_id, body.watchers))


@router.post("/items/{item_id}/watch", response_model=list[AssigneeOut])
def watch(
    item_id: str, auth: WriteAuth, session: DbSession, body: WatchIn | None = None
) -> list[dict]:
    """Add a watcher: yourself, or `account` (a person or agent; they are told you added them).
    A watcher hears about every change to the item (inbox and check-in `watching`, Web Push)."""
    account = body.account if body else None
    return _people(watchers.watch(session, auth.actor, item_id, account))


@router.post("/items/{item_id}/unwatch", response_model=list[AssigneeOut])
def unwatch(
    item_id: str, auth: WriteAuth, session: DbSession, body: WatchIn | None = None
) -> list[dict]:
    """Remove a watcher: yourself, or `account`."""
    account = body.account if body else None
    return _people(watchers.unwatch(session, auth.actor, item_id, account))


@router.post("/items/{item_id}/report", response_model=ItemOut)
def report(item_id: str, body: ReportIn, auth: WriteAuth, session: DbSession) -> dict:
    """An agent says what it is doing: `working`, `blocked` or `review` put a live badge on the
    card (who, note, progress); `done` clears it and completes the item (unless
    `complete: false`); `idle` just clears it. The note is also posted as your comment.
    `blocked` with `questions` (or one `question` with optional `options`) asks a person:
    the card waits on them and lands in their Today "waiting on me". `waiting_on` names the
    recipient. Waiting on a person without a structured ask is refused (422). Review is
    for inspecting finished work and cannot carry questions."""
    ask = reports.check_ask(body.question, body.options, body.questions)
    fields = body.model_dump(exclude={"question", "options", "questions"})
    item = reports.report(session, auth.actor, item_id, ask=ask, **fields)
    return items.views(session, [item])[0]


@router.post("/items/{item_id}/run", response_model=EventOut, status_code=status.HTTP_202_ACCEPTED)
def run(item_id: str, auth: WriteAuth, session: DbSession) -> Any:
    """Run now: ask the item's agent assignees to start on it now instead of at its run time.
    Clears parking and overrides a future start without changing the saved start date. Records
    `item.run_requested` (`after.for` = the agents), which reaches each agent's stream
    as a `work` hint (its runner then takes this task with `POST /work/next {item_id}`).
    Returns 422 when no agent is assigned or the item is done, cancelled or archived."""
    return event_payload(work.request_run(session, auth.actor, item_id))


@router.post("/items/{item_id}/stop", response_model=EventOut, status_code=status.HTTP_202_ACCEPTED)
def stop(item_id: str, auth: WriteAuth, session: DbSession) -> Any:
    """Stop: ask the agent working on the item to stop what it is doing. Records
    `item.stop_requested` (`after.for` = the account running it), which reaches its runner at
    once; the run ends when the agent confirms termination (answered, saying where it stopped),
    or enters reconciliation hold if remote termination could not be verified. Pressing it again
    during the same run returns the first request. 409 when no agent is working on the item."""
    return event_payload(work.request_stop(session, auth.actor, item_id))


class RetriesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool = Field(description="True pauses automatic retries on a failed run; false resumes")


@router.post("/items/{item_id}/retries", response_model=ItemOut)
def set_retries(item_id: str, body: RetriesIn, auth: WriteAuth, session: DbSession) -> dict:
    """Pause or resume automatic retries on an item whose last agent run failed. Records
    `item.retries_paused` or `item.retries_resumed`. Pressing Run now also clears a retry pause.
    409 when the item has no failed agent run."""
    item = work.set_retries(session, auth.actor, item_id, paused=body.paused)
    return items.views(session, [item])[0]


class ApprovalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)
    choice: Literal["once", "session", "deny"]


@router.post(
    "/items/{item_id}/approval", response_model=EventOut, status_code=status.HTTP_202_ACCEPTED
)
def decide_approval(
    item_id: str, body: ApprovalDecisionIn, auth: WriteAuth, session: DbSession
) -> Any:
    """Approve or deny a pending command approval for the agent working on the item. Only
    workspace members (not agents or guests) may call this. Records `item.approval_decided`
    (`after.for`, `request_id`, `choice`), which reaches its runner at once via `control` and
    the next heartbeat. 409 when no agent is working on the item."""
    return event_payload(
        work.decide_approval(
            session,
            auth.actor,
            item_id,
            request_id=body.request_id,
            choice=body.choice,
        )
    )


class BriefOut(BaseModel):
    text: str
    ask: str


@router.get("/items/{item_id}/brief", response_model=BriefOut)
def get_brief(
    item_id: str,
    auth: ReadAuth,
    session: DbSession,
    ask: Annotated[
        str | None,
        Query(description="Handle an agent's question goes to (default: you, or the owner)"),
    ] = None,
) -> Any:
    """The task as one paste-ready prompt for an agent in another product's chat ("Copy
    brief"): title, due date, description, checklists and recent comments, then the run rule,
    which asks it to end its answer with `SLATE: done`, `SLATE: review`, `SLATE: later` (the
    rest waits for the due time), `SLATE: answered` or up to four trailing
    `SLATE: ask <ask>: <question> [option | option]` lines, one per question for the same
    person. Post that answer back as a comment and the ending reports on the task.
    `ask` (a handle) defaults to you, or the workspace owner."""
    who = ask or brief_svc.default_ask(session, auth.actor.account_id)
    text = brief_svc.brief(session, item_id, ask=who, account_id=auth.actor.account_id)
    return {"text": text, "ask": who}
