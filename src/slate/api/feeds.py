"""Read-only ICS calendar feed routes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from slate.api.auth import DbSession, ReadAuth, WriteAuth, public_origin
from slate.api.collaboration import Attempts, client_key
from slate.service import feeds as feeds_svc
from slate.service.errors import NotFound

router = APIRouter(tags=["feeds"])
_reads = Attempts()  # per feed address
_invalid_reads = Attempts()  # per client address: invalid/not-found feed probes


class CalendarFeedStatusOut(BaseModel):
    active: bool
    id: str | None = None
    created_at: datetime | None = None
    last_used_at: datetime | None = None


class CalendarFeedCreatedOut(BaseModel):
    """Includes the revocable feed token and URL once at creation/rotation."""

    id: str
    token: str
    url: str
    created_at: datetime


@router.get("/me/calendar-feed", response_model=CalendarFeedStatusOut)
def get_my_calendar_feed(auth: ReadAuth, session: DbSession) -> CalendarFeedStatusOut:
    """Metadata for the signed-in account's active read-only ICS calendar feed (never the token)."""
    feed = feeds_svc.get_active_feed(session, auth.account.id)
    if feed is None:
        return CalendarFeedStatusOut(active=False)
    return CalendarFeedStatusOut(
        active=True,
        id=feed.id,
        created_at=feed.created_at,
        last_used_at=feed.last_used_at,
    )


@router.post(
    "/me/calendar-feed",
    status_code=status.HTTP_201_CREATED,
    response_model=CalendarFeedCreatedOut,
)
def create_my_calendar_feed(
    auth: WriteAuth, session: DbSession, request: Request, response: Response
) -> CalendarFeedCreatedOut:
    """Create or rotate a revocable read-only `.ics` calendar feed URL (token shown once)."""
    feed, token = feeds_svc.create_or_rotate_feed(
        session, auth.actor, account_id=auth.account.id, by=auth.principal
    )
    base = public_origin(request)
    url = f"{base}/api/v1/feeds/ics/{token}"
    response.headers["Cache-Control"] = "no-store"
    return CalendarFeedCreatedOut(
        id=feed.id,
        token=token,
        url=url,
        created_at=feed.created_at,
    )


@router.delete("/me/calendar-feed", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_calendar_feed(auth: WriteAuth, session: DbSession) -> Response:
    """Revoke the signed-in account's read-only ICS calendar feed URL."""
    feeds_svc.revoke_feed(session, auth.actor, account_id=auth.account.id, by=auth.principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/feeds/ics/{token}")
def get_ics_feed(
    token: str,
    request: Request,
    session: DbSession,
    scope: Literal["mine", "all"] = "mine",
) -> Response:
    """Read-only RFC 5545 `.ics` calendar feed for the account owning `token`. A calendar asks a
    few times an hour; past ten times a minute the answer is 429."""
    key = client_key(request)
    _invalid_reads.take(key, spend=False)
    _reads.take(token)
    try:
        ics = feeds_svc.render_ics_for_token(session, token, scope=scope)
    except NotFound:
        _invalid_reads.take(key, spend=True)
        raise
    return Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=300",
            "Content-Disposition": 'inline; filename="slate.ics"',
            "X-Content-Type-Options": "nosniff",
        },
    )
