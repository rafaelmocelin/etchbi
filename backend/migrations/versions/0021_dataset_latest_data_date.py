from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021_dataset_latest_data_date"
down_revision = "0020_sample_dataset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable on purpose: NULL means "never yet computed". Read paths must
    # tolerate NULL (lazy compute on first preset use; daily job backfills).
    op.add_column(
        "datasets",
        sa.Column("latest_data_date", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("datasets", "latest_data_date")
