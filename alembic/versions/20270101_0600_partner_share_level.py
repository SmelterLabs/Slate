"""Add partner share level and nullable level on invitations

Revision ID: c0e5f3a4b162
Revises: b9d4e2f3a051
Create Date: 2027-01-01 06:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c0e5f3a4b162"
down_revision = "b9d4e2f3a051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("shares", recreate="always") as batch:
        batch.drop_constraint("share_level", type_="check")
        batch.create_check_constraint(
            "share_level", "level IN ('view', 'comment', 'edit', 'partner')"
        )
    with op.batch_alter_table("invitations", recreate="always") as batch:
        batch.add_column(sa.Column("level", sa.String(length=16), nullable=True))
        batch.create_check_constraint(
            "invitation_level", "level IN ('view', 'comment', 'edit', 'partner')"
        )


def downgrade() -> None:
    with op.batch_alter_table("invitations", recreate="always") as batch:
        batch.drop_constraint("invitation_level", type_="check")
        batch.drop_column("level")
    op.execute(sa.text("UPDATE shares SET level = 'edit' WHERE level = 'partner'"))
    with op.batch_alter_table("shares", recreate="always") as batch:
        batch.drop_constraint("share_level", type_="check")
        batch.create_check_constraint("share_level", "level IN ('view', 'comment', 'edit')")
