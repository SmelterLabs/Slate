"""The agent action deny-list: one workspace rule naming what agent accounts may never do.

A token limits what an account reaches (role, shares, `Token.limit_json`); this limits what an
*agent* may do anywhere, whatever its token: an agent on an unlimited admin token, or a project
agent a guest is driving, is refused an action the workspace has ruled out. People are never
affected, owners and admins included, except through a token issued to an OAuth client: a remote
assistant follows this rule whichever account it acts as.

The vocabulary is fixed (`ACTIONS`): each key names the event types (optionally `type:field`)
it covers. Enforcement is in the single change path: `core.Change` calls `check()` before every
create/set/delete/record, so REST, MCP (`LocalBackend`) and batch are all covered and nothing is
enforced in routes. `export` is a read, so `export.py` calls `check_read()` itself.

Not checked: Slate's own work (an actor with source `system`, or the `slate` account: purging
the trash after its days, automations), consequences recorded with `Change.derive`, and an
agent revoking its own token or connection. Changing the rule itself is never open to agents.

Stored as one `workspace_settings` row (`agents.denied`, a list of keys); with no row the
`DEFAULT` applies. A change is a `settings.changed` event with its actor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from slate.models import SYSTEM_HANDLE, Account, AccountKind, Source, Token, WorkspaceSetting
from slate.service.errors import Forbidden, Invalid

if TYPE_CHECKING:
    from slate.service.core import Actor

KEY = "agents.denied"
BYO_KEY = "agents.allow_member_byo"
BYO_DEFAULT = True


@dataclass(frozen=True)
class Rule:
    label: str  # "Agents may not …" on the board
    verb: str  # "agents may not <verb> here (workspace rule)"
    covers: frozenset[str]  # event types, or "type:field"


ACTIONS: dict[str, Rule] = {
    "delete": Rule(
        "delete tasks, docs or files for good, or empty the trash",
        "delete things for good",
        frozenset({"item.purged", "item.attachment_removed", "doc.deleted", "doc.file_removed"}),
    ),
    "trash": Rule(
        "move tasks to the trash",
        "move tasks to the trash",
        frozenset({"item.trashed"}),
    ),
    "archive_structure": Rule(
        "archive sections or lists",
        "archive sections or lists",
        frozenset({"section.archived", "list.archived"}),
    ),
    "share": Rule(
        "share, invite, change roles or make things private",
        "change sharing",
        frozenset(
            {
                "share.granted",
                "share.changed",
                "share.revoked",
                "invitation.created",
                "invitation.revoked",
                "session.extended",
                "account.role_changed",
                "section.updated:private",
                "list.updated:private",
                "comment.shared",
                "comment.unshared",
            }
        ),
    ),
    "tokens": Rule(
        "issue or revoke tokens, connect agents, or create, disable, enable or erase accounts",
        "issue tokens or manage accounts",
        frozenset(
            {
                "token.created",
                "token.revoked",
                "agent.connection_created",
                "agent.connection_revoked",
                "account.created",
                "account.disabled",
                "account.enabled",
                "account.erased",
            }
        ),
    ),
    "automations": Rule(
        "create or change automations",
        "change automations",
        frozenset(
            {
                "automation.created",
                "automation.updated",
                "automation.deleted",
                "automation.secret_rotated",
            }
        ),
    ),
    "export": Rule(
        "export data or download the backup",
        "export",
        frozenset(),  # a read: export.py calls check_read("export")
    ),
}
DEFAULT: tuple[str, ...] = ("delete", "archive_structure", "share", "tokens")

# Event type (or "type:field") -> the key that covers it.
_COVERED: dict[str, str] = {c: key for key, rule in ACTIONS.items() for c in rule.covers}
_TYPES = frozenset(c.partition(":")[0] for c in _COVERED)
# Covered types an agent may still do to its own credential (obj.account_id is the actor).
# Undoing your own: giving up your own token or connection, or removing a file you attached.
_OWN_OK = {
    "token.revoked": "account_id",
    "agent.connection_revoked": "account_id",
    "item.attachment_removed": "uploaded_by",
}


def _ordered(keys: Any) -> list[str]:
    return [k for k in ACTIONS if k in set(keys)]


def denied(session: Session) -> list[str]:
    """The keys agents may not do now: the stored list, else `DEFAULT`."""
    with session.no_autoflush:
        row = session.get(WorkspaceSetting, KEY)
    if row is None or not isinstance(row.value_json, list):
        return list(DEFAULT)
    return _ordered(row.value_json)


def allow_member_byo(session: Session) -> bool:
    """Whether workspace members may register and connect personal agents (default: True)."""
    with session.no_autoflush:
        row = session.get(WorkspaceSetting, BYO_KEY)
    if row is None or not isinstance(row.value_json, bool):
        return BYO_DEFAULT
    return row.value_json


def owner_denied(session: Session, account_id: str) -> list[str]:
    """Additional action keys denied by the owning member (or admin) on one agent account."""
    with session.no_autoflush:
        account = session.get(Account, account_id)
    if account is None or not isinstance(account.scope_json, dict):
        return []
    raw = account.scope_json.get("denied_actions")
    if not isinstance(raw, list):
        return []
    return _ordered(raw)


def effective_denied(session: Session, account_id: str) -> list[str]:
    """Effective denied action keys for `account_id`: workspace deny-list union account-level
    denied_actions. People are not limited by agent rules."""
    if not _is_agent(session, account_id):
        return []
    return _ordered(set(denied(session)) | set(owner_denied(session, account_id)))


def view(session: Session) -> dict[str, Any]:
    with session.no_autoflush:
        stored = session.get(WorkspaceSetting, KEY) is not None
    return {
        "denied": denied(session),
        "default": not stored,
        "allow_member_byo": allow_member_byo(session),
        "actions": [{"key": k, "label": r.label} for k, r in ACTIONS.items()],
    }


def _is_agent(session: Session, account_id: str) -> bool:
    with session.no_autoflush:
        account = session.get(Account, account_id)
    return (
        account is not None
        and account.kind == AccountKind.agent
        and account.handle != SYSTEM_HANDLE
    )


def _bound(session: Session, account_id: str) -> bool:
    """Whether these rules bind the caller: an agent, or an OAuth client acting as a person."""
    if _is_agent(session, account_id):
        return True
    token_id = session.info.get("slate_authenticated_token_id")
    with session.no_autoflush:
        token = session.get(Token, token_id) if token_id else None
    return token is not None and token.oauth_client is not None


def _refuse(key: str, *, owner_rule: bool = False) -> Forbidden:
    if owner_rule:
        return Forbidden(f"this personal agent may not {ACTIONS[key].verb} here (owner rule)")
    return Forbidden(f"agents may not {ACTIONS[key].verb} here (workspace rule)")


def covering(type_: str, field: str | None) -> str | None:
    """The deny-list key an event of `type_` (setting `field`) falls under, if any."""
    if type_ not in _TYPES:
        return None
    if field is not None and f"{type_}:{field}" in _COVERED:
        return _COVERED[f"{type_}:{field}"]
    return _COVERED.get(type_)


def check(
    session: Session, actor: Actor, type_: str, *, field: str | None = None, obj: Any = None
) -> None:
    """Raise `Forbidden` when `actor` is an agent and this write falls under a denied key.
    Costs nothing for event types no key covers (most of them)."""
    key = covering(type_, field)
    if key is None or actor.source == Source.system:
        return
    if type_ in _OWN_OK and getattr(obj, _OWN_OK[type_], None) == actor.account_id:
        return
    if not _bound(session, actor.account_id):
        return
    if key in denied(session):
        raise _refuse(key)
    if key in owner_denied(session, actor.account_id):
        raise _refuse(key, owner_rule=True)


def check_read(session: Session, key: str) -> None:
    """For a covered read (`export`): refuse it when the session's caller is an agent and the
    key is denied. A session with no caller (scheduler, CLI) is Slate's own."""
    from slate.service import access

    caller = access.caller(session)
    if caller is None or not _bound(session, caller.account_id):
        return
    if key in denied(session):
        raise _refuse(key)
    if key in owner_denied(session, caller.account_id):
        raise _refuse(key, owner_rule=True)


def set_denied(
    session: Session,
    actor: Actor,
    keys: list[str] | None = None,
    *,
    allow_byo: bool | None = None,
) -> dict[str, Any]:
    """Replace the deny-list and/or member-BYO toggle (owner or admin person; never an agent)."""
    from slate.service import access
    from slate.service.core import apply_change

    if keys is not None:
        unknown = sorted(set(keys) - set(ACTIONS))
        if unknown:
            raise Invalid(f"unknown action(s): {', '.join(unknown)}; known: {', '.join(ACTIONS)}")
    if _bound(session, actor.account_id):
        raise Forbidden("agents may not change the agent rules")
    access.require_admin(session, "change the agent rules")
    with apply_change(session, actor) as cx:
        if keys is not None:
            new = _ordered(keys)
            before = denied(session)
            row = session.get(WorkspaceSetting, KEY)
            if row is None:
                row = WorkspaceSetting(key=KEY, value_json=new)
                session.add(row)
                cx.record("settings.changed", field=KEY, before=before, after=new, covers=[row])
            elif row.value_json != new:
                row.value_json = new
                cx.record("settings.changed", field=KEY, before=before, after=new, covers=[row])
        if allow_byo is not None:
            before_byo = allow_member_byo(session)
            new_byo = bool(allow_byo)
            byo_row = session.get(WorkspaceSetting, BYO_KEY)
            if byo_row is None:
                if new_byo != before_byo:
                    byo_row = WorkspaceSetting(key=BYO_KEY, value_json=new_byo)
                    session.add(byo_row)
                    cx.record(
                        "settings.changed",
                        field=BYO_KEY,
                        before=before_byo,
                        after=new_byo,
                        covers=[byo_row],
                    )
            elif byo_row.value_json != new_byo:
                byo_row.value_json = new_byo
                cx.record(
                    "settings.changed",
                    field=BYO_KEY,
                    before=before_byo,
                    after=new_byo,
                    covers=[byo_row],
                )
    return view(session)
