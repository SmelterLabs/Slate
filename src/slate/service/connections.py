"""Single-use consent exchange and exact-credential connection lifecycle.

Pairing is not a share grant. The issuer and agent must already reach every selected
list at edit, and this is checked again under the single process write lock at exchange.
"""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.connection_models import AgentConnection
from slate.ids import new_id
from slate.models import (
    SYSTEM_HANDLE,
    Account,
    AccountKind,
    Event,
    List,
    Section,
    Source,
    Token,
    utcnow,
)
from slate.runner_compat import MIN_RUNNER_PROTOCOL
from slate.service import access, accounts, agent_rules
from slate.service.accounts import Principal
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Gone, Invalid, NotFound

CAPABILITIES = frozenset(
    {"task", "tasks", "chat", "doc", "docs", "resume", "cancel", "probe", "stop_verify"}
)
WORK_KINDS = ("tasks", "chat", "docs", "stop_verify")
_WORK_KIND_ALIASES = {
    "task": "tasks",
    "tasks": "tasks",
    "chat": "chat",
    "doc": "docs",
    "docs": "docs",
    "stop_verify": "stop_verify",
}
CHECKS = {
    "connected": "Connected; agent test not run.",
    "ready": "Agent test passed; connection active.",
    "probe_passed": "Agent test passed; connection active.",
    "runtime_unavailable": "Agent runtime unavailable. Check the local command and installation.",
    "needs_setup": "Local setup needs attention. Run doctor on the agent computer.",
}
STALE = timedelta(seconds=120)
CONNECTION_EVENTS = {
    "created": "agent.connection_created",
    "connected": "agent.connection_connected",
    "checked": "agent.connection_checked",
    "revoked": "agent.connection_revoked",
}


def _manager(session: Session, by: Principal) -> bool:
    token = session.get(Token, by.token_id, populate_existing=True)
    account = session.get(Account, by.account.id, populate_existing=True)
    return bool(
        token
        and account
        and token.account_id == account.id
        and not account.disabled_at
        and not token.revoked_at
        and (not token.expires_at or token.expires_at > utcnow())
        and not token.oauth_client
        and access.grants_admin(
            account.role, token.scopes.split(), token.limit_json or access.scope_narrows(account)
        )
    )


def _can_manage_agent(
    session: Session, by: Principal, account_id: str, *, for_pairing: bool = False
) -> bool:
    """True when `by` is an unrestricted workspace manager OR the owning member of `account_id`
    (with a live unrestricted write token, and workspace BYO policy enabled when pairing)."""
    if _manager(session, by):
        return True
    agent = session.get(Account, account_id, populate_existing=True)
    if agent is None or not accounts.is_owner_of(by, agent):
        return False
    token = session.get(Token, by.token_id, populate_existing=True)
    account = session.get(Account, by.account.id, populate_existing=True)
    if not (
        token
        and account
        and token.account_id == account.id
        and not account.disabled_at
        and not token.revoked_at
        and (not token.expires_at or token.expires_at > utcnow())
        and not token.limit_json
        and not token.oauth_client
        and accounts.has_scope(set(token.scopes.split()), "write")
    ):
        return False
    return not (for_pairing and not agent_rules.allow_member_byo(session))


def _canonical_work_kinds(caps: list[str] | set[str]) -> set[str]:
    return {_WORK_KIND_ALIASES[c] for c in caps if c in _WORK_KIND_ALIASES}


def _is_healthy(session: Session, row: AgentConnection, now: datetime) -> bool:
    if row.revoked_at is not None or row.exchanged_at is None:
        return False
    token = session.get(Token, row.token_id) if row.token_id else None
    if (
        token is None
        or token.revoked_at is not None
        or (token.expires_at is not None and token.expires_at <= now)
    ):
        return False
    if row.last_seen_at is None or now - row.last_seen_at > STALE:
        return False
    return row.check not in ("needs_setup", "runtime_unavailable")


def capabilities_summary(
    session: Session, account_id: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """Aggregate an agent's healthy connections by work kind (`tasks`, `chat`, `docs`,
    `stop_verify`) and by list."""
    now = now or utcnow()
    with access.unrestricted(session):
        rows = list(
            session.scalars(
                select(AgentConnection)
                .where(
                    AgentConnection.account_id == account_id,
                    AgentConnection.exchanged_at.is_not(None),
                    AgentConnection.revoked_at.is_(None),
                )
                .order_by(AgentConnection.created_at, AgentConnection.id)
            )
        )
        healthy = [r for r in rows if _is_healthy(session, r, now)]
    by_work_kind: dict[str, dict[str, Any]] = {
        k: {"supported": False, "connection_ids": [], "list_ids": []} for k in WORK_KINDS
    }
    by_list: dict[str, dict[str, Any]] = {}
    all_caps: set[str] = set()
    for row in healthy:
        canonical = _canonical_work_kinds(row.capabilities or [])
        all_caps.update(canonical)
        for kind in sorted(canonical):
            bucket = by_work_kind[kind]
            bucket["supported"] = True
            bucket["connection_ids"].append(row.id)
            bucket["list_ids"] = sorted(set(bucket["list_ids"]) | set(row.list_ids or []))
        for lid in row.list_ids or []:
            entry = by_list.setdefault(
                lid, {"connection_ids": [], "capabilities": [], "work_kinds": []}
            )
            entry["connection_ids"].append(row.id)
            entry["capabilities"] = sorted(set(entry["capabilities"]) | set(row.capabilities or []))
            entry["work_kinds"] = sorted(set(entry["work_kinds"]) | canonical)
    return {
        "account_id": account_id,
        "has_connections": bool(rows),
        "healthy_connections": len(healthy),
        "capabilities": sorted(all_caps),
        "by_work_kind": by_work_kind,
        "by_list": by_list,
    }


def dispatch_mismatch(
    session: Session,
    account_id: str,
    work_kind: str,
    *,
    list_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Check whether `account_id` has a healthy paired connection that can handle `work_kind`
    (and `list_id`, when scoped to a list).

    Returns None when the agent has no active paired connections (legacy/API/MCP runners) or
    when a healthy connection matches. Returns a structured mismatch dict otherwise so callers
    can surface why a chat or doc mention was not dispatched."""
    canonical = _WORK_KIND_ALIASES.get(work_kind, work_kind)
    summary = capabilities_summary(session, account_id, now=now)
    if not summary["has_connections"]:
        return None
    if summary["healthy_connections"] == 0:
        return {
            "account_id": account_id,
            "required": canonical,
            "declared": summary["capabilities"],
            "healthy_connections": 0,
            "reason": "no_healthy_connection",
            "detail": f"No healthy connected runner is online to handle {canonical} work.",
        }
    kind_info = summary["by_work_kind"].get(canonical)
    if not kind_info or not kind_info["supported"]:
        return {
            "account_id": account_id,
            "required": canonical,
            "declared": summary["capabilities"],
            "healthy_connections": summary["healthy_connections"],
            "reason": "missing_capability",
            "detail": f"Connected runner does not declare the '{canonical}' capability.",
        }
    if list_id is not None and list_id not in kind_info["list_ids"]:
        return {
            "account_id": account_id,
            "required": canonical,
            "declared": summary["capabilities"],
            "healthy_connections": summary["healthy_connections"],
            "reason": "list_not_connected",
            "detail": f"Connected runner supporting '{canonical}' is not scoped to this list.",
        }
    return None


def _agent_scope(session: Session, account_id: str, list_ids: list[str], issuer: Principal):
    agent = session.get(Account, account_id, populate_existing=True)
    if (
        not agent
        or agent.kind != AccountKind.agent
        or agent.disabled_at
        or agent.handle == SYSTEM_HANDLE
    ):
        raise Invalid("Select an enabled agent account, not the system account.")
    if not list_ids or len(list_ids) > 100 or not all(isinstance(x, str) for x in list_ids):
        raise Invalid("Select at least one editable list (at most 100).")
    with access.unrestricted(session):
        agent_access = access.compute(session, agent)
        issuer_access = access.compute(session, issuer.account, session.get(Token, issuer.token_id))
        for lid in list_ids:
            row = session.get(List, lid, populate_existing=True)
            section = session.get(Section, row.section_id) if row else None
            if (
                not row
                or row.archived_at
                or not section
                or section.archived_at
                or agent_access.list_level(lid) < access.EDIT
                or issuer_access.list_level(lid) < access.EDIT
            ):
                raise Invalid(
                    "Both issuer and agent need edit access to every active selected list."
                )
    return agent


def _capabilities(value: list[str]) -> list[str]:
    if not isinstance(value, list) or any(x not in CAPABILITIES for x in value):
        raise Invalid("Unsupported connection capability.")
    return sorted(set(value))


def _text(value: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise Invalid("Connection metadata is missing or too long.")
    if any(ord(ch) < 32 for ch in value):
        raise Invalid("Connection metadata must be plain text.")
    return value.strip()


def view(session: Session, row: AgentConnection) -> dict:
    """Private lifecycle view, with no credentials, runtime paths or diagnostic output."""
    now = utcnow()
    token = session.get(Token, row.token_id) if row.token_id else None
    agent = session.get(Account, row.account_id)
    if row.revoked_at or (token and token.revoked_at):
        state, detail = "revoked", "Disconnected. This does not prove a remote process stopped."
    elif not agent or agent.disabled_at:
        state, detail = "problem", "Agent account is disabled."
    elif not row.exchanged_at:
        if row.expires_at <= now:
            state, detail = "expired", "Pairing code expired. Create a new connection."
        else:
            state, detail = "waiting", "Run the connection command on your computer."
    elif not token or (token.expires_at and token.expires_at <= now):
        state, detail = "problem", "Connection credential expired or unavailable. Reconnect."
    elif not row.last_seen_at or now - row.last_seen_at > STALE:
        state, detail = "offline", "Connection not seen recently. Run doctor on the agent computer."
    elif row.check in ("needs_setup", "runtime_unavailable"):
        state, detail = "problem", CHECKS[row.check]
    elif row.check == "ready" and row.verified_at:
        state, detail = "ready", CHECKS["ready"]
    else:
        state, detail = "connected", CHECKS["connected"]
    return {
        "id": row.id,
        "account_id": row.account_id,
        "label": row.label,
        "list_ids": row.list_ids,
        "state": state,
        "capabilities": row.capabilities,
        "last_seen_at": row.last_seen_at,
        "verified_at": row.verified_at,
        "detail": detail,
        "created_at": row.created_at,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
    }


def _event(cx, row: AgentConnection, verb: str):
    cx.record(
        CONNECTION_EVENTS[verb],
        subject_id=row.account_id,
        after={
            "connection_id": row.id,
            "account_id": row.account_id,
            "state": view(cx.session, row)["state"],
        },
        covers=[row],
    )


def issue(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    account_id: str,
    label: str,
    list_ids: list[str],
    ttl_seconds: int = 600,
) -> tuple[dict, str]:
    """Create a short-lived pending connection without granting account access."""
    with apply_change(session, actor) as cx:
        if not _can_manage_agent(session, by, account_id, for_pairing=True):
            raise Forbidden(
                "Only an unrestricted owner, admin, or the agent's owning member "
                "(when BYO is enabled) can connect an agent."
            )
        if accounts.ends_at(session, by) is not None:
            raise Forbidden(
                "A connection lasts until it is revoked, so an expiring token cannot make one. "
                "Connect the agent from the board."
            )
        if not 60 <= ttl_seconds <= 900:
            raise Invalid("Pairing lifetime must be 60 to 900 seconds.")
        _agent_scope(session, account_id, list_ids, by)
        code = secrets.token_urlsafe(32)
        row = AgentConnection(
            id=new_id(),
            account_id=account_id,
            issuer_id=by.account.id,
            issuer_token_id=by.token_id,
            label=_text(label, 80),
            list_ids=sorted(set(list_ids)),
            secret_hash=accounts.hash_token(code),
            expires_at=utcnow() + timedelta(seconds=ttl_seconds),
            created_at=utcnow(),
            capabilities=[],
            check="connected",
        )
        session.add(row)
        with session.no_autoflush:
            _event(cx, row, "created")
    return view(session, row), code


def exchange(
    session: Session,
    *,
    code: str,
    device_name: str,
    adapter: str,
    capabilities: list[str],
    version: str,
) -> dict:
    """Consume once atomically; issue a distinct list-limited write token, never an admin."""
    # The actor is the issuer: the bearer of their one-time consent has no account yet.
    # Take the same write lock before the first lookup (not a cached pre-lock ORM read).
    from slate.service.core import write_lock

    with write_lock:
        row = session.scalar(
            select(AgentConnection)
            .where(AgentConnection.secret_hash == accounts.hash_token(code))
            .execution_options(populate_existing=True)
        )
        if (
            not row
            or not hmac.compare_digest(row.secret_hash, accounts.hash_token(code))
            or row.exchanged_at
            or row.revoked_at
            or row.expires_at <= utcnow()
        ):
            raise Gone("Pairing code is invalid, expired or already used. Create a new connection.")
        issuer = session.get(Account, row.issuer_id, populate_existing=True)
        issuer_token = session.get(Token, row.issuer_token_id, populate_existing=True)
        if (
            issuer is None
            or issuer_token is None
            or issuer_token.account_id != issuer.id
            or issuer_token.revoked_at is not None
            or (issuer_token.expires_at is not None and issuer_token.expires_at <= utcnow())
        ):
            raise Gone("Pairing authorization changed. Create a new connection.")
        by = Principal(issuer, frozenset(issuer_token.scopes.split()), issuer_token.id)
        actor = Actor(row.issuer_id, Source.api)
        with apply_change(session, actor) as cx:
            try:
                if not _can_manage_agent(session, by, row.account_id, for_pairing=True):
                    raise Invalid("Issuer unavailable")
                agent = _agent_scope(session, row.account_id, row.list_ids, by)
            except Invalid:
                raise Gone("Pairing authorization changed. Create a new connection.") from None
            caps = _capabilities(capabilities)
            device_name, adapter, version = (
                _text(device_name, 80),
                _text(adapter, 80),
                _text(version, 40),
            )
            token, plaintext = accounts.create_token(
                session,
                actor,
                account_id=row.account_id,
                scopes=["write"],
                label="Local connection",
                limit={"list_ids": row.list_ids, "level": "edit"},
                by=by,
            )
            row.token_id = token.id
            row.exchanged_at = row.last_seen_at = utcnow()
            row.device_name, row.adapter, row.version = device_name, adapter, version
            row.capabilities = caps
            with session.no_autoflush:
                _event(cx, row, "connected")
        return {
            "connection": view(session, row),
            "token": plaintext,
            "server_protocol": MIN_RUNNER_PROTOCOL,
            "account_handle": agent.handle,
        }


def list_connections(session: Session, *, by: Principal, account_id: str) -> list[dict]:
    """Only the agent itself, its owning member, or an unrestricted manager sees its connections."""
    if by.account.id != account_id and not _can_manage_agent(session, by, account_id):
        raise Forbidden(
            "Only this account, its owning member, or an unrestricted manager can see connections."
        )
    q = select(AgentConnection).where(AgentConnection.account_id == account_id)
    token = session.get(Token, by.token_id)
    if token is not None and token.limit_json and not token.browser_session:
        q = q.where(AgentConnection.token_id == token.id)  # as `accounts.list_tokens` does
    return [
        view(session, row)
        for row in session.scalars(q.order_by(AgentConnection.created_at, AgentConnection.id))
    ]


def _owned(session: Session, by: Principal, connection_id: str, *, manager: bool = False):
    row = session.get(AgentConnection, connection_id, populate_existing=True)
    if not row:
        raise NotFound("Connection not found.")
    if manager and _can_manage_agent(session, by, row.account_id):
        return row
    token = session.get(Token, by.token_id, populate_existing=True)
    account = session.get(Account, by.account.id, populate_existing=True)
    if not (
        row.account_id == by.account.id
        and row.token_id == by.token_id
        and token
        and token.account_id == by.account.id
        and not token.revoked_at
        and (not token.expires_at or token.expires_at > utcnow())
        and account
        and not account.disabled_at
    ):
        raise Forbidden("Use this connection's exact live credential.")
    return row


def heartbeat(
    session: Session,
    actor: Actor,
    *,
    by: Principal,
    connection_id: str,
    check: str,
    capabilities: list[str] | None = None,
) -> dict:
    """Record local health, never launch work; readiness is a recent reported executor probe."""
    with apply_change(session, actor) as cx:
        row = _owned(session, by, connection_id)
        if row.revoked_at:
            raise Gone("Connection revoked.")
        caps = row.capabilities if capabilities is None else _capabilities(capabilities)
        if not set(caps) <= set(row.capabilities):
            raise Invalid("Reconnect to add capabilities.")
        if check not in CHECKS or (check in ("ready", "probe_passed") and "probe" not in caps):
            raise Invalid("Ready requires a supported successful executor probe.")
        if check == "ready" and row.verified_at is None:
            raise Invalid("Run the explicit connection test before reporting ready.")
        old_state = view(session, row)["state"]
        normalized = "ready" if check == "probe_passed" else check
        changed = normalized != row.check or caps != row.capabilities
        row.last_seen_at = utcnow()
        if check == "probe_passed":
            row.verified_at = row.last_seen_at
        elif check in ("runtime_unavailable", "needs_setup") or "probe" not in caps:
            row.verified_at = None
        row.check, row.capabilities = normalized, caps
        with session.no_autoflush:
            # An SSE-only board needs bounded liveness notices even when health is
            # unchanged. Do not make every 30-second beat a new history entry.
            last_notice = session.scalar(
                select(Event.at)
                .where(
                    Event.subject_id == row.account_id,
                    Event.type.in_(("agent.connection_connected", "agent.connection_checked")),
                    Event.after_json["connection_id"].as_string() == row.id,
                )
                .order_by(Event.id.desc())
                .limit(1)
            )
            refresh = last_notice is None or row.last_seen_at - last_notice >= timedelta(seconds=60)
            if (
                changed
                or check == "probe_passed"
                or refresh
                or old_state != view(session, row)["state"]
            ):
                _event(cx, row, "checked")
    return view(session, row)


def revoke(session: Session, actor: Actor, *, by: Principal, connection_id: str) -> None:
    """Revoke this credential; does not assert that a remote process has stopped."""
    with apply_change(session, actor) as cx:
        row = _owned(session, by, connection_id, manager=True)
        if row.revoked_at:
            return
        if row.token_id:
            accounts.revoke_token(session, actor, token_id=row.token_id, by=by)
        row.revoked_at = utcnow()
        with session.no_autoflush:
            _event(cx, row, "revoked")
