"""Editor title acceptance for report publishing (REP-012 / UX 8.1).

Revision ID: 0051_report_title_acceptance
Revises: 0050_report_versions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0051_report_title_acceptance"
down_revision = "0050_report_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable, no backfill: an existing report's current title was never
    # explicitly accepted by an editor, so it must go through the same
    # acceptance gate as a brand-new "Untitled report" the next time someone
    # tries to publish it.
    op.add_column(
        "dashboards", sa.Column("accepted_title", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("dashboards", "accepted_title")
