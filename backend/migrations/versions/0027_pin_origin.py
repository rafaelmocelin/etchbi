from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027_pin_origin"
down_revision = "0027_dashboard_op_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pins",
        sa.Column(
            "origin",
            sa.String(length=32),
            nullable=False,
            server_default="manual",
        ),
    )
    op.create_check_constraint(
        "ck_pins_pin_origin",
        "pins",
        "origin IN ('harvested', 'generated', 'manual')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_pins_pin_origin", "pins", type_="check")
    op.drop_column("pins", "origin")
