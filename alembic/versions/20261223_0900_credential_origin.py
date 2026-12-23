"""record the OAuth client a token was issued to, and the sign-in that registered a push device

Revision ID: 5c1d8f3a7e62
Revises: 2a7c9e4b1d30
Create Date: 2026-12-23 09:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "5c1d8f3a7e62"
down_revision = "2a7c9e4b1d30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tokens", sa.Column("oauth_client", sa.String(40), nullable=True))
    # Tokens issued before the client was kept: known by the label Slate gave them. Which client
    # it was is not known, so revoking that client does not reach them; they end in 30 days.
    op.execute(
        "UPDATE tokens SET oauth_client = 'unrecorded' "
        "WHERE label LIKE 'OAuth MCP: %' OR label LIKE 'OAuth: %'"
    )
    op.execute(
        "ALTER TABLE push_subscriptions ADD COLUMN token_id VARCHAR(12) REFERENCES tokens(id)"
    )


def downgrade() -> None:
    with op.batch_alter_table("push_subscriptions") as batch_op:
        batch_op.drop_column("token_id")
    with op.batch_alter_table("tokens") as batch_op:
        batch_op.drop_column("oauth_client")
