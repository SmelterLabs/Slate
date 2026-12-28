"""index what listings show of stored files, so they never read the files

Building an index on a column stored after the bytes reads every stored file once. The files
themselves are not rewritten.

Revision ID: 5c8f1b7e2d93
Revises: 3e9a5d7c1f84
Create Date: 2026-12-28 15:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "5c8f1b7e2d93"
down_revision = "3e9a5d7c1f84"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_doc_files_listing",
        "doc_files",
        [
            "doc_id",
            "revision_no",
            "id",
            "filename",
            "content_type",
            "size",
            "uploaded_by",
            "created_at",
            "note",
            "superseded_at",
            "restored_from",
            sa.text("(text IS NOT NULL)"),
        ],
    )
    op.create_index("ix_doc_files_uploaded_by_size", "doc_files", ["uploaded_by", "size"])
    op.drop_index("ix_doc_files_doc_id", "doc_files")
    op.create_index(
        "ix_message_files_listing",
        "message_files",
        ["message_id", "created_at", "id", "filename", "content_type", "size", "uploaded_by"],
    )
    op.drop_index("ix_message_files_message_id", "message_files")


def downgrade() -> None:
    op.create_index("ix_message_files_message_id", "message_files", ["message_id"])
    op.drop_index("ix_message_files_listing", "message_files")
    op.create_index("ix_doc_files_doc_id", "doc_files", ["doc_id"])
    op.drop_index("ix_doc_files_uploaded_by_size", "doc_files")
    op.drop_index("ix_doc_files_listing", "doc_files")
