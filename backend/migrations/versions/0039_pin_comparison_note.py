"""Give the dropped-comparison note its own column.

`pins.projection` held two unrelated things: a recipe for reading a widget back
out of its rows, and — riding in the same record under `unavailable` — a note
saying a comparison pill could not be recomputed and was dropped.

Migration 0038 moved the first thing into the widget spec itself, where the
agent now declares it, so the recipe is gone. The note is not: a reader who
pinned an answer partly for its delta is still owed an explanation of where the
delta went. It gets a column that says what it is.

The `projection` column is deliberately left in place, empty of meaning and
read by nothing. Dropping it is a one-way door on 55 rows of derivation
evidence in the same release that stops using it; that can be a separate,
boring migration once the new path has run in anger.

Revision ID: 0039_pin_comparison_note
Revises: 0038_pin_result_bindings
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0039_pin_comparison_note"
down_revision = "0038_pin_result_bindings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pins",
        sa.Column("comparison_unavailable_reason", sa.Text(), nullable=True),
    )
    op.execute(
        """
        UPDATE pins
           SET comparison_unavailable_reason = projection ->> 'reason'
         WHERE projection ? 'unavailable'
           AND (projection ->> 'unavailable')::boolean IS TRUE
           AND projection ->> 'reason' IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_column("pins", "comparison_unavailable_reason")
