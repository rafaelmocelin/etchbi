from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020_sample_dataset"
down_revision = "0019_workspace_tagging_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "datasets",
        sa.Column(
            "is_sample",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("datasets", "is_sample")
