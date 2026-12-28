"""Long-polling: answer now if there is something, else wait for the event bus and look again.

    out = await wait_async(lambda: attempt(session), wait, session)   # REST (async routes)
    out = wait_sync(lambda: attempt(session), wait, session)          # MCP (a worker thread)

`attempt()` returns None for "nothing yet". Between attempts the session's transaction is ended,
so the next attempt reads a fresh snapshot (SQLite WAL keeps a reader on its old one). A
published event wakes a waiter, which then simply asks again, and never misses a change
because the subscription (or the published count) is taken before the first attempt.

`wait_async` asks again at once only for an event that may concern its caller
(`checkin.may_concern`). One that does not is still followed by a look within `SKIPPED_LOOK`
seconds, because some tasks come free by the clock alone (a start date passes, a pause ends).

An account holds a bounded number of waits (`waits`), and their later looks run beside the
threads ordinary requests need.

When the server stops (`bus.stop`), every wait ends at once as if its time had run out, so the
caller gets the usual "nothing yet" and asks again.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from typing import Any

import anyio
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from slate import db
from slate.models import Account
from slate.ratelimit import Slots
from slate.service import access, checkin
from slate.service.bus import bus
from slate.service.core import in_change

MAX_WAIT = 60  # seconds; below the usual 60-100 s proxy and MCP client timeouts
SKIPPED_LOOK = 10.0  # seconds from an event that was not the caller's to the next look
BURST = 20  # past this many events at once, one look costs less than asking about each

waits = Slots("requests waiting for news", each=50, total=500)
_LOOKERS = anyio.CapacityLimiter(8)


def _again[T](attempt: Callable[[], T | None], session: Session) -> T | None:
    """A later look, by a caller whose token or share may have been taken away meanwhile. A
    server that is stopping hands out nothing more: the taker could not report back."""
    access.refresh(session)
    return None if bus.stopping else attempt()


def _waiting(session: Session) -> contextlib.AbstractContextManager[None]:
    caller = access.caller(session)
    return waits.hold(caller.account_id if caller is not None else "")


def _not_in_change(session: Session, wait: float) -> None:
    # A wait inside apply_change() would sleep holding the write lock, and the rollback
    # between attempts would throw away the change's earlier writes.
    if wait > 0 and in_change(session):
        raise RuntimeError("a long-poll cannot wait inside a change (apply_change)")


def _concerns(account_id: str, messages: list[dict[str, Any]], pool: bool) -> bool:
    with db.SessionLocal() as session:
        account = session.get(Account, account_id)
        return account is None or any(
            checkin.may_concern(session, account, m, pool=pool) for m in messages
        )


async def wait_async[T](
    attempt: Callable[[], T | None], wait: float, session: Session, *, pool: bool = True
) -> T | None:
    """`pool=False` when `attempt` never answers with a task nobody is assigned to: the caller
    is then not woken for changes to those."""
    _not_in_change(session, wait)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, wait)
    async with bus.subscribe() as sub:
        out = await run_in_threadpool(attempt)
        if out is not None or wait <= 0:
            return out
        caller = access.caller(session)
        look_by = deadline
        with _waiting(session):
            await run_in_threadpool(session.rollback)
            while not bus.stopping and loop.time() < deadline:
                got: list[dict[str, Any]] = []
                with contextlib.suppress(TimeoutError):
                    got.append(await asyncio.wait_for(sub.get(), look_by - loop.time()))
                    await asyncio.sleep(0.02)  # let a change's burst of events land, then
                    got += sub.take_ready()  # look once for all of them
                if (
                    0 < len(got) <= BURST
                    and loop.time() < look_by
                    and caller is not None
                    and not await anyio.to_thread.run_sync(
                        _concerns, caller.account_id, got, pool, limiter=_LOOKERS
                    )
                    and not bus.stopping  # asked last: a stop meanwhile still gets its look
                ):
                    look_by = min(look_by, loop.time() + SKIPPED_LOOK)
                    continue
                look_by = deadline
                out = await anyio.to_thread.run_sync(_again, attempt, session, limiter=_LOOKERS)
                if out is not None:
                    return out
                await run_in_threadpool(session.rollback)
    return None


def wait_sync[T](attempt: Callable[[], T | None], wait: float, session: Session) -> T | None:
    _not_in_change(session, wait)
    deadline = time.monotonic() + max(0.0, wait)
    seq = bus.seq
    out = attempt()
    if out is not None or wait <= 0:
        return out
    with _waiting(session):
        while not bus.stopping and (left := deadline - time.monotonic()) > 0:
            session.rollback()
            bus.wait_sync(seq, left)
            seq = bus.seq
            out = _again(attempt, session)
            if out is not None:
                return out
    return None
