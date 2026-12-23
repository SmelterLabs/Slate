"""/batch: many MCP-style operations in one request (see `slate.batch`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from slate import batch
from slate.api.auth import DbSession, ReadAuth
from slate.ratelimit import limiter

router = APIRouter(tags=["batch"])


class OpResult(BaseModel):
    ok: bool
    result: Any = None
    error: str | None = None
    status: int | None = None


class BatchOut(BaseModel):
    atomic: bool
    results: list[OpResult]


@router.post("/batch", response_model=BatchOut, response_model_exclude_none=True)
def run_batch(body: batch.BatchIn, auth: ReadAuth, session: DbSession, request: Request) -> dict:
    """Up to 100 operations in one round trip. Each op is an MCP call: `{tool, action, params,
    ref?}` (tool `item`, `comment`, `list`...; see docs/agents/reference/mcp.md); a
    string param `$ref.field` uses an earlier op's result. `atomic` (default) commits all or
    nothing: on a failure the answer is that op's error status with `failed_op` (its index) and
    nothing is written. `atomic: false` runs each op on its own and reports each slot. Each op
    needs its own scope (a read token can batch reads) and takes one rate-limit unit, a read or a
    write. An op that long-polls (`wait` above 0) is refused: a batch never waits."""
    costs = batch.op_costs(body.ops)
    costs["read"] -= 1  # the request itself was charged as one read
    for kind, cost in costs.items():
        if cost <= 0:
            continue
        verdict = limiter.take(auth.principal.token_id, auth.principal.account.id, kind, cost=cost)
        request.state.ratelimit = verdict
        if not verdict.allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"rate limit: {verdict.limit} {kind}s per minute for this token "
                f"(batch needs {cost}); retry in {verdict.retry_after} s",
                headers={
                    "Retry-After": str(verdict.retry_after),
                    "X-RateLimit-Limit": str(verdict.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
    return batch.run_batch(
        session, auth.principal, auth.actor, body.ops, atomic=body.atomic, views=body.views
    )
