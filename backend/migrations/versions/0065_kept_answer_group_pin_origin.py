"""Distinguish Pins owned by a complete Kept Answer group.

Revision ID: 0065_group_pin_origin
Revises: 0064_kept_answer_groups
"""

from __future__ import annotations

from alembic import op

revision = "0065_group_pin_origin"
down_revision = "0064_kept_answer_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_pins_pin_origin", "pins", type_="check")
    op.create_check_constraint(
        "ck_pins_pin_origin",
        "pins",
        "origin IN ('harvested', 'generated', 'manual', 'kept_answer_group')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_pins_pin_origin", "pins", type_="check")
    op.create_check_constraint(
        "ck_pins_pin_origin",
        "pins",
        "origin IN ('harvested', 'generated', 'manual')",
    )
