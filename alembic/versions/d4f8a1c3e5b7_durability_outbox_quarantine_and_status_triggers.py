"""durability: action receipts, webhook outbox, poison events, and status triggers

Revision ID: d4f8a1c3e5b7
Revises: 7c1e5a2b9d40
Create Date: 2026-12-16 19:05:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f8a1c3e5b7"
down_revision: str | Sequence[str] | None = "7c1e5a2b9d40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TRIGGERS: tuple[str, ...] = (
    """CREATE TRIGGER items_status_list_insert BEFORE INSERT ON items
WHEN NEW.status_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM statuses WHERE id = NEW.status_id AND list_id = NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'item status does not belong to item list'); END""",
    """CREATE TRIGGER items_status_list_update BEFORE UPDATE OF list_id, status_id ON items
WHEN NEW.status_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM statuses WHERE id = NEW.status_id AND list_id = NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'item status does not belong to item list'); END""",
    """CREATE TRIGGER statuses_list_update BEFORE UPDATE OF list_id ON statuses
WHEN NEW.list_id != OLD.list_id AND EXISTS (
  SELECT 1 FROM items WHERE status_id = OLD.id AND list_id != NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'cannot move status to another list while items reference it'); END""",
)


def upgrade() -> None:
    op.create_table(
        "automation_action_receipts",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("automation_id", sa.String(length=12), nullable=False),
        sa.Column("event_id", sa.String(length=12), nullable=False),
        sa.Column("action_index", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("at", sa.String(length=27), nullable=False),
        sa.ForeignKeyConstraint(["automation_id"], ["automations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "automation_id",
            "event_id",
            "action_index",
            name="uq_automation_action_receipt",
        ),
    )
    op.create_index(
        op.f("ix_automation_action_receipts_automation_id"),
        "automation_action_receipts",
        ["automation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_automation_action_receipts_event_id"),
        "automation_action_receipts",
        ["event_id"],
        unique=False,
    )

    op.create_table(
        "webhook_outbox",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("idempotency_key", sa.String(length=80), nullable=False),
        sa.Column("automation_id", sa.String(length=12), nullable=False),
        sa.Column("event_id", sa.String(length=12), nullable=True),
        sa.Column("action_index", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(length=2000), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=27), nullable=False),
        sa.Column("updated_at", sa.String(length=27), nullable=False),
        sa.Column("delivered_at", sa.String(length=27), nullable=True),
        sa.ForeignKeyConstraint(["automation_id"], ["automations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_webhook_outbox_automation_id"),
        "webhook_outbox",
        ["automation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_outbox_event_id"),
        "webhook_outbox",
        ["event_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_outbox_idempotency_key"),
        "webhook_outbox",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index(
        op.f("ix_webhook_outbox_state"),
        "webhook_outbox",
        ["state"],
        unique=False,
    )

    op.create_table(
        "poison_events",
        sa.Column("id", sa.String(length=12), nullable=False),
        sa.Column("engine", sa.String(length=40), nullable=False),
        sa.Column("event_id", sa.String(length=12), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("quarantined_at", sa.String(length=27), nullable=False),
        sa.Column("last_attempt_at", sa.String(length=27), nullable=False),
        sa.Column("replayed_at", sa.String(length=27), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engine", "event_id", name="uq_poison_events_engine_event"),
    )
    op.create_index(op.f("ix_poison_events_engine"), "poison_events", ["engine"], unique=False)
    op.create_index(op.f("ix_poison_events_event_id"), "poison_events", ["event_id"], unique=False)

    for sql in TRIGGERS:
        op.execute(sql)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS statuses_list_update")
    op.execute("DROP TRIGGER IF EXISTS items_status_list_update")
    op.execute("DROP TRIGGER IF EXISTS items_status_list_insert")

    op.drop_index(op.f("ix_poison_events_event_id"), table_name="poison_events")
    op.drop_index(op.f("ix_poison_events_engine"), table_name="poison_events")
    op.drop_table("poison_events")

    op.drop_index(op.f("ix_webhook_outbox_state"), table_name="webhook_outbox")
    op.drop_index(op.f("ix_webhook_outbox_idempotency_key"), table_name="webhook_outbox")
    op.drop_index(op.f("ix_webhook_outbox_event_id"), table_name="webhook_outbox")
    op.drop_index(op.f("ix_webhook_outbox_automation_id"), table_name="webhook_outbox")
    op.drop_table("webhook_outbox")

    op.drop_index(
        op.f("ix_automation_action_receipts_event_id"),
        table_name="automation_action_receipts",
    )
    op.drop_index(
        op.f("ix_automation_action_receipts_automation_id"),
        table_name="automation_action_receipts",
    )
    op.drop_table("automation_action_receipts")
