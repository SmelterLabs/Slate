"""Speed and waiting, measured so that a slow machine cannot fail a test and a slow Slate does.

Which one to use (docs/repository-checks.md, "Speed checks"):

- `steps`: count SQLite's work. Nothing else on the machine moves it.
- `assert_reads_once`: how the time grows between a short text and a long one.
- `quickest`: a wall-clock limit that has to stay, met by any one of several tries.
- `ARRIVES`: how long to wait for something that must happen. It ends when it does.
- `STARTS`: the same, when a new process has to start first.
- `until`, `wait_until`: look again until something is so, instead of sleeping and hoping.
- `HELD`: how long to hold up what others must not wait for."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterator

# Bounds a missing event, thread or answer; it is no speed limit. The longest a CI machine has
# been seen to stand still is 3 s.
ARRIVES = 20
# Far past ARRIVES, so whatever does wait for the thing held is always caught.
HELD = 3 * ARRIVES

# For a new process: a machine short of memory reads the whole interpreter from its disk.
STARTS = 9 * ARRIVES

GROWTH = 8  # the long text is this many times the short one


def steps(db, fn):
    """`fn()` and how many SQLite steps it took. `db` is a session on the connection
    `fn` uses (in memory, every session and request shares one)."""
    raw = db.connection().connection.driver_connection
    count = 0

    def tick():
        nonlocal count
        count += 1
        return 0

    raw.set_progress_handler(tick, 1)
    try:
        return fn(), count
    finally:
        raw.set_progress_handler(None, 0)


def assert_reads_once(fn: Callable, make: Callable[[int], object], size: int) -> None:
    """`fn(make(size))` takes time in step with `size`, not with its square or worse. It is
    compared with `GROWTH` runs on a text `GROWTH` times shorter: a reading in step takes as long,
    one that rereads the text for each character `GROWTH` times as long, and the limit is 3 times.
    Each side keeps its best time, so a pause only means another try; the two take about as long,
    so a crowded machine interrupts both alike."""
    part, whole = make(size // GROWTH), make(size)
    parts_took = whole_took = math.inf
    start = time.perf_counter()
    tries = 0
    while tries < 5 or (tries < 20 and time.perf_counter() - start < 10):
        tries += 1
        began = time.perf_counter()
        for _ in range(GROWTH):
            fn(part)
        between = time.perf_counter()
        fn(whole)
        parts_took = min(parts_took, between - began)
        whole_took = min(whole_took, time.perf_counter() - between)
        if whole_took <= 3 * parts_took:
            return
    raise AssertionError(
        f"the text took {whole_took / parts_took:.1f} times as long as {GROWTH} runs of an eighth "
        f"of it ({whole_took * 1000:.2f} ms and {parts_took * 1000:.2f} ms)"
    )


async def quickest(attempt: Callable[[], Awaitable[None]], within: float, tries: int = 8) -> None:
    """Any one of `tries` calls of `attempt` finishes `within` seconds."""
    took: list[float] = []
    while not took or (min(took) >= within and len(took) < tries):
        start = time.monotonic()
        await attempt()
        took.append(time.monotonic() - start)
    assert min(took) < within, took


def _looks(check: Callable[[], object], what: str) -> Iterator[None]:
    deadline = time.monotonic() + ARRIVES
    while not check():
        assert time.monotonic() < deadline, f"still waiting for {what}"
        yield


async def until(check: Callable[[], object], what: str) -> None:
    """Return once `check()` is true."""
    for _ in _looks(check, what):
        await asyncio.sleep(0.01)


def wait_until(check: Callable[[], object], what: str) -> None:
    """`until`, for a test without an event loop."""
    for _ in _looks(check, what):
        time.sleep(0.01)
