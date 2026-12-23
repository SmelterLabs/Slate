"""Who may direct an agent: what a project's guests may do with the workspace's own agents,
and who gives work to a member's personal agent.

A **workspace agent** is an agent account that is not a guest: it works for the
workspace's members. A project's own agent is a guest account shared into that project. A
project's guests talk with the project's agent and never with a workspace agent. They may read
what a workspace agent wrote on a card (chat between members and it is hidden from them,
`Message.members_only`), but nothing a guest does reaches it:

- an Ask addressed to it (card comment or doc thread), or a reassignment to it: `Forbidden`;
- assigning it to an item, or Run now on an item it is assigned to: `Forbidden`;
- an `@mention` of it by a guest (card comment, doc, chat) is dropped from the mentions that
  notify and wake, and a guest's reply is never its next turn;
- on a task assigned to it, what the task asks and when it runs (title, description,
  acceptance, checklists, due and start dates, Later/Parked, its repeating rule, who it waits
  on, bringing it back once closed, archived or trashed): `Forbidden`, in the write check
  (`access.refuse_steering`), so no write path skips it. The same holds for a repeating rule
  whose cards go to it (`recurrences._require_edit`), and for its badge on the card
  (`reports.report`);
- an automation a guest's change sets off gives it no work and mentions it to nobody
  (`automations._do`), and its `pool` leaves out cards a guest filed (`work.eligible`).
  A guest's comments reach its brief only quoted, as information; everything else on the card
  (status, priority, tags, comments, files) stays the guest's to change.

A **personal agent** (`Account.owner_account_id`) runs on its owner's computer with its owner's
access, so only its owner gives it work (`may_reach`): another member, or another agent, cannot
ask, assign, hand over to, wake or start it, make it a list's or a rule's assignee, or approve a
command for it. The owner's other personal agents act for the owner. Anyone may still answer a
question it asked them, and stop its run on a card they can edit (`refuse_guest`).

Read-only helpers: no writes, no events.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from slate.models import SYSTEM_HANDLE, Account, AccountKind, Role
from slate.service.errors import Forbidden

_accounts = Account.__table__


def workspace_agent(account: Account | None) -> bool:
    """An agent that belongs to the workspace rather than to one project: any agent account
    that is not a guest. `workspace_agents()` is the same rule in SQL."""
    return (
        account is not None
        and account.kind == AccountKind.agent
        and account.role != Role.guest
        and account.handle != SYSTEM_HANDLE  # Slate's own account is not an agent here
    )


def _is_workspace_agent() -> tuple[Any, ...]:
    """`workspace_agent` as SQL conditions on the accounts table. Table columns, not the
    mapped class, so the read filter never narrows it inside another query."""
    return (
        _accounts.c.kind == AccountKind.agent,
        _accounts.c.role != Role.guest,
        _accounts.c.handle != SYSTEM_HANDLE,
    )


def workspace_agents() -> Any:
    """SQL: the ids of the workspace agents (`workspace_agent`), for `IN` and `NOT IN`."""
    return select(_accounts.c.id).where(*_is_workspace_agent())


def is_guest(session: Session, account_id: str | None) -> bool:
    account = session.get(Account, account_id) if account_id else None
    return account is not None and account.role == Role.guest


def viewer_is_guest(session: Session) -> bool:
    """Whether this request reads as a guest (service/access.py's attached caller)."""
    from slate.service import access  # access imports models only; keep the import local

    found = access.current(session)
    return found is not None and found.role == Role.guest


def workspace_agent_ids(session: Session) -> set[str]:
    from slate.service import access  # noqa: PLC0415

    with access.unrestricted(session):
        return set(session.scalars(workspace_agents()))


def _acts_for(session: Session, account_id: str | None) -> str | None:
    """The person whose work an account does: a personal agent's owner, else the account itself.
    None for Slate's own account, which carries out what was checked when it was asked for."""
    account = session.get(Account, account_id) if account_id else None
    if account is None or account.handle == SYSTEM_HANDLE:
        return None
    return account.owner_account_id or account.id


def guest_barred(session: Session, actor_id: str | None, target: Account | None) -> bool:
    """A project's guest and a workspace agent: neither reaches the other."""
    return workspace_agent(target) and is_guest(session, actor_id)


def may_reach(session: Session, actor_id: str | None, target: Account | None) -> bool:
    """Whether the actor may give `target` work (ask, assign, wake, start, approve)."""
    if guest_barred(session, actor_id, target):
        return False
    if target is None or target.owner_account_id is None:
        return True
    return _acts_for(session, actor_id) in (None, target.owner_account_id)


def refuse(session: Session, actor_id: str | None, target: Account | None) -> None:
    """403 unless the actor may give `target` work."""
    refuse_guest(session, actor_id, target)
    if target is not None and not may_reach(session, actor_id, target):
        raise Forbidden(
            f"@{target.handle} is a personal agent: only the member it belongs to can direct it"
        )


def refuse_guest(session: Session, actor_id: str | None, target: Account | None) -> None:
    """For what gives the agent no work (stop its run, clear its badge): only a guest is refused."""
    if guest_barred(session, actor_id, target):
        # Generic: a guest never learns that workspace agents exist, error messages included.
        raise Forbidden("you cannot address that account")


def read_here(session: Session, list_id: str) -> bool:
    """Whether any guest person reads this list (a share on it or on its section)."""
    from slate.models import List, Share

    section = select(List.section_id).where(List.id == list_id).scalar_subquery()
    return (
        session.scalar(
            select(Share.id)
            .join(_accounts, _accounts.c.id == Share.account_id)
            .where(
                _accounts.c.kind == AccountKind.person,
                _accounts.c.role == Role.guest,
                _accounts.c.disabled_at.is_(None),
                or_(
                    and_(Share.scope_kind == "list", Share.scope_id == list_id),
                    and_(Share.scope_kind == "section", Share.scope_id == section),
                ),
            )
            .limit(1)
        )
        is not None
    )


def reachable_handles(session: Session, actor_id: str | None, handles: Iterable[str]) -> list[str]:
    """`handles` without the agents the actor may not reach (`may_reach`, in SQL)."""
    handles = list(handles)
    if not handles:
        return handles
    if is_guest(session, actor_id):
        barred = and_(*_is_workspace_agent())
    elif (person := _acts_for(session, actor_id)) is not None:
        barred = _accounts.c.owner_account_id != person  # NULL (nobody's own) is not barred
    else:
        return handles
    blocked = set(
        session.scalars(select(_accounts.c.handle).where(_accounts.c.handle.in_(handles), barred))
    )
    return [h for h in handles if h not in blocked]
