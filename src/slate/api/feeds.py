"""Per-account revocable read-only ICS calendar feed."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field

from slate.api.auth import DbSession, ReadAuth, WriteAuth
from slate.service import feeds

router = APIRouter(tags=["feeds"])


class CalendarFeedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(
        default=None,
        max_length=100,
        description="Optional label (e.g. 'Phone Calendar')",
    )


class CalendarFeedOut(BaseModel):
    id: str
    account_id: str
    label: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class CalendarFeedCreatedOut(CalendarFeedOut):
    """Includes the plaintext `token` and subscription `url` once, at creation time only."""

    token: str
    url: str


@router.get("/me/calendar-feeds", response_model=list[CalendarFeedOut])
def list_my_calendar_feeds(
    auth: ReadAuth, session: DbSession, include_revoked: bool = False
) -> list[dict[str, Any]]:
    """List your revocable ICS calendar feed tokens (never the secret)."""
    rows = feeds.list_feed_tokens(
        session, auth.principal.account.id, include_revoked=include_revoked
    )
    return [feeds.feed_token_view(r) for r in rows]


@router.post(
    "/me/calendar-feeds",
    status_code=status.HTTP_201_CREATED,
    response_model=CalendarFeedCreatedOut,
)
def create_my_calendar_feed(
    body: CalendarFeedIn, auth: WriteAuth, session: DbSession
) -> dict[str, Any]:
    """Create a revocable read-only ICS calendar feed URL for your dated tasks."""
    row, plaintext = feeds.create_feed_token(
        session, auth.actor, account_id=auth.principal.account.id, label=body.label
    )
    return {
        **feeds.feed_token_view(row),
        "token": plaintext,
        "url": f"/api/v1/feeds/calendar/{plaintext}.ics",
    }


@router.delete("/me/calendar-feeds/{feed_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_calendar_feed(feed_id: str, auth: WriteAuth, session: DbSession) -> Response:
    """Revoke a calendar feed token so its `.ics` URL stops working immediately."""
    feeds.revoke_feed_token(session, auth.actor, feed_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/feeds/calendar/{token}.ics")
def get_ics_calendar_feed(token: str, session: DbSession, assigned_only: bool = False) -> Response:
    """Read-only RFC 5545 `.ics` calendar feed authenticated by its revocable token URL."""
    body = feeds.render_ics_feed(session, token, assigned_only=assigned_only)
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "private, no-cache",
            "Content-Disposition": 'inline; filename="slate-tasks.ics"',
        },
    )
