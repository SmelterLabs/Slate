"""human auth, unified invitations, magic links, and OAuth 2.1 PKCE

Revision ID: e8a4f1b2c3d9
Revises: 7c1e5a2b9d40
Create Date: 2026-12-16 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e8a4f1b2c3d9"
down_revision = "7c1e5a2b9d40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("email", sa.String(length=254), nullable=True))
    op.add_column("accounts", sa.Column("password_hash", sa.String(length=255), nullable=True))
    op.add_column("accounts", sa.Column("oidc_issuer", sa.String(length=512), nullable=True))
    op.add_column("accounts", sa.Column("oidc_sub", sa.String(length=255), nullable=True))
    op.create_index(
        "ux_accounts_email",
        "accounts",
        ["email"],
        unique=True,
        sqlite_where=sa.text("email IS NOT NULL"),
    )
    op.create_index(
        "ux_accounts_oidc",
        "accounts",
        ["oidc_issuer", "oidc_sub"],
        unique=True,
        sqlite_where=sa.text("oidc_issuer IS NOT NULL AND oidc_sub IS NOT NULL"),
    )

    op.add_column("tokens", sa.Column("user_agent", sa.String(length=200), nullable=True))

    with op.batch_alter_table("invitations") as batch_op:
        batch_op.alter_column("section_id", existing_type=sa.String(length=12), nullable=True)
        batch_op.add_column(
            sa.Column(
                "role",
                sa.String(length=16),
                nullable=False,
                server_default="guest",
            )
        )
        batch_op.add_column(sa.Column("email", sa.String(length=254), nullable=True))

    op.create_table(
        "magic_links",
        sa.Column("id", sa.String(length=12), primary_key=True),
        sa.Column("account_id", sa.String(length=12), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("expires_at", sa.String(length=27), nullable=False),
        sa.Column("used_at", sa.String(length=27), nullable=True),
    )
    op.create_index("ix_magic_links_account_id", "magic_links", ["account_id"])

    op.create_table(
        "oauth_clients",
        sa.Column("id", sa.String(length=12), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("redirect_uris_json", sa.JSON(), nullable=False),
        sa.Column("scopes", sa.String(length=64), nullable=False, server_default="read write"),
        sa.Column("created_by", sa.String(length=12), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("revoked_at", sa.String(length=27), nullable=True),
    )

    op.create_table(
        "oauth_auth_codes",
        sa.Column("id", sa.String(length=12), primary_key=True),
        sa.Column(
            "client_id", sa.String(length=12), sa.ForeignKey("oauth_clients.id"), nullable=False
        ),
        sa.Column("account_id", sa.String(length=12), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("redirect_uri", sa.String(length=2048), nullable=False),
        sa.Column("scopes", sa.String(length=64), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=False),
        sa.Column(
            "code_challenge_method", sa.String(length=16), nullable=False, server_default="S256"
        ),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("expires_at", sa.String(length=27), nullable=False),
        sa.Column("used_at", sa.String(length=27), nullable=True),
    )
    op.create_index("ix_oauth_auth_codes_client_id", "oauth_auth_codes", ["client_id"])
    op.create_index("ix_oauth_auth_codes_account_id", "oauth_auth_codes", ["account_id"])


def downgrade() -> None:
    op.drop_table("oauth_auth_codes")
    op.drop_table("oauth_clients")
    op.drop_table("magic_links")

    with op.batch_alter_table("invitations") as batch_op:
        batch_op.drop_column("email")
        batch_op.drop_column("role")
        batch_op.alter_column("section_id", existing_type=sa.String(length=12), nullable=False)

    with op.batch_alter_table("tokens") as batch_op:
        batch_op.drop_column("user_agent")

    op.drop_index("ux_accounts_oidc", table_name="accounts")
    op.drop_index("ux_accounts_email", table_name="accounts")
    with op.batch_alter_table("accounts") as batch_op:
        batch_op.drop_column("oidc_sub")
        batch_op.drop_column("oidc_issuer")
        batch_op.drop_column("password_hash")
        batch_op.drop_column("email")
