"""Database connections: a request that waits never holds one, and the pool never runs dry.

The token check runs on the event loop. If it ever had to wait for a pooled connection, the
loop would stop, and with it every request that would have handed one back: the whole server
would freeze until the pool's timeout. These tests run a real uvicorn server on a file
database, as in production, keep many requests waiting (long-polls, live streams, uploads
whose body trickles in), and check that an ordinary request still answers at once.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn
from sqlalchemy.orm import sessionmaker

from slate import db as slate_db
from slate.app import create_app
from slate.db import Base, make_engine
from slate.service import accounts

API = "/api/v1"
WAITERS = 40  # well above the 15 connections a default pool would allow


@pytest.fixture
def server(tmp_path, monkeypatch) -> Iterator[tuple[str, dict, object]]:
    monkeypatch.setenv("SLATE_MCP_TOOLS", "all")
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'pool.db').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(slate_db, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    with slate_db.SessionLocal() as s:
        _, _, token = accounts.bootstrap(s, handle="alex", display_name="Alex")
    config = uvicorn.Config(
        create_app(), host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1
    )
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.01)
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"}, engine
    srv.should_exit = True
    thread.join(timeout=5)
    engine.dispose()


def test_file_pool_never_makes_a_caller_wait(tmp_path):
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'p.db').as_posix()}")
    try:
        held = [engine.raw_connection() for _ in range(WAITERS)]
        assert len(held) == WAITERS  # a bounded pool would have timed out here
        for conn in held:
            conn.close()
    finally:
        engine.dispose()


def test_an_idle_connection_keeps_no_statement(tmp_path):
    """sqlite3 would keep a connection's last 128 statements with the values bound to them, so
    an idle connection held the last file it stored. SQLite asks the authorizer when it compiles
    a statement: asked again for the same text, it kept nothing."""
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 's.db').as_posix()}")
    compiled = []
    try:
        conn = engine.raw_connection()
        conn.driver_connection.set_authorizer(lambda *a: compiled.append(a) or sqlite3.SQLITE_OK)
        for _ in range(2):
            cursor = conn.cursor()
            cursor.execute("SELECT length(?)", (b"a stored file",))
            assert cursor.fetchall() == [(13,)]
            cursor.close()
        assert sum(a[0] == sqlite3.SQLITE_SELECT for a in compiled) == 2
        conn.close()
    finally:
        engine.dispose()


def _item(base: str, h: dict) -> str:
    sec = httpx.post(f"{base}{API}/sections", json={"name": "P", "audience": "personal"}, headers=h)
    lst = httpx.post(
        f"{base}{API}/lists", json={"section_id": sec.json()["id"], "name": "T"}, headers=h
    )
    item = httpx.post(
        f"{base}{API}/items", json={"list_id": lst.json()["id"], "title": "x"}, headers=h
    )
    return item.json()["id"]


def _settle(engine, waiters: list[threading.Thread]) -> None:
    """Return once the waiting requests hold (almost) no connection; fail if they never let go.
    A busy machine needs a while to get them all in, so this looks again instead of once. They
    must still be waiting when it returns, or it would prove nothing."""
    time.sleep(1.0)
    deadline = time.monotonic() + 6
    while engine.pool.checkedout() > 5:
        assert time.monotonic() < deadline, engine.pool.status()
        time.sleep(0.05)
    assert all(t.is_alive() for t in waiters)


def test_waiting_requests_do_not_hold_connections(server):
    base, h, engine = server
    item_id = _item(base, h)
    since = httpx.get(f"{base}{API}/checkin", headers=h).json()["next_since"]
    stop = threading.Event()

    def trickle() -> Iterator[bytes]:
        for _ in range(120):
            if stop.is_set():
                return
            yield b"x"
            time.sleep(0.1)

    def upload() -> None:
        with contextlib.suppress(httpx.HTTPError):
            httpx.post(
                f"{base}{API}/items/{item_id}/attachments?filename=a.txt",
                content=trickle(),
                headers={**h, "Content-Type": "text/plain"},
                timeout=40,
            )

    def long_poll() -> None:
        with contextlib.suppress(httpx.HTTPError):
            httpx.get(
                f"{base}{API}/checkin",
                params={"since": since, "wait": 12},
                headers=h,
                timeout=40,
            )

    def stream() -> None:
        try:
            with httpx.stream("GET", f"{base}{API}/events/stream", headers=h, timeout=40) as r:
                for _ in r.iter_bytes():
                    if stop.is_set():
                        return
        except httpx.HTTPError:
            pass

    threads = [
        threading.Thread(target=f) for f in (upload, long_poll) for _ in range(WAITERS // 2)
    ] + [threading.Thread(target=stream) for _ in range(10)]
    for t in threads:
        t.start()
    try:
        _settle(engine, threads)  # bodies trickling, polls and streams waiting
        started = time.perf_counter()
        r = httpx.get(f"{base}{API}/favorites", headers=h, timeout=10)
        elapsed = time.perf_counter() - started
        assert r.status_code == 200, r.text
        assert elapsed < 2.0, f"an ordinary request took {elapsed:.1f} s behind waiting ones"
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=40)


def _mcp_call(
    base: str, h: dict, tool: str, arguments: dict, *, timeout: float = 40
) -> httpx.Response:
    return httpx.post(
        f"{base}/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        headers={
            **h,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        timeout=timeout,
    )


def test_mcp_long_polls_do_not_exhaust_pool_or_threads(server):
    base, h, engine = server
    since = httpx.get(f"{base}{API}/checkin", headers=h).json()["next_since"]
    responses: list[httpx.Response] = []
    lock = threading.Lock()

    def work_poll() -> None:
        r = _mcp_call(base, h, "slate_work", {"action": "next", "params": {"wait": 12}})
        with lock:
            responses.append(r)

    def checkin_poll() -> None:
        r = _mcp_call(base, h, "slate_checkin", {"params": {"since": since, "wait": 12}})
        with lock:
            responses.append(r)

    threads = [
        threading.Thread(target=f) for f in (work_poll, checkin_poll) for _ in range(WAITERS // 2)
    ]
    for t in threads:
        t.start()
    try:
        _settle(engine, threads)  # all 40 MCP long-polls are waiting on the event bus

        started = time.perf_counter()
        r_rest = httpx.get(f"{base}{API}/work", headers=h, timeout=10)
        rest_elapsed = time.perf_counter() - started
        assert r_rest.status_code == 200, r_rest.text
        assert rest_elapsed < 2.0, f"GET /api/v1/work took {rest_elapsed:.2f} s behind MCP waits"

        started = time.perf_counter()
        r_mcp = _mcp_call(base, h, "slate_account", {"action": "me"}, timeout=10)
        mcp_elapsed = time.perf_counter() - started
        assert r_mcp.status_code == 200, r_mcp.text
        body = r_mcp.json()
        assert not body["result"].get("isError"), body
        assert mcp_elapsed < 2.0, f"slate_account me took {mcp_elapsed:.2f} s behind MCP waits"
    finally:
        for t in threads:
            t.join(timeout=40)

    assert len(responses) == WAITERS
    for r in responses:
        assert r.status_code == 200, r.text
        body = r.json()
        assert not body["result"].get("isError"), body
