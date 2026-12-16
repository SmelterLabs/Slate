"""account timezone, templates, and calendar feed tokens

Revision ID: 9a4c2e1f8b30
Revises: 7c1e5a2b9d40
Create Date: 2026-12-16 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "9a4c2e1f8b30"
down_revision = "7c1e5a2b9d40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("timezone", sa.String(length=64), nullable=True))

    op.create_table(
        "templates",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("task", "list", name="template_kind", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_id", sa.String(length=12), nullable=False),
        sa.Column("section_id", sa.String(length=12), nullable=True),
        sa.Column("shared", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("data_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("updated_at", sa.String(length=27), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["section_id"], ["sections.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_templates_owner_id", "templates", ["owner_id"], unique=False)
    op.create_index("ix_templates_section_id", "templates", ["section_id"], unique=False)

    op.create_table(
        "calendar_feed_tokens",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("account_id", sa.String(length=12), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("revoked_at", sa.String(length=27), nullable=True),
        sa.Column("last_used_at", sa.String(length=27), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_calendar_feed_tokens_account_id", "calendar_feed_tokens", ["account_id"], unique=False
    )
    op.create_index(
        "ix_calendar_feed_tokens_token_hash", "calendar_feed_tokens", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_calendar_feed_tokens_token_hash", table_name="calendar_feed_tokens")
    op.drop_index("ix_calendar_feed_tokens_account_id", table_name="calendar_feed_tokens")
    op.drop_table("calendar_feed_tokens")

    op.drop_index("ix_templates_section_id", table_name="templates")
    op.drop_index("ix_templates_owner_id", table_name="templates")
    op.drop_table("templates")

    with op.batch_alter_table("accounts") as batch_op:
        batch_op.drop_column("timezone")
