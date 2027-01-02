"""/checkin: the caller's work queue and the news that concerns it, from one cursor."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, Field, TypeAdapter
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.concurrency import run_in_threadpool

from slate import db
from slate.api import events as events_api
from slate.api import longpoll
from slate.api.auth import DbSession, ReadAuth
from slate.api.events import (
    CURSOR_PATTERN,
    RETRY_MS,
    Cursor,
    Filters,
    Heartbeat,
    Ready,
    payloads,
    stream_auth,
    stream_read,
    streaming,
)
from slate.api.items import parse_fields
from slate.api.schemas import ItemOut
from slate.models import Account, Item, Status
from slate.service import access, checkin, fanout, item_cache, items, lists, reports, work

router = APIRouter(tags=["checkin"])

Why = Literal[
    "assigned",
    "unassigned",
    "mentioned",
    "reply",
    "waiting_on_you",
    "asked",
    "on_your_item",
    "watching",
    "reminder",
    "digest",
]


class NewsOut(BaseModel):
    """An event (the `/events` shape) plus why it is in your check-in."""

    id: str
    type: str
    item_id: str | None
    subject_id: str | None
    actor_id: str
    source: Literal["ui", "api", "mcp", "system"]
    field: str | None
    before: Any
    after: Any
    session_ref: str | None
    at: datetime
    why: Why
    item_title: str | None


class CheckinList(BaseModel):
    id: str
    section_id: str
    name: str
    note_md: str | None
    kind: Literal["tasks", "drawer"]
    reference: bool


class CheckinOut(BaseModel):
    lists: list[CheckinList] = Field(description="Visible active lists with filing notes and kinds")
    queue: list[ItemOut] = Field(
        description="Open items assigned to you or waiting on you, most urgent first (the "
        "first `queue_limit`; `fields` trims each)"
    )
    queue_total: int = Field(description="How many open items you have in all")
    news: list[NewsOut] = Field(description="Others' events that concern you, oldest first")
    next_since: str | None = Field(description="Pass back as `since` next time")
    has_more: bool = Field(description="More news is waiting: call again with next_since now")


QUEUE_LIMIT = 50
_ITEM = TypeAdapter(ItemOut)


def build(
    session,
    account,
    since: str | None,
    limit: int,
    queue_limit: int = QUEUE_LIMIT,
    wanted: set[str] | None = None,
) -> dict:
    """The check-in with the queue cut to `queue_limit`, its items as `ItemOut` JSON from the
    item cache (an agent's queue rarely changes between two check-ins)."""
    token = item_cache.cache.begin(session)
    out = checkin.checkin(session, account, since=since, limit=limit, queue_limit=queue_limit)
    out["queue"] = item_cache.render(
        session, out["queue"], items.views, _ITEM, token, wanted=wanted
    )
    out["lists"] = [
        CheckinList.model_validate(lst, from_attributes=True) for lst in lists.list_lists(session)
    ]
    return out


def dump(out: dict, wanted: set[str] | None = None) -> bytes:
    """JSON for a check-in, the queue's items already trimmed to `wanted` fields (None: all)."""
    rest = CheckinOut.model_validate({**out, "queue": []}).model_dump_json(exclude={"queue"})
    queue_parts = out["queue"] if wanted is None else item_cache.trim(out["queue"], wanted)
    queue = b"[" + b",".join(queue_parts) + b"]"
    return b'{"queue":' + queue + b"," + rest[1:].encode()


@router.get("/checkin", response_model=CheckinOut)
async def get_checkin(
    auth: ReadAuth,
    session: DbSession,
    since: Cursor = None,
    limit: Annotated[int, Query(ge=1, le=500, description="Most news entries to return")] = 50,
    queue_limit: Annotated[
        int, Query(ge=0, le=1000, description="Most queue items to return (0: news only)")
    ] = QUEUE_LIMIT,
    fields: Annotated[
        str | None,
        Query(description="Comma-separated item fields for the queue (id always); default all"),
    ] = None,
    wait: Annotated[
        int,
        Query(
            ge=0,
            le=longpoll.MAX_WAIT,
            description="With since: hold the request up to this many seconds until news comes",
        ),
    ] = 0,
) -> Response:
    """What to work on and what changed for you, in one call. `lists` gives visible active
    lists with filing notes, kind and reference flag. `queue`: your open items
    (assigned or waiting on you). `news`: other accounts' events that concern you, each with
    `why` (assigned, unassigned, mentioned, reply, waiting_on_you, on_your_item, watching,
    reminder, digest); a chat mention or thread reply carries the message in `after`. Keep
    `next_since` and pass it as `since` next time; without `since` you get the latest news.
    The queue is the most urgent `queue_limit` (50) of `queue_total`; `fields=id,title,due_at`
    keeps it small. With `since` and `wait`, an empty answer waits (long-poll) until news
    arrives or `wait` seconds pass; `/checkin/stream` is the same news pushed live."""
    wanted = parse_fields(fields)
    account = auth.account

    def attempt() -> dict | None:
        out = build(session, account, since, limit, queue_limit, wanted)
        return out if out["news"] or since is None or not wait else None

    out = await longpoll.wait_async(attempt, wait, session, pool=False)
    if out is None:  # waited the whole time: the answer as it stands now
        out = await run_in_threadpool(build, session, account, since, limit, queue_limit, wanted)
    return Response(dump(out), media_type="application/json")


# --- the agent stream ----------------------------------------------------------------------


CLOSE_TYPES = frozenset({"item.status_changed", "item.archived", "item.trashed"})


def _is_closed_event(session: Any, payload: dict[str, Any]) -> bool:
    kind = payload["type"]
    if kind in ("item.archived", "item.trashed"):
        return True
    if kind == "item.status_changed":
        after = payload.get("after")
        if isinstance(after, str):
            status = session.get(Status, after)
            return status is not None and status.kind in lists.CLOSED_KINDS
    return False


def _judge(
    gate: access.EventGate, me: Any, pool: bool, payload: dict[str, Any], hinted: set[str]
) -> list[ServerSentEvent]:
    """What one visible event means for this agent: a `news` message (it concerns you, with
    `why`), a `work` hint (a task you could take with /work/next is free now), a `control`
    nudge (a live run got a message or Stop), a `closed` hint (a task with a saved thread
    just closed, archived or was trashed), or none."""
    own = payload.get("actor_id") == me.id
    # Run now pressed by the agent's own account (another of its sessions, say a desktop chat
    # filing a card for its runner) still wakes the runner: nothing else would start it.
    # So does its own reconcile of an expired run: Asks that arrived while the card was fenced
    # hinted nothing (the card was not takeable then), and nothing else would wake it now.
    after_raw = payload.get("after")
    self_wake = own and (
        payload["type"] == "item.run_requested"
        or (
            payload["type"] == "item.work_finished"
            and isinstance(after_raw, dict)
            and after_raw.get("reconciled") is True
            and after_raw.get("expired") is True  # not a runner giving back a live grant
        )
    )
    close_candidate = payload["type"] in CLOSE_TYPES
    if (
        own
        and not self_wake
        and not close_candidate
        and payload["type"] not in ("item.reminder", "account.digest")
    ):
        return []
    out: list[ServerSentEvent] = []
    item_id = payload.get("item_id")
    with db.SessionLocal() as session:
        if gate.reader is not None:  # bound for unrestricted callers too (personal events)
            access.attach(session, gate.reader)
        ev = work.as_event(payload)
        assigned, watched = checkin._held(session, me.id, {item_id} if item_id else set())
        reason = checkin.why(ev, me, assigned, watched)
        if reason:
            item = session.get(Item, item_id) if item_id else None
            news = {**payload, "why": reason, "item_title": item.title if item else None}
            out.append(_message("news", news))
        after = payload.get("after") if isinstance(payload.get("after"), dict) else {}
        # A person's Clear of the agent's expired chat or doc turn, with a mention that waited
        # in it: that mention is a turn to take now, and nothing else would tell the runner.
        cleared = (
            not own
            and payload["type"] in (work.CHAT_TURN_TYPE, work.DOC_TURN_TYPE)
            and after.get("agent") == me.id
            and after.get("reconciled") is True
            and after.get("pending") is True
        )
        if cleared:
            place = (
                {"channel": after.get("channel"), "message_id": after.get("message_id")}
                if payload["type"] == work.CHAT_TURN_TYPE
                else {"doc_id": after.get("doc_id"), "comment_id": after.get("comment_id")}
            )
            out.append(
                _message(
                    "work",
                    {
                        "id": payload["id"],
                        "type": payload["type"],
                        **place,
                        "thread_id": after.get("thread_id"),
                        "queued": False,
                    },
                )
            )
        if payload["type"] == work.CHAT_WAKE_TYPE and (
            me.id in (after.get("for") or []) or me.id in (after.get("queued") or [])
        ):
            # A chat mention: the runner takes the turn with /work/next {channel, thread_id}.
            # `queued`: a turn there is already open, and this mention joins it (no new run).
            out.append(
                _message(
                    "work",
                    {
                        "id": payload["id"],
                        "type": payload["type"],
                        "channel": after.get("channel"),
                        "thread_id": after.get("thread_id"),
                        "message_id": after.get("message_id"),
                        "queued": me.id in (after.get("queued") or []),
                    },
                )
            )
        if payload["type"] == work.DOC_WAKE_TYPE and (
            me.id in (after.get("for") or []) or me.id in (after.get("queued") or [])
        ):
            # A doc mention: the runner takes the turn with /work/next {doc_id, thread_id}.
            out.append(
                _message(
                    "work",
                    {
                        "id": payload["id"],
                        "type": payload["type"],
                        "doc_id": after.get("doc_id"),
                        "thread_id": after.get("thread_id"),
                        "comment_id": after.get("comment_id"),
                        "queued": me.id in (after.get("queued") or []),
                    },
                )
            )
        if (
            item_id
            and not own
            and (
                (
                    payload["type"] in (work.STOP_TYPE, work.APPROVAL_DECIDED_TYPE)
                    and me.id in (after.get("for") or [])
                )
                or (
                    payload["type"] == "comment.assigned"
                    and after.get("assignee_id") == me.id
                    and work.is_running(session, me.id, item_id)
                )
            )
        ):
            # Something for a run of yours that is going now (a new message, or Stop): the
            # runner heartbeats at once and reads it from the answer (`messages`, `stop`).
            out.append(
                _message(
                    "control",
                    {"id": payload["id"], "item_id": item_id, "type": payload["type"]},
                )
            )
        if (
            item_id
            and (not own or self_wake)
            # A wake (Run now, the run time, the due time) always hints: the runner acts on it.
            and (item_id not in hinted or payload["type"] in work.WAKE_TYPES)
            and work.may_free_work(payload["type"])
            and work.is_takeable(session, me.id, item_id, pool=pool)
        ):
            hinted.add(item_id)
            hint = {"id": payload["id"], "item_id": item_id, "type": payload["type"]}
            if payload["type"] == "comment.assigned" and after.get("comment_id"):
                # An Ask, or a reply to the agent's question: the comment is its next turn.
                hint["comment_id"] = after["comment_id"]
                if after.get("reply"):
                    hint["reply"] = True
            out.append(_message("work", hint))
        if item_id and close_candidate and _is_closed_event(session, payload):
            thread = reports.thread_of(session, item_id, me.id)
            if thread is not None:
                out.append(
                    _message(
                        "closed",
                        {
                            "id": payload["id"],
                            "item_id": item_id,
                            "type": payload["type"],
                            "thread": thread,
                        },
                    )
                )
    return out


def _message(kind: str, data: dict[str, Any]) -> ServerSentEvent:
    return ServerSentEvent(data=json.dumps(data, separators=(",", ":")), event=kind, id=data["id"])


def _me(account_id: str) -> Any:
    with db.SessionLocal() as session:
        a = session.get(Account, account_id)
        return SimpleNamespace(id=a.id, handle=a.handle)


async def _agent_stream(
    since: str | None,
    gate: access.EventGate,
    pool: bool,
    *,
    generation: str | None = None,
    controls: bool = False,
    slots: int = 0,
) -> AsyncIterator[ServerSentEvent]:
    me = await stream_read(_me, gate.account_id)
    hinted: set[str] = set()  # during the replay, one hint per task is enough
    emit_controls = controls or (generation is not None)
    sent = time.monotonic()
    async with streaming(gate, slots):
        async for payload in payloads(
            since,
            Filters(),
            gate,
            expected_generation=generation,
            listener=fanout.Listener(me.id, pool),
        ):
            if isinstance(payload, Ready):
                hinted = set()
                if emit_controls:
                    yield ServerSentEvent(
                        event="ready",
                        data=json.dumps(
                            {
                                "cursor": payload.cursor,
                                "generation": payload.generation,
                                "reset": payload.reset,
                            },
                            separators=(",", ":"),
                        ),
                        retry=RETRY_MS,
                    )
                else:
                    yield ServerSentEvent(comment="ready", retry=RETRY_MS)
                continue
            if isinstance(payload, Heartbeat):
                if emit_controls:
                    yield ServerSentEvent(
                        event="heartbeat",
                        data=json.dumps(
                            {"cursor": payload.cursor, "generation": payload.generation},
                            separators=(",", ":"),
                        ),
                    )
                else:
                    yield ServerSentEvent(comment="heartbeat")
                continue
            if str(payload["type"]).startswith("account.") and payload["subject_id"] == me.id:
                me = await stream_read(_me, me.id)  # a new handle changes mentions
            for message in await stream_read(_judge, gate, me, pool, payload, hinted):
                yield message
                sent = time.monotonic()
            if time.monotonic() - sent > events_api.PING_SECONDS:
                # A long replay of events that say nothing to this agent: a silent stream reads as
                # a dead one, and the client would start the same replay over.
                yield ServerSentEvent(comment="heartbeat")
                sent = time.monotonic()
            if len(hinted) > 1000:
                hinted = set()


@router.get(
    "/checkin/stream",
    response_class=EventSourceResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "SSE stream"}},
)
async def checkin_stream(
    gate: Annotated[access.EventGate, Depends(stream_auth)],
    since: Cursor = None,
    generation: Annotated[
        str | None,
        Query(
            pattern=CURSOR_PATTERN,
            description="Expected database generation id from a previous ready/heartbeat event.",
        ),
    ] = None,
    controls: Annotated[
        bool,
        Query(
            description="Emit client-visible ready and heartbeat SSE control events carrying "
            "{cursor, generation}. Automatically enabled when generation or X-Slate-Runner is "
            "supplied.",
        ),
    ] = False,
    pool: Annotated[
        bool, Query(description="Also hint at unassigned tasks you could take (pool)")
    ] = False,
    slots: Annotated[
        int,
        Query(
            ge=0,
            le=1000,
            description="How many tasks you run at once. While that many are running, a task "
            "waiting on you says you are at your limit instead of not picked up (0: not said)",
        ),
    ] = 0,
    last_event_id: Annotated[str | None, Header(pattern=CURSOR_PATTERN)] = None,
    x_slate_runner: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> EventSourceResponse:
    """Your check-in, pushed live: react instead of polling. Four SSE event names, all with
    `id` = the event id (your resume cursor; EventSource resends it as `Last-Event-ID`):
    `news` = an event that concerns you (the `/checkin` news shape, with `why`); `work` = a
    task you could take with `POST /work/next` just became free (`{id, item_id, type}`: it
    was assigned to you, unblocked, released...), or a chat mention to answer (`{id, type:
    message.mentioned_agent, channel, thread_id, message_id, queued}`: take it with `POST
    /work/next {channel, thread_id}`; `queued` means your open turn there takes it, no new
    run), or a doc mention (`{id, type: doc.mentioned_agent, doc_id, thread_id, comment_id,
    queued}`: take it with `POST /work/next {doc_id, thread_id}`); `control` = something for
    a task you are working on now (`{id, item_id, type}`: `comment.assigned` is a new message
    for the run, `item.stop_requested` is Stop): heartbeat that task now and read `messages`
    and `stop` from the answer; `closed` = a task that carries a saved `thread` for you just
    moved to a closed status, was archived, or was trashed (`{id, item_id, type, thread}`),
    whether you or someone else closed it. With `since` or
    `Last-Event-ID` it first replays what you missed; with `controls=true` (or `generation`, or
    from `slate-runner`), client-visible `ready` and periodic `heartbeat` events mark live
    delivery and liveness (older clients receive `: ready` and `: heartbeat` SSE comments). Auth
    uses `Authorization: Bearer` or a browser cookie; you only hear about lists you can see."""
    return EventSourceResponse(
        _agent_stream(
            last_event_id or since,
            gate,
            pool,
            generation=generation,
            controls=controls or (generation is not None) or bool(x_slate_runner),
            slots=slots,
        ),
        ping=0,
        send_timeout=30,
    )
