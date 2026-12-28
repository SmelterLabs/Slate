"""index events by item and type and by type in log order, and a list's cards by position

Revision ID: 3e9a5d7c1f84
Revises: 8b2e6d4c9a17
Create Date: 2026-12-28 11:00:00.000000
"""

from alembic import op

revision = "3e9a5d7c1f84"
down_revision = "8b2e6d4c9a17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_events_item_id_type_id", "events", ["item_id", "type", "id"])
    op.drop_index("ix_events_type", "events")
    op.create_index("ix_events_type_id", "events", ["type", "id"])
    op.create_index("ix_items_list_id_position", "items", ["list_id", "position"])


def downgrade() -> None:
    op.drop_index("ix_items_list_id_position", "items")
    op.drop_index("ix_events_type_id", "events")
    op.create_index("ix_events_type", "events", ["type"])
    op.drop_index("ix_events_item_id_type_id", "events")
