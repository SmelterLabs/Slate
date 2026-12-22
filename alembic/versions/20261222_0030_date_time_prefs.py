"""preserve existing accounts' 12-hour and month/day date preferences

Revision ID: 2a7c9e4b1d30
Revises: 9e4b2c1a8f10
Create Date: 2026-12-22 00:30:00.000000
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2a7c9e4b1d30"
down_revision: str | Sequence[str] | None = "9e4b2c1a8f10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, prefs_json FROM accounts")).fetchall()
    for account_id, raw in rows:
        if isinstance(raw, str):
            try:
                prefs = json.loads(raw) if raw else {}
            except ValueError:
                prefs = {}
        elif isinstance(raw, dict):
            prefs = dict(raw)
        else:
            prefs = {}
        if not isinstance(prefs, dict):
            prefs = {}
        changed = False
        if "time_format" not in prefs:
            prefs["time_format"] = "12h"
            changed = True
        if "date_order" not in prefs:
            prefs["date_order"] = "mdy"
            changed = True
        if changed:
            conn.execute(
                sa.text("UPDATE accounts SET prefs_json = :prefs WHERE id = :id"),
                {"prefs": json.dumps(prefs), "id": account_id},
            )


def downgrade() -> None:
    pass
