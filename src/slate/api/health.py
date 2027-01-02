"""/health: is Slate working, and what broke (owners and admins). `GET /health` outside the API
is the same verdict without details, for anyone (slate.app)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from slate.api.auth import AdminAuth, DbSession, ReadAuth
from slate.service import health

router = APIRouter(tags=["health"])


class HealthCheck(BaseModel):
    key: str
    label: str
    status: str  # ok | warn | fail | off
    detail: str | None = None


class HealthOut(BaseModel):
    status: str  # ok | warn | fail: the worst check
    at: datetime
    version: str
    uptime_s: float
    window_minutes: int
    slow_ms: float
    alert_after: int
    checks: list[HealthCheck]
    scheduler: dict[str, Any]
    pollers: list[dict[str, Any]]
    engines: list[HealthCheck]
    agents: dict[str, Any]
    latency: dict[str, Any]
    automations: dict[str, Any]
    queues: dict[str, Any]
    db: dict[str, Any]
    backups: dict[str, Any] | None = None  # the deploy pack's last backup run, when it records one
    quarantined_events: dict[str, Any] | None = None


class QuarantineReplayIn(BaseModel):
    engine: str
    event_id: str | None = None


@router.get("/health", response_model=HealthOut)
def get_health(auth: ReadAuth, session: DbSession) -> dict:
    """Slate's health, for owners and admins: `status` (ok, warn or fail: the worst of
    `checks`), all twelve background pollers (recurring, due, reminders, digest, escalation,
    trash, leases, chat_turns, doc_turns, sessions, chat_uploads, updates) with each poller's
    last run, last success, error and failures in a row, the engines
    (scheduler, automations, push, email), calls per token over the last hour
    (errors, error rate, slow calls, average and worst time) with recent examples, request
    latency percentiles, failed automation runs in the last day, queue depths and engine lag,
    and database size and free disk. Counters start over when Slate restarts. A poller that
    fails `alert_after` runs in a row records `health.alert` (and `health.recovered` once it
    works again)."""
    health.require_viewer(session, auth.account)
    return health.report(session, viewer=auth.account)


@router.post("/health/quarantine/replay")
def replay_quarantined(
    body: QuarantineReplayIn, auth: AdminAuth, session: DbSession
) -> dict[str, int]:
    """Replay quarantined poison events for one background engine (`automations`, `push`, or
    `email`). Owners and admins only."""
    health.require_viewer(session, auth.account)
    return health.replay_quarantined(session, body.engine, event_id=body.event_id)
