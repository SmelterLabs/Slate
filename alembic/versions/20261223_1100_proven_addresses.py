"""keep where a sign-in link was sent, and which notification address is confirmed

Revision ID: 8b2e6d4c9a17
Revises: 5c1d8f3a7e62
Create Date: 2026-12-23 11:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "8b2e6d4c9a17"
down_revision = "5c1d8f3a7e62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("magic_links", sa.Column("email", sa.String(254), nullable=True))
    # An address already in use counts as confirmed, so nobody's mail stops without a word.
    op.execute(
        "UPDATE accounts SET prefs_json = json_set(prefs_json, '$.email_to_confirmed', "
        "json_extract(prefs_json, '$.email_to')) "
        "WHERE json_valid(prefs_json) AND json_extract(prefs_json, '$.email_to') IS NOT NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("magic_links") as batch_op:
        batch_op.drop_column("email")
