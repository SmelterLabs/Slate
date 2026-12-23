"""Decide which chat mentions wake an agent and record those wakes with the message."""

from __future__ import annotations

from functools import partial
from typing import Any

from sqlalchemy.orm import Session

from slate.models import Account, AccountKind, ChatWake, Message, Role
from slate.service import access, chat, guests, turns
from slate.service.core import Actor

# The board's end-to-end harness advances chat leases through this binding.
expire = partial(turns.expire, "chat")


def _chat_can_post(session: Session, agent: Account, channel: str) -> bool:
    """May this agent read and post in the channel? Computed for the agent itself, not for
    whoever is posting now (whose filter would otherwise shape the answer)."""
    with access.unrestricted(session):
        a = access.compute(session, agent)
    return a.channel_level(channel) >= access.COMMENT


def _chat_reaches(session: Session, poster: Account, agent: Account, msg: Message) -> bool:
    """A project's guests talk with the project's own agent, never a workspace agent (a guest's
    `@my-agent` wakes nothing), and neither does a token limited to some lists: the agent would
    answer it with everything it reads itself. A members-only message never wakes a guest agent,
    which could not read it."""
    caller = access.caller(session)
    confined = caller is not None and caller.limited and not caller.general
    if guests.workspace_agent(agent) and (poster.role == Role.guest or confined):
        return False
    return not (msg.members_only and agent.role == Role.guest)


# --- the wake -------------------------------------------------------------------------------


def on_posted(
    cx: Any, session: Session, actor: Actor, msg: Message, mentions: list[str], ch: chat.Channel
) -> None:
    """After `message.posted` in the same change: a person's mentions wake agents; an agent's
    post answers its open turn there."""
    poster = session.get(Account, actor.account_id)
    if poster is not None and poster.kind == AccountKind.agent:
        _answered(cx, session, actor, msg)
        return
    on_mentioned(cx, session, actor, msg, mentions, ch)


def on_mentioned(
    cx: Any, session: Session, actor: Actor, msg: Message, handles: list[str], ch: chat.Channel
) -> None:
    """Wake every push agent among `handles` that may post in `ch`, unless the poster is an
    agent. One `message.mentioned_agent` event when anyone is woken or queued."""
    thread_key = msg.parent_id or ""

    def _update(row: ChatWake, _poster: Account, joins: bool) -> None:
        if joins and row.taken_id is not None and row.since_id <= row.taken_id:
            row.since_id = msg.id
        row.message_id = msg.id

    turns.wake_mentioned(
        "chat",
        cx,
        session,
        handles,
        ch.key,
        ch.name,
        thread_key,
        can_wake=lambda poster, a: (
            _chat_can_post(session, a, ch.key) and _chat_reaches(session, poster, a, msg)
        ),
        make_row=lambda a, _p, now: ChatWake(
            account_id=a.id,
            channel=ch.key,
            thread_id=thread_key,
            message_id=msg.id,
            since_id=msg.id,
            created_at=now,
        ),
        update_row=_update,
        event_name="message.mentioned_agent",
        subject_id=msg.id,
        after={
            "channel": ch.key,
            "channel_name": ch.name,
            "thread_id": msg.parent_id,
            "message_id": msg.id,
        },
    )


def _answered(cx: Any, session: Session, actor: Actor, msg: Message) -> None:
    row = session.get(ChatWake, (actor.account_id, msg.channel, msg.parent_id or ""))
    if row is None or row.claimed_at is None or row.run_id is not None:
        return
    turns.end("chat", cx, session, row, "done", reply_id=msg.id)
