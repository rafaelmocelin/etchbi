from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0024_pin_parameter_bindings"
down_revision = "0023_latest_data_computed_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pins",
        sa.Column(
            "parameter_bindings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("pins", "parameter_bindings")
