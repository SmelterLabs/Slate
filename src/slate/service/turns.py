"""Agent turns woken by chat and page mentions.

A person's @mention of a push agent in a chat channel or on a page is a turn: one row per
(agent, place, thread), `ChatWake` for a channel and `DocWake` for a page, that the agent's
runner takes with a lease, keeps with heartbeats and ends with a finish. The kind table
holds the wake model, mention lookup, runner context, and reply posting for each place.

- `take` hands out the agent's oldest pending turn, or the one asked for. A pending turn the
  agent itself can no longer answer (its share was lowered below comment or removed, the place
  is gone) is dropped (`state: dropped`, `reason`) instead of failing the call; one only the
  calling token cannot reach (a list-limited token) is skipped and left for another token.
- `heartbeat` moves `until` (bookkeeping, no event); `finish` and `reconcile` end the turn and
  need the run's proof (`run_id`).
- `expire` (scheduler hook) ends a turn whose lease ran out (`state: expired`,
  `reconciliation_required`). The run may still be writing somewhere, so the row stays claimed
  (quarantined) until the agent reconciles with its proof, a person clears it (`clear`), or a
  person mentions the agent there again (`fold`). The same sweep drops pending and quarantined
  turns the agent can no longer answer, so nothing waits forever for an agent shut out.
- `clear`: a person who may post (chat) or comment (doc) there confirms an expired turn is
  over: `state: released`, `reconciled`, the person as actor. A mention that waited in the
  turn is pending again, and the agent's next take answers it. A live turn is never cleared.
- `fold`: a new mention on an existing row joins a live turn (`queued`); on an expired turn it
  settles the dead run first (`state: released`, `reconciled`, the person as actor) and wakes
  the agent again, so a mention is never swallowed by a run that is gone.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate.models import (
    Account,
    AccountKind,
    ChatWake,
    Doc,
    DocComment,
    DocWake,
    Event,
    Message,
    Role,
    utcnow,
)
from slate.service import access, chat, comments, guests, work
from slate.service.core import Actor, Change, apply_change
from slate.service.errors import Conflict, Forbidden, Invalid, NotFound

OUTCOMES = ("done", "release")


@dataclass(frozen=True)
class _Kind:
    """What differs between chat turns and doc turns."""

    noun: str  # "chat" | "doc": the turn's key in a /work/next answer
    model: type  # ChatWake | DocWake
    place: str  # the row's place column: "channel" | "doc_id"
    turn_event: str
    latest: str  # the row's newest mention: "message_id" | "mention_no"
    taken: str  # the mention the open turn took: "taken_id" | "taken_no"
    order: tuple[str, ...]  # pending turns, oldest first
    name: Callable[[Session, str], str | None]  # the place's name, None when it is gone
    after: Callable[[Any, str | None], dict[str, Any]]  # the place fields of a turn event
    subject: Callable[[Any], str]  # a turn event's subject id
    view: Callable[[Session, Any], dict[str, Any]]  # what the runner is handed
    level: Callable[[Session, access.Access, str], int]  # an Access's level at the place
    where: Callable[[str, str | None], str]  # "in list:x thread y", for error messages
    require: Callable[[Session, str], None]  # the caller may comment there (404 / 403)
    post: Callable[[Session, Actor, Any, str, str | None, str], tuple[Any, dict[str, Any]]]
    reply_key: str  # "message" | "comment": the posted reply in a finish result
    check_held: Callable[[Session, Any], None] = field(default=lambda session, row: None)


def _key(thread_id: str | None) -> str:
    return thread_id or ""


# A turn row is `waiting` (mentioned, not taken), `working` (taken, lease live) or `expired`
# (taken, lease ran out: it waits for a reconcile, a person's clear or a new mention). The row
# is deleted when the turn ends, so there is no fourth state (`docs/state-machines.md`).
STATES = ("waiting", "working", "expired")


def state(row: Any, now: datetime) -> str:
    """The one rule for a turn row's state, for chat and doc turns alike."""
    if row.claimed_at is None:
        return "waiting"
    return "working" if row.until is not None and row.until >= now else "expired"


def live(row: Any, now: datetime) -> bool:
    """Taken, and its lease has not run out."""
    return state(row, now) == "working"


def turn_view(row: Any, now: datetime) -> dict[str, Any]:
    """An open turn as the board shows it, on a channel or a page (`agent_turns`): `waiting`
    (mentioned, no runner has taken it), `working` (taken, lease live) or `expired` (taken, the
    lease ran out: it waits for its runner to reconcile, or for a person's Clear)."""
    now_is = state(row, now)
    return {
        "agent_id": row.account_id,
        "thread_id": row.thread_id or None,
        "state": now_is,
        "since": row.created_at if now_is == "waiting" else row.claimed_at,
    }


def doc_turns(session: Session, doc_id: str) -> list[dict[str, Any]]:
    """The page's open turns, for a board that opens it mid-turn. The session's caller sees the
    rows it may read (`access.read_criteria`: a guest none of a workspace agent's), and none in
    a thread it cannot read."""
    rows = session.scalars(
        select(DocWake)
        .where(DocWake.doc_id == doc_id)
        .order_by(DocWake.thread_id, DocWake.account_id)
    ).all()
    if not rows:
        return []
    threads = set(
        session.scalars(select(DocComment.id).where(DocComment.id.in_([r.thread_id for r in rows])))
    )
    now = utcnow()
    return [turn_view(r, now) for r in rows if not r.thread_id or r.thread_id in threads]


def lease_view(row: Any) -> dict[str, Any]:
    return {
        "account_id": row.account_id,
        "claimed_at": row.claimed_at,
        "until": row.until,
        "run_id": row.run_id,
    }


def _name(k: _Kind, session: Session, place: str) -> str | None:
    with access.unrestricted(session):
        return k.name(session, place)


def _own_access(session: Session, account_id: str) -> access.Access | None:
    """The agent's own access (its account, not the calling token's narrower limit)."""
    with access.unrestricted(session):
        account = session.get(Account, account_id)
        return access.compute(session, account) if account is not None else None


def _after(k: _Kind, row: Any, name: str | None, state: str, **extra: Any) -> dict[str, Any]:
    return {
        **k.after(row, name),
        "thread_id": row.thread_id or None,
        "agent": row.account_id,
        "state": state,
        "pending": False,
        **extra,
    }


def _waiting(k: _Kind, row: Any) -> bool:
    """A mention arrived after the open turn took its own."""
    taken = getattr(row, k.taken)
    return taken is not None and getattr(row, k.latest) > taken


def _reset(k: _Kind, row: Any) -> None:
    row.claimed_at = None
    row.until = None
    row.run_id = None
    setattr(row, k.taken, None)


def _mine(k: _Kind, account_id: str, place: str | None, thread_id: str | None) -> Any:
    q = select(k.model).where(k.model.account_id == account_id)
    if place:
        q = q.where(getattr(k.model, k.place) == place, k.model.thread_id == _key(thread_id))
    return q


def _pending(k: _Kind, q: Any) -> Any:
    return q.where(k.model.claimed_at.is_(None)).order_by(*(getattr(k.model, c) for c in k.order))


def remaining(kind: str, session: Session, account_id: str) -> int:
    """How many turns of this kind the account could take now."""
    k = _KINDS[kind]
    sub = (
        _pending(k, _mine(k, account_id, None, None))
        .order_by(None)
        .with_only_columns(k.model.account_id)
        .subquery()
    )
    return session.scalar(select(func.count()).select_from(sub)) or 0


def held_by(
    kind: str, session: Session, account_id: str, *, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Claimed turns of `kind` for `account_id` (working or expired/quarantined). Never exposes
    `run_id`; carries `run_digest` so a runner can distinguish its own attempt from another's."""
    k = _KINDS[kind]
    now = now or utcnow()
    rows = session.scalars(
        select(k.model)
        .where(k.model.account_id == account_id, k.model.claimed_at.is_not(None))
        .order_by(k.model.claimed_at, getattr(k.model, k.place))
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        place_val = getattr(row, k.place)
        thread_val = row.thread_id or None
        key = f"{kind}:{place_val}|{thread_val or ''}"
        st = state(row, now)
        out.append(
            {
                "kind": kind,
                "key": key,
                "state": st,
                "run_digest": work._digest(row.run_id) if row.run_id else None,
                "item_id": None,
                "channel": place_val if kind == "chat" else None,
                "doc_id": place_val if kind == "doc" else None,
                "thread_id": thread_val,
                "claimed_at": row.claimed_at,
                "until": row.until,
                "reconciliation_required": st == "expired",
            }
        )
    return out


def _claimed_by_id(
    k: _Kind,
    session: Session,
    account_id: str,
    claim_id: str,
    place: str | None,
    thread_id: str | None,
    now: datetime,
) -> Any | None:
    """Return the live turn row already granted for `claim_id`, if still active."""
    ev = session.scalar(
        select(Event)
        .where(
            Event.type == k.turn_event,
            Event.actor_id == account_id,
            Event.after_json["claim_id"].as_string() == claim_id,
            Event.after_json["state"].as_string() == "started",
        )
        .order_by(Event.id.desc())
        .limit(1)
    )
    if ev is None or not isinstance(ev.after_json, dict):
        return None
    row_place = ev.after_json.get(k.place)
    row_thread = ev.after_json.get("thread_id")
    if not isinstance(row_place, str) or (place and row_place != place):
        return None
    if place and _key(row_thread) != _key(thread_id):
        return None
    row = session.get(k.model, (account_id, row_place, _key(row_thread)), populate_existing=True)
    if row is None or not row.run_id or not live(row, now):
        return None
    if ev.after_json.get("run_digest") != work._digest(row.run_id):
        return None
    return row


# --- take, keep, end ----------------------------------------------------------------------


def take(
    kind: str,
    session: Session,
    actor: Actor,
    *,
    lease: int | None = None,
    place: str | None = None,
    thread_id: str | None = None,
    resume: bool = True,
    run_id: str | None = None,
    claim_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Take the agent's next turn (at `place` and thread, when given): `{<noun>, resumed}`, or
    None. With `run_id` and `resume`, or a repeated `claim_id`, the turn it already holds comes
    back, lease renewed."""
    k = _KINDS[kind]
    if thread_id and not place:
        raise Invalid(f"thread_id goes with {k.place}")
    seconds = work.lease_seconds(lease)
    now = now or utcnow()
    with apply_change(session, actor) as cx:
        if run_id:
            if not resume or not place:
                raise Invalid(f"run_id resume requires resume=true and {k.place}")
            held = _held(k, session, actor, place, thread_id, now, run_id)
            held.until = now + timedelta(seconds=seconds)
            return {k.noun: k.view(session, held), "resumed": True}
        if claim_id:
            existing = _claimed_by_id(k, session, actor.account_id, claim_id, place, thread_id, now)
            if existing is not None:
                existing.until = now + timedelta(seconds=seconds)
                return {k.noun: k.view(session, existing), "resumed": True}
        rows = session.scalars(
            _pending(k, _mine(k, actor.account_id, place, thread_id)).execution_options(
                populate_existing=True
            )
        ).all()
        if not rows:
            return None
        own = _own_access(session, actor.account_id)
        caller = access.current(session)
        for row in rows:
            at = getattr(row, k.place)
            name = _name(k, session, at)
            reason = _unanswerable(k, session, own, row, name)
            if reason is not None:
                _drop(k, cx, session, row, name, reason)
                continue
            if caller is not None and k.level(session, caller, at) < access.COMMENT:
                continue  # this token cannot answer there; another of the agent's may
            row.run_id = secrets.token_urlsafe(32)
            row.claimed_at = now
            row.until = now + timedelta(seconds=seconds)
            setattr(row, k.taken, getattr(row, k.latest))
            cx.record(
                k.turn_event,
                subject_id=k.subject(row),
                after=_after(
                    k,
                    row,
                    name,
                    "started",
                    run_digest=work._digest(row.run_id),
                    **({"claim_id": claim_id} if claim_id else {}),
                ),
                covers=[row],
            )
            return {k.noun: k.view(session, row), "resumed": False}
    return None


def _unanswerable(
    k: _Kind, session: Session, own: access.Access | None, row: Any, name: str | None
) -> str | None:
    """Why the agent can never answer the turn in `row`, or None."""
    if name is None:
        return "gone"
    if own is None or k.level(session, own, getattr(row, k.place)) < access.COMMENT:
        return "no_access"
    if isinstance(row, ChatWake) and own.role == Role.guest:
        # An edit can hide the message (or the thread it is in) after it woke the agent.
        with access.unrestricted(session):
            hidden = session.scalar(
                select(Message.id)
                .where(
                    Message.id.in_([i for i in (row.message_id, row.thread_id) if i]),
                    Message.members_only.is_(True),
                )
                .limit(1)
            )
        if hidden is not None:
            return "hidden"
    return None


def _drop(k: _Kind, cx: Change, session: Session, row: Any, name: str | None, reason: str) -> None:
    """End a turn nobody can take (`state: dropped`): the board's "will answer" line clears."""
    after = _after(k, row, name, "dropped", reason=reason)
    subject = k.subject(row)
    session.delete(row)
    # The agent may no longer write there, which is why the turn goes: dropping it follows from
    # that (like `Change.derive`), so the caller's write check does not apply.
    with access.unrestricted(session):
        cx.record(k.turn_event, subject_id=subject, after=after, covers=[row])


def _held(
    k: _Kind,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    now: datetime,
    run_id: str | None = None,
) -> Any:
    row = session.get(k.model, (actor.account_id, place, _key(thread_id)), populate_existing=True)
    if row is None or not live(row, now):
        raise Conflict(
            f"you hold no open turn {k.where(place, thread_id)}: take it with /work/next first"
        )
    if not run_id or not row.run_id or not secrets.compare_digest(run_id, row.run_id):
        raise Conflict(f"current run_id proof required for {k.noun} turn")
    access.check_object(session, row)
    k.check_held(session, row)
    return row


def heartbeat(
    kind: str,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    *,
    lease: int | None = None,
    now: datetime | None = None,
    run_id: str | None = None,
) -> Any:
    """Keep the turn: the lease runs `lease` seconds from now. No event (bookkeeping)."""
    k = _KINDS[kind]
    seconds = work.lease_seconds(lease)
    now = now or utcnow()
    with apply_change(session, actor):
        row = _held(k, session, actor, place, thread_id, now, run_id)
        row.until = now + timedelta(seconds=seconds)
    return row


def end(kind: str, cx: Change, session: Session, row: Any, state: str, **extra: Any) -> bool:
    """End the turn: the row goes, unless a mention arrived while it was open (then it is
    pending again, `after.pending` true, and the next take answers it). One event."""
    k = _KINDS[kind]
    name = _name(k, session, getattr(row, k.place))  # read before the row changes
    pending = _waiting(k, row)
    after = _after(k, row, name, state, **extra)
    after["pending"] = pending
    subject = k.subject(row)
    if pending:
        _reset(k, row)
    else:
        session.delete(row)
    cx.record(k.turn_event, subject_id=subject, after=after, covers=[row])
    return pending


def finish(
    kind: str,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    *,
    outcome: str,
    run_id: str | None = None,
    reply: str | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """End the turn with its proof. `done` with `reply` posts it in the turn's place.
    `done` without a reply, or `release`, posts nothing. Returns
    `{<reply_key>, pending}`; an identical retry returns the same result (the receipt is the
    event that settled the turn, so it survives the row)."""
    k = _KINDS[kind]
    if outcome not in OUTCOMES:
        raise Invalid(f"outcome must be one of {', '.join(OUTCOMES)}")
    now = now or utcnow()
    note = (note or "").strip() or None
    payload = {
        k.place: place,
        "thread_id": thread_id,
        "outcome": outcome,
        "reply": reply,
        "note": note,
    }
    with apply_change(session, actor) as cx:
        k.require(session, place)
        receipt = work._receipt(session, actor, k.turn_event, run_id, payload)
        if receipt is not None:
            return receipt["result"]
        row = _held(k, session, actor, place, thread_id, now, run_id)
        posted, view = None, None
        if outcome == "done" and reply and reply.strip():
            posted, view = k.post(session, actor, row, place, thread_id, reply)
        result = jsonable_encoder({k.reply_key: view, "pending": _waiting(k, row)})
        end(
            kind,
            cx,
            session,
            row,
            "done" if outcome == "done" else "released",
            note=note,
            reply_id=posted.id if posted is not None else None,
            run_digest=work._digest(run_id),
            request_digest=work._digest(payload),
            result=result,
        )
    return result


def reconcile(
    kind: str,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    *,
    run_id: str,
    state: str,
    evidence: str,
) -> dict[str, Any]:
    """Unlock a quarantined turn once its agent confirms the remote run's terminal state with
    its proof (`stopped` or `completed`), or put a live turn straight into reconciliation hold
    when local stop could not verify remote termination (`unknown`)."""
    k = _KINDS[kind]
    if state not in ("stopped", "completed", "unknown") or not evidence.strip():
        raise Invalid("state ('stopped', 'completed' or 'unknown') and evidence required")
    payload = {
        k.place: place,
        "thread_id": thread_id,
        "state": state,
        "evidence": evidence,
        "reconcile": True,
    }
    with apply_change(session, actor) as cx:
        k.require(session, place)
        if state != "unknown":
            receipt = work._receipt(session, actor, k.turn_event, run_id, payload)
            if receipt is not None:
                return {"reconciled": True}
        row = session.get(
            k.model, (actor.account_id, place, _key(thread_id)), populate_existing=True
        )
        if row is None or not row.run_id or not secrets.compare_digest(row.run_id, run_id):
            raise Conflict("current run proof required for reconciliation")
        access.check_object(session, row)
        if state == "unknown":
            name = _name(k, session, place)
            row.until = None
            cx.record(
                k.turn_event,
                subject_id=k.subject(row),
                after=_after(
                    k,
                    row,
                    name,
                    "expired",
                    reconciliation_required=True,
                    runtime_state="unknown",
                    evidence=evidence,
                    run_digest=work._digest(run_id),
                    hold_request_digest=work._digest(payload),
                ),
                covers=[row],
            )
            return {"reconciled": False, "reconciliation_required": True}
        end(
            kind,
            cx,
            session,
            row,
            "released",
            reconciled=True,
            runtime_state=state,
            evidence=evidence,
            run_digest=work._digest(run_id),
            request_digest=work._digest(payload),
        )
    return {"reconciled": True}


def retain_late_result(
    kind: str,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    *,
    run_id: str,
    outcome: str,
    reply: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Durably retain a late turn result after its lease expired or was settled (409 on finish),
    without posting unreviewed text into the live channel or doc."""
    k = _KINDS[kind]
    if outcome not in OUTCOMES:
        raise Invalid(f"outcome must be one of {', '.join(OUTCOMES)}")
    reply_clean = (reply or "").strip() or None
    note_clean = (note or "").strip() or None
    digest = work._digest(run_id)
    payload = {
        k.place: place,
        "thread_id": thread_id,
        "outcome": outcome,
        "reply": reply_clean,
        "note": note_clean,
        "late_result": True,
    }
    with apply_change(session, actor) as cx:
        k.require(session, place)
        started = session.scalar(
            select(Event)
            .where(
                Event.type == k.turn_event,
                Event.actor_id == actor.account_id,
                Event.after_json["state"].as_string() == "started",
                Event.after_json["run_digest"].as_string() == digest,
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
        row = session.get(
            k.model, (actor.account_id, place, _key(thread_id)), populate_existing=True
        )
        matches_row = (
            row is not None and bool(row.run_id) and secrets.compare_digest(row.run_id, run_id)
        )
        if started is None and not matches_row:
            raise Conflict("run proof does not match any turn started by this account")
        existing = session.scalar(
            select(Event)
            .where(
                Event.type == k.turn_event,
                Event.actor_id == actor.account_id,
                Event.after_json["run_digest"].as_string() == digest,
                Event.after_json["late_result"].as_boolean().is_(True),
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
        if existing is not None:
            if (existing.after_json or {}).get("late_request_digest") != work._digest(payload):
                raise Conflict("late result already retained with a different payload")
            return {"retained": True}
        name = _name(k, session, place)
        subject = (
            k.subject(row)
            if row is not None
            else (started.subject_id if started is not None else place)
        )
        after = {
            k.place: place,
            f"{k.place}_name" if kind == "chat" else "title": name,
            "thread_id": thread_id or None,
            "agent": actor.account_id,
            "state": "released",
            "pending": _waiting(k, row) if matches_row else False,
            "late_result": True,
            "outcome": outcome,
            **({"reply": reply_clean} if reply_clean else {}),
            **({"note": note_clean} if note_clean else {}),
            "run_digest": digest,
            "late_request_digest": work._digest(payload),
        }
        cx.record(k.turn_event, subject_id=subject, after=after)
    return {"retained": True}


def clear(
    kind: str,
    session: Session,
    actor: Actor,
    place: str,
    thread_id: str | None,
    *,
    agent_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """A person's confirmation that an agent's expired turn there is over (the runner lost its
    proof, crashed or was replaced). Only a person who may comment there, only an expired turn:
    a live one ends when the agent finishes or its lease runs out, and an agent settles its own
    with `reconcile`. Returns `{cleared, pending}`; `pending` true when a mention waited in the
    turn and the agent's next take answers it."""
    k = _KINDS[kind]
    now = now or utcnow()
    with apply_change(session, actor) as cx:
        k.require(session, place)
        me = session.get(Account, actor.account_id)
        if me is None or me.kind != AccountKind.person:
            raise Forbidden(
                "only a person clears an agent's expired turn; an agent reconciles its own "
                "with its run proof"
            )
        guests.refuse_guest(session, actor.account_id, session.get(Account, agent_id))
        row = session.get(k.model, (agent_id, place, _key(thread_id)), populate_existing=True)
        if row is None or row.claimed_at is None:
            raise Conflict(f"no expired turn {k.where(place, thread_id)} to clear")
        if live(row, now):
            raise Conflict(
                "the turn is live: it ends when the agent finishes or its lease runs out"
            )
        pending = end(
            kind,
            cx,
            session,
            row,
            "released",
            reconciled=True,
            runtime_state="stopped",
            evidence=f"{me.handle} cleared the expired turn",
            run_digest=work._digest(row.run_id) if row.run_id else None,
        )
    return {"cleared": True, "pending": pending}


def fold(kind: str, cx: Change, row: Any, name: str | None, now: datetime, by: str) -> bool:
    """A new mention on an existing turn row, inside the mention's change (no reads here: the
    caller has read everything first). True when it joins a live turn (`queued`: the next take
    answers it if that run ends without seeing it). Otherwise the row is made pending and the
    mention wakes the agent; a turn whose lease ran out is settled first (`state: released`,
    `reconciled`, by the mention's author), so a run that is gone never swallows it."""
    k = _KINDS[kind]
    if row.claimed_at is None:
        return False
    if live(row, now):
        return True
    after = _after(
        k,
        row,
        name,
        "released",
        reconciled=True,
        evidence=f"{by} mentioned the agent again after the turn's lease ran out",
        run_digest=work._digest(row.run_id) if row.run_id else None,
    )
    after["pending"] = True
    cx.record(k.turn_event, subject_id=k.subject(row), after=after, covers=[row])
    _reset(k, row)
    return False


def wake_mentioned(
    kind: str,
    cx: Change,
    session: Session,
    handles: list[str],
    place: str,
    place_name: str | None,
    thread_key: str,
    *,
    can_wake: Callable[[Account, Account], bool],
    make_row: Callable[[Account, Account, datetime], Any],
    update_row: Callable[[Any, Account, bool], None],
    event_name: str,
    subject_id: str,
    after: dict[str, Any],
    list_id: str | None = None,
) -> None:
    """Wake every reachable push agent among `handles` for `kind` at `(place, thread_key)`,
    unless the poster is missing or an agent. Reads everything before mutating any wake row.
    When an agent has active paired connections that do not support `kind` (or `list_id`),
    surfaces a `capability_mismatches` entry instead of queuing an undeliverable wake."""
    if not handles:
        return
    poster = session.get(Account, cx.actor.account_id)
    if poster is None or poster.kind == AccountKind.agent:
        return
    agents = [
        a
        for a in session.scalars(
            select(Account).where(
                Account.handle.in_(handles),
                Account.kind == AccountKind.agent,
                Account.disabled_at.is_(None),
            )
        )
        if (a.wake or "push") == "push"
        and guests.may_reach(session, poster.id, a)
        and can_wake(poster, a)
    ]
    if not agents:
        return
    agents.sort(key=lambda a: a.id)
    k, now = _KINDS[kind], utcnow()
    if list_id is None and kind == "chat" and place.startswith("list:"):
        list_id = place.partition(":")[2] or None
    from slate.service import connections  # noqa: PLC0415

    deliverable: list[Account] = []
    mismatches: list[dict[str, Any]] = []
    for a in agents:
        mismatch = connections.dispatch_mismatch(session, a.id, kind, list_id=list_id, now=now)
        if mismatch is not None:
            mismatches.append({**mismatch, "handle": a.handle})
        else:
            deliverable.append(a)
    # Every read first: a query after the first row changes would flush it uncovered.
    rows = (
        {
            r.account_id: r
            for r in session.scalars(
                select(k.model).where(
                    k.model.account_id.in_([a.id for a in deliverable]),
                    getattr(k.model, k.place) == place,
                    k.model.thread_id == thread_key,
                )
            )
        }
        if deliverable
        else {}
    )
    woken: list[str] = []
    queued: list[str] = []
    covers: list[Any] = []
    for a in deliverable:
        row = rows.get(a.id)
        if row is None:
            row = make_row(a, poster, now)
            session.add(row)
            woken.append(a.id)
        else:
            joins = fold(kind, cx, row, place_name, now, poster.handle)
            update_row(row, poster, joins)
            (queued if joins else woken).append(a.id)
        covers.append(row)
    payload = {**after, "for": woken, "queued": queued}
    if mismatches:
        payload["capability_mismatches"] = mismatches
    cx.record(
        event_name,
        subject_id=subject_id,
        after=payload,
        covers=covers,
    )


# --- the scheduler -------------------------------------------------------------------------


def expire(kind: str, session: Session, now: datetime) -> int:
    """Scheduler hook: end every turn whose lease ran out (`state: expired`, actor `slate`,
    `reconciliation_required`; the row stays claimed), then drop the turns nobody can take any
    more. Returns how many turns it ended or dropped."""
    k = _KINDS[kind]
    from slate.service.due import system_actor  # noqa: PLC0415

    rows = session.scalars(
        select(k.model).where(k.model.claimed_at.is_not(None), k.model.until < now)
    ).all()
    ended = 0
    actor = system_actor(session) if rows else None
    for row in rows:
        with apply_change(session, actor) as cx:
            pk = (row.account_id, getattr(row, k.place), row.thread_id)
            fresh = session.get(k.model, pk, populate_existing=True)
            if fresh is None or fresh.until is None or fresh.until >= now:
                continue
            name = _name(k, session, pk[1])
            fresh.until = None
            cx.record(
                k.turn_event,
                subject_id=k.subject(fresh),
                after=_after(k, fresh, name, "expired", reconciliation_required=True),
                covers=[fresh],
            )
        ended += 1
    return ended + _sweep(k, session, now)


def _sweep(k: _Kind, session: Session, now: datetime) -> int:
    """Drop the pending and expired turns whose agent can no longer answer there (its share was
    lowered or removed, the place is gone). Unseen by the agent, they would wait forever."""
    from slate.service.due import system_actor  # noqa: PLC0415

    rows = session.scalars(
        select(k.model).where(or_(k.model.claimed_at.is_(None), k.model.until.is_(None)))
    ).all()
    seen: dict[str, access.Access | None] = {}
    dropped = 0
    actor = system_actor(session) if rows else None
    for row in rows:
        if row.account_id not in seen:
            seen[row.account_id] = _own_access(session, row.account_id)
        pk = (row.account_id, getattr(row, k.place), row.thread_id)
        name = _name(k, session, pk[1])
        reason = _unanswerable(k, session, seen[row.account_id], row, name)
        if reason is None:
            continue
        with apply_change(session, actor) as cx:
            fresh = session.get(k.model, pk, populate_existing=True)
            if fresh is None or live(fresh, now):
                continue
            _drop(k, cx, session, fresh, name, reason)
        dropped += 1
    return dropped


# Chat mentions and replies

TURN_MESSAGES = 20


def _channel_name(session: Session, key: str) -> str | None:
    try:
        return chat.parse_channel(session, key).name
    except (NotFound, Invalid):
        return None


def _chat_view(session: Session, row: ChatWake) -> dict[str, Any]:
    """What the runner hands the agent: where, which mention, and the recent messages it may
    read (the thread, or the newest top-level messages of the channel). `message_id` is the
    mention this turn covers (`taken_id` once taken): a mention that arrives while the turn is
    open is in `messages` already, and is the next turn's own `message_id` if the reply does
    not cover it."""
    ch = chat.parse_channel(session, row.channel)
    msg = chat.get_message(session, row.taken_id or row.message_id)
    if row.thread_id:
        msgs = chat.thread(session, row.thread_id)
    else:
        msgs = chat.messages(session, row.channel, limit=TURN_MESSAGES)
    said = {m.id: m.author_id for m in [*msgs, msg]}
    authors = comments.authors_of(session, list(said.values()))
    authorizes = comments.typed_in_charge(
        session,
        row.account_id,
        said,
        types=("message.posted", "message.edited"),
        written_id=Event.subject_id,
    )
    views = {}
    for v in chat.message_views(session, [*msgs, msg]):
        handle, kind = authors.get(v["author_id"], (None, None))
        views[v["id"]] = {
            **v,
            "author_handle": handle,
            "author_kind": kind,
            "authorizes": v["id"] in authorizes,
        }
    return {
        "channel": ch.key,
        "channel_name": ch.name,
        "thread_id": row.thread_id or None,
        "message_id": msg.id,
        "since_id": row.since_id,
        "message": views[msg.id],
        "messages": [views[m.id] for m in msgs],
        "lease": lease_view(row),
    }


def _require_chat_comment(session: Session, channel: str) -> None:
    chat.parse_channel(session, channel)
    a = access.current(session)
    if a is not None and a.channel_level(channel) < access.COMMENT:
        raise Forbidden("comment access required")


def _not_archived(session: Session, row: ChatWake) -> None:
    if chat.parse_channel(session, row.channel).archived:
        raise Conflict("channel is archived; stop execution")


def _chat_where(channel: str, thread_id: str | None) -> str:
    return f"in {channel}" + (f" thread {thread_id}" if thread_id else "")


def _post_chat(
    session: Session, actor: Actor, row: ChatWake, channel: str, thread_id: str | None, text: str
) -> tuple[Message, dict[str, Any]]:
    posted = chat.post(session, actor, channel, body_md=text, parent_id=thread_id)
    return posted, chat.message_views(session, [posted])[0]


# Page mentions and replies

SECTION_MAX = 8000
_HEADING = re.compile(r"^(#{1,6})\s")


def _doc_level(session: Session, agent: Account, doc: Doc | str) -> int:
    """The agent's own access to the doc, not the poster's (whose filter would shape it)."""
    with access.unrestricted(session):
        a = access.compute(session, agent)
        return a.doc_level(access.doc_place(session, doc))


# --- the wake -------------------------------------------------------------------------------


def on_doc_mentioned(
    cx: Change,
    session: Session,
    doc: Doc,
    handles: list[str],
    *,
    comment: DocComment | None = None,
    excerpt: str = "",
    excerpts: dict[str, str] | None = None,
    anchors: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Wake every push agent among `handles` that may comment on `doc`, unless the poster is an
    agent. `comment` is the mentioning comment (None for a mention in the page body). One
    `doc.mentioned_agent` event when anyone is woken or queued. A guest never wakes a workspace
    agent (service/guests.py)."""
    handles = guests.reachable_handles(session, cx.actor.account_id, handles)
    thread_key = (comment.parent_id or comment.id) if comment is not None else ""
    comment_id = comment.id if comment is not None else None
    short_excerpt = excerpt[:200]
    per_handle = {h: (excerpts or {}).get(h, short_excerpt)[:200] for h in handles}
    handle_by_id = (
        dict(
            session.execute(
                select(Account.id, Account.handle).where(Account.handle.in_(handles))
            ).all()
        )
        if handles
        else {}
    )

    def _excerpt_for(account_id: str) -> str:
        h = handle_by_id.get(account_id)
        return per_handle.get(h, short_excerpt) if h else short_excerpt

    def _update(row: DocWake, poster: Account, _joins: bool) -> None:
        row.comment_id, row.by_id, row.excerpt = comment_id, poster.id, _excerpt_for(row.account_id)
        row.mention_no = (row.mention_no or 0) + 1

    event_after: dict[str, Any] = {
        "doc_id": doc.id,
        "title": doc.title,
        "thread_id": thread_key or None,
        "comment_id": comment_id,
        "excerpt": short_excerpt,
    }
    if excerpts:
        event_after["excerpts"] = {h: v[:200] for h, v in excerpts.items() if h in per_handle}
    if anchors:
        event_after["anchors"] = {h: v for h, v in anchors.items() if h in per_handle}

    wake_mentioned(
        "doc",
        cx,
        session,
        handles,
        doc.id,
        doc.title,
        thread_key,
        can_wake=lambda _poster, a: _doc_level(session, a, doc) >= access.COMMENT,
        make_row=lambda a, poster, now: DocWake(
            account_id=a.id,
            doc_id=doc.id,
            thread_id=thread_key,
            mention_no=1,
            created_at=now,
            comment_id=comment_id,
            by_id=poster.id,
            excerpt=_excerpt_for(a.id),
        ),
        update_row=_update,
        event_name="doc.mentioned_agent",
        subject_id=doc.id,
        after=event_after,
        list_id=doc.list_id,
    )


# --- the turn -------------------------------------------------------------------------------


def section_around(body: str, needle: str | None) -> str:
    """The heading section of `body` that holds `needle` (case-insensitive), else the start of
    the body; at most SECTION_MAX characters, centred on the needle when it is longer."""
    lines = (body or "").splitlines()
    if not lines:
        return ""
    if needle and needle.startswith("@"):
        pat = re.compile(rf"(?<![\w@]){re.escape(needle)}(?![\w-])", re.IGNORECASE)
        at = next((i for i, ln in enumerate(lines) if pat.search(ln)), None)
    else:
        low = needle.lower() if needle else None
        at = next((i for i, ln in enumerate(lines) if low and low in ln.lower()), None)
    if at is None:
        return "\n".join(lines)[:SECTION_MAX]
    start, level = 0, 7
    for i in range(at, -1, -1):
        m = _HEADING.match(lines[i])
        if m:
            start, level = i, len(m.group(1))
            break
    end = len(lines)
    for i in range(start + 1, len(lines)):
        m = _HEADING.match(lines[i])
        if m and len(m.group(1)) <= level:
            end = i
            break
    text = "\n".join(lines[start:end])
    if len(text) <= SECTION_MAX:
        return text
    offset = sum(len(ln) + 1 for ln in lines[start:at])
    lo = max(0, min(offset - SECTION_MAX // 2, len(text) - SECTION_MAX))
    return text[lo : lo + SECTION_MAX]


def _path(session: Session, doc: Doc) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen = {doc.id}
    cur = session.get(Doc, doc.parent_id) if doc.parent_id else None
    while cur is not None and cur.id not in seen:
        out.append({"id": cur.id, "title": cur.title})
        seen.add(cur.id)
        cur = session.get(Doc, cur.parent_id) if cur.parent_id else None
    return list(reversed(out))


def _file_turn_context(
    session: Session, doc: Doc, root: DocComment | None
) -> dict[str, Any] | None:
    """Revision identity, pinned/current status, file metadata and authorized retrieval
    instructions for a file-doc turn."""
    from slate.service import doc_files  # noqa: PLC0415

    if doc.kind != "file":
        return None
    revisions = doc_files.revisions_of(session, doc.id)
    current_rev = revisions[0] if revisions else None
    pinned_no = doc.pinned_revision_no
    pinned_rev = next((r for r in revisions if r.revision_no == pinned_no), None)
    target_no = (
        root.anchor_revision
        if root is not None and root.anchor_revision
        else (pinned_no or (current_rev.revision_no if current_rev else None))
    )
    target_rev = next((r for r in revisions if r.revision_no == target_no), None) or current_rev
    if target_rev is None:
        return {
            "revision_id": None,
            "revision_no": None,
            "filename": None,
            "content_type": None,
            "size": None,
            "note": None,
            "has_text": False,
            "is_current": False,
            "is_pinned": False,
            "current_revision_no": None,
            "current_revision_id": None,
            "pinned_revision_no": pinned_no,
            "pinned_revision_id": None,
            "pinned_note": doc.pinned_note,
            "url": None,
            "retrieval": None,
        }
    url = f"/api/v1/doc-files/{target_rev.id}"
    return {
        "revision_id": target_rev.id,
        "revision_no": target_rev.revision_no,
        "filename": target_rev.filename,
        "content_type": target_rev.content_type,
        "size": target_rev.size,
        "note": target_rev.note,
        "has_text": bool(getattr(target_rev, "has_text", False)),
        "is_current": current_rev is not None and target_rev.revision_no == current_rev.revision_no,
        "is_pinned": pinned_no is not None and target_rev.revision_no == pinned_no,
        "current_revision_no": current_rev.revision_no if current_rev else None,
        "current_revision_id": current_rev.id if current_rev else None,
        "pinned_revision_no": pinned_no,
        "pinned_revision_id": pinned_rev.id if pinned_rev else None,
        "pinned_note": doc.pinned_note,
        "url": url,
        "retrieval": {
            "endpoint": f"GET {url}",
            "download_endpoint": f"GET {url}?download=true",
            "revisions_endpoint": f"GET /api/v1/docs/{doc.id}/revisions",
            "auth": "Send your agent token in the Authorization: Bearer header",
        },
    }


def _review_anchor(
    root: DocComment | None, comments: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Exact review selection coordinates (page span or file page/x/y spot) for a turn."""
    if root is None:
        return None
    anchor_fields = (
        "anchor_quote",
        "anchor_start",
        "anchor_end",
        "anchor_page",
        "anchor_x",
        "anchor_y",
    )
    has_coords = any(getattr(root, f) is not None for f in anchor_fields)
    if not has_coords:
        return None
    root_view = next((c for c in comments if c["id"] == root.id), None)
    raw = {
        "surface": root.surface,
        "quote": root.anchor_quote,
        "start": root.anchor_start,
        "end": root.anchor_end,
        "page": root.anchor_page,
        "x": root.anchor_x,
        "y": root.anchor_y,
        "revision": root.anchor_revision,
        "page_revision": root.anchor_page_revision,
        "outdated": root_view.get("outdated") if root_view else None,
    }
    return {k: v for k, v in raw.items() if v is not None}


def _doc_view(session: Session, row: DocWake) -> dict[str, Any]:
    """What the runner hands the agent: the page, where on it, which mention, the thread's
    comments (oldest first) and what the agent may do there."""
    from slate.service import doc_threads  # noqa: PLC0415 (doc_threads calls this module)

    doc = session.get(Doc, row.doc_id)
    agent = session.get(Account, row.account_id)
    by = session.get(Account, row.by_id)
    thread: list[DocComment] = []
    if row.thread_id:
        thread = list(
            session.scalars(
                select(DocComment)
                .where(
                    DocComment.doc_id == doc.id,
                    or_(DocComment.id == row.thread_id, DocComment.parent_id == row.thread_id),
                )
                .order_by(DocComment.created_at, DocComment.id)
            )
        )
    authorizes = comments.typed_in_charge(
        session,
        row.account_id,
        {c.id: c.author_id for c in thread},
        types=("doc.commented", "doc.comment_edited"),
        written_id=func.coalesce(
            func.json_extract(Event.after_json, "$.comment_id"),
            func.json_extract(Event.after_json, "$.id"),
        ),
    )
    said = [
        {**v, "authorizes": v["id"] in authorizes}
        for v in (doc_threads.views(session, doc, thread) if thread else [])
    ]
    root = thread[0] if thread and thread[0].id == row.thread_id else None
    if doc.kind == "file":
        section = (
            section_around(doc.body_md, f"@{agent.handle}" if agent else None)
            if row.comment_id is None and doc.body_md
            else ""
        )
    elif root is not None and root.anchor_quote:
        section = section_around(doc.body_md, root.anchor_quote)
    else:
        section = section_around(doc.body_md, f"@{agent.handle}" if agent else None)
    level = _doc_level(session, agent, doc) if agent else 0
    return {
        "doc_id": doc.id,
        "title": doc.title,
        "kind": doc.kind,
        "path": _path(session, doc),
        "thread_id": row.thread_id or None,
        "comment_id": row.comment_id,
        "mention": {
            "excerpt": row.excerpt,
            "by_id": row.by_id,
            "by_handle": by.handle if by else None,
            "by_kind": by.kind.value if by else None,
            "comment": next((c for c in said if c["id"] == row.comment_id), None),
        },
        "file": _file_turn_context(session, doc, root),
        "anchor": _review_anchor(root, said),
        "section_md": section,
        "body_chars": len(doc.body_md or ""),
        "comments": said,
        "may": {"reply": True, "edit": doc.kind == "page" and level >= access.EDIT},
        "lease": lease_view(row),
    }


def _title(session: Session, doc_id: str) -> str | None:
    return session.scalar(select(Doc.title).where(Doc.id == doc_id))


def _require_doc_comment(session: Session, doc_id: str) -> None:
    from slate.service import doc_pages  # noqa: PLC0415

    doc = doc_pages.get_doc(session, doc_id)
    a = access.current(session)
    if a is not None and a.doc_level(access.doc_place(session, doc)) < access.COMMENT:
        raise Forbidden("comment access required")


def _doc_where(doc_id: str, thread_id: str | None) -> str:
    return f"on doc {doc_id}" + (f" thread {thread_id}" if thread_id else "")


def _post_doc(
    session: Session, actor: Actor, row: DocWake, doc_id: str, thread_id: str | None, text: str
) -> tuple[DocComment, dict[str, Any]]:
    from slate.service import doc_threads  # noqa: PLC0415

    posted = doc_threads.add_comment(
        session, actor, doc_id, body_md=text, parent_id=row.thread_id or None
    )
    return posted, doc_threads.view(session, posted)


_KINDS = {
    "chat": _Kind(
        noun="chat",
        model=ChatWake,
        place="channel",
        turn_event="message.agent_turn",
        latest="message_id",
        taken="taken_id",
        order=("since_id",),
        name=_channel_name,
        after=lambda row, name: {
            "channel": row.channel,
            "channel_name": name,
            "message_id": row.taken_id or row.message_id,
        },
        subject=lambda row: row.taken_id or row.message_id,
        view=_chat_view,
        level=lambda session, a, channel: a.channel_level(channel),
        where=_chat_where,
        require=_require_chat_comment,
        post=_post_chat,
        reply_key="message",
        check_held=_not_archived,
    ),
    "doc": _Kind(
        noun="doc",
        model=DocWake,
        place="doc_id",
        turn_event="doc.agent_turn",
        latest="mention_no",
        taken="taken_no",
        order=("created_at", "doc_id"),
        name=_title,
        after=lambda row, title: {
            "doc_id": row.doc_id,
            "title": title,
            "comment_id": row.comment_id,
        },
        subject=lambda row: row.doc_id,
        view=_doc_view,
        level=lambda session, a, doc_id: a.doc_level(access.doc_place(session, doc_id)),
        where=_doc_where,
        require=_require_doc_comment,
        post=_post_doc,
        reply_key="comment",
    ),
}
