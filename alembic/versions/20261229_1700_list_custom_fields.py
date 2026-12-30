"""list-scoped custom fields and item custom field values

Revision ID: 7f2c9a4e1b80
Revises: 9c4e7a2d5b18
Create Date: 2026-12-29 17:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7f2c9a4e1b80"
down_revision = "9c4e7a2d5b18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "list_custom_fields",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("list_id", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "field_type",
            sa.Enum(
                "text",
                "dropdown",
                "number",
                "checkbox",
                name="custom_field_type",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("options_json", sa.JSON(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("updated_at", sa.String(length=27), nullable=False),
        sa.ForeignKeyConstraint(["list_id"], ["lists.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("list_id", "name"),
    )
    op.create_index(
        "ix_list_custom_fields_list_id", "list_custom_fields", ["list_id"], unique=False
    )

    op.create_table(
        "item_custom_field_values",
        sa.Column("item_id", sa.String(length=12), nullable=False),
        sa.Column("field_id", sa.String(length=12), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.String(length=27), nullable=False),
        sa.ForeignKeyConstraint(["field_id"], ["list_custom_fields.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("item_id", "field_id"),
    )
    op.create_index(
        "ix_item_custom_field_values_field_id",
        "item_custom_field_values",
        ["field_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_item_custom_field_values_field_id", table_name="item_custom_field_values")
    op.drop_table("item_custom_field_values")
    op.drop_index("ix_list_custom_fields_list_id", table_name="list_custom_fields")
    op.drop_table("list_custom_fields")
