from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_dashboard_controls"
down_revision = "0021_dataset_latest_data_date"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable on purpose: NULL means "no controls declared" (every dashboard
    # created before phase 15 slice 4). The blob is version-stamped
    # ({"version": 1, "filters": [...]}) and validated by
    # backend/storage/dashboard_controls.py; slice 5 extends the same blob
    # with parameters, so this column is deliberately broader than filters.
    op.add_column(
        "dashboards",
        sa.Column("controls", JSONB, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("dashboards", "controls")
