"""Archive conversations without deleting their history or provenance.

Revision ID: 0053_conversation_archive
Revises: 0052_publication_revoked
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0053_conversation_archive"
down_revision = "0052_publication_revoked"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversations", "archived_at")
