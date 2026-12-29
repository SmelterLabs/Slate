from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator
from pathlib import Path

from alembic import context
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from slate import connection_models, models  # noqa: F401 (register tables)
from slate.db import Base, engine

target_metadata = Base.metadata

_FTS_PREFIXES = tuple(f"{fts}" for fts, _ in models.FTS_INDEXES.values())


def _include_object(_obj, name, type_, _reflected, _compare_to) -> bool:
    return not (
        type_ == "table"
        and name
        and any(name == p or name.startswith(f"{p}_") for p in _FTS_PREFIXES)
    )


@contextlib.contextmanager
def _migrator_lock() -> Iterator[None]:
    """Serialize concurrent migrations on the same file-based SQLite database."""
    db_file = engine.url.database
    if not db_file or db_file == ":memory:":
        yield
        return
    lock_path = Path(f"{db_file}.migrate.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as fh:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + 30.0
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"timed out waiting for migration lock {lock_path}"
                        ) from None
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def refuse_unknown_revision(connection) -> None:
    """The history starts at a baseline; a database stamped with a revision from before it
    cannot be upgraded by this version. Say so plainly instead of Alembic's "Can't locate
    revision"."""
    if not inspect(connection).has_table("alembic_version"):
        return
    script = ScriptDirectory.from_config(context.config)
    known = {rev.revision for rev in script.walk_revisions()}
    for (version,) in connection.exec_driver_sql("SELECT version_num FROM alembic_version"):
        if version not in known:
            base = ", ".join(script.get_bases())
            raise RuntimeError(
                f"this database is at revision {version}, which is older than this version's "
                f"first migration ({base}): upgrade it with Slate 0.1.0 first, then run this "
                "version's upgrade"
            )


def run_migrations_offline() -> None:
    context.configure(
        url=str(engine.url),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with _migrator_lock(), engine.connect() as connection:
        # SQLite changes a column by building a new table, dropping the old one and renaming the
        # new one. With foreign keys on, dropping a table that other tables point at fails as soon
        # as it holds rows (accounts does), so a migration that works on an empty file fails on a
        # database with data. SQLite's own procedure for this is: keys off, rebuild, check, keys on.
        # The pragma is ignored inside a transaction, so it goes first, before anything begins.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
        connection.commit()  # ends the transaction SQLAlchemy opened for the pragma
        refuse_unknown_revision(connection)
        connection.commit()
        # Run every migration step AND post-migration PRAGMA foreign_key_check inside one explicit
        # SQLite IMMEDIATE transaction with pysqlite autocommit disabled so DDL never auto-commits
        # partway through. Any migration error or broken FK rolls back the entire upgrade cleanly.
        dbapi_conn = connection.connection.dbapi_connection
        prev_isolation = dbapi_conn.isolation_level
        dbapi_conn.isolation_level = None
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,  # SQLite needs batch mode for ALTER
                include_object=_include_object,
                transactional_ddl=False,
            )
            with context.begin_transaction():
                migrations = context.get_context()
                before = migrations.get_current_heads()
                context.run_migrations()
                migrated = migrations.get_current_heads() != before
                models.ensure_fts_sync(connection, compare_text=migrated)
            # The check reads every row of every table, which takes minutes on a slow disk while
            # nothing is served. Every other connection has foreign keys on, so only a migration,
            # which runs with them off, needs it.
            if migrated:
                broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise RuntimeError(
                        f"migration left {len(broken)} broken foreign key(s): {broken[:5]}"
                    )
            if dbapi_conn.in_transaction:
                connection.exec_driver_sql("COMMIT")
        except BaseException:
            if dbapi_conn.in_transaction:
                connection.exec_driver_sql("ROLLBACK")
            raise
        finally:
            dbapi_conn.isolation_level = prev_isolation
            connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
