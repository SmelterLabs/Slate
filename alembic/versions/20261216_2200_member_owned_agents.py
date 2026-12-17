"""member-owned personal agents

Revision ID: 9e4b2c1a8f10
Revises: 7c1e5a2b9d40
Create Date: 2026-12-16 22:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "9e4b2c1a8f10"
down_revision = "7c1e5a2b9d40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE accounts ADD COLUMN owner_account_id VARCHAR(12) REFERENCES accounts(id)"
    )
    op.add_column("accounts", sa.Column("scope_json", sa.JSON(), nullable=True))
    op.create_index("ix_accounts_owner_account_id", "accounts", ["owner_account_id"])


def downgrade() -> None:
    op.drop_index("ix_accounts_owner_account_id", table_name="accounts")
    with op.batch_alter_table("accounts") as batch_op:
        batch_op.drop_column("scope_json")
        batch_op.drop_column("owner_account_id")
