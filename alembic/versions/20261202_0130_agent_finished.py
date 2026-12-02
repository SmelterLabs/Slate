"""agent finished

Revision ID: 7c1e5a2b9d40
Revises: 48ca17da99a9
Create Date: 2026-12-02 01:30:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "7c1e5a2b9d40"
down_revision = "48ca17da99a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("items", sa.Column("agent_finished", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("items") as batch_op:
        batch_op.drop_column("agent_finished")
