"""SQLite FTS5 search indexes and personal-first Agenda default

Revision ID: e4b7a1f3c208
Revises: 7c1e5a2b9d40
Create Date: 2026-12-15 22:00:00.000000
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "e4b7a1f3c208"
down_revision = "7c1e5a2b9d40"
branch_labels = None
depends_on = None

_FTS_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("items", "items_fts", ("title", "body_md")),
    ("comments", "comments_fts", ("body_md",)),
    ("docs", "docs_fts", ("title", "body_md")),
    ("messages", "messages_fts", ("body_md",)),
)

_OLD_AGENDA_FILTER = {
    "op": "or",
    "rules": [
        {"field": "due", "cmp": "today_or_earlier", "value": None},
        {"field": "waiting_on", "cmp": "is", "value": "me"},
    ],
}

_NEW_AGENDA_FILTER = {
    "op": "or",
    "rules": [
        {
            "op": "and",
            "rules": [
                {"field": "due", "cmp": "today_or_earlier", "value": None},
                {"field": "assignee", "cmp": "is", "value": "me"},
            ],
        },
        {
            "op": "and",
            "rules": [
                {"field": "due", "cmp": "today_or_earlier", "value": None},
                {"field": "assignee", "cmp": "empty", "value": None},
                {"field": "created_by", "cmp": "is", "value": "me"},
            ],
        },
        {"field": "waiting_on", "cmp": "is", "value": "me"},
    ],
}


def upgrade() -> None:
    for table, fts_table, cols in _FTS_INDEXES:
        col_list = ", ".join(cols)
        new_vals = ", ".join(f"new.{c}" for c in cols)
        old_vals = ", ".join(f"old.{c}" for c in cols)
        op.execute(
            f"""CREATE VIRTUAL TABLE IF NOT EXISTS {fts_table} USING fts5(
    {col_list},
    content='{table}',
    content_rowid='rowid',
    tokenize='unicode61'
)"""
        )
        op.execute(
            f"""CREATE TRIGGER {fts_table}_ai AFTER INSERT ON {table} BEGIN
    INSERT INTO {fts_table}(rowid, {col_list}) VALUES (new.rowid, {new_vals});
END"""
        )
        op.execute(
            f"""CREATE TRIGGER {fts_table}_ad AFTER DELETE ON {table} BEGIN
    INSERT INTO {fts_table}({fts_table}, rowid, {col_list})
    VALUES ('delete', old.rowid, {old_vals});
END"""
        )
        op.execute(
            f"""CREATE TRIGGER {fts_table}_au AFTER UPDATE OF {col_list} ON {table} BEGIN
    INSERT INTO {fts_table}({fts_table}, rowid, {col_list})
    VALUES ('delete', old.rowid, {old_vals});
    INSERT INTO {fts_table}(rowid, {col_list}) VALUES (new.rowid, {new_vals});
END"""
        )
        op.execute(f"INSERT INTO {fts_table}({fts_table}) VALUES('rebuild')")

    conn = op.get_bind()
    row = conn.execute(
        sa.text("SELECT config_json FROM views WHERE id = 'vwagenda0001'")
    ).fetchone()
    if row and row[0]:
        config = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        if isinstance(config, dict) and config.get("filter") == _OLD_AGENDA_FILTER:
            config["filter"] = _NEW_AGENDA_FILTER
            conn.execute(
                sa.text("UPDATE views SET config_json = :cfg WHERE id = 'vwagenda0001'"),
                {"cfg": json.dumps(config)},
            )


def downgrade() -> None:
    for _table, fts_table, _cols in reversed(_FTS_INDEXES):
        op.execute(f"DROP TRIGGER IF EXISTS {fts_table}_au")
        op.execute(f"DROP TRIGGER IF EXISTS {fts_table}_ad")
        op.execute(f"DROP TRIGGER IF EXISTS {fts_table}_ai")
        op.execute(f"DROP TABLE IF EXISTS {fts_table}")

    conn = op.get_bind()
    row = conn.execute(
        sa.text("SELECT config_json FROM views WHERE id = 'vwagenda0001'")
    ).fetchone()
    if row and row[0]:
        config = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        if isinstance(config, dict) and config.get("filter") == _NEW_AGENDA_FILTER:
            config["filter"] = _OLD_AGENDA_FILTER
            conn.execute(
                sa.text("UPDATE views SET config_json = :cfg WHERE id = 'vwagenda0001'"),
                {"cfg": json.dumps(config)},
            )
