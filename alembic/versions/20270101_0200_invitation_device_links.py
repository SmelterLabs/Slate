"""Add session_expires_at and source_token_id to invitations for second-device links

Revision ID: a8c3f1d2e940
Revises: 7f2c9a4e1b80
Create Date: 2027-01-01 02:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a8c3f1d2e940"
down_revision = "7f2c9a4e1b80"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("invitations") as batch:
        batch.add_column(sa.Column("session_expires_at", sa.String(length=27), nullable=True))
        batch.add_column(sa.Column("source_token_id", sa.String(length=12), nullable=True))
        batch.create_foreign_key(
            "fk_invitations_source_token_id", "tokens", ["source_token_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("invitations") as batch:
        batch.drop_constraint("fk_invitations_source_token_id", type_="foreignkey")
        batch.drop_column("source_token_id")
        batch.drop_column("session_expires_at")
