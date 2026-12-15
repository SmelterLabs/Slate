"""inbox mark read and snoozed_until

Revision ID: a4b8e2f19c30
Revises: 7c1e5a2b9d40
Create Date: 2026-12-14 23:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a4b8e2f19c30"
down_revision = "7c1e5a2b9d40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("inbox_marks") as batch_op:
        batch_op.add_column(
            sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.text("1"))
        )
        batch_op.add_column(sa.Column("snoozed_until", sa.String(length=27), nullable=True))
    op.create_index(
        "ix_inbox_marks_account_snoozed", "inbox_marks", ["account_id", "snoozed_until"]
    )


def downgrade() -> None:
    op.drop_index("ix_inbox_marks_account_snoozed", table_name="inbox_marks")
    with op.batch_alter_table("inbox_marks") as batch_op:
        batch_op.drop_column("snoozed_until")
        batch_op.drop_column("read")
