"""The event log, read two ways: a live SSE stream and a polling page.

    GET /api/v1/events/stream?since=&type=&item_id=   (SSE; token in header or ?token=)
    GET /api/v1/events?since=&type=&item_id=&limit=   (polling fallback; header only)

Both return `service.core.event_payload()` dicts in event-id order. Event ids are assigned,
committed and published in one order (`core.apply_change` holds a write lock across all
three), so "every event with id > cursor" is a complete, duplicate-free answer whether it
comes from the table or from the bus. The stream relies on that:

1. subscribe to the bus first, so nothing published from now on can be missed;
2. replay `id > since` from the table (or, with no `since`, take the newest id as cursor);
3. go live: skip any bus message with `id <= cursor` (it was in the replay), send the rest
   and advance the cursor;
4. if the subscriber's queue overflowed (`sub.dropped`), replay `id > cursor` from the table
   again instead of trusting the queue.

`?token=` exists because a browser's EventSource cannot set headers. It goes through the same
`resolve_token()` path, and `install()` adds a filter that redacts it from uvicorn's access log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, replace
from typing import Annotated, Any, Literal
from weakref import WeakKeyDictionary

import anyio
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    status,
)
from pydantic import BaseModel
from sqlalchemy import and_, bindparam, exists, func, or_, select
from sqlalchemy.orm import Session
from sse_starlette import EventSourceResponse, ServerSentEvent

from slate import db
from slate.api.auth import DbSession, ReadAuth, WriteAuth, unauthorized
from slate.api.schemas import ItemOut
from slate.db import one_of, page_within
from slate.models import Account, AccountKind, Event, Token, utcnow
from slate.presence import presence
from slate.ratelimit import Slots
from slate.service import access, accounts, catchup, fanout, items, revert
from slate.service.bus import bus
from slate.service.core import EVENT_SIZE, event_payload

router = APIRouter(tags=["events"])

CURSOR_PATTERN = r"^[0-9A-Za-z]{1,12}$"
PING_SECONDS = 15
RETRY_MS = 2000  # EventSource reconnect delay we ask browsers for
REPLAY_PAGE = 1000

Cursor = Annotated[
    str | None,
    Query(pattern=CURSOR_PATTERN, description="Event id; return events after it. `0` = all."),
]
Types = Annotated[str | None, Query(description="Comma-separated event types, e.g. item.updated")]
ItemId = Annotated[str | None, Query(max_length=12)]


Actor = Annotated[
    str | None, Query(max_length=32, description="Only events by this account (handle or id)")
]
NO_MATCH = "-"  # an actor_id no account has: an unknown handle matches nothing


@dataclass(frozen=True)
class Filters:
    types: frozenset[str] | None = None
    item_id: str | None = None
    actor_id: str | None = None
    actor_kind: str | None = None  # person | agent (polling only)
    # Replay after `items.changed`: nothing that message stands for, nor anything past it.
    beside_cards_until: str | None = None
    ids: frozenset[str] | None = None  # only these events (replay for a `fanout.Listener`)

    @classmethod
    def parse(cls, type: str | None, item_id: str | None, actor_id: str | None = None) -> Filters:
        types = frozenset(t.strip() for t in (type or "").split(",") if t.strip())
        return cls(types or None, item_id, actor_id)

    def matches(self, payload: dict[str, Any]) -> bool:
        if self.types is not None and payload["type"] not in self.types:
            return False
        if self.actor_id is not None and payload.get("actor_id") != self.actor_id:
            return False
        return self.item_id is None or payload.get("item_id") == self.item_id


def resolve_actor(session: Session, actor: str | None) -> str | None:
    """A handle or id -> account id; None stays None; unknown -> `NO_MATCH`."""
    if not actor:
        return None
    ref = actor.strip()
    found = session.scalar(
        select(Account.id).where(or_(Account.id == ref, Account.handle == ref.lower()))
    )
    return found or NO_MATCH


def read_events(
    session: Session, since: str | None, filters: Filters, limit: int, *, tail: bool = False
) -> tuple[list[dict[str, Any]], bool]:
    """`(events after since, oldest first, whether there are more)`; `tail` takes the newest
    `limit` instead of the oldest (still returned oldest first)."""
    q = select(Event)
    if since is not None:
        q = q.where(Event.id > since)
    if filters.actor_kind is not None:
        q = q.where(
            Event.actor_id.in_(
                select(Account.id).where(Account.kind == AccountKind(filters.actor_kind))
            )
        )
    if filters.types is not None:
        q = q.where(Event.type.in_(filters.types))
    if filters.item_id is not None:
        q = q.where(Event.item_id == filters.item_id)
    if filters.actor_id is not None:
        q = q.where(Event.actor_id == filters.actor_id)
    if filters.beside_cards_until is not None:
        q = q.where(Event.id <= filters.beside_cards_until, ~catchup.changes_card())
    if filters.ids is not None:
        q = q.where(Event.id.in_(one_of(filters.ids)))
    found, more = page_within(session, q, Event.id, EVENT_SIZE, limit, newest=tail)
    rows = [event_payload(ev) for ev in found]
    return (rows[::-1] if tail else rows), more


# --- polling -------------------------------------------------------------------------------


class EventOut(BaseModel):
    id: str
    type: str
    item_id: str | None
    subject_id: str | None
    actor_id: str | None
    source: str
    field: str | None
    before: Any
    after: Any
    session_ref: str | None
    at: str


class EventPage(BaseModel):
    events: list[EventOut]
    next_since: str | None  # pass back as `since` for the next page
    has_more: bool


def poll(
    session: Session, since: str | None, filters: Filters, limit: int, *, tail: bool = False
) -> dict[str, Any]:
    """One page of `/events` (REST and MCP `slate_events`)."""
    page, more = read_events(session, since, filters, limit, tail=tail)
    return {
        "events": page,
        "next_since": page[-1]["id"] if page else since,
        "has_more": more and not tail,
    }


@router.get("/events", response_model=EventPage)
def list_events(
    _auth: ReadAuth,
    session: DbSession,
    since: Cursor = None,
    type: Types = None,
    item_id: ItemId = None,
    actor: Actor = None,
    actor_kind: Annotated[
        Literal["person", "agent"] | None, Query(description="Only events by agents (or people)")
    ] = None,
    tail: Annotated[
        bool, Query(description="The newest `limit` events instead of the oldest after since")
    ] = False,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> dict[str, Any]:
    """Events after `since`, oldest first. The polling fallback for agents without a doorbell.
    `actor` (handle or id) keeps one account's events: a per-agent audit trail. `tail=true`
    returns the newest `limit` (what just happened), still oldest first."""
    filters = replace(
        Filters.parse(type, item_id, resolve_actor(session, actor)), actor_kind=actor_kind
    )
    return poll(session, since, filters, limit, tail=tail)


@router.post("/events/{event_id}/revert", response_model=ItemOut, status_code=200)
def revert_event(
    event_id: Annotated[str, Path(pattern=CURSOR_PATTERN)], auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Undo one recorded item change by issuing its inverse as you: an `item.updated` on a
    field (title, priority, dates, waiting on, description, tags...), `item.status_changed`,
    `item.assigned` or `item.moved`. The log is append-only, so this writes a new event (its
    `session_ref` is `revert:<event id>`) through the same access checks as a PATCH. 409 when
    the field has changed again since that event (nothing is written); 422 for any other
    event type."""
    item = revert.revert_event(session, auth.actor, event_id)
    return items.views(session, [item])[0]


# --- stream --------------------------------------------------------------------------------


def stream_auth(
    request: Request,
    token: Annotated[
        str | None,
        Query(description="For EventSource, which cannot set headers. Prefer the header."),
    ] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Iterator[access.EventGate]:
    """Read access from a bearer header, legacy query token, or HttpOnly browser session, and
    one of the account's live streams (`open_streams`), held until the response has ended.

    Runs before response start so failures are plain 401/403/429. Uses a short session rather
    than keeping a request-scoped database session open for the life of the stream.
    """
    scheme, _, header_token = (authorization or "").partition(" ")
    if authorization:
        if scheme.lower() != "bearer" or not header_token:
            raise unauthorized("missing bearer token")
        plaintext = header_token.strip()
        request.state.deprecated_query_token = False
    elif token:
        plaintext = token
        request.state.deprecated_query_token = True
    else:
        plaintext = request.cookies.get("slate_session", "")
        request.state.deprecated_query_token = False
    with db.SessionLocal() as session:
        principal = accounts.authenticate(
            session, plaintext, cookie=not authorization and not token
        )
        if principal is None:
            raise unauthorized("invalid or revoked token")
        if not principal.has("read"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="token lacks 'read' scope")
        owner_id = principal.account.owner_account_id or principal.account.id
        gate = access.EventGate(principal.account.id, principal.token_id)
        mark = _reach_mark()  # before computing: a change meanwhile reloads next time
        gate.load(session)
    _fresh(gate, mark)
    with open_streams.hold(owner_id):
        yield gate


# Live streams (`/events/stream` and `/checkin/stream`) open in this process, a person's and
# their personal agents' together: each one is a task, a bus queue and a recheck per event.
open_streams = Slots("live streams open", each=30, total=500)
# Their reads run beside the ordinary requests, never in the threads those need.
_READERS = anyio.CapacityLimiter(8)


async def stream_read[T](fn: Callable[..., T], *args: Any) -> T:
    return await anyio.to_thread.run_sync(fn, *args, limiter=_READERS)


# Live delivery rechecks the token and the account before it sends anything, but recomputes the
# caller's whole reach only when something that may change it has happened since the last
# computation (any event outside `CONTENT_FAMILIES`, anywhere in Slate, whether this stream
# was sent it or not), or after `GATE_TTL_SECONDS`, whichever comes first.
GATE_TTL_SECONDS = 10.0
# Event families that never change who may read what. Any other family (shares, accounts,
# tokens, sections, lists, invitations, sessions, connections, settings, and any new one)
# makes the next live check recompute.
CONTENT_FAMILIES = frozenset(
    {
        "automation",
        "channel",
        "checklist",
        "comment",
        "doc",
        "favorite",
        "health",
        "inbox",
        "item",
        "message",
        "push",
        "recurrence",
        "tag",
        "view",
    }
)
_gate_loaded: WeakKeyDictionary[access.EventGate, tuple[float, str]] = WeakKeyDictionary()


def _reach_mark() -> str:
    """The newest event id published in a family that may change reach ("" if none yet)."""
    marks = dict(bus.last_id_by_family)
    return max((v for k, v in marks.items() if k not in CONTENT_FAMILIES), default="")


def _fresh(gate: access.EventGate, mark: str) -> None:
    """Record that `gate` was just computed; `mark` is `_reach_mark()` taken before that."""
    _gate_loaded[gate] = (time.monotonic(), mark)


# The account is disabled or gone, or the token (if the stream has one) is revoked, expired or
# gone. The parameters are `_caller(gate)`.
_LAPSED = or_(
    ~exists(Account.id).where(Account.id == bindparam("account"), Account.disabled_at.is_(None)),
    and_(
        bindparam("token", type_=Token.id.type).is_not(None),
        ~exists(Token.id).where(
            Token.id == bindparam("token"),
            Token.revoked_at.is_(None),
            or_(Token.expires_at.is_(None), Token.expires_at > bindparam("now")),
        ),
    ),
)
# What `_db_state` reads. Subqueries: SQLite seeks to one end of an index for a lone min or max,
# but reads the whole index when one SELECT asks for both.
_STATE = select(
    select(func.max(Event.id)).scalar_subquery(),
    select(func.min(Event.id)).scalar_subquery(),
    exists(Event.id).where(Event.id == bindparam("cursor")),
    _LAPSED,
)


def _caller(gate: access.EventGate | None) -> dict[str, Any]:
    return {
        "account": gate.account_id if gate else None,
        "token": gate.token_id or None if gate else None,
        "now": utcnow(),
    }


def _lapsed(session: Session, gate: access.EventGate) -> bool:
    return session.scalar(select(_LAPSED), _caller(gate))


def _expired(gate: access.EventGate) -> bool:
    return gate.expires_at is not None and gate.expires_at <= utcnow()


def _bind(session: Session, gate: access.EventGate) -> bool:
    """Read as the stream's caller, reach recomputed; False when they are cut off."""
    mark = _reach_mark()
    gate.load(session)
    _fresh(gate, mark)
    if gate.denied:
        return False
    # Always bound, unrestricted callers too: an unbound replay skipped the personal-
    # event filter and the webhook-address mask that `GET /events` applies.
    access.attach(session, gate.reader)
    return True


def _read_page(
    since: str, filters: Filters, gate: access.EventGate | None = None
) -> tuple[list[dict], bool]:
    with db.SessionLocal() as session:
        if gate is not None and not _bind(session, gate):
            return [], False
        return read_events(session, since, filters, REPLAY_PAGE)


def _read_missed(since: str, gate: access.EventGate) -> catchup.Missed | None:
    with db.SessionLocal() as session:
        return catchup.missed(session, since) if _bind(session, gate) else None


def _project_with_session(
    session: Session, gate: access.EventGate, payload: dict[str, Any]
) -> dict[str, Any] | None:
    """What the caller may see of `payload`, their reach recomputed first when it may have
    changed. The caller of this checks `_lapsed` before anything is sent."""
    loaded = _gate_loaded.get(gate)
    if (
        loaded is None
        or gate.needs_reload(payload)
        or loaded[1] != _reach_mark()
        or time.monotonic() - loaded[0] > GATE_TTL_SECONDS
    ):
        mark = _reach_mark()
        gate.load(session)
        _fresh(gate, mark)
    return gate.project(session, payload)


def _gate_check(gate: access.EventGate, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Before every live delivery, in the threadpool: recheck the token and the account (a
    revoked token is cut off at the next event), and recompute the caller's reach when it may
    have changed since the last computation or that is `GATE_TTL_SECONDS` old."""
    with db.SessionLocal() as session:
        if _lapsed(session, gate):
            gate.denied = True
            return None
        return _project_with_session(session, gate, payload)


def _db_state(
    check_cursor: str | None = None, gate: access.EventGate | None = None
) -> tuple[str, str, bool, bool]:
    """Read `(newest_id, generation, cursor_valid, lapsed)` from the durable SQLite event log, in
    one statement: every open stream asks this every `PING_SECONDS`."""
    with db.SessionLocal() as session:
        newest, first, found, lapsed = session.execute(
            _STATE, {"cursor": check_cursor, **_caller(gate)}
        ).one()
    valid = check_cursor in (None, "", "0") or found
    return newest or "", first or "", valid, gate is not None and lapsed


def _read_live_batch(
    since: str, gate: access.EventGate | None = None, listener: fanout.Listener | None = None
) -> tuple[list[dict[str, Any]], str, bool, bool]:
    """Read durable events with `id > since` from SQLite after a bus wake or heartbeat tick, for a
    `listener` (which has a gate) only those that may concern it.

    Returns `(projected_payloads, next_cursor, has_more, cut_off)`.
    """
    heard = fanout.recent.missed(since, listener) if listener is not None else None
    with db.SessionLocal() as session:
        newer = select(Event).where(Event.id > since)
        if heard is not None:
            newer = newer.where(Event.id.in_(one_of(heard.ids)))
        rows, has_more = page_within(session, newer, Event.id, EVENT_SIZE, REPLAY_PAGE)
        if not rows and heard is None:
            return [], since, False, False
        next_cursor = rows[-1].id if heard is None or has_more else heard.upto
        raw_payloads = [event_payload(ev) for ev in rows]
        if gate is None:
            return raw_payloads, next_cursor, has_more, False
        if listener is not None:
            gate.forget_places()
        out: list[dict[str, Any]] = []
        for raw in raw_payloads:
            projected = _project_with_session(session, gate, raw)
            if gate.denied or gate.narrowed:
                return [], next_cursor, False, True
            if projected is not None:
                out.append(projected)
        # Once, after the last event: nothing has been sent yet, and each statement reads the
        # newest commit, so this sees any lapse a check before each event would have seen.
        if _lapsed(session, gate):
            gate.denied = True
            return [], next_cursor, False, True
    if listener is not None and heard is None:
        out = fanout.recent.sift(out, listener)
    return out, next_cursor, has_more, False


def _newest_id() -> str:
    with db.SessionLocal() as session:
        return session.scalar(select(func.max(Event.id))) or ""


def _sse(payload: dict[str, Any]) -> ServerSentEvent:
    # An id-less message (`item.activity`, `items.changed`) leaves the client's Last-Event-ID alone.
    return ServerSentEvent(
        data=json.dumps(payload, separators=(",", ":")),
        event=payload["type"],
        id=payload.get("id"),
    )


async def _replay_heard(
    since: str, gate: access.EventGate, listener: fanout.Listener
) -> AsyncIterator[dict[str, Any] | str]:
    """The replay for one listener: the missed events that may concern it, and after each page the
    id it reaches to."""
    while True:
        heard = await stream_read(fanout.recent.missed, since, listener)
        page, more = [], False
        if heard is None or heard.ids:
            only = Filters(ids=frozenset(heard.ids) if heard else None)
            page, more = await stream_read(_read_page, since, only, gate)
        if heard is not None and not more:
            since = heard.upto
        elif page:
            since = page[-1]["id"]
        if heard is None:
            page = await stream_read(fanout.recent.sift, page, listener)
        for payload in page:
            yield payload
        yield since
        if gate.denied or not more:
            return


async def _replay(
    since: str, filters: Filters, gate: access.EventGate | None = None
) -> AsyncIterator[dict[str, Any]]:
    while True:
        page, more = await stream_read(_read_page, since, filters, gate)
        for payload in page:
            yield payload
        if not more or not page:
            return
        since = page[-1]["id"]


async def _stream(
    since: str | None,
    filters: Filters,
    gate: access.EventGate | None = None,
    *,
    generation: str | None = None,
    controls: bool = False,
    coalesce: bool = False,
) -> AsyncIterator[ServerSentEvent]:
    async with streaming(gate):
        async for message in _stream_events(
            since, filters, gate, generation=generation, controls=controls, coalesce=coalesce
        ):
            yield message


@asynccontextmanager
async def streaming(gate: access.EventGate | None, slots: int = 0) -> AsyncIterator[None]:
    """Count an open stream in the caller's presence (the Agents page's live streams)."""
    with presence.streaming(gate.account_id, slots) if gate is not None else nullcontext():
        yield


@dataclass(frozen=True)
class Ready:
    """Client-visible control frame emitted once subscribed and caught up."""

    cursor: str
    generation: str
    reset: bool = False


@dataclass(frozen=True)
class Heartbeat:
    """Client-visible liveness frame emitted every `PING_SECONDS`."""

    cursor: str
    generation: str


StreamItem = dict[str, Any] | Ready | Heartbeat


async def payloads(
    since: str | None,
    filters: Filters,
    gate: access.EventGate | None = None,
    *,
    live: bool = False,
    expected_generation: str | None = None,
    coalesce: bool = False,
    listener: fanout.Listener | None = None,
) -> AsyncIterator[StreamItem]:
    """Every event after `since` that the caller may see, in id order: the replay from the
    SQLite `events` table, then `Ready`, then durable live rows woken by the bus (or caught on
    periodic `Heartbeat` checks). Shared by `/events/stream` and `/checkin/stream`. `live` adds
    the id-less transient messages (`item.activity`, `updates.available`): they pass the same
    gate and filters, and never move the cursor. `coalesce` (a caller with no filters) replaces
    the replayed card events with one id-less `items.changed` naming the cards to fetch again
    (`catchup.missed`), sent first: a link that drops after it has moved no cursor past it.
    `listener` (a caller with a gate and no filters) leaves out the events that cannot concern that
    account (`fanout.recent`)."""
    async with bus.subscribe(live=live) as sub:
        if since is None:
            cursor, generation, _, lapsed = await stream_read(_db_state, None, gate)
            if lapsed:
                return
            yield Ready(cursor=cursor, generation=generation, reset=False)
        else:
            newest, generation, valid, lapsed = await stream_read(_db_state, since, gate)
            if lapsed:
                return
            if expected_generation and expected_generation != generation:
                valid = False
            if not valid:
                cursor = newest
                yield Ready(cursor=cursor, generation=generation, reset=True)
            else:
                cursor, replay = since, filters
                if coalesce and gate is not None and filters == Filters():
                    missed = await stream_read(_read_missed, since, gate)
                    if missed is None:
                        return
                    if missed.ids != []:
                        yield {"type": "items.changed", "ids": missed.ids}
                    newest = missed.until
                    replay = replace(filters, beside_cards_until=newest)
                pages = (
                    _replay(cursor, replay, gate)
                    if listener is None
                    else _replay_heard(cursor, gate, listener)
                )
                checked = time.monotonic()
                async for payload in pages:
                    if gate is not None and gate.denied:
                        return
                    if isinstance(payload, str):  # as far as a page that may have had nothing
                        cursor = payload
                        if time.monotonic() - checked >= PING_SECONDS:
                            checked = time.monotonic()
                            yield Heartbeat(cursor=cursor, generation=generation)
                        continue
                    cursor = payload["id"]
                    yield payload
                if gate is not None and gate.denied:  # cut off between two pages: not caught up
                    return
                if newest > cursor:
                    cursor = newest
                yield Ready(cursor=cursor, generation=generation, reset=False)

        checked = time.monotonic()  # events a listener passes over do not put off the heartbeat
        while True:
            wait = checked + PING_SECONDS - time.monotonic()
            try:
                first = await asyncio.wait_for(sub.get(), timeout=wait)
            except TimeoutError:
                first = None

            if first is None:
                newest, current_gen, valid, lapsed = await stream_read(
                    _db_state, cursor if cursor else None, gate
                )
                if lapsed:
                    return
                if (generation and current_gen != generation) or (cursor and not valid):
                    generation = current_gen
                    cursor = newest
                    yield Ready(cursor=cursor, generation=generation, reset=True)
                    continue
                if current_gen and not generation:
                    generation = current_gen
                while newest > cursor:
                    batch, cursor, has_more, cut_off = await stream_read(
                        _read_live_batch, cursor, gate, listener
                    )
                    if cut_off:
                        return
                    for msg in batch:
                        if filters.matches(msg):
                            yield msg
                    if not has_more:
                        break
                yield Heartbeat(cursor=cursor, generation=generation)
                checked = time.monotonic()
                continue

            woken = [first, *sub.take_ready()]
            check_durable = bool(sub.dropped)
            sub.dropped = 0
            transient: list[dict[str, Any]] = []
            for m in woken:
                if m.get("_wake") or m.get("id") is not None:
                    check_durable = True
                elif live and m.get("type"):
                    transient.append(m)

            if (
                listener is not None
                and not _expired(gate)
                and all(m.get("id") for m in woken)
                and await fanout.recent.reach(max(m["id"] for m in woken))
                and (passed := fanout.recent.quiet(cursor, listener)) is not None
            ):
                # What cannot concern this account costs it no query, session or thread. It says
                # nothing about the token either, so `checked` stays: the heartbeat looks.
                cursor = passed
                continue

            if check_durable:
                saw_any = False
                while True:
                    batch, next_cursor, has_more, cut_off = await stream_read(
                        _read_live_batch, cursor, gate, listener
                    )
                    if cut_off:
                        return
                    if next_cursor != cursor:
                        saw_any = True
                        cursor = next_cursor
                    for msg in batch:
                        if filters.matches(msg):
                            yield msg
                    if not has_more:
                        break
                if not saw_any:
                    newest, current_gen, valid, lapsed = await stream_read(
                        _db_state, cursor if cursor else None, gate
                    )
                    if lapsed:
                        return
                    if (generation and current_gen != generation) or (cursor and not valid):
                        generation = current_gen
                        cursor = newest
                        yield Ready(cursor=cursor, generation=generation, reset=True)
                        continue
                elif not generation:
                    _, current_gen, _, _ = await stream_read(_db_state, None, None)
                    if current_gen:
                        generation = current_gen

            for m in transient:
                if gate is not None:
                    projected = await stream_read(_gate_check, gate, m)
                    if gate.denied or gate.narrowed:
                        return
                    if projected is None:
                        continue
                    m = projected
                if filters.matches(m):
                    yield m
            checked = time.monotonic()


def _control_sse(
    event_name: str, data: dict[str, Any], *, retry: int | None = None
) -> ServerSentEvent:
    return ServerSentEvent(
        event=event_name,
        data=json.dumps(data, separators=(",", ":")),
        retry=retry,
    )


async def _stream_events(
    since: str | None,
    filters: Filters,
    gate: access.EventGate | None = None,
    *,
    generation: str | None = None,
    controls: bool = False,
    coalesce: bool = False,
) -> AsyncIterator[ServerSentEvent]:
    """Replay uses current read filters; live delivery checks credentials and current reach."""
    emit_controls = controls or (generation is not None)
    async for item in payloads(
        since, filters, gate, live=True, expected_generation=generation, coalesce=coalesce
    ):
        if isinstance(item, Ready):
            if emit_controls:
                yield _control_sse(
                    "ready",
                    {"cursor": item.cursor, "generation": item.generation, "reset": item.reset},
                    retry=RETRY_MS,
                )
            else:
                yield ServerSentEvent(comment="ready", retry=RETRY_MS)
        elif isinstance(item, Heartbeat):
            if emit_controls:
                yield _control_sse(
                    "heartbeat",
                    {"cursor": item.cursor, "generation": item.generation},
                )
            else:
                yield ServerSentEvent(comment="heartbeat")
        else:
            yield _sse(item)


def _actor_id(actor: str | None) -> str | None:
    with db.SessionLocal() as session:
        return resolve_actor(session, actor)


@router.get(
    "/events/stream",
    response_class=EventSourceResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "SSE stream"}},
)
async def stream_events(
    request: Request,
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
            "{cursor, generation}. Automatically enabled when generation is supplied; older "
            "clients that omit both receive bare : ready and : heartbeat SSE comments.",
        ),
    ] = False,
    coalesce: Annotated[
        bool,
        Query(
            description="Catch up by card: the missed events that change a card arrive as one "
            "`items.changed` message naming the cards to fetch again. Ignored with a `type`, "
            "`item_id` or `actor` filter.",
        ),
    ] = False,
    type: Types = None,
    item_id: ItemId = None,
    actor: Actor = None,
    last_event_id: Annotated[str | None, Header(pattern=CURSOR_PATTERN)] = None,
) -> EventSourceResponse:
    """Live events as SSE (`id` = event id, `event` = type, `data` = payload JSON).

    Cookie-backed browser sessions authenticate automatically without `?token=`.
    Catch-up: `Last-Event-ID` (sent by EventSource on reconnect) or `since` replays every
    event after that id first. With `controls=true` (or `generation`), client-visible `ready` and
    periodic `heartbeat` events carry `{cursor, generation}` (and `reset: true` on `ready` when a
    cursor is stale or the database generation changed); without either, control frames are sent
    as `: ready` and `: heartbeat` SSE comments so older event-only clients see only event data.
    With `coalesce=true` the replay starts with one `items.changed` message (no `id`) in place of
    every event that changes a card: `ids` are the cards to read again with `GET /items?ids=`
    (one that does not come back is gone for you), or null to load everything again.
    One token holds at most 10 open streams (429 beyond that).
    """
    actor_id = await stream_read(_actor_id, actor) if actor else None
    headers = (
        {
            "Deprecation": "true",
            "Warning": '299 - "Query ?token= is deprecated; use cookie or header"',
        }
        if getattr(request.state, "deprecated_query_token", False)
        else None
    )
    return EventSourceResponse(
        _stream(
            last_event_id or since,
            Filters.parse(type, item_id, actor_id),
            gate,
            generation=generation,
            controls=controls or (generation is not None),
            coalesce=coalesce,
        ),
        ping=0,
        send_timeout=30,
        headers=headers,
    )


# --- access-log redaction ------------------------------------------------------------------

# A stream's `?token=`, and a calendar feed's address, whose last part is its only credential.
_TOKEN_IN_URL = re.compile(r"((?<=[?&]token=)|(?<=/feeds/ics/))[^&?\s\"]*")


class RedactTokens(logging.Filter):
    """Blanks the credentials an address may carry in uvicorn's access-log lines (whose args are
    the client, the method, the path...)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_IN_URL.sub("REDACTED", a) if isinstance(a, str) else a for a in record.args
            )
        elif isinstance(record.msg, str):
            record.msg = _TOKEN_IN_URL.sub("REDACTED", record.msg)
        return True


def install(app: FastAPI) -> None:
    app.include_router(router, prefix="/api/v1")
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactTokens) for f in access.filters):
        access.addFilter(RedactTokens())
