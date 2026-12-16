"""per-account timezone, saveable templates, and read-only ICS calendar feeds

Revision ID: f1b2c3d4e5a6
Revises: e8a4f1b2c3d9
Create Date: 2026-12-16 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f1b2c3d4e5a6"
down_revision = "e8a4f1b2c3d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("timezone", sa.String(length=64), nullable=True))
    op.add_column(
        "accounts",
        sa.Column("email_verified", sa.Boolean(), server_default=sa.text("0"), nullable=False),
    )

    op.create_table(
        "templates",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("owner_id", sa.String(length=12), nullable=False),
        sa.Column("shared", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("updated_at", sa.String(length=27), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_templates_owner_id", "templates", ["owner_id"], unique=False)

    op.create_table(
        "calendar_feeds",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("account_id", sa.String(length=12), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("revoked_at", sa.String(length=27), nullable=True),
        sa.Column("last_used_at", sa.String(length=27), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_calendar_feeds_account_id", "calendar_feeds", ["account_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_calendar_feeds_account_id", table_name="calendar_feeds")
    op.drop_table("calendar_feeds")

    op.drop_index("ix_templates_owner_id", table_name="templates")
    op.drop_table("templates")

    op.drop_column("accounts", "email_verified")
    op.drop_column("accounts", "timezone")
