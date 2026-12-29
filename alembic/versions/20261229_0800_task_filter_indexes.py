"""index what tasks are picked by, so no filter reads their text; and find a task's chat message and
open questions, the trash and the agent badges without reading the rest

Revision ID: 9c4e7a2d5b18
Revises: 5c8f1b7e2d93
Create Date: 2026-12-29 08:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "9c4e7a2d5b18"
down_revision = "5c8f1b7e2d93"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_items_listing",
        "items",
        [
            "list_id",
            "position",
            "id",
            "trashed_at",
            "archived_at",
            "completed_at",
            "status_id",
            "parked_until",
            "due_at",
            "due_date_only",
            "start_at",
            "priority",
            "waiting_on_account_id",
            "created_by",
            "created_at",
        ],
    )
    op.drop_index("ix_items_list_id_position", "items")
    op.drop_index("ix_items_list_id", "items")
    op.drop_index("ix_items_due_at", "items")
    op.create_index(
        "ix_items_due_at",
        "items",
        [
            "due_at",
            "id",
            "archived_at",
            "parked_until",
            "status_id",
            "list_id",
            "last_due_event",
        ],
    )
    op.drop_index("ix_items_trashed_at", "items")
    op.create_index(
        "ix_items_trashed_at",
        "items",
        ["trashed_at"],
        sqlite_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.create_index(
        "ix_items_agent_state",
        "items",
        ["agent_state"],
        sqlite_where=sa.text("agent_state IS NOT NULL"),
    )
    op.create_index(
        "ix_comments_open_ask",
        "comments",
        ["item_id", "created_at", "id", "assignee_id"],
        sqlite_where=sa.text("assignee_id IS NOT NULL AND resolved_at IS NULL"),
    )
    op.create_index(
        "ix_messages_item_id",
        "messages",
        ["item_id"],
        sqlite_where=sa.text("item_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_messages_item_id", "messages")
    op.drop_index("ix_comments_open_ask", "comments")
    op.drop_index("ix_items_agent_state", "items")
    op.drop_index("ix_items_trashed_at", "items")
    op.create_index("ix_items_trashed_at", "items", ["trashed_at"])
    op.drop_index("ix_items_due_at", "items")
    op.create_index("ix_items_due_at", "items", ["due_at"])
    op.create_index("ix_items_list_id", "items", ["list_id"])
    op.create_index("ix_items_list_id_position", "items", ["list_id", "position"])
    op.drop_index("ix_items_listing", "items")
