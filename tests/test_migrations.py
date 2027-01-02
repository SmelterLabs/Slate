"""The checked-in migration builds the same schema the models describe, triggers included."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from slate.models import FTS_INDEXES, TRIGGERS, ensure_fts_sync, fts_trigger_ddl

ROOT = Path(__file__).resolve().parents[1]


def _alembic(db: Path, *args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    env = {**os.environ, "SLATE_DATABASE_PATH": str(db)}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_upgrade_on_empty_file_matches_models_then_downgrades(tmp_path):
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    check = _alembic(db, "check")
    assert check.returncode == 0, check.stdout + check.stderr

    with sqlite3.connect(db) as conn:
        triggers = {
            r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger'")
        }
    expected_triggers = {sql for stmts in TRIGGERS.values() for sql in stmts} | {
        sql
        for table, (fts_table, cols) in FTS_INDEXES.items()
        for sql in fts_trigger_ddl(table, fts_table, cols)
    }
    assert triggers == expected_triggers

    down = _alembic(db, "downgrade", "base")
    assert down.returncode == 0, down.stderr


def test_upgrade_backfills_fts5_and_updates_agenda(tmp_path):
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "7c1e5a2b9d40")
    assert up.returncode == 0, up.stderr
    old_agenda = {
        "layout": "list",
        "group_by": "due",
        "filter": {
            "op": "or",
            "rules": [
                {"field": "due", "cmp": "today_or_earlier", "value": None},
                {"field": "waiting_on", "cmp": "is", "value": "me"},
            ],
        },
    }
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="alex00000001", handle="alex", kind="person", role="owner")
        _row(conn, "sections", id="sec000000001", slug="home", audience="personal")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="todo")
        _row(
            conn,
            "items",
            id="itm000000001",
            list_id="lst000000001",
            kind="task",
            title="Invoice for Northstar",
            body_md="Quarterly billing",
            created_by="alex00000001",
        )
        conn.execute(
            "INSERT INTO views (id, name, scope_kind, scope_id, config_json, position, owner_id, "
            "shared, created_at, updated_at) VALUES (?, 'Agenda', 'everything', NULL, ?, 1, ?, 1, "
            "'2026-11-21T00:00:00Z', '2026-11-21T00:00:00Z')",
            ("vwagenda0001", json.dumps(old_agenda), "alex00000001"),
        )
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        matched = conn.execute(
            "SELECT i.id FROM items i WHERE i.rowid IN "
            '(SELECT rowid FROM items_fts WHERE items_fts MATCH \'"northstar"* "invoice"*\')'
        ).fetchall()
        assert matched == [("itm000000001",)]
        cfg = json.loads(
            conn.execute("SELECT config_json FROM views WHERE id = 'vwagenda0001'").fetchone()[0]
        )
        assert len(cfg["filter"]["rules"]) == 3
    down = _alembic(db, "downgrade", "7c1e5a2b9d40")
    assert down.returncode == 0, down.stderr


def test_ensure_fts_sync_recovers_after_batch_table_rebuild(tmp_path):
    """A SQLite batch alter drops a table's triggers and reassigns implicit rowids;
    `ensure_fts_sync` (run by `alembic/env.py` after migrations) restores triggers and rebuilds."""
    from sqlalchemy import create_engine

    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="alex00000001", handle="alex", kind="person", role="owner")
        _row(conn, "sections", id="sec000000001", slug="home", audience="personal")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="todo")
        _row(
            conn,
            "items",
            id="itm000000001",
            list_id="lst000000001",
            kind="task",
            title="Transient item",
            created_by="alex00000001",
        )
        _row(
            conn,
            "items",
            id="itm000000002",
            list_id="lst000000001",
            kind="task",
            title="Surviving lighthouse",
            created_by="alex00000001",
        )
        # Delete rowid 1 so the surviving row has rowid 2 before the batch rebuild.
        conn.execute("DELETE FROM items WHERE id = 'itm000000001'")
        # Simulate render_as_batch recreating `items`: drops triggers and compacts rowids to 1.
        create_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='items'"
        ).fetchone()[0]
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("PRAGMA legacy_alter_table=ON")
        conn.execute(
            re.sub(
                r'CREATE TABLE\s+"?items"?', "CREATE TABLE _alembic_tmp_items", create_sql, count=1
            )
        )
        conn.execute("INSERT INTO _alembic_tmp_items SELECT * FROM items")
        conn.execute("DROP TABLE items")
        conn.execute("ALTER TABLE _alembic_tmp_items RENAME TO items")

    eng = create_engine(f"sqlite:///{db}")
    try:
        with eng.begin() as conn:
            assert ensure_fts_sync(conn) == ["items_fts"]
            # Second pass is a no-op once triggers and rowids match.
            assert ensure_fts_sync(conn) == []
    finally:
        eng.dispose()

    with sqlite3.connect(db) as conn:
        # Triggers restored and FTS index matches the compacted rowid.
        conn.execute("INSERT INTO items_fts(items_fts) VALUES('integrity-check')")
        matched = conn.execute(
            "SELECT i.id FROM items i WHERE i.rowid IN "
            "(SELECT rowid FROM items_fts WHERE items_fts MATCH '\"lighthouse\"*')"
        ).fetchall()
        assert matched == [("itm000000002",)]
        # Subsequent inserts are synced by the restored triggers.
        _row(
            conn,
            "items",
            id="itm000000003",
            list_id="lst000000001",
            kind="task",
            title="Fresh beacon",
            created_by="alex00000001",
        )
        assert conn.execute(
            "SELECT i.id FROM items i WHERE i.rowid IN "
            "(SELECT rowid FROM items_fts WHERE items_fts MATCH '\"beacon\"*')"
        ).fetchall() == [("itm000000003",)]


FTS_DAMAGE = {
    # Each leaves the triggers exactly as the models declare them.
    "text changed": "UPDATE items SET title = 'Quiet harbour' WHERE id = 'itm000000002'",
    "row deleted": "DELETE FROM items WHERE id = 'itm000000002'",
    "rowid moved": "UPDATE items SET rowid = 40 WHERE id = 'itm000000002'",
}


@pytest.mark.parametrize("damage", FTS_DAMAGE)
def test_a_start_finds_a_search_index_that_differs_from_its_table(tmp_path, damage):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="alex00000001", handle="alex", kind="person", role="owner")
        _row(conn, "sections", id="sec000000001", slug="home", audience="personal")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="todo")
        for n, title in enumerate(("Lighthouse", "Beacon", "Foghorn"), start=1):
            _row(
                conn,
                "items",
                id=f"itm00000000{n}",
                list_id="lst000000001",
                kind="task",
                title=title,
                created_by="alex00000001",
            )
        triggers = fts_trigger_ddl("items", "items_fts", FTS_INDEXES["items"][1])
        for suffix in ("ai", "ad", "au"):
            conn.execute(f"DROP TRIGGER items_fts_{suffix}")
        conn.execute(FTS_DAMAGE[damage])
        for sql in triggers:
            conn.execute(sql)

    def in_step() -> bool:
        with sqlite3.connect(db) as conn:
            try:
                conn.execute("INSERT INTO items_fts(items_fts, rank) VALUES('integrity-check', 1)")
            except sqlite3.DatabaseError:
                return False
        return True

    assert not in_step()
    # With no migration to run, a start compares rowids; text is compared once one has run.
    assert _alembic(db, "upgrade", "head").returncode == 0
    assert in_step() == (damage != "text changed")
    assert _alembic(db, "downgrade", "-1").returncode == 0
    assert in_step()


# `slate migrate` in its own process, printing how many steps SQLite took and each statement's text.
COUNTED_START = """
import json
from sqlalchemy import event
from slate import cli
from slate.db import engine
steps, statements = [0], []
def step():
    steps[0] += 1
@event.listens_for(engine, "connect")
def count(dbapi_connection, _record):
    dbapi_connection.set_progress_handler(step, 1)
@event.listens_for(engine, "before_cursor_execute")
def note(_conn, _cursor, statement, *_rest):
    statements.append(statement)
cli.main(["migrate"])
print(json.dumps([steps[0], statements]))
"""


def _counted_start(db: Path) -> tuple[int, list[str]]:
    env = {**os.environ, "SLATE_DATABASE_PATH": str(db)}
    run = subprocess.run(
        [sys.executable, "-c", COUNTED_START], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr
    steps, statements = json.loads(run.stdout.splitlines()[-1])
    return steps, statements


KEY_CHECK = "PRAGMA foreign_key_check"


def test_a_start_with_nothing_to_migrate_does_not_read_the_history(tmp_path):
    """The key check looks up every row of every table, minutes on a slow disk with the server
    down, so only a start that ran a migration pays for it."""
    db = tmp_path / "slate.db"
    _, statements = _counted_start(db)
    assert statements.count(KEY_CHECK) == 1  # a new database ran every migration
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="alex00000001", handle="alex", kind="person", role="owner")
    small, statements = _counted_start(db)
    assert KEY_CHECK not in statements
    with sqlite3.connect(db) as conn:
        for n in range(2000):
            _row(conn, "events", id=f"evt{n:09}", actor_id="alex00000001", source="api")
    assert _counted_start(db)[0] == small


def _orphan_token(db: Path) -> None:
    with sqlite3.connect(db) as conn:
        _row(conn, "tokens", id="tok000000001", account_id="gone00000001", token_hash="h")


def _revision(db: Path) -> str:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def test_only_a_migration_is_refused_over_a_broken_key(tmp_path):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    head = _revision(db)
    assert _alembic(db, "downgrade", "-1").returncode == 0
    before = _revision(db)
    _orphan_token(db)

    up = _alembic(db, "upgrade", "head")
    assert up.returncode != 0
    assert "broken foreign key" in up.stderr
    assert _revision(db) == before  # the whole upgrade rolled back
    # A second start tries the same migration again, so it is refused again.
    assert _alembic(db, "upgrade", "head").returncode != 0

    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM tokens")
    assert _alembic(db, "upgrade", "head").returncode == 0
    assert _revision(db) == head
    _orphan_token(db)
    assert _alembic(db, "upgrade", "head").returncode == 0


def test_a_migration_that_breaks_a_key_is_rolled_back_whole(tmp_path):
    root = tmp_path / "source"
    shutil.copytree(ROOT / "alembic", root / "alembic")
    shutil.copy(ROOT / "alembic.ini", root)
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head", cwd=root).returncode == 0
    head = _revision(db)
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="alex00000001", handle="alex", kind="person", role="owner")
        _row(conn, "tokens", id="tok000000001", account_id="alex00000001", token_hash="h")
    (root / "alembic" / "versions" / "breaks_a_key.py").write_text(
        f"from alembic import op\nrevision = 'breaksakey01'\ndown_revision = {head!r}\n"
        "def upgrade():\n    op.execute('DELETE FROM accounts')\n",
        encoding="utf-8",
    )
    for _ in range(2):  # the next start tries it again and is refused again
        up = _alembic(db, "upgrade", "head", cwd=root)
        assert up.returncode != 0
        assert "migration left 1 broken foreign key(s)" in up.stderr
        assert _revision(db) == head
        with sqlite3.connect(db) as conn:
            assert conn.execute("SELECT count(*) FROM accounts").fetchone() == (1,)


@pytest.mark.parametrize("broken", [False, True])
def test_two_starts_at_once_run_a_migration_once_or_are_both_refused(tmp_path, broken):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    head = _revision(db)
    assert _alembic(db, "downgrade", "-1").returncode == 0
    before = _revision(db)
    if broken:
        _orphan_token(db)
    with ThreadPoolExecutor(2) as pool:
        starts = list(pool.map(lambda _: _alembic(db, "upgrade", "head"), range(2)))
    assert [s.returncode != 0 for s in starts] == [broken, broken], [s.stderr for s in starts]
    if broken:
        assert all("broken foreign key" in s.stderr for s in starts)
    assert _revision(db) == (before if broken else head)


def test_upgrade_wraps_existing_structured_asks(tmp_path):
    db = tmp_path / "slate.db"
    prior = "9eb6bad16d52"
    up = _alembic(db, "upgrade", prior)
    assert up.returncode == 0, up.stderr
    old = {"question": "Which date?", "options": ["Friday", "Saturday"]}
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="author", handle="my-agent", kind="agent", role="member")
        _row(conn, "sections", id="section", slug="home", audience="work")
        _row(conn, "lists", id="list", section_id="section", slug="tasks")
        _row(conn, "items", id="item", list_id="list", kind="task", created_by="author")
        conn.executemany(
            "INSERT INTO comments (id, item_id, author_id, body_md, created_at, ask_json) "
            "VALUES (?, 'item', 'author', 'Report', '2026-11-21T00:00:00Z', ?)",
            [("ask", json.dumps(old)), ("plain", "null"), ("unset", None)],
        )
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        rows = dict(conn.execute("SELECT id, ask_json FROM comments"))
    assert json.loads(rows["ask"]) == {"questions": [old]}
    assert rows["plain"] == "null" and rows["unset"] is None


BASELINE = "a7e2c9d4f1b3"
VERSIONS = ROOT / "alembic" / "versions"


def _baseline():
    [path] = VERSIONS.glob("*_baseline.py")
    spec = importlib.util.spec_from_file_location("baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_triggers_repeat_the_models_verbatim():
    # Triggers created across the baseline and follow-up migrations must repeat models.TRIGGERS
    # verbatim (and test_upgrade_on_empty_file_matches_models_then_downgrades checks live SQLite).
    migrated: list[str] = list(_baseline().TRIGGERS)
    for path in VERSIONS.glob("*.py"):
        if path.name.endswith("_baseline.py"):
            continue
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        migrated.extend(getattr(module, "TRIGGERS", ()))
    assert sorted(sql for stmts in TRIGGERS.values() for sql in stmts) == sorted(migrated)


def test_history_starts_at_one_baseline():
    baseline = _baseline()
    assert baseline.revision == BASELINE and baseline.down_revision is None
    roots = [
        p.name
        for p in VERSIONS.glob("*.py")
        if "down_revision = None" in p.read_text(encoding="utf-8")
    ]
    assert roots == [Path(baseline.__file__).name]


def test_migrations_do_not_import_app_code():
    # A migration that imports `slate` changes meaning when the app changes.
    for path in VERSIONS.glob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            assert not re.match(r"\s*(from|import) slate\b", line), f"{path.name}: {line}"


def test_a_database_older_than_the_baseline_is_refused_with_advice(tmp_path):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE alembic_version SET version_num = 'fbf0dc707d9f'")
    up = _alembic(db, "upgrade", "head")
    assert up.returncode != 0
    assert "older than this version's first migration" in up.stderr
    assert "Slate 0.1.0" in up.stderr


def test_a_database_at_the_baseline_or_head_needs_nothing(tmp_path):
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    # Stamped at the baseline (as a database the step-by-step history brought there is), it
    # upgrades to head; at head, upgrading again changes nothing.
    assert _alembic(db, "downgrade", BASELINE).returncode == 0
    assert _alembic(db, "stamp", BASELINE).returncode == 0
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        before = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    again = _alembic(db, "upgrade", "head")
    assert again.returncode == 0, again.stderr
    assert "Running upgrade" not in again.stderr
    with sqlite3.connect(db) as conn:
        after = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert before == after


def test_upgrade_keeps_rows_that_other_tables_point_at(tmp_path):
    """Every revision after the baseline must work on a file that already holds rows.

    SQLite swaps a table by dropping it, which fails with foreign keys on once another table
    points at a row, so the upgrade is run on a file that holds rows, not an empty one.
    """
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", BASELINE)
    assert up.returncode == 0, up.stderr

    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO accounts (id, handle, display_name, kind, created_at) "
            "VALUES ('acc000000001', 'alex', 'Alex', 'person', '2026-10-01T00:00:00.000000Z')"
        )
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, created_at) "
            "VALUES ('tok000000001', 'acc000000001', 'h', 'admin', '2026-10-01T00:00:00.000000Z')"
        )

    head = _alembic(db, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT count(*) FROM accounts").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM tokens").fetchone() == (1,)
        leftovers = conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '_alembic_tmp%'")
        assert leftovers.fetchall() == []


def _row(conn: sqlite3.Connection, table: str, **values: object) -> None:
    """Insert a row, filling every other NOT NULL column without a default with "x"."""
    cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
    for c in cols:
        if c[3] and c[4] is None and c[1] not in values:
            values[c[1]] = "2026-10-01T00:00:00.000000Z" if c[1].endswith("_at") else "x"
    names = list(values)
    marks = ", ".join("?" * len(names))
    conn.execute(
        f"INSERT INTO {table} ({', '.join(names)}) VALUES ({marks})", list(values.values())
    )


DEAD_COLUMNS = {
    "items": {"estimate_minutes"},
    "comments": {"anchor_version_id", "anchor_start", "anchor_end", "anchor_quote"},
    "attachments": {"path"},
    "work_leases": {"from_pool"},
}


def test_standing_upgrade_resolves_asks_at_the_first_answer_after_assignment(tmp_path):
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "63af8de1487b")
    assert up.returncode == 0, up.stderr

    person, agent = "acc000000001", "acc000000002"
    item = "itm000000001"
    times = [f"2026-10-01T00:00:0{second}.000000Z" for second in range(6)]
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id=person, handle="alex", kind="person", role="owner")
        _row(conn, "accounts", id=agent, handle="my-agent", kind="agent", role="member")
        _row(conn, "sections", id="sec000000001", slug="home", audience="work")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="tasks")
        _row(conn, "statuses", id="sta000000001", list_id="lst000000001", kind="open")
        _row(
            conn,
            "items",
            id=item,
            list_id="lst000000001",
            status_id="sta000000001",
            kind="task",
            priority="normal",
            created_by=person,
        )
        for name, author, assignee, second in (
            ("original", person, agent, 0),
            ("reassigned", person, agent, 0),
            ("person-ask", person, person, 0),
            ("first-answer", agent, None, 1),
            ("same-time", agent, None, 2),
            ("later-answer", agent, None, 3),
            ("last-answer", agent, None, 4),
            ("unanswered", person, agent, 5),
        ):
            _row(
                conn,
                "comments",
                id=name,
                item_id=item,
                author_id=author,
                assignee_id=assignee,
                created_at=times[second],
            )
        for second in (0, 2):
            _row(
                conn,
                "events",
                id=f"evt00000000{second}",
                type="comment.assigned",
                subject_id="reassigned",
                after_json=json.dumps({"assignee_id": agent}),
                at=times[second],
                actor_id=person,
                source="api",
            )

    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT id, resolved_at, resolved_by_id FROM comments "
            "WHERE assignee_id IS NOT NULL ORDER BY id"
        ).fetchall() == [
            ("original", times[1], agent),
            ("person-ask", None, None),
            ("reassigned", times[3], agent),
            ("unanswered", None, None),
        ]


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_dead_columns_and_the_doc_item_kind_are_dropped_and_rows_kept(tmp_path):
    """Columns nothing reads go and a `doc` item becomes a task; the rows stay, the item
    triggers survive the rebuild of `items`, and downgrade brings the columns back."""
    db = tmp_path / "slate.db"
    assert _alembic(db, "upgrade", "b4f8d2e6a1c9").returncode == 0
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="acc000000001", handle="alex", kind="person", role="owner")
        _row(conn, "sections", id="sec000000001", slug="home", audience="work")
        _row(conn, "lists", id="lst000000001", section_id="sec000000001", slug="l")
        _row(conn, "statuses", id="sta000000001", list_id="lst000000001", kind="open")
        _row(
            conn,
            "items",
            id="itm000000001",
            list_id="lst000000001",
            status_id="sta000000001",
            kind="task",
            priority="normal",
            created_by="acc000000001",
            estimate_minutes=30,
        )
        _row(
            conn,
            "items",
            id="itm000000002",
            list_id="lst000000001",
            status_id="sta000000001",
            kind="doc",
            created_by="acc000000001",
        )
        _row(conn, "comments", id="com000000001", item_id="itm000000001", author_id="acc000000001")
        _row(
            conn,
            "attachments",
            id="att000000001",
            item_id="itm000000001",
            uploaded_by="acc000000001",
            size=1,
            path="db:att000000001",
        )
        _row(conn, "work_leases", item_id="itm000000001", account_id="acc000000001", from_pool=1)
        _row(conn, "capacities", id="cap000000001", account_id="acc000000001", tasks_per_day=2)
        kept_rule = {"field": "blocked", "cmp": "is", "value": True}
        estimate_rule = {"field": "estimate", "cmp": "gt", "value": 10}
        kept_sort = {"field": "due", "dir": "asc"}
        config = {
            "layout": "list",
            "card_fields": ["priority", "estimate"],
            "sort": [{"field": "estimate", "dir": "asc"}, kept_sort],
            "filter": {"op": "and", "rules": [{"op": "or", "rules": [estimate_rule, kept_rule]}]},
        }
        _row(
            conn,
            "views",
            id="vw0000000001",
            owner_id="acc000000001",
            scope_kind="everything",
            config_json=json.dumps(config),
        )
        conn.execute(
            "UPDATE accounts SET prefs_json = ? WHERE id = 'acc000000001'",
            (json.dumps({"theme": "dark", "view_drafts": {"vw0000000001": config}}),),
        )
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        for table, gone in DEAD_COLUMNS.items():
            assert not gone & _columns(conn, table), table
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (
                2 if table == "items" else 1,
            )
        assert not _columns(conn, "capacities")
        expected = {
            **config,
            "card_fields": ["priority"],
            "sort": [kept_sort],
            "filter": {"op": "and", "rules": [{"op": "or", "rules": [kept_rule]}]},
        }
        assert json.loads(conn.execute("SELECT config_json FROM views").fetchone()[0]) == expected
        prefs = conn.execute("SELECT prefs_json FROM accounts WHERE id = 'acc000000001'")
        assert json.loads(prefs.fetchone()[0]) == {
            "theme": "dark",
            "time_format": "12h",
            "date_order": "mdy",
            "view_drafts": {"vw0000000001": expected},
        }
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT DISTINCT kind FROM items").fetchall() == [("task",)]
        with pytest.raises(sqlite3.IntegrityError):
            _row(conn, "items", id="itm000000003", list_id="lst000000001", kind="doc")
        triggers = {
            r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger'")
        }
        expected_triggers = {sql for stmts in TRIGGERS.values() for sql in stmts} | {
            sql
            for table, (fts_table, cols) in FTS_INDEXES.items()
            for sql in fts_trigger_ddl(table, fts_table, cols)
        }
        assert triggers == expected_triggers
    down = _alembic(db, "downgrade", "b4f8d2e6a1c9")
    assert down.returncode == 0, down.stderr
    with sqlite3.connect(db) as conn:
        for table, gone in DEAD_COLUMNS.items():
            assert gone <= _columns(conn, table), table
        assert conn.execute("SELECT count(*) FROM capacities").fetchone() == (0,)
        assert conn.execute("SELECT path FROM attachments").fetchone() == ("db:att000000001",)


def test_upgrade_preserves_existing_accounts_date_time_defaults(tmp_path):
    """Existing accounts keep 12-hour clock and month/day order when upgrading; existing explicit
    values are not overwritten."""
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "9e4b2c1a8f10")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        _row(
            conn,
            "accounts",
            id="acc000000001",
            handle="alex",
            kind="person",
            role="owner",
            prefs_json=json.dumps({"theme": "dark"}),
        )
        _row(
            conn,
            "accounts",
            id="acc000000002",
            handle="sam",
            kind="person",
            role="member",
            prefs_json=json.dumps({"time_format": "24h", "date_order": "dmy"}),
        )
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        rows = dict(conn.execute("SELECT id, prefs_json FROM accounts"))
    assert json.loads(rows["acc000000001"]) == {
        "theme": "dark",
        "time_format": "12h",
        "date_order": "mdy",
    }
    assert json.loads(rows["acc000000002"]) == {
        "time_format": "24h",
        "date_order": "dmy",
    }


def test_upgrade_adds_source_token_id_and_upgrades_admin_browser_sessions(tmp_path):
    """Migration `d1f6a4b5c273` adds `tokens.source_token_id`, clears the legacy default
    `{"level": "edit"}` limit on open sessions of people already promoted out of `guest`, and
    upgrades pre-existing unrestricted, non-OAuth browser sessions of current owners/admins to
    `read write admin` without widening still-guest, pinned, OAuth, or API token rows."""
    db = tmp_path / "slate.db"
    up = _alembic(db, "upgrade", "c0e5f3a4b162")
    assert up.returncode == 0, up.stderr
    with sqlite3.connect(db) as conn:
        _row(conn, "accounts", id="accowner0001", handle="alex", kind="person", role="owner")
        _row(conn, "accounts", id="accadmin0001", handle="sam", kind="person", role="admin")
        _row(conn, "accounts", id="accmemb00001", handle="lee", kind="person", role="member")
        _row(conn, "accounts", id="accguest0001", handle="pat", kind="person", role="guest")
        now = "2027-01-01T00:00:00Z"
        # Pre-existing open browser session for a promoted admin with legacy 'write' scope.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, created_at, browser_session) "
            "VALUES ('tokadm000001', 'accadmin0001', 'h1', 'write', ?, 1)",
            (now,),
        )
        # Guest promoted to admin before upgrade: default {"level":"edit"} cleared + admin scope.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, limit_json, created_at, "
            "browser_session) VALUES ('tokgstadm001', 'accadmin0001', 'h2', 'read write', "
            '\'{"level":"edit"}\', ?, 1)',
            (now,),
        )
        # Guest promoted to member before upgrade: default {"level": "edit"} cleared.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, limit_json, created_at, "
            "browser_session) VALUES ('tokgstmem001', 'accmemb00001', 'h3', 'read write', "
            '\'{"level": "edit"}\', ?, 1)',
            (now,),
        )
        # Still-guest person keeps {"level": "edit"}.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, limit_json, created_at, "
            "browser_session) VALUES ('tokgststay01', 'accguest0001', 'h4', 'read write', "
            '\'{"level": "edit"}\', ?, 1)',
            (now,),
        )
        # Pinned list-limited browser session for admin must NOT be widened.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, limit_json, created_at, "
            "browser_session) VALUES ('tokpin000001', 'accadmin0001', 'h5', 'write', "
            '\'{"list_ids":["lst000000001"],"level":"edit"}\', ?, 1)',
            (now,),
        )
        # View-only limited browser session for admin must NOT be widened.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, limit_json, created_at, "
            "browser_session) VALUES ('tokview00001', 'accadmin0001', 'h6', 'write', "
            '\'{"level":"view"}\', ?, 1)',
            (now,),
        )
        # OAuth session for owner must NOT be upgraded.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, oauth_client, created_at, "
            "browser_session) VALUES ('tokoau000001', 'accowner0001', 'h7', 'read write', "
            "'oauth_1', ?, 1)",
            (now,),
        )
        # Non-session API token for owner must NOT be upgraded.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, created_at, browser_session) "
            "VALUES ('tokapi000001', 'accowner0001', 'h8', 'write', ?, 0)",
            (now,),
        )
        # Member browser session must NOT be upgraded to admin.
        conn.execute(
            "INSERT INTO tokens (id, account_id, token_hash, scopes, created_at, browser_session) "
            "VALUES ('tokmem000001', 'accmemb00001', 'h9', 'write', ?, 1)",
            (now,),
        )

    up2 = _alembic(db, "upgrade", "head")
    assert up2.returncode == 0, up2.stderr
    with sqlite3.connect(db) as conn:
        assert "source_token_id" in _columns(conn, "tokens")
        rows = {
            tid: (scopes, limit_json)
            for tid, scopes, limit_json in conn.execute("SELECT id, scopes, limit_json FROM tokens")
        }
    assert rows["tokadm000001"] == ("read write admin", None)
    assert rows["tokgstadm001"] == ("read write admin", None)
    assert rows["tokgstmem001"] == ("read write", None)
    assert rows["tokgststay01"][1] is not None
    assert rows["tokpin000001"][0] == "write" and rows["tokpin000001"][1] is not None
    assert rows["tokview00001"] == ("write", '{"level":"view"}')
    assert rows["tokoau000001"] == ("read write", None)
    assert rows["tokapi000001"] == ("write", None)
    assert rows["tokmem000001"] == ("write", None)
