from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025_share_link_saved_view"
down_revision = "0024_pin_parameter_bindings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dashboard_share_links",
        sa.Column(
            "saved_view",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("dashboard_share_links", "saved_view")
