from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023_latest_data_computed_at"
down_revision = "0022_dashboard_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Marks "the MAX(canonical_timestamp) probe has run at least once", so a
    # NULL `latest_data_date` from an *empty* table is distinguishable from
    # one that was simply never computed. Without it the tile-data endpoint
    # re-probes an empty dataset's customer DB on every request. NULL = never
    # probed; existing rows backfill to NULL and get probed once lazily (or by
    # the next daily refresh).
    op.add_column(
        "datasets",
        sa.Column(
            "latest_data_date_computed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("datasets", "latest_data_date_computed_at")
