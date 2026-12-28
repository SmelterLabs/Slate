"""Long-polling: answer now if there is something, else wait for the event bus and look again.

    out = await wait_async(lambda: attempt(session), wait, session)   # REST (async routes)
    out = wait_sync(lambda: attempt(session), wait, session)          # MCP (a worker thread)

`attempt()` returns None for "nothing yet". Between attempts the session's transaction is ended,
so the next attempt reads a fresh snapshot (SQLite WAL keeps a reader on its old one). Any
published event wakes a waiter, which then simply asks again: cheap, and never misses a change
because the subscription (or the published count) is taken before the first attempt.

Each waiter looks again at every event anywhere in Slate, so an account holds a bounded number
of waits (`waits`), and their later looks run beside the threads ordinary requests need.

When the server stops (`bus.stop`), every wait ends at once as if its time had run out, so the
caller gets the usual "nothing yet" and asks again.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable

import anyio
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from slate.ratelimit import Slots
from slate.service import access
from slate.service.bus import bus
from slate.service.core import in_change

MAX_WAIT = 60  # seconds; below the usual 60-100 s proxy and MCP client timeouts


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


async def wait_async[T](attempt: Callable[[], T | None], wait: float, session: Session) -> T | None:
    _not_in_change(session, wait)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, wait)
    async with bus.subscribe() as sub:
        out = await run_in_threadpool(attempt)
        if out is not None or wait <= 0:
            return out
        with _waiting(session):
            while not bus.stopping and (left := deadline - loop.time()) > 0:
                await run_in_threadpool(session.rollback)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(sub.__anext__(), left)
                    await asyncio.sleep(0.02)  # let a change's burst of events land, then
                    sub.drain()  # look once for all of them
                out = await anyio.to_thread.run_sync(_again, attempt, session, limiter=_LOOKERS)
                if out is not None:
                    return out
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
