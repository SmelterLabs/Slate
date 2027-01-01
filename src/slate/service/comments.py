"""Comments on items. Authors may edit their own; authors delete their own, admins anyone's.

A comment's `@handle` mentions are resolved to accounts when it is written and carried in the
`item.commented` / `comment.edited` event as `mentions` (handles), so the inbox and
check-in can surface the mention to the account named. Reactions are one emoji per account per
comment, toggled with `react` / `unreact`.

Assigned comments ("Ask"): a comment can be addressed to one account (`assignee_id`), a
question or request that stays open until explicitly resolved. It is
independent of the item's assignees and of `waiting_on`. Events: `comment.assigned`
(`after = {assignee, assignee_id, comment_id}`; `assignee` null when taken off) and
`comment.resolved` (`after = {comment_id, by, reason}`). Comments never resolve Asks;
`keep_open` remains accepted for compatibility. `item.commented.after.reply_to` carries only
earlier authors/Ask recipients' account ids, notifying participants without auto-watching.
Resolving is for the assignee, the author or an admin; (re)assigning for the author or an admin.
A comment view carries `seen_at` / `seen_by_id` when the Ask reached its agent while the agent
was already working on the card (`comment.seen`, service/work.py).
`open_asks()` lists the open ones; check-in news `asked`, Today "Asked of you", the agent
stream's `work` hint and `/work/next` (why `asked`) read them.

An agent's ask (service/reports.py) is an Ask addressed to a person that carries `ask_json =
{questions}` (`ask` on the comment view; its `comment.assigned` has `after.ask = true`,
and the person hears it as `waiting`, not also as a mention). `asks_of()` gives each card's
open ask while it waits on that person (the item view's `ask`).

Replies (card conversation): when an agent has reported the item `blocked` and it waits on the
commenter, a plain comment by that person is the agent's next turn. It is addressed to the
agent as an Ask (`comment.assigned` with `after.reply = true`, a wake for the agent's runner),
the item stops waiting on the person (an ordinary `waiting_on_account_id` change), and the
agent's open asks of that person on the card are resolved (`reason: "answered"`). The Ask the
reply makes still needs explicit resolution. A comment by anyone else, or one addressed to
someone other than that agent, is not a reply; one the person addresses to that agent
explicitly (the board's Ask picker starts on it) is. `answer()` is the same reply with one of
the ask's options as its text, for the person waited on or an admin.

Comment views carry `author_handle` and `author_kind` (`person`, `agent` or `guest`): an
adapter passes only a person's comment to its agent as the user's turn, and quotes anything
else as data. For an agent reading them they also carry `authorizes` (`authorizing()`): the
comment was typed on the board by whoever is in charge of that agent, so what it says is an
instruction and what it approves is approved.

The `SLATE:` closing line (service/brief.py): with `closing_line=True` (REST and MCP
replies; never a comment Slate writes itself, like a report's note) a comment whose last line
is `SLATE: done | review | later | answered | ask <handle>: <question> [a | b]` also reports
back on the task, so an agent working from inside another product's chat (or the person
pasting its answer) can finish it. From an agent account it is that agent's report
(service/reports.py: done completes the task when the agent is assigned; review sets its
badge; later clears its badge and leaves the task for its due time, which must still be to
come; answered clears its own badge; ask makes this comment the ask). From anyone else,
`done` completes the task and the rest change nothing. A malformed agent ask is refused before
posting. An ending that cannot apply leaves the body as is.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import (
    Account,
    AccountKind,
    Comment,
    CommentReaction,
    CommentRun,
    Event,
    Item,
    Role,
    Source,
    utcnow,
)
from slate.service import access, guests
from slate.service.attachments import attach_pasted, split_pasted
from slate.service.core import Actor, apply_change, one_change, snapshot
from slate.service.errors import Conflict, Forbidden, Invalid, NotFound
from slate.service.items import get_item, resolve_account

MENTION_RE = re.compile(r"(?<![\w@])@([a-z][a-z0-9_-]{1,31})", re.IGNORECASE)
MAX_EMOJI = 32
COMMENT_SNIPPET_MAX = 200


def comment_snippet(body_md: str, *, limit: int = COMMENT_SNIPPET_MAX) -> str:
    """Single-line trimmed preview of a comment's text, bounded to `limit` characters."""
    flat = " ".join((body_md or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def latest_comments_of(
    session: Session, item_ids: Sequence[str]
) -> dict[str, dict[str, Any] | None]:
    """The newest visible comment snippet for each id in `item_ids` (or None when none exist).

    Queries the ORM `Comment` table so `access.read_criteria` and `_guest_criteria` filter out
    unseen items and workspace-agent comments before selecting the latest row per item.
    """
    ids = list(dict.fromkeys(item_ids))
    out: dict[str, dict[str, Any] | None] = {item_id: None for item_id in ids}
    if not ids:
        return out
    from slate.db import one_of

    rn = (
        func.row_number()
        .over(
            partition_by=Comment.item_id,
            order_by=(Comment.created_at.desc(), Comment.id.desc()),
        )
        .label("rn")
    )
    ranked = select(Comment.id.label("id"), rn).where(Comment.item_id.in_(one_of(ids))).subquery()
    latest_rows = list(
        session.scalars(
            select(Comment).join(ranked, ranked.c.id == Comment.id).where(ranked.c.rn == 1)
        )
    )
    if not latest_rows:
        return out
    authors = authors_of(session, [c.author_id for c in latest_rows])
    for c in latest_rows:
        handle, kind = authors.get(c.author_id, (None, None))
        out[c.item_id] = {
            "id": c.id,
            "author_id": c.author_id,
            "author_handle": handle,
            "author_kind": kind,
            "shared_by_id": c.shared_by_id,
            "snippet": comment_snippet(c.body_md),
            "created_at": c.created_at,
            "edited_at": c.edited_at,
        }
    scrubbed = access.scrub(session, out)
    for entry in scrubbed.values():
        if isinstance(entry, dict):
            entry.pop("shared_by_id", None)
    return scrubbed


def _body(value: str) -> str:
    if not (value or "").strip():
        raise Invalid("comment body is empty")
    return value


def mentions_in(session: Session, body_md: str) -> list[str]:
    """Handles of real accounts `@mentioned` in `body_md`, in first-mention order. For a
    restricted caller, only accounts it can see (`access.participant_ids`): a mention must not
    tell it which other handles exist."""
    return mentions_of(session, [body_md])[0]


def mentions_of(session: Session, bodies: Sequence[str | None]) -> list[list[str]]:
    """`mentions_in` for each of `bodies`, the accounts read once for all of them."""
    wanted = [
        list(dict.fromkeys(m.lower() for m in MENTION_RE.findall(body or ""))) for body in bodies
    ]
    named = set().union(*wanted)
    if not named:
        return wanted
    ids = {h: i for h, i in session.execute(select(Account.handle, Account.id)) if h in named}
    visible = access.participant_ids(session, ids.values())
    known = {h for h, i in ids.items() if visible is None or i in visible}
    return [[h for h in handles if h in known] for handles in wanted]


# What one account may write on one task or page. Every reader loads the whole discussion, and
# the limit is each writer's own, so nobody can fill a card up for the others.
MAX_COMMENTS_EACH = 1_000
MAX_COMMENT_CHARS_EACH = 5_000_000


def check_share(session: Session, model: Any, place: Any, author_id: str, adding: int) -> None:
    """Refuse a comment past its author's share of the discussion at `place` (a condition on
    `model`, which is `Comment` or `DocComment`)."""
    count, chars = session.execute(
        select(func.count(), func.coalesce(func.sum(func.length(model.body_md)), 0)).where(
            place, model.author_id == author_id
        )
    ).one()
    if count >= MAX_COMMENTS_EACH or chars + adding > MAX_COMMENT_CHARS_EACH:
        raise Invalid(
            f"one account writes at most {MAX_COMMENTS_EACH:,} comments in one discussion; "
            "carry on in a new task or page"
        )


def get_comment(session: Session, comment_id: str) -> Comment:
    comment = session.get(Comment, comment_id)
    if comment is None:
        raise NotFound(f"comment {comment_id} not found")
    return comment


def reactions_of(session: Session, comment_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """{comment_id: [{emoji, account_ids}]} with emoji in first-used order."""
    grouped: dict[str, dict[str, list[str]]] = defaultdict(dict)
    if comment_ids:
        for r in session.scalars(
            select(CommentReaction)
            .where(CommentReaction.comment_id.in_(comment_ids))
            .order_by(CommentReaction.created_at)
        ):
            grouped[r.comment_id].setdefault(r.emoji, []).append(r.account_id)
    return {
        cid: [{"emoji": e, "account_ids": ids} for e, ids in by_emoji.items()]
        for cid, by_emoji in grouped.items()
    }


def authors_of(session: Session, account_ids: Sequence[str]) -> dict[str, tuple[str, str]]:
    """{account_id: (handle, person | agent | guest)}: a guest is a person with the guest role."""
    out: dict[str, tuple[str, str]] = {}
    if account_ids:
        for aid, handle, kind, role in session.execute(
            select(Account.id, Account.handle, Account.kind, Account.role).where(
                Account.id.in_(set(account_ids))
            )
        ):
            kind = getattr(kind, "value", kind)
            out[aid] = (handle, "guest" if kind == "person" and role == Role.guest else str(kind))
    return out


def _normalize_questions(ask: dict[str, Any], *, resolved: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, q in enumerate(ask.get("questions") or (), 1):
        qid = q.get("id") or f"q{idx}"
        ans = q.get("answer")
        if ans is not None or q.get("status") == "answered":
            st = "answered"
        elif resolved:
            st = "skipped"
        else:
            st = q.get("status") if q.get("status") in ("open", "answered", "skipped") else "open"
        out.append(
            {
                "id": qid,
                "question": q["question"],
                "options": list(q.get("options") or []),
                "status": st,
                "answer": ans,
            }
        )
    return out


def ask_headline(ask: dict[str, Any]) -> str:
    questions = ask["questions"]
    if len(questions) == 1:
        return questions[0]["question"]
    open_qs = [q for q in questions if q.get("answer") is None and q.get("status") != "skipped"]
    if 0 < len(open_qs) < len(questions):
        first = open_qs[0]["question"]
        return first if len(open_qs) == 1 else f"{len(open_qs)} open questions: {first}"
    first = questions[0]["question"]
    return f"{len(questions)} questions: {first}"


def ask_view(ask: dict[str, Any], answered: bool | None = None) -> dict[str, Any]:
    resolved = answered is not None
    questions = _normalize_questions(ask, resolved=resolved and not answered)
    # Single- or multi-question ask answered via free-text reply comment (no per-question answer
    # strings stored): open questions were answered in the reply, never skipped.
    if answered is True:
        questions = [{**q, "status": "answered"} if q["status"] == "open" else q for q in questions]
    out = {
        "questions": questions,
        "question": ask_headline({"questions": questions}),
        "options": questions[0]["options"] if len(questions) == 1 else [],
    }
    if answered is not None:  # a resolved ask on a comment: was it answered, or just closed
        out["answered"] = answered
    return out


def _events_about(
    session: Session, ids: Sequence[str], types: Sequence[str], *columns: Any
) -> list[tuple[Any, ...]]:
    """`(subject id, *columns)` of the events of `types` about these rows, oldest first. The type
    is checked here, not in the query: given a type and many ids, SQLite reads every event of
    that type in the workspace instead of the few about these rows."""
    rows = session.execute(
        select(Event.type, Event.subject_id, *columns)
        .where(Event.subject_id.in_(ids))
        .order_by(Event.id)
    )
    return [tuple(found) for type_, *found in rows if type_ in types]


def resolved_reasons_of(session: Session, comments: Sequence[Comment]) -> dict[str, str]:
    """`{comment id: "answered" | "resolved"}` for resolved asks among `comments`."""
    ids = [c.id for c in comments if c.assignee_id is not None and c.resolved_at is not None]
    if not ids:
        return {}
    rows = _events_about(session, ids, ("comment.resolved",), Event.after_json)
    return {
        subject: (
            "answered"
            if isinstance(after, dict) and after.get("reason") == "answered"
            else "resolved"
        )
        for subject, after in rows
    }


def answered_of(session: Session, comments: Sequence[Comment]) -> dict[str, bool]:
    """`{comment id: was it answered}` for the resolved agent asks among `comments`: False
    when the ask was closed without an answer (resolved by hand: `reason` is not `answered`)."""
    reasons = resolved_reasons_of(session, [c for c in comments if c.ask_json is not None])
    return {cid: reason == "answered" for cid, reason in reasons.items()}


def authorizing(
    session: Session, comments: Sequence[Comment], agent_id: str | None
) -> frozenset[str]:
    """The ids of the comments that instruct and approve for the agent, as if said to it
    directly: written by a person in charge of it (its owning member, else the workspace's owner
    or an admin) and typed on the board. One written or edited with that person's token (an API
    or MCP client) is not proof they said it, so it does not count. Empty for a person."""
    return typed_in_charge(
        session,
        agent_id,
        {c.id: c.author_id for c in comments},
        types=("item.commented", "comment.edited"),
    )


def typed_in_charge(
    session: Session,
    agent_id: str | None,
    written: Mapping[str, str],
    *,
    types: Sequence[str],
    doc_id: str | None = None,
) -> frozenset[str]:
    """The rule of `authorizing` for anything written (`{id: author id}`): a card comment or a
    chat message, which its events of `types` are about, or a comment on the page `doc_id`, whose
    events are about the page and name the comment in what they recorded."""
    agent = session.get(Account, agent_id) if agent_id else None
    if agent is None or agent.kind != AccountKind.agent or not written:
        return frozenset()
    in_charge = (
        Account.id == agent.owner_account_id
        if agent.owner_account_id
        else Account.role.in_((Role.owner, Role.admin))
    )
    people = set(
        session.scalars(
            select(Account.id).where(
                Account.id.in_(set(written.values())),
                Account.kind == AccountKind.person,
                Account.disabled_at.is_(None),
                in_charge,
            )
        )
    )
    theirs = [i for i, author_id in written.items() if author_id in people]
    if not theirs:
        return frozenset()
    if doc_id is None:
        found = _events_about(session, theirs, types, Event.source)
    else:
        comment_id = func.coalesce(
            func.json_extract(Event.after_json, "$.comment_id"),
            func.json_extract(Event.after_json, "$.id"),
        )
        found = session.execute(
            select(comment_id, Event.source).where(
                Event.subject_id == doc_id, Event.type.in_(types), comment_id.in_(theirs)
            )
        )
    sources: dict[str, set[str]] = defaultdict(set)
    for found_id, source in found:
        sources[found_id].add(source)
    return frozenset(cid for cid, seen in sources.items() if seen == {Source.ui})


def comment_views(session: Session, comments: Sequence[Comment]) -> list[dict[str, Any]]:
    """Comments as dicts with their reactions, mentions, author handle and kind, and whether
    each one authorizes the agent reading them."""
    reader = access.caller(session)
    authorizes = authorizing(session, comments, reader.account_id if reader else None)
    reactions = reactions_of(session, [c.id for c in comments])
    authors = authors_of(session, [c.author_id for c in comments])
    seen = seen_of(session, [c.id for c in comments if c.assignee_id])
    steps = run_steps_of(session, [c.id for c in comments])
    reasons = resolved_reasons_of(session, comments)
    mentions = mentions_of(session, [c.body_md for c in comments])
    views = [
        {
            **snapshot(c),
            "created_at": c.created_at,
            "edited_at": c.edited_at,
            "resolved_reason": reasons.get(c.id) if c.resolved_at is not None else None,
            "seen_at": seen.get(c.id, (None, None))[0],
            "seen_by_id": seen.get(c.id, (None, None))[1],
            "run_steps": steps.get(c.id),
            "ask": (
                ask_view(c.ask_json, reasons.get(c.id) == "answered" if c.id in reasons else None)
                if c.ask_json is not None
                else None
            ),
            "reactions": reactions.get(c.id, []),
            "mentions": named,
            "author_handle": authors.get(c.author_id, (None, None))[0],
            "author_kind": authors.get(c.author_id, (None, None))[1],
            "authorizes": c.id in authorizes,
        }
        for c, named in zip(comments, mentions, strict=True)
    ]
    return access.scrub(session, views)


def seen_of(session: Session, comment_ids: Sequence[str]) -> dict[str, tuple[Any, str]]:
    """`{comment id: (when, account id)}` for the Asks their agent read while it was already
    working (`comment.seen`, recorded by the run's heartbeat: service/work.py)."""
    if not comment_ids:
        return {}
    rows = _events_about(session, comment_ids, ("comment.seen",), Event.at, Event.actor_id)
    return {subject: (at, actor) for subject, at, actor in rows}


def run_steps_of(session: Session, comment_ids: Sequence[str]) -> dict[str, int]:
    """`{comment id: lines}` for the comments that carry a run log (service/work.py), without
    a workspace agent's for a guest."""
    if not comment_ids:
        return {}
    q = select(CommentRun.comment_id, CommentRun.steps).where(
        CommentRun.comment_id.in_(comment_ids)
    )
    if guests.viewer_is_guest(session):
        q = q.where(CommentRun.account_id.not_in(guests.workspace_agent_ids(session)))
    return dict(session.execute(q).all())


def asks_of(session: Session, items: Sequence[Any]) -> dict[str, dict[str, Any]]:
    """Each card's newest open structured ask, with its comment id, author and time.
    addressed to the person it waits on (a card waiting on nobody, or on someone it did not
    ask, has none)."""
    waits = {i.id: i.waiting_on_account_id for i in items if i.waiting_on_account_id}
    if not waits:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for c in session.scalars(
        select(Comment)
        .where(
            Comment.item_id.in_(waits),
            Comment.ask_json.is_not(None),
            Comment.resolved_at.is_(None),
        )
        .order_by(Comment.created_at, Comment.id)
    ):
        if c.assignee_id == waits[c.item_id] and c.ask_json is not None:
            out[c.item_id] = {
                "comment_id": c.id,
                **ask_view(c.ask_json),
                "by_id": c.author_id,
                "at": c.created_at,
            }
    return out


def _answered(
    session: Session,
    cx: Any,
    item: Any,
    person_id: str,
    *,
    skip_ask_id: str | None = None,
    reply_text: str | None = None,
) -> None:
    """The person answered: the card stops waiting on them and the open asks they were sent
    on it are resolved (`reason: "answered"`), except a partially-answered multi-question ask
    (`skip_ask_id`) whose remaining unanswered questions stay open. Inside the caller's change."""
    asks = session.scalars(
        select(Comment).where(
            Comment.item_id == item.id,
            Comment.assignee_id == person_id,
            Comment.ask_json.is_not(None),
            Comment.resolved_at.is_(None),
        )
    ).all()
    for ask in asks:
        if skip_ask_id is not None and ask.id == skip_ask_id:
            continue
        if ask.ask_json is not None:
            qs = _normalize_questions(ask.ask_json, resolved=False)
            if len(qs) == 1 and qs[0]["answer"] is None and reply_text:
                stripped = reply_text.strip()
                first_line = stripped.splitlines()[0][:2000] if stripped else None
                if first_line:
                    qs[0] = {**qs[0], "answer": first_line, "status": "answered"}
                    ask.ask_json = {"questions": qs}
            elif any(q["status"] == "open" for q in qs):
                ask.ask_json = {
                    "questions": [
                        {**q, "status": "answered"} if q["status"] == "open" else q for q in qs
                    ]
                }
        _resolve(cx, ask, cx.actor.account_id, "answered")
    if item.waiting_on_account_id == person_id:
        from slate.service.items import update_item

        update_item(session, cx.actor, item.id, {"waiting_on_account_id": None})


def _withdrawn(session: Session, cx: Any, comment: Comment) -> None:
    """An agent's open ask is being closed without an answer (resolved or deleted): when it
    was the last one the card waited on that person for, the card stops waiting on them and
    the asking agent's blocked badge clears, so the card goes straight back to the agent as
    ordinary work (its brief says the question was closed: brief.WITHDRAWN_RULE). Inside the
    caller's change."""
    if comment.ask_json is None or comment.resolved_at is not None:
        return
    item = get_item(session, comment.item_id)
    if item.waiting_on_account_id != comment.assignee_id:
        return
    other = session.scalar(
        select(Comment.id)
        .where(
            Comment.item_id == item.id,
            Comment.id != comment.id,
            Comment.assignee_id == comment.assignee_id,
            Comment.ask_json.is_not(None),
            Comment.resolved_at.is_(None),
        )
        .limit(1)
    )
    if other is None:
        from slate.service import reports
        from slate.service.items import update_item

        update_item(session, cx.actor, item.id, {"waiting_on_account_id": None})
        blocked = getattr(item.agent_state, "value", item.agent_state) == "blocked"
        if blocked and item.agent_state_by == comment.author_id:
            reports.clear_flag(cx, item)


def reply_target(session: Session, item: Any, author_id: str) -> Account | None:
    """The agent a comment by `author_id` answers (module doc, Replies), or None. The agent is
    the one whose blocked report names the author; once that flag is cleared (the person stopped
    the run) while the card still waits on them, it is whoever last set the wait, if an agent."""
    if item.waiting_on_account_id != author_id:
        return None
    blocked = (
        item.agent_state is not None
        and getattr(item.agent_state, "value", item.agent_state) == "blocked"
    )
    if blocked:
        agent_id = item.agent_state_by
    elif item.agent_state is None:
        agent_id = session.scalar(
            select(Event.actor_id)
            .where(
                Event.item_id == item.id,
                Event.field == "waiting_on_account_id",
                func.json_extract(Event.after_json, "$") == author_id,
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
    else:
        return None  # an agent is working or reported something else: not waiting on a reply
    if agent_id in (None, author_id):
        return None
    author = session.get(Account, author_id)
    agent = session.get(Account, agent_id)
    if author is None or agent is None or agent.disabled_at is not None:
        return None
    if getattr(author.kind, "value", author.kind) == "agent":
        return None
    return agent if getattr(agent.kind, "value", agent.kind) == "agent" else None


def add_comment(
    session: Session,
    actor: Actor,
    item_id: str,
    *,
    body_md: str,
    assignee: str | None = None,
    keep_open: bool = False,
    answers_comment_id: str | None = None,
    closing_line: bool = False,
    ask: dict[str, Any] | None = None,
    _id: str | None = None,
    _skip_resolve_ask_id: str | None = None,
    _answering: bool = False,
) -> Comment:
    """Post a comment. With `assignee` (a handle or id) it is an Ask for that account.
    Regardless of `keep_open`, leave every Ask open unless `answers_comment_id` explicitly
    names an open person-to-person question addressed to the caller on this card.
    With `closing_line`, a last line `SLATE: …` also reports back on the task (module doc).
    `ask` (`{questions}`, checked by service/reports.py, with `assignee`) makes it an
    agent's ask."""
    item = get_item(session, item_id)
    body, pasted = split_pasted(_body(body_md))
    check_share(session, Comment, Comment.item_id == item.id, actor.account_id, len(body))
    answered_question: Comment | None = None
    if answers_comment_id is not None:
        q = get_comment(session, answers_comment_id)
        if q.item_id != item.id:
            raise Invalid("answered question does not belong to this task")
        if q.assignee_id is None or q.ask_json is not None:
            raise Invalid("answers_comment_id applies only to a person-to-person question")
        q_author = session.get(Account, q.author_id)
        q_assignee = session.get(Account, q.assignee_id)
        if (
            q_author is None
            or q_assignee is None
            or q_author.kind != AccountKind.person
            or q_assignee.kind != AccountKind.person
        ):
            raise Invalid("answers_comment_id applies only to a person-to-person question")
        if q.assignee_id != actor.account_id:
            raise Forbidden("only the person asked can mark this question answered by replying")
        answered_question = q
    comment_id = _id or new_id()
    replying = reply_target(session, item, actor.account_id)
    if replying is not None and guests.guest_barred(session, actor.account_id, replying):
        replying = None
    participants = set(
        session.scalars(select(Comment.author_id).where(Comment.item_id == item.id))
    ) | set(
        session.scalars(
            select(Comment.assignee_id).where(
                Comment.item_id == item.id, Comment.assignee_id.is_not(None)
            )
        )
    )
    with apply_change(session, actor) as cx:
        # Who may direct an agent: service/guests.py. An answer goes to whoever asked.
        target = resolve_account(session, assignee) if assignee else None
        (guests.refuse_guest if _answering else guests.refuse)(session, actor.account_id, target)
        if closing_line:
            body, ending_ask = _apply_closing_line(session, actor, item, body, comment_id)
            if ending_ask is not None:
                ask = ending_ask
                target = session.get(Account, item.waiting_on_account_id)
        mentions = guests.reachable_handles(session, actor.account_id, mentions_in(session, body))
        if target is not None and (replying is None or replying.id != target.id):
            replying = None  # addressed to someone other than the agent waiting on the author
        addressed = replying or target
        # The Ask has its own notification; do not also send a mention/reply to its target.
        if addressed is not None:
            mentions = [h for h in mentions if h != addressed.handle]
            participants.discard(addressed.id)
        participants.discard(actor.account_id)
        if guests.is_guest(session, actor.account_id):
            participants = {
                p
                for p in participants
                if guests.may_reach(session, actor.account_id, session.get(Account, p))
            }
        comment = Comment(
            id=comment_id,
            item_id=item.id,
            author_id=actor.account_id,
            body_md=body,
            created_at=utcnow(),
            ask_json=ask,
        )
        cx.session.add(comment)
        cx.record(
            "item.commented",
            item_id=item.id,
            subject_id=comment.id,
            after={**snapshot(comment), "mentions": mentions, "reply_to": sorted(participants)},
            covers=[comment],
        )
        from slate.service.watchers import auto_watch  # watchers imports items, like us

        auto_watch(cx, item.id, [actor.account_id], "commented")
        attach_pasted(cx, item, pasted, comment_id=comment.id)
        if answered_question is not None and answered_question.resolved_at is None:
            _resolve(cx, answered_question, actor.account_id, "answered")
        if replying is not None:
            _assign(cx, comment, replying, reply=True)
            _answered(
                session,
                cx,
                item,
                actor.account_id,
                skip_ask_id=_skip_resolve_ask_id,
                reply_text=body,
            )
        elif target is not None:
            _assign(cx, comment, target, ask=ask is not None)
            if (
                ask is None
                and item.waiting_on_account_id == actor.account_id
                and session.scalar(
                    select(Comment.id)
                    .where(
                        Comment.item_id == item.id,
                        Comment.author_id == target.id,
                        Comment.assignee_id == actor.account_id,
                        Comment.ask_json.is_not(None),
                        Comment.resolved_at.is_(None),
                    )
                    .limit(1)
                )
                is not None
            ):
                _answered(
                    session,
                    cx,
                    item,
                    actor.account_id,
                    skip_ask_id=_skip_resolve_ask_id,
                    reply_text=body,
                )
    return comment


def _escape_md_inline(text: str) -> str:
    return re.sub(r"([\\`*_[\]~:])", r"\\\1", text)


@one_change
def answer(
    session: Session,
    actor: Actor,
    comment_id: str,
    *,
    option: str | None = None,
    question_id: str | None = None,
    answers: dict[str, str] | None = None,
) -> Comment:
    """Answer an agent's structured ask per question ID (or single-question `option` tap).
    Partial answers record only the answered question IDs and leave unanswered questions
    marked `open` on the ask comment rather than fabricating `(no answer)`, while passing
    the card's move back to the agent with the answered subset."""
    ask = get_comment(session, comment_id)
    if ask.ask_json is None:
        raise Invalid("this comment is not an agent's question")
    if ask.resolved_at is not None:
        raise Conflict("this question was already answered")
    if actor.account_id != ask.assignee_id and not access.is_admin(session, actor.account_id):
        raise Forbidden("only the person asked or an admin can answer it")
    questions = _normalize_questions(ask.ask_json, resolved=False)
    by_id = {q["id"]: q for q in questions}
    single_tap = answers is None and question_id is None
    if single_tap:
        if option is None or not option.strip():
            raise Invalid("provide option or answers")
        if len(questions) != 1:
            raise Invalid("this ask has several questions: answer them in one comment")
        options = questions[0]["options"]
        if option not in options:
            raise Invalid("option must be one of: " + ", ".join(options))
        given: dict[str, str] = {questions[0]["id"]: option}
    else:
        raw_map: dict[str, str] = {}
        if answers is not None:
            if not isinstance(answers, dict):
                raise Invalid("answers must be an object mapping question id to answer")
            for k, v in answers.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise Invalid("answers must map question ids to string answers")
                raw_map[k.strip()] = v.strip()
        if question_id is not None:
            if option is None or not option.strip():
                raise Invalid("option is required with question_id")
            raw_map[question_id.strip()] = option.strip()
        unknown = [qid for qid in raw_map if qid not in by_id]
        if unknown:
            raise Invalid(f"unknown question id(s): {', '.join(unknown)}")
        given = {qid: val[:2000] for qid, val in raw_map.items() if val}
        if not given:
            raise Invalid("answer at least one question")
        if question_id is not None and answers is None:
            q_opts = by_id[question_id.strip()]["options"]
            if q_opts and given[question_id.strip()] not in q_opts:
                raise Invalid("option must be one of: " + ", ".join(q_opts))

    updated: list[dict[str, Any]] = []
    answered_lines: list[str] = []
    for idx, q in enumerate(questions, 1):
        qid = q["id"]
        if qid in given:
            val = given[qid]
            updated.append({**q, "answer": val, "status": "answered"})
            answered_lines.append(f"{idx}. {q['question']} **{_escape_md_inline(val)}**")
        else:
            updated.append(q)
    remaining_open = [q["id"] for q in updated if q["answer"] is None]
    reply_body = option if single_tap and option is not None else "\n".join(answered_lines)
    item = get_item(session, ask.item_id)
    with apply_change(session, actor) as cx:
        ask.ask_json = {"questions": updated}
        cx.record(
            "comment.answered",
            item_id=item.id,
            subject_id=ask.id,
            field="ask_json",
            after={"comment_id": ask.id, "answers": given, "open_ids": remaining_open},
            covers=[ask],
        )
        skip_id = ask.id if remaining_open else None
        reply = add_comment(
            session,
            actor,
            item.id,
            body_md=reply_body,
            assignee=ask.author_id,
            _skip_resolve_ask_id=skip_id,
            _answering=True,
        )
        if not remaining_open and ask.resolved_at is None:
            _answered(session, cx, item, ask.assignee_id)
        elif remaining_open and item.waiting_on_account_id == ask.assignee_id:
            from slate.service.items import update_item

            update_item(session, cx.actor, item.id, {"waiting_on_account_id": None})
    return reply


def _apply_closing_line(
    session: Session, actor: Actor, item: Item, body: str, comment_id: str
) -> tuple[str, dict[str, Any] | None]:
    from slate.models import ItemAssignee
    from slate.service import reports
    from slate.service.brief import closing_line
    from slate.service.items import update_item

    line = closing_line(body)
    if line is None:
        return body, None
    account = session.get(Account, actor.account_id)
    is_agent = account is not None and account.kind == AccountKind.agent
    # The line's text is the status; without it the review stays in review requesting clarification.
    said = {"reply": line.body, "status": reports.standing_line(line.status or "")}
    outcome = line.outcome
    ask = reports.check_ask(questions=line.questions) if is_agent and outcome == "ask" else None
    if not is_agent:
        if outcome == "done":
            try:
                status = reports.done_status(session, item)
            except Invalid:
                return body, None
            if status is not None:
                update_item(session, actor, item.id, {"status": status.id})
        return body, None

    if outcome == "later":
        from slate.service.work import check_later

        try:
            check_later(item)
        except Invalid:
            return body, None
    if outcome == "answered" and item.agent_state_by not in (None, actor.account_id):
        return body, None

    complete = outcome == "done" and session.get(ItemAssignee, (item.id, account.id)) is not None
    try:
        reports.report(
            session, actor, item.id,
            state={"ask": "blocked", "later": "idle", "answered": "idle"}.get(outcome, outcome),
            comment=False, complete=complete, _closing_line=True,
            waiting_on=line.waiting_on if ask is not None else None, ask=ask,
            _ask_comment_id=comment_id if ask is not None else None,
            **(said if ask is None else {}),
        )  # fmt: skip
    except reports.ClosingReportRefused:
        return body, None
    return (line.body or ask_headline(ask), ask) if ask is not None else (body, None)


def _assign(
    cx: Any, comment: Comment, target: Account | None, *, reply: bool = False, ask: bool = False
) -> None:
    before = comment.assignee_id
    item = cx.session.get(Item, comment.item_id)  # read before the writes below
    comment.assignee_id = target.id if target else None
    if target is not None:
        comment.resolved_at = comment.resolved_by_id = None
    stall = target is not None and target.kind == AccountKind.agent and item.stalled_at
    if stall:
        item.stalled_at = None  # a new Ask for the agent ends a stall
    cx.record(
        "comment.assigned",
        item_id=comment.item_id,
        subject_id=comment.id,
        field="assignee_id",
        before=before,
        after={
            "assignee": target.handle if target else None,
            "assignee_id": target.id if target else None,
            "comment_id": comment.id,
            **({"reply": True} if reply else {}),
            **({"ask": True} if ask else {}),
        },
        covers=[comment, item] if stall else [comment],
    )


def _resolve(cx: Any, comment: Comment, by: str, reason: str) -> None:
    if comment.ask_json is not None and reason != "answered":
        qs = _normalize_questions(comment.ask_json, resolved=False)
        if any(q["answer"] is None for q in qs):
            comment.ask_json = {
                "questions": [
                    {**q, "status": "answered" if q["answer"] is not None else "skipped"}
                    for q in qs
                ]
            }
    comment.resolved_at = utcnow()
    comment.resolved_by_id = by
    cx.record(
        "comment.resolved",
        item_id=comment.item_id,
        subject_id=comment.id,
        field="resolved_at",
        after={
            "comment_id": comment.id,
            "by": by,
            "reason": reason,
            **({"ask": True} if comment.ask_json is not None else {}),
        },
        covers=[comment],
    )


def assign_comment(
    session: Session, actor: Actor, comment_id: str, assignee: str | None
) -> Comment:
    """Address a comment to an account (a handle or id), or take it off with None. For the
    comment's author or an admin. Assigning reopens a resolved comment."""
    comment = get_comment(session, comment_id)
    if comment.author_id != actor.account_id and not access.is_admin(session, actor.account_id):
        raise Forbidden("only the comment's author or an admin can assign it")
    target = resolve_account(session, assignee) if assignee else None
    guests.refuse(session, actor.account_id, target)
    if (target.id if target else None) == comment.assignee_id and comment.resolved_at is None:
        return comment
    with apply_change(session, actor) as cx:
        _assign(cx, comment, target)
    return comment


def close_open_asks(cx: Any, item: Item) -> None:
    """The card closed: an agent's question still open on it closes unanswered, so no closed
    card keeps asking a person something. Inside the caller's change."""
    for ask in cx.session.scalars(
        select(Comment).where(Comment.item_id == item.id, Comment.resolved_at.is_(None))
    ):
        if ask.ask_json is not None:  # a JSON null is not SQL NULL: test the value
            _resolve(cx, ask, cx.actor.account_id, "resolved")


@one_change
def resolve_comment(
    session: Session,
    actor: Actor,
    comment_id: str,
    *,
    reason: str = "resolved",
    answer: str | None = None,
) -> Comment:
    """Close an Ask: for its assignee, its author or an admin. Already resolved: no change.
    `reason` is `answered` when an agent's finish answered it. Closing an agent's question
    this way withdraws it: the card stops waiting on the person asked. `answer` is for the
    agent that asked one question, when the person answered it in the agent's own app: it is
    recorded as the question's answer, so the question reads answered, not withdrawn."""
    comment = get_comment(session, comment_id)
    if comment.assignee_id is None:
        raise Invalid("this comment is not addressed to anyone")
    if comment.resolved_at is not None:
        return comment
    mine = actor.account_id in (comment.assignee_id, comment.author_id)
    if not mine and not access.is_admin(session, actor.account_id):
        raise Forbidden("only the assignee, the author or an admin can resolve it")
    questions = _normalize_questions(comment.ask_json) if comment.ask_json is not None else []
    if answer is not None and (len(questions) != 1 or actor.account_id != comment.author_id):
        raise Invalid("answer goes with your own ask of one question")
    with apply_change(session, actor) as cx:
        _withdrawn(session, cx, comment)
        if answer is not None:
            reason = "answered"
            comment.ask_json = {
                "questions": [{**questions[0], "answer": answer, "status": "answered"}]
            }
        _resolve(cx, comment, actor.account_id, reason)
    return comment


def open_asks(
    session: Session, account_id: str | None = None, *, item_id: str | None = None
) -> list[Comment]:
    """Open assigned comments, oldest first: for an account, on an item, or both."""
    q = select(Comment).where(Comment.assignee_id.is_not(None), Comment.resolved_at.is_(None))
    if account_id is not None:
        q = q.where(Comment.assignee_id == account_id)
    if item_id is not None:
        q = q.where(Comment.item_id == item_id)
    return list(session.scalars(q.order_by(Comment.created_at, Comment.id)))


def edit_comment(session: Session, actor: Actor, comment_id: str, *, body_md: str) -> Comment:
    """Only the author edits a comment. Stamps `edited_at`; one `comment.edited` event."""
    comment = get_comment(session, comment_id)
    if comment.author_id != actor.account_id:
        raise Forbidden("only a comment's author can edit it")
    body, pasted = split_pasted(_body(body_md))
    if body == comment.body_md:
        return comment
    before = comment.body_md
    # Only newly added mentions are news; the ones already there were delivered with the comment.
    old = set(mentions_in(session, before))
    added = [h for h in mentions_in(session, body) if h not in old]
    with apply_change(session, actor) as cx:
        attach_pasted(cx, get_item(session, comment.item_id), pasted, comment_id=comment.id)
        comment.body_md = body
        comment.edited_at = utcnow()
        cx.record(
            "comment.edited",
            item_id=comment.item_id,
            subject_id=comment.id,
            field="body_md",
            before=before,
            after=body,
            covers=[comment],
        )
        if added:
            cx.record(
                "item.mentioned",
                item_id=comment.item_id,
                subject_id=comment.id,
                after={"comment_id": comment.id, "mentions": added},
            )
    return comment


@one_change
def delete_comment(session: Session, actor: Actor, comment_id: str) -> None:
    """Delete a comment for good: its author may delete their own, an owner or admin anyone's.
    Its reactions go with it, and an open Ask it carried closes with it (an agent's question:
    the card stops waiting on the person asked). One `comment.deleted`
    event keeps what it said (`before` = the comment and its reactions), so the history and the
    audit log still hold it; inboxes and check-in news drop every entry about it."""
    comment = get_comment(session, comment_id)
    if comment.author_id != actor.account_id and not access.is_admin(session, actor.account_id):
        raise Forbidden("only a comment's author or an admin can delete it")
    reactions = list(
        session.scalars(select(CommentReaction).where(CommentReaction.comment_id == comment.id))
    )
    with apply_change(session, actor) as cx:
        _withdrawn(session, cx, comment)
        cx.record(
            "comment.deleted",
            item_id=comment.item_id,
            subject_id=comment.id,
            before={
                **snapshot(comment),
                "reactions": [{"emoji": r.emoji, "account_id": r.account_id} for r in reactions],
            },
            covers=[comment, *reactions],
        )
        for r in reactions:
            cx.session.delete(r)
        cx.session.flush()  # the reactions first: the comment's ON DELETE CASCADE would beat them
        cx.session.delete(comment)


def not_about_deleted_comment() -> Any:
    """An events filter: not about a deleted comment (one whose `comment.deleted` event exists).
    Inboxes and check-in news use it, so a deleted comment is no longer anyone's news."""
    gone = select(Event.subject_id).where(Event.type == "comment.deleted")
    return or_(Event.subject_id.is_(None), Event.subject_id.not_in(gone))


def clean_emoji(value: str) -> str:
    """A reaction emoji, trimmed: 1 to `MAX_EMOJI` characters, no spaces (comments and chat)."""
    emoji = (value or "").strip()
    if not emoji or len(emoji) > MAX_EMOJI or any(c.isspace() for c in emoji):
        raise Invalid(f"emoji must be 1-{MAX_EMOJI} characters with no spaces")
    return emoji


@one_change
def react(session: Session, actor: Actor, comment_id: str, *, emoji: str) -> Comment:
    """Add the caller's `emoji` to a comment. Reacting twice with the same emoji changes nothing
    and records nothing."""
    comment = get_comment(session, comment_id)
    emoji = clean_emoji(emoji)
    key = (comment.id, actor.account_id, emoji)
    if session.get(CommentReaction, key) is not None:
        return comment
    with apply_change(session, actor) as cx:
        reaction = CommentReaction(comment_id=comment.id, account_id=actor.account_id, emoji=emoji)
        cx.session.add(reaction)
        cx.record(
            "comment.reacted",
            item_id=comment.item_id,
            subject_id=comment.id,
            after={"comment_id": comment.id, "emoji": emoji},
            covers=[reaction],
        )
    return comment


@one_change
def unreact(session: Session, actor: Actor, comment_id: str, *, emoji: str) -> Comment:
    """Take back the caller's `emoji`. Absent is fine (nothing recorded)."""
    comment = get_comment(session, comment_id)
    reaction = session.get(CommentReaction, (comment.id, actor.account_id, clean_emoji(emoji)))
    if reaction is None:
        return comment
    with apply_change(session, actor) as cx:
        cx.record(
            "comment.unreacted",
            item_id=comment.item_id,
            subject_id=comment.id,
            before={"comment_id": comment.id, "emoji": reaction.emoji},
            covers=[reaction],
        )
        cx.session.delete(reaction)
    return comment


@one_change
def share_comment(session: Session, actor: Actor, comment_id: str, *, by: Any) -> Comment:
    """Share one workspace-agent answer with the project's guests under the sharer's name.

    Only accounts allowed to share sections (owners/admins with an unlimited admin token) may
    do this; workspace `agent_rules` denies `"share"` to agents unless a person allowed it.
    Never shares questions, comments addressed to workspace agents, run logs, or card status.
    """
    from slate.service import permissions

    permissions._require_manager(by)
    comment = get_comment(session, comment_id)
    author = session.get(Account, comment.author_id)
    if not guests.workspace_agent(author):
        raise Invalid("only a workspace agent's answer needs to be shared with guests")
    if comment.ask_json is not None:
        raise Invalid("an agent's question cannot be shared with guests")
    if comment.assignee_id is not None and guests.workspace_agent(
        session.get(Account, comment.assignee_id)
    ):
        raise Invalid("a comment addressed to a workspace agent cannot be shared with guests")
    if comment.shared_by_id is not None:
        return comment
    with apply_change(session, actor) as cx:
        now = utcnow()
        comment.shared_by_id = actor.account_id
        comment.shared_at = now
        cx.record(
            "comment.shared",
            item_id=comment.item_id,
            subject_id=comment.id,
            after={
                "comment_id": comment.id,
                "shared_by_id": actor.account_id,
                "shared_at": now,
            },
            covers=[comment],
        )
    return comment


@one_change
def unshare_comment(session: Session, actor: Actor, comment_id: str, *, by: Any) -> Comment:
    """Undo sharing a workspace-agent answer with the project's guests."""
    from slate.service import permissions

    permissions._require_manager(by)
    comment = get_comment(session, comment_id)
    if comment.shared_by_id is None:
        return comment
    prev_by, prev_at = comment.shared_by_id, comment.shared_at
    with apply_change(session, actor) as cx:
        comment.shared_by_id = None
        comment.shared_at = None
        cx.record(
            "comment.unshared",
            item_id=comment.item_id,
            subject_id=comment.id,
            before={
                "comment_id": comment.id,
                "shared_by_id": prev_by,
                "shared_at": prev_at,
            },
            after={"comment_id": comment.id, "shared_by_id": None, "shared_at": None},
            covers=[comment],
        )
    return comment
