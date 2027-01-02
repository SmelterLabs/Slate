"""Add source_token_id on tokens and align existing owner/admin browser session scopes

Revision ID: d1f6a4b5c273
Revises: c0e5f3a4b162
Create Date: 2027-01-01 08:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d1f6a4b5c273"
down_revision = "c0e5f3a4b162"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("tokens") as batch:
        batch.add_column(sa.Column("source_token_id", sa.String(length=12), nullable=True))
        batch.create_index("ix_tokens_source_token_id", ["source_token_id"])
    # Clear the legacy default guest `{"level": "edit"}` limit on open browser sessions of people
    # who were already promoted from guest to member, admin, or owner before this upgrade, while
    # leaving pinned limits (such as `list_ids` / `section_ids` or `view`/`comment`) untouched.
    op.execute(
        sa.text(
            """
            UPDATE tokens
            SET limit_json = NULL
            WHERE browser_session = 1
              AND revoked_at IS NULL
              AND oauth_client IS NULL
              AND source_token_id IS NULL
              AND json_valid(limit_json)
              AND json_type(limit_json) = 'object'
              AND json_extract(limit_json, '$.level') = 'edit'
              AND (SELECT count(*) FROM json_each(limit_json)) = 1
              AND account_id IN (
                  SELECT id FROM accounts
                  WHERE kind = 'person' AND role IN ('owner', 'admin', 'member')
              )
            """
        )
    )
    # Existing unrestricted, non-OAuth browser sessions belonging to current owners and admins
    # (for example, members or guests promoted before stored scopes were enforced directly) retain
    # full admin scope after upgrading.
    op.execute(
        sa.text(
            """
            UPDATE tokens
            SET scopes = 'read write admin'
            WHERE browser_session = 1
              AND revoked_at IS NULL
              AND oauth_client IS NULL
              AND source_token_id IS NULL
              AND (limit_json IS NULL OR limit_json = '' OR limit_json = 'null')
              AND (' ' || scopes || ' ') LIKE '% write %'
              AND scopes != 'read write admin'
              AND account_id IN (
                  SELECT id FROM accounts
                  WHERE kind = 'person' AND role IN ('owner', 'admin')
              )
            """
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("tokens") as batch:
        batch.drop_index("ix_tokens_source_token_id")
        batch.drop_column("source_token_id")
