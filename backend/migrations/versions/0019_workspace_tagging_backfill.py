from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_workspace_tagging_backfill"
down_revision = "0018_operations_dataset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE workspaces SET tagging = 'external' WHERE tagging IS NULL")
    )


def downgrade() -> None:
    pass
