"""Archive reports without deleting their published versions or edit history.

Revision ID: 0054_report_archive
Revises: 0053_conversation_archive
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0054_report_archive"
down_revision = "0053_conversation_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dashboards",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("dashboards", "archived_at")
