"""Batch: many operations in one request, all-or-nothing by default.

    POST /api/v1/batch
    {"ops": [
        {"ref": "t", "tool": "item", "action": "create",
         "params": {"list_id": "Ab12Cd34Ef56", "title": "Renew passport"}},
        {"tool": "comment", "action": "add", "params": {"id": "$t.id", "body_md": "Filed"}}
    ]}

An op is exactly an MCP call (`tool`, `action`, `params`): the same action table
(`slate.mcp_tools.TOOLS`), the same params models, the same service functions, the same output.
`tool` may drop its `slate_` prefix. A string param that is exactly `$<ref>` or
`$<ref>.<path>` is replaced by an earlier op's result (`$t.id`, `$t.status.name`).

`atomic` (default true) runs every op inside one `apply_change()` block: one transaction, one
commit, events published only if every op succeeds, and the first failure rolls everything
back. With `atomic: false` each op commits on its own and a failure is reported in its slot
while the rest carry on. Either way a batch is one round trip: 50 creates cost one request
instead of fifty.

`views` says which state of a task an op answers with. `"final"` (default): every write op
that answers with a task (create, update, set_status, report, ...) answers with the task as
the whole batch left it, built once after the commit for all ops together, outside the write
lock. Two ops on one task therefore both show the end state, and a task deleted for good later
in the batch answers `null`. `"each"`: each op answers with the task as it was right after that
op, built inside the batch (slower, and an atomic batch holds the write lock while it
builds). Read ops (`get`, `query`, ...) and `$ref` lookups always see the state at
their point in the batch: `$t.status.name` is the status right after op `t`.

Filing several items in one batch is several separate `POST /items`; it never creates children
(AGENTS.md rule 1). A batch cannot contain another batch or a long-poll. An op with `wait` above
0 (`checkin`, `work next`, `work finish` with `next.wait`) is refused before it runs. An atomic
batch would hold the write lock while it waited.
"""

from __future__ import annotations

import re
import time
from contextlib import nullcontext
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from slate.models import Item
from slate.service.accounts import Principal
from slate.service.core import Actor, apply_change
from slate.service.errors import Forbidden, Invalid, ServiceError

MAX_OPS = 100
# Nested batches are refused. So is running an automation: it commits each action on its own
# and calls out to webhooks, which an atomic batch could neither hold nor roll back.
EXCLUDED = {
    ("slate_batch", "run"),
    ("slate_automation", "run"),
}
# Reading an uploaded file takes seconds: never under the write lock an atomic batch holds.
READS_FILES = {
    ("slate_doc", "upload"),
    ("slate_doc", "restore_revision"),
    ("slate_item", "promote_attachment"),
}
# An atomic batch that has held the write lock this long is given up and rolled back.
ATOMIC_SECONDS = 20.0
MAX_REFERENCE_CHARS = 1_000_000  # what one batch's `$ref`s may paste in, all together
_REF = re.compile(r"^\$([a-z][a-z0-9_]{0,31})((?:\.[A-Za-z0-9_]+)*)$")


class Op(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(description="MCP tool name, with or without `slate_` (item, comment, ...)")
    action: str | None = Field(
        default=None, description="The tool's action; omit for single-action tools"
    )
    params: dict[str, Any] = Field(default_factory=dict)
    ref: str | None = Field(
        default=None,
        pattern=r"^[a-z][a-z0-9_]{0,31}$",
        description="Name this op's result so later ops can say `$name.field`",
    )


class BatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ops: list[Op] = Field(min_length=1, max_length=MAX_OPS)
    atomic: bool = Field(
        default=True, description="All or nothing (default); false = each op commits alone"
    )
    views: Literal["final", "each"] = Field(
        default="final",
        description="Tasks in write results: `final` (default, faster) = as the whole batch "
        "left them; `each` = as each op left them",
    )


class Later:
    """A task a write op answers with, built after the batch commits (`views="final"`)."""

    __slots__ = ("id",)

    def __init__(self, item_id: str) -> None:
        self.id = item_id


class BatchFailed(ServiceError):
    """An atomic batch stopped at op `index`; nothing was written."""

    def __init__(self, index: int, cause: Exception) -> None:
        super().__init__(f"op {index}: {cause}. Nothing was written.")
        self.index = index
        self.cause = cause


class Refs(dict[str, Any]):
    """The results later ops may name, and how much of them has been pasted in: a result that
    is pasted twice into an op whose own result is pasted twice doubles at every step."""

    pasted = 0

    def paste(self, value: Any) -> Any:
        self.pasted += _size(value)
        if self.pasted > MAX_REFERENCE_CHARS:
            raise Invalid("`$ref`s paste in too much; name the one field each op needs")
        return value


def _size(value: Any) -> int:
    if isinstance(value, dict):
        return sum(len(str(k)) + _size(v) for k, v in value.items()) + 1
    if isinstance(value, list):
        return sum(map(_size, value)) + 1
    return len(value) if isinstance(value, str) else 1


def _resolve(value: Any, refs: Refs, session: Any) -> Any:
    if isinstance(value, str):
        m = _REF.match(value)
        if not m:
            return value
        name, path = m.group(1), m.group(2)
        if name not in refs:
            raise Invalid(f"`{value}` names no earlier op (refs so far: {sorted(refs) or 'none'})")
        out = refs[name]
        for key in filter(None, path.split(".")):
            if isinstance(out, Later):
                if key == "id":  # the common `$t.id` needs no view
                    out = out.id
                    continue
                out = _now(session, out)
            if isinstance(out, dict) and key in out:
                out = out[key]
            elif isinstance(out, list) and key.isdigit() and int(key) < len(out):
                out = out[int(key)]
            else:
                raise Invalid(f"`{value}`: the result of `{name}` has no `{key}`")
        return refs.paste(_now(session, out))
    if isinstance(value, dict):
        return {k: _resolve(v, refs, session) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, refs, session) for v in value]
    return value


def _now(session: Any, value: Any) -> Any:
    """`value` with its `Later` marks built as the task stands now (inside the batch)."""
    if isinstance(value, Later):
        from slate.mcp_tools import item_views

        row = session.get(Item, value.id)
        return item_views(_Views(session), [row])[0] if row is not None else None
    if isinstance(value, list) and any(isinstance(v, Later) for v in value):
        return [_now(session, v) for v in value]
    return value


class _Views:
    """Enough of `mcp_tools.Local` to build item views."""

    later = None

    def __init__(self, session: Any) -> None:
        self.session = session


def _marks(value: Any, into: list[str]) -> None:
    if isinstance(value, Later):
        into.append(value.id)
    elif isinstance(value, list):
        for v in value:
            _marks(v, into)
    elif isinstance(value, dict):
        for v in value.values():
            _marks(v, into)


def _fill(value: Any, built: dict[str, dict]) -> Any:
    if isinstance(value, Later):
        return built.get(value.id)
    if isinstance(value, list):
        return [_fill(v, built) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, built) for k, v in value.items()}
    return value


def _finish(session: Any, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build every task the results name, once each and all together, after the commit."""
    from slate.mcp_tools import item_views

    ids: list[str] = []
    _marks(results, ids)
    if not ids:
        return results
    wanted = list(dict.fromkeys(ids))
    rows = list(session.scalars(select(Item).where(Item.id.in_(wanted))))
    built = {v["id"]: v for v in item_views(_Views(session), rows)}
    return _fill(results, built)


def op_costs(ops: list[Op]) -> dict[str, int]:
    """The rate-limit units a batch takes: one read or one write for each op."""
    writes = mutating_op_count(ops)
    return {"read": len(ops) - writes, "write": writes}


def mutating_op_count(ops: list[Op]) -> int:
    """How many ops in `ops` require write/admin scope."""
    from slate.mcp_tools import TOOLS, single_action

    count = 0
    for op in ops:
        name = op.tool if op.tool.startswith("slate_") else f"slate_{op.tool}"
        spec = TOOLS.get(name)
        if spec is None:
            continue
        action_name = op.action or (next(iter(spec.actions)) if single_action(spec) else None)
        action = spec.actions.get(action_name) if action_name else None
        if action is not None and action.scope != "read":
            count += 1
    return count


def _prepare(
    session: Any, op: Op, refs: Refs, principal: Principal, locked: bool
) -> tuple[Any, BaseModel]:
    from slate.mcp_tools import TOOLS, ToolError, single_action

    name = op.tool if op.tool.startswith("slate_") else f"slate_{op.tool}"
    spec = TOOLS.get(name)
    if spec is None:
        raise Invalid(f"unknown tool '{op.tool}'")
    action_name = op.action or (next(iter(spec.actions)) if single_action(spec) else None)
    if action_name is None:
        raise Invalid(f"{name} needs an action: one of {', '.join(spec.actions)}")
    action = spec.actions.get(action_name)
    if action is None:
        raise Invalid(f"unknown action '{action_name}' for {name}")
    if (name, action_name) in EXCLUDED or action.local is None:
        raise Invalid(f"{name} {action_name} cannot run inside a batch")
    if locked and (name, action_name) in READS_FILES:
        raise Invalid(
            f"{name} {action_name} reads a file, which would hold up every other write; call it "
            "on its own, or send the batch with atomic false"
        )
    if not principal.has(action.scope):
        raise Forbidden(f"this token lacks the '{action.scope}' scope for {name} {action_name}")
    try:
        params = action.params.model_validate(_resolve(op.params, refs, session))
    except ValidationError as exc:
        msg = "; ".join(
            f"{'.'.join(str(x) for x in e['loc']) or 'params'}: {e['msg']}" for e in exc.errors()
        )
        raise Invalid(msg) from None
    except ToolError as exc:  # pragma: no cover - params models do not raise it today
        raise Invalid(str(exc)) from None
    if _waits(params):
        raise Invalid(
            f"{name} {action_name}: wait cannot be used inside a batch (a batch never "
            "long-polls); call it on its own, or pass wait 0"
        )
    return action, params


def _waits(params: BaseModel) -> bool:
    """Does this op long-poll (`wait`, or `next.wait` on `work finish`)?"""
    if (getattr(params, "wait", 0) or 0) > 0:
        return True
    nxt = getattr(params, "next", None)
    if isinstance(nxt, BaseModel):
        return (getattr(nxt, "wait", 0) or 0) > 0
    if isinstance(nxt, dict):
        try:
            return float(nxt.get("wait") or 0) > 0
        except (TypeError, ValueError):
            return False  # the action refuses the bad value itself
    return False


def _run_one(
    session: Any,
    principal: Principal,
    actor: Actor,
    op: Op,
    refs: Refs,
    final: bool,
    locked: bool = False,
) -> Any:
    from slate.mcp_tools import Local, ToolError

    action, params = _prepare(session, op, refs, principal, locked)
    # Only writes defer their views: a read answers with what it saw at its point.
    later = [] if final and action.scope != "read" else None
    try:
        result = action.local(Local(session, principal, actor, later), params)
    except ToolError as exc:
        raise Invalid(str(exc)) from None
    if op.ref:
        refs[op.ref] = result
    return result


def run_batch(
    session: Any,
    principal: Principal,
    actor: Actor,
    ops: list[Op],
    *,
    atomic: bool = True,
    views: str = "final",
) -> dict[str, Any]:
    """Run `ops` in order. Returns `{atomic, results: [{ok, result} | {ok, error}]}`.

    Atomic: raises `BatchFailed` (carrying the op index) on the first failure, writing nothing.
    `views="final"` builds the tasks write ops answer with after the commit (see the module).
    """
    final = views == "final"
    refs = Refs()
    results: list[dict[str, Any]] = []
    if atomic:
        # A batch that only reads changes nothing: it takes no lock and holds nobody up.
        writes = mutating_op_count(ops) > 0
        with apply_change(session, actor) if writes else nullcontext():
            started = time.monotonic()
            for i, op in enumerate(ops):
                try:
                    if writes and time.monotonic() - started > ATOMIC_SECONDS:
                        raise Invalid("the batch is taking too long; send it in smaller parts")
                    result = _run_one(session, principal, actor, op, refs, final, writes)
                except ServiceError as exc:
                    raise BatchFailed(i, exc) from exc
                results.append({"ok": True, "result": result})
        return {"atomic": True, "results": _finish(session, results)}

    for op in ops:
        try:
            result = _run_one(session, principal, actor, op, refs, final)
            results.append({"ok": True, "result": result})
        except ServiceError as exc:
            session.rollback()
            results.append({"ok": False, "error": str(exc), "status": _status_of(exc)})
    return {"atomic": False, "results": _finish(session, results)}


def _status_of(exc: ServiceError) -> int:
    from slate.api import status_of

    return status_of(exc)
