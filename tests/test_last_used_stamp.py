"""The "last used" stamp on a token or a calendar feed never makes a read wait or fail.

A read stamps its credential at most once a minute, and SQLite has one writer at a time. These
tests hold that writer the ways it is held in production (a change in this process, a commit
outside the change lock, another process) on a real file database, and check that reads answer
without queueing and that the use is written once the writer is done.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from slate import db as slate_db
from slate.app import create_app
from slate.db import Base, make_engine
from slate.models import CalendarFeed, Source, Token, utcnow
from slate.service import accounts, core, feeds
from slate.service.core import Actor

API = "/api/v1"
LONG_AGO = timedelta(hours=1)


class Board:
    """A workspace in a file database with an owner, an agent and the owner's calendar feed."""

    def __init__(self, engine) -> None:  # noqa: ANN001
        self.engine = engine
        with slate_db.SessionLocal() as s:
            owner, token, self.owner = accounts.bootstrap(s, handle="alex", display_name="Alex")
            actor = Actor(account_id=owner.id, source=Source.api)
            agent = accounts.create_account(
                s, actor, handle="my-agent", display_name="My agent", kind="agent"
            )
            agent_token, self.agent = accounts.create_token(
                s, actor, account_id=agent.id, scopes=["write"]
            )
            by = accounts.resolve_token(s, self.owner)
            feed, self.feed = feeds.create_or_rotate_feed(s, actor, account_id=owner.id, by=by)
            self.owner_id, self.agent_id, self.feed_id = token.id, agent_token.id, feed.id
        self.before = utcnow() - LONG_AGO
        for model, row_id in self.rows:
            self.set_used(model, row_id, self.before)
        self.client = TestClient(create_app())

    @property
    def rows(self) -> list[tuple[type, str]]:
        return [(Token, self.owner_id), (Token, self.agent_id), (CalendarFeed, self.feed_id)]

    def set_used(self, model, row_id, at) -> None:  # noqa: ANN001
        with slate_db.SessionLocal() as s:
            s.get(model, row_id).last_used_at = at
            s.commit()

    def used(self, model, row_id):  # noqa: ANN001, ANN201
        with slate_db.SessionLocal() as s:
            return s.get(model, row_id).last_used_at

    def read(self, plaintext: str) -> None:
        r = self.client.get(f"{API}/me", headers={"Authorization": f"Bearer {plaintext}"})
        assert r.status_code == 200, r.text

    def read_all(self) -> None:
        self.read(self.owner)
        self.read(self.agent)
        r = self.client.get(f"{API}/feeds/ics/{self.feed}")
        assert r.status_code == 200, r.text

    @contextlib.contextmanager
    def statements(self) -> Iterator[list[str]]:
        seen: list[str] = []

        def note(_conn, _cursor, statement, *_rest) -> None:  # noqa: ANN001, ANN002
            seen.append(statement)

        event.listen(self.engine, "before_cursor_execute", note)
        try:
            yield seen
        finally:
            event.remove(self.engine, "before_cursor_execute", note)


@pytest.fixture
def board(tmp_path, monkeypatch) -> Iterator[Board]:
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'stamp.db').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(slate_db, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    yield Board(engine)
    engine.dispose()


@contextlib.contextmanager
def change_running() -> Iterator[None]:
    """Another thread is inside `apply_change()` (an import, a bulk edit)."""
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with core.write_lock:
            held.set()
            done.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(5)
    try:
        yield
    finally:
        done.set()
        thread.join(5)


@contextlib.contextmanager
def database_busy(engine) -> Iterator[None]:  # noqa: ANN001
    """Something writes without the change lock: an engine's bookkeeping, or another process."""
    conn = engine.raw_connection()
    try:
        conn.driver_connection.execute("BEGIN IMMEDIATE")
        yield
    finally:
        conn.rollback()
        conn.close()


def test_reads_do_not_touch_the_database_writer_while_a_change_runs(board):
    with change_running(), board.statements() as seen:
        board.read_all()
    assert not [s for s in seen if s.startswith(("UPDATE", "BEGIN IMMEDIATE"))]
    assert [board.used(*row) for row in board.rows] == [board.before] * 3


def test_reads_answer_without_queueing_when_the_database_is_busy(board):
    with database_busy(board.engine), board.statements() as seen:
        board.read_all()
    # Asked for the writer once each, with no busy wait, and never sent the UPDATE.
    asked = [i for i, s in enumerate(seen) if s == "BEGIN IMMEDIATE"]
    assert len(asked) == 3
    assert all(seen[i - 1] == "PRAGMA busy_timeout=0" for i in asked)
    assert not [s for s in seen if s.startswith("UPDATE")]
    assert [board.used(*row) for row in board.rows] == [board.before] * 3


def test_a_connection_gets_its_busy_wait_back(board):
    with database_busy(board.engine):
        board.read_all()
    board.read_all()
    held = [board.engine.raw_connection() for _ in range(5)]
    try:
        waits = {c.driver_connection.execute("PRAGMA busy_timeout").fetchone()[0] for c in held}
    finally:
        for conn in held:
            conn.close()
    assert waits == {slate_db.BUSY_TIMEOUT_MS}


@pytest.mark.parametrize("busy", ["change", "database"])
def test_a_use_that_could_not_be_written_is_written_by_the_next_stamp(board, busy):
    start = utcnow()
    with change_running() if busy == "change" else database_busy(board.engine):
        board.read(board.agent)
        assert board.client.get(f"{API}/feeds/ics/{board.feed}").status_code == 200
    end = utcnow()
    assert board.used(Token, board.agent_id) == board.before
    # The agent never calls again. Whoever opens the page that shows it stamps their own token
    # first, and that writes what was missed, with the time it happened.
    board.read(board.owner)
    assert start <= board.used(Token, board.agent_id) <= end
    assert start <= board.used(CalendarFeed, board.feed_id) <= end
    assert board.used(Token, board.owner_id) >= end


def test_a_read_survives_a_stamp_the_disk_refuses(board):
    def refuse(_conn, _cursor, statement, *_rest) -> None:  # noqa: ANN001, ANN002
        if statement.startswith("UPDATE"):
            raise sqlite3.OperationalError("database or disk is full")

    event.listen(board.engine, "before_cursor_execute", refuse)
    try:
        board.read_all()
    finally:
        event.remove(board.engine, "before_cursor_execute", refuse)
    board.read_all()  # the write lock and the connections were handed back
    assert all(board.used(*row) > board.before for row in board.rows)


def test_a_quiet_database_is_stamped_at_once_and_once_a_minute(board):
    with board.statements() as seen:
        board.read_all()
        board.read_all()
    assert len([s for s in seen if s.startswith("UPDATE")]) == 3
    assert all(board.used(*row) > board.before for row in board.rows)
