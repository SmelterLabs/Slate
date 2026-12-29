"""Database engine and session factory.

SQLite in WAL mode with foreign keys on. One engine per process; sessions are short-lived.

Rows are fetched in turns (`SerialCursor`). Python's sqlite3 gives up the GIL around each row it
steps; with several threads reading at once each row then waits for the GIL behind another
thread, a convoy that turned a 13 ms read of 20,000 rows into 12 s with ten readers
(docs/PERFORMANCE.md). Turns keep every read close to its time alone. The statement itself (up
to its first row) runs outside them. Every read gets one turn of `TURN` seconds under
`STATEMENT_LOCK`, enough for nearly all of them; one that is not over by then is copying or
still searching for many rows, and goes on in turns with the other `LONG_READS`. So at most two
threads step rows at once, and a small read never waits for a long one to finish.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import threading
import time
import weakref
from collections.abc import AsyncIterator, Iterable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Select,
    and_,
    bindparam,
    create_engine,
    event,
    func,
    literal_column,
    or_,
    select,
    text,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, InstrumentedAttribute, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from slate.settings import settings


class Base(DeclarativeBase):
    pass


class FairLock:
    """A lock that whoever lets go of cannot take straight back while another thread waits: the
    one waiting holds `next` until it gets `held`. With a plain lock a long read would win every
    turn, because it asks again before the thread it woke is running."""

    def __init__(self) -> None:
        self.next = threading.Lock()
        self.held = threading.Lock()

    def __enter__(self) -> None:
        with self.next:
            self.held.acquire()

    def __exit__(self, *_exc) -> None:  # noqa: ANN002
        self.held.release()


TURN = 0.003  # seconds
STATEMENT_LOCK = threading.Lock()  # a read's first turn
LONG_READS = FairLock()  # its later ones


class SerialCursor(sqlite3.Cursor):
    """A cursor that fetches its rows in turns (`STATEMENT_LOCK`, `LONG_READS`) and buffers them.

    SQLAlchemy reads results through `fetchone`/`fetchmany`/`fetchall`, which serve the buffer.
    """

    _rows: list | None = None
    _pos = 0

    def execute(self, sql, parameters=(), /):  # noqa: ANN001, ANN201
        turn = getattr(self.connection, "turn", None)
        if turn is None:
            return self._execute(sql, parameters)
        with turn:
            return self._execute(sql, parameters)

    def _execute(self, sql, parameters):  # noqa: ANN001, ANN202
        # The statement runs (up to its first row) without a lock: a long aggregate or sort
        # steps once, without the GIL, and must not hold up anyone else. Only the row-by-row
        # fetch, where the convoy happens, takes turns.
        try:
            super().execute(sql, parameters)
        except OverflowError:  # a number no column can hold, from an offset, an id, a version
            from slate.service.errors import Invalid  # slate.service imports this module

            raise Invalid("a number in this request is too large") from None
        rows: list = []
        if self.description is not None:
            with STATEMENT_LOCK:
                more = self._turn(rows, 2)  # a read of one row is over with its first two
            while more:
                with LONG_READS:
                    more = self._turn(rows, 100)
        self._rows, self._pos = rows, 0
        return self

    def _turn(self, rows: list, size: int) -> bool:
        """Fetch into `rows` for `TURN` seconds; False once the statement is over.

        SQLite finds each row inside the same call that copies it, so a turn looks at the clock
        after every `size` rows and overruns by one such piece. A first turn, which small reads
        wait for, starts with a tiny piece and grows it to 16 while rows come quickly. Long reads
        take 100: handing a turn over costs a wait for the GIL, which is long while other
        threads run Python."""
        ends = time.perf_counter() + TURN
        while True:
            piece = super().fetchmany(size)
            rows += piece
            if len(piece) < size:
                return False
            if time.perf_counter() >= ends:
                return True
            if size < 16:
                size *= 2

    def executemany(self, sql, seq_of_parameters, /):  # noqa: ANN001, ANN201
        turn = getattr(self.connection, "turn", None)
        with turn if turn is not None else contextlib.nullcontext():
            super().executemany(sql, seq_of_parameters)
        self._rows, self._pos = [], 0
        return self

    def close(self) -> None:
        turn = getattr(self.connection, "turn", None)
        with turn if turn is not None else contextlib.nullcontext():
            super().close()

    def fetchone(self):  # noqa: ANN201
        if self._rows is None:
            return super().fetchone()
        if self._pos >= len(self._rows):
            return None
        self._pos += 1
        return self._rows[self._pos - 1]

    def fetchmany(self, size=None):  # noqa: ANN001, ANN201
        if self._rows is None:
            return super().fetchmany(size or self.arraysize)
        start = self._pos
        self._pos = min(len(self._rows), start + (size or self.arraysize))
        return self._rows[start : self._pos]

    def fetchall(self):  # noqa: ANN201
        if self._rows is None:
            return super().fetchall()
        rest = self._rows[self._pos :] if self._pos else self._rows
        self._pos = len(self._rows)
        return rest

    def __iter__(self):  # noqa: ANN204
        return self

    def __next__(self):  # noqa: ANN204
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row


class SerialConnection(sqlite3.Connection):
    def cursor(self, factory=SerialCursor):  # noqa: ANN001, ANN201
        return super().cursor(factory)


class SharedConnection(SerialConnection):
    """The in-memory database's one connection, which every session and thread shares
    (`StaticPool`, so all of them see one database). sqlite3 does not make one connection safe
    for two threads at once: a statement stepped while another thread runs, fetches, closes or
    commits on the same connection can return the other's rows, raise, or crash the process.
    So every use takes the connection's `turn`: a statement runs and reads all its rows (the
    cursor buffers them), and a cursor close, commit, rollback or close happens, one at a time.
    A file database never needs this: its pool hands each connection to one holder at a time
    (docs/PERFORMANCE.md)."""

    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        super().__init__(*args, **kwargs)
        self.turn = threading.RLock()

    # A transaction's end and the connection's close touch every statement on it: in turn too.
    def commit(self) -> None:
        with self.turn:
            super().commit()

    def rollback(self) -> None:
        with self.turn:
            super().rollback()

    def close(self) -> None:
        with self.turn:
            super().close()


# How long a write waits inside SQLite for another connection's before "database is locked".
BUSY_WAIT = "PRAGMA busy_timeout=5000"  # milliseconds


def _ulower(value: str | None) -> str | None:
    return value.lower() if isinstance(value, str) else value


def _configure_sqlite(dbapi_connection, _record) -> None:  # noqa: ANN001
    # SQLite's own lower() changes only A-Z; text search compares with Python's lower().
    dbapi_connection.create_function("ulower", 1, _ulower, deterministic=True)
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute(f"PRAGMA synchronous={settings.sqlite_synchronous}")
    cursor.execute(BUSY_WAIT)
    cursor.close()


# Connections kept open between requests. Past this the pool opens more (a SQLite connection
# is a few file handles) and closes them on return; it never makes a caller wait. The token
# check runs on the event loop, so a wait for a connection there would stop every request,
# including the ones that would hand a connection back. How many are open at once is bounded
# by the work running (the threadpool), because a request gives its connection back after the
# token check and while it waits (`api.auth.require`, `api.longpoll`).
POOL_SIZE = 20


def make_engine(url: str | None = None) -> Engine:
    url = url or settings.database_url
    # No prepared statements kept between uses: sqlite3 keeps 128 per connection with the values
    # last bound to them, so an idle connection would hold the last file it stored.
    connect_args = {
        "check_same_thread": False,
        "factory": SerialConnection,
        "cached_statements": 0,
    }
    kwargs: dict = {"connect_args": connect_args}
    if url.endswith(":memory:"):
        kwargs["poolclass"] = StaticPool
        kwargs["connect_args"]["factory"] = SharedConnection
    else:
        kwargs.update(pool_size=POOL_SIZE, max_overflow=-1)
        Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    # An error's text names the statement, never the values: one may be a secret, and the text
    # travels (a log line, an automation's run log).
    engine = create_engine(url, hide_parameters=True, **kwargs)
    event.listen(engine, "connect", _configure_sqlite)
    event.listen(engine, "first_connect", _seed_event_clock)
    event.listen(engine, "before_cursor_execute", _guard_cursor)
    return engine


# The session each open connection works for, so the cursor-level guard can find its change.
_session_of: weakref.WeakKeyDictionary[Connection, weakref.ref[Session]] = (
    weakref.WeakKeyDictionary()
)
SNAPSHOT_STATE_KEY = "slate.snapshot_state"


@event.listens_for(Session, "after_begin")
def _remember_session(session, _transaction, connection) -> None:  # noqa: ANN001
    _session_of[connection] = weakref.ref(session)
    state = session.info.get(SNAPSHOT_STATE_KEY)
    if state is not None:
        # pysqlite's default isolation_level="" does not emit BEGIN on SELECT; start an explicit
        # transaction so all queries in this request share one pinned SQLite WAL read snapshot.
        driver_conn = connection.connection.driver_connection
        if driver_conn is not None and not driver_conn.in_transaction:
            connection.exec_driver_sql("BEGIN")
        row = connection.exec_driver_sql("SELECT max(id) FROM events").fetchone()
        state.snapshot_cursor = (row[0] if row else None) or "0"


def _guard_cursor(conn, _cursor, statement, *_rest) -> None:  # noqa: ANN001, ANN002
    ref = _session_of.get(conn)
    session = ref() if ref is not None else None
    if session is not None:
        from slate.service.core import guard_cursor

        guard_cursor(session, statement)


def _seed_event_clock(dbapi_connection, _record) -> None:  # noqa: ANN001
    """Event ids continue after the newest stored one (slate.ids.seed_event_clock)."""
    from slate.ids import seed_event_clock

    cursor = dbapi_connection.cursor()
    try:
        newest = []
        for newest_id in ("SELECT max(id) FROM events", "SELECT max(id) FROM messages"):
            try:
                cursor.execute(newest_id)
                newest.append(cursor.fetchone()[0])
            except sqlite3.OperationalError:  # not migrated yet: nothing to continue after
                pass
        seed_event_clock(newest)
    finally:
        cursor.close()


PAGE_CHARS = 10_000_000  # text in one page of history


def page_within(
    session: Session,
    q: Select,
    key: ColumnElement,
    size: ColumnElement,
    limit: int,
    *,
    newest: bool = False,
) -> tuple[list[Any], bool]:
    """`(rows, more)`: the rows of `q` (one mapped class, not ordered yet) in `key` order from
    the oldest, or from the `newest`; at most `limit`, and fewer once they hold PAGE_CHARS of
    text by `size`. An event or a version can carry hundreds of thousands of characters and a
    query loads all of its rows at once, so the sizes are read first."""
    order = key.desc() if newest else key
    sizes = session.execute(q.with_only_columns(key, size).order_by(order).limit(limit + 1)).all()
    taken = chars = 0
    for _, n in sizes[:limit]:
        chars += n or 0
        if taken and chars > PAGE_CHARS:
            break
        taken += 1
    if not taken:
        return [], False
    edge = sizes[taken - 1][0]
    rows = session.scalars(q.where(key >= edge if newest else key <= edge).order_by(order))
    return list(rows), len(sizes) > taken


def one_of(ids: Iterable[str]) -> Select:
    """`column.in_(one_of(ids))`: any number of ids as one parameter, where a list is limited to
    the parameters SQLite takes in one statement."""
    return select(func.json_each(json.dumps(sorted(ids))).table_valued("value").c.value)


def like_pattern(q: str) -> str:
    """`%q%`, lower-cased, with the caller's `%`, `_` and `\\` escaped (use with `escape="\\"`)."""
    body = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{body}%"


MAX_QUERY = 200  # characters a text search may look for
MAX_TERMS = 10  # words of it that are matched as text
_FTS_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
_PLAIN_WORD_RE = re.compile(r"^[^\W_]+$", flags=re.UNICODE)
# CJK scripts (Hiragana, Katakana, Han, Hangul) are indexed as unbroken runs by unicode61, so
# substring queries inside them bypass FTS5 and use `contains_all` directly.
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")


def _check_query_length(q: str) -> None:
    if len(q) > MAX_QUERY:
        from slate.service.errors import Invalid  # slate.service imports this module

        raise Invalid(f"search text is longer than {MAX_QUERY} characters")


def contains(column: ColumnElement, q: str) -> ColumnElement[bool]:
    """`column` contains `q`, any case (Unicode, not only A-Z), `%` and `_` taken literally.
    `q` is at most MAX_QUERY characters (`Invalid`, a 422, past it)."""
    _check_query_length(q)
    return func.ulower(column).like(like_pattern(q), escape="\\")


def contains_all(columns: Sequence[ColumnElement], q: str) -> ColumnElement[bool]:
    """Match rows where every whitespace-separated term in `q` appears in at least one of
    `columns` (Unicode case-insensitive substring match; `%` and `_` stay literal)."""
    _check_query_length(q)
    clauses = [or_(*(contains(col, term) for col in columns)) for term in _terms(q)]
    return and_(*clauses) if len(clauses) > 1 else clauses[0]


def _terms(q: str) -> list[str]:
    """The words of `q`, each once whatever its case, at most MAX_TERMS (the longest, which say
    the most): every one lower-cases and scans each text it is looked for in."""
    words = list(dict.fromkeys(q.lower().split())) or [q]
    kept = set(sorted(words, key=len, reverse=True)[:MAX_TERMS])
    return [w for w in words if w in kept]


def fts_query(q: str, *, column: str | None = None) -> str | None:
    """Build a safe SQLite FTS5 `MATCH` expression from user text `q`.

    Every Unicode word token is double-quoted with a prefix wildcard (`"word"*`) and combined
    with FTS5's implicit AND, so `northstar invoice` matches `Invoice for Northstar` in any word
    order without allowing FTS5 operator injection. Returns `None` when `q` contains no indexable
    tokens (e.g. `%` or `_`) or contains CJK characters (which `unicode61` does not segment), in
    which case callers fall back to `contains_all()`.
    """
    _check_query_length(q)
    if _CJK_RE.search(q):
        return None
    tokens = _FTS_TOKEN_RE.findall(q)
    if not tokens:
        return None
    prefix = f"{column}:" if column else ""
    return " ".join(f'{prefix}"{tok.replace(chr(34), "")}"*' for tok in tokens)


def punctuation_terms(q: str) -> list[str]:
    """Whitespace-delimited terms in `q` that include non-word punctuation (such as `%`, `_` or
    `-`). FTS5's `unicode61` tokenizer treats punctuation as separators, so these terms are
    additionally verified with `contains()` to keep punctuation literal."""
    return [term for term in _terms(q) if not _PLAIN_WORD_RE.match(term)]


def fts_match(
    base_table: str,
    fts_table: str,
    columns: Sequence[ColumnElement],
    q: str,
    *,
    fts_column: str | None = None,
) -> ColumnElement[bool]:
    """Match `base_table` rows against `q` using SQLite FTS5 (`fts_table`), falling back to
    `contains_all()` for punctuation-only or CJK queries and verifying literal punctuation terms."""
    expr = fts_query(q, column=fts_column)
    if expr is None:
        return contains_all(columns, q)
    param = bindparam("fts_q", value=expr, unique=True)
    sub = (
        select(literal_column("rowid"))
        .select_from(text(fts_table))
        .where(text(f"{fts_table} MATCH :fts_q").bindparams(param))
    )
    clauses: list[ColumnElement[bool]] = [literal_column(f"{base_table}.rowid").in_(sub)]
    for term in punctuation_terms(q):
        clauses.append(or_(*(contains(col, term) for col in columns)))
    return and_(*clauses) if len(clauses) > 1 else clauses[0]


def text_matches_all(text_value: str | None, q: str) -> bool:
    """Whether `text_value` contains every search term in `q` (case-insensitive, word-order
    independent), matching the semantics of `fts_match` for in-Python classification."""
    hay = (text_value or "").lower()
    if not hay:
        return False
    terms = q.split()
    if not terms:
        return False
    return all(term.lower() in hay for term in terms)


def begin_write_now(session: Session) -> bool:
    """Open a write transaction on `session` if SQLite's one writer is free this instant; False,
    with the session as it was, if anything else is writing. For a write that may be put off."""
    conn = session.connection()
    conn.exec_driver_sql("PRAGMA busy_timeout=0")
    try:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
    except OperationalError:
        return False
    finally:
        conn.exec_driver_sql(BUSY_WAIT)
    return True


@event.listens_for(Session, "before_flush")
def _guard_flush(session, flush_context, instances) -> None:  # noqa: ANN001
    # Imported lazily: slate.service imports the models, which import this module.
    from slate.service.core import guard_flush

    guard_flush(session, flush_context, instances)


@event.listens_for(Session, "do_orm_execute")
def _guard_bulk(state) -> None:  # noqa: ANN001
    from slate.service.access import read_criteria
    from slate.service.core import guard_bulk

    guard_bulk(state)
    read_criteria(state)


engine: Engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[Session]:
    """FastAPI dependency: one session per request, committed by the service layer.

    Async so FastAPI does not spend two worker-thread round trips opening and closing it; the
    (sync) route still runs in the threadpool and uses the session there, one thread at a time.
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def release(session: Session) -> None:
    """End `session`'s read transaction and hand its connection back to the pool.

    Loaded rows stay loaded (`expire_on_commit=False`); the next query takes a connection
    again. Call it before a request waits on anything that is not the database.
    """
    session.commit()


def read_blob(column: InstrumentedAttribute[bytes], key: str, start: int, size: int) -> bytes:
    """`size` bytes from `start` of the blob in `column` of the row `key`, without loading the
    rest. The read is a short transaction of its own, over when this returns, so a file sent in
    pieces holds nothing between them. `NotFound` once the row is gone.

    The row is looked up by its key every time, in the same snapshot as the read: a deleted
    row's rowid goes to the next one inserted, which may be a file the reader cannot see."""
    from slate.service.errors import NotFound  # slate.service imports this module

    table = column.class_.__table__
    with SessionLocal() as session:
        conn = session.connection()
        raw = conn.connection.driver_connection
        turn = getattr(raw, "turn", None)
        if turn is None:  # a shared connection's turn is its snapshot: nobody else writes in it
            conn.exec_driver_sql("BEGIN")
        with turn or contextlib.nullcontext():
            rowid = conn.scalar(
                select(literal_column("rowid"))
                .select_from(table)
                .where(table.primary_key.columns[0] == key)
            )
            if rowid is None:
                raise NotFound(f"file {key} was deleted")
            with raw.blobopen(table.name, column.key, rowid, readonly=True) as blob:
                blob.seek(start)
                return blob.read(size)
