"""Report views may declare a breakdown: ``pins.breakdown``.

The columns a reader can group the view by and the one shown first, filled
into the view's ``{{breakdown}}`` slot (see ``backend.query.breakdown_slots``).
NULL for every view without one, which is every view before this revision.

Revision ID: 0064_pin_breakdown
Revises: 0063_turn_operation_ids
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0064_pin_breakdown"
down_revision = "0063_turn_operation_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pins", sa.Column("breakdown", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("pins", "breakdown")
