"""Add shared_by_id/shared_at to comments and comment_id to attachments

Revision ID: b9d4e2f3a051
Revises: a8c3f1d2e940
Create Date: 2027-01-01 03:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b9d4e2f3a051"
down_revision = "a8c3f1d2e940"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("comments") as batch:
        batch.add_column(sa.Column("shared_by_id", sa.String(length=12), nullable=True))
        batch.add_column(sa.Column("shared_at", sa.String(length=27), nullable=True))
        batch.create_foreign_key("fk_comments_shared_by_id", "accounts", ["shared_by_id"], ["id"])
    with op.batch_alter_table("attachments") as batch:
        batch.add_column(sa.Column("comment_id", sa.String(length=12), nullable=True))
        batch.create_foreign_key(
            "fk_attachments_comment_id",
            "comments",
            ["comment_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_attachments_comment_id", ["comment_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("attachments") as batch:
        batch.drop_index("ix_attachments_comment_id")
        batch.drop_constraint("fk_attachments_comment_id", type_="foreignkey")
        batch.drop_column("comment_id")
    with op.batch_alter_table("comments") as batch:
        batch.drop_constraint("fk_comments_shared_by_id", type_="foreignkey")
        batch.drop_column("shared_at")
        batch.drop_column("shared_by_id")
