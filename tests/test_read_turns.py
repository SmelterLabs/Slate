"""Reads take turns (`db.SerialCursor`): a small one passes while a long one is still searching,
the rows are SQLite's own, and a read that fails lets the others go on.

A search is held where the test wants it by an SQL function that waits, so nothing here depends
on how fast the machine is. `TURN` is set to 0 where a read must be past its first turn: a turn
then ends after its first rows."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from measure import ARRIVES, HELD, wait_until
from slate import db as slate_db
from slate.db import make_engine

ROWS = 400


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'turns.db').as_posix()}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.exec_driver_sql(
            "INSERT INTO t WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n"
            f" WHERE i < {ROWS}) SELECT i, 'row' || i FROM n"
        )
    yield engine
    engine.dispose()


class Held:
    """A read of every row of `t`, in a thread of its own, that stops inside SQLite at row `at`
    until `let_go` is set."""

    def __init__(self, engine, at: int) -> None:
        self.searching, self.let_go = threading.Event(), threading.Event()
        self.rows: list = []

        def step(i: int) -> int:
            if i == at:
                self.searching.set()
                self.let_go.wait(HELD)
            return 1

        def read() -> None:
            with engine.connect() as conn:
                conn.connection.driver_connection.create_function("step", 1, step)
                sql = "SELECT id FROM t WHERE step(id) = 1 ORDER BY id"
                self.rows = conn.exec_driver_sql(sql).fetchall()

        self.thread = threading.Thread(target=read, daemon=True)
        self.thread.start()
        assert self.searching.wait(ARRIVES)

    def finish(self) -> None:
        self.let_go.set()
        self.thread.join(ARRIVES)
        assert self.rows == [(i,) for i in range(1, ROWS + 1)]


def _in_thread(fn) -> threading.Thread:
    thread = threading.Thread(target=fn, daemon=True)
    thread.start()
    return thread


def _free() -> bool:
    """Nobody holds a turn: the next read of either kind starts at once."""
    return not slate_db.STATEMENT_LOCK.locked() and not slate_db.LONG_READS.held.locked()


def test_small_reads_pass_while_a_long_one_searches(engine, monkeypatch):
    monkeypatch.setattr(slate_db, "TURN", 0, raising=False)
    long_read = Held(engine, at=300)
    answers: list = []

    def small() -> None:
        with engine.connect() as conn:
            for i in (1, 7, ROWS):
                answers.append(conn.exec_driver_sql(f"SELECT v FROM t WHERE id = {i}").scalar())

    reader = _in_thread(small)
    try:
        reader.join(ARRIVES)
        assert answers == ["row1", "row7", f"row{ROWS}"]
        assert long_read.thread.is_alive(), "they were answered only after the long read"
    finally:
        long_read.finish()


def test_two_long_reads_take_turns():
    """The one that lets go cannot take its turn straight back while another waits for it."""
    order: list[str] = []
    in_turn, go_on = threading.Event(), threading.Event()

    def first() -> None:
        with slate_db.LONG_READS:
            in_turn.set()
            assert go_on.wait(ARRIVES)
            order.append("first")
        with slate_db.LONG_READS:
            order.append("first again")

    def second() -> None:
        with slate_db.LONG_READS:
            order.append("second")

    a = _in_thread(first)
    assert in_turn.wait(ARRIVES)
    b = _in_thread(second)
    wait_until(slate_db.LONG_READS.next.locked, "the second to queue")
    go_on.set()
    a.join(ARRIVES)
    b.join(ARRIVES)
    assert order == ["first", "second", "first again"]
    assert _free()


@pytest.mark.parametrize("turn", [0, HELD])  # every turn as short, and as long, as it gets
def test_rows_are_sqlites_own_at_every_size(engine, monkeypatch, turn):
    monkeypatch.setattr(slate_db, "TURN", turn)
    plain = sqlite3.connect(engine.url.database)
    statements = [f"SELECT id, v FROM t ORDER BY id LIMIT {n}" for n in range(140)]
    statements += [
        "SELECT id, v FROM t ORDER BY v DESC",
        "SELECT id % 7, count(*), max(v) FROM t GROUP BY id % 7",
        "SELECT max(id) FROM t",
        "SELECT id FROM t WHERE id < 0",
        "SELECT NULL UNION ALL SELECT x'00ff' UNION ALL SELECT 1.5",
        "PRAGMA table_info(t)",
        "EXPLAIN QUERY PLAN SELECT * FROM t",
        "INSERT INTO t (id, v) SELECT id + 1000, v FROM t WHERE id <= 90 RETURNING id",
        "UPDATE t SET v = 'new' WHERE id > 1000 RETURNING id, v",
        "DELETE FROM t WHERE id > 1000 RETURNING id",
    ]
    try:
        with engine.connect() as conn:
            for sql in statements:
                expected = plain.execute(sql).fetchall()
                plain.rollback()
                if "RETURNING" in sql:  # the plain connection changed nothing for good
                    continue
                result = conn.exec_driver_sql(sql)
                head = [result.fetchone(), *result.fetchmany(3)]
                assert [r for r in head if r is not None] + result.fetchall() == expected, sql
            for sql in statements[-3:]:
                assert len(conn.exec_driver_sql(sql).fetchall()) == 90, sql
    finally:
        plain.close()
    assert _free()


@pytest.mark.parametrize("at", [2, 300])  # in the first turn, and long after it
def test_a_read_that_fails_lets_the_others_go_on(engine, monkeypatch, at):
    monkeypatch.setattr(slate_db, "TURN", 0)

    def step(i: int) -> int:
        if i == at:
            raise ValueError("a broken row")
        return 1

    raw = engine.raw_connection()
    try:
        raw.driver_connection.create_function("step", 1, step)
        cursor = raw.cursor()
        with pytest.raises(sqlite3.OperationalError):
            cursor.execute("SELECT id FROM t WHERE step(id) = 1 ORDER BY id")
        assert _free()
        cursor.execute("SELECT count(*) FROM t")
        assert cursor.fetchall() == [(ROWS,)]
    finally:
        raw.close()


@pytest.mark.parametrize("at", [2, 300])
def test_a_read_interrupted_by_another_thread_lets_the_others_go_on(engine, monkeypatch, at):
    monkeypatch.setattr(slate_db, "TURN", 0)
    searching, let_go = threading.Event(), threading.Event()
    failed: list[BaseException] = []

    def step(i: int) -> int:
        if i == at:
            searching.set()
            let_go.wait(HELD)
        return 1

    raw = engine.raw_connection()
    raw.driver_connection.create_function("step", 1, step)

    def read() -> None:
        try:
            raw.cursor().execute("SELECT id FROM t WHERE step(id) = 1 ORDER BY id")
        except sqlite3.OperationalError as exc:
            failed.append(exc)

    reader = _in_thread(read)
    try:
        assert searching.wait(ARRIVES)
        raw.driver_connection.interrupt()
    finally:
        let_go.set()
        reader.join(ARRIVES)
        raw.close()
    assert [str(e) for e in failed] == ["interrupted"]
    assert _free()
