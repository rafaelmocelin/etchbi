"""Persist the exact report operations applied by an assistant turn.

Revision ID: 0063_turn_operation_ids
Revises: 0062_pin_visual_id
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0063_turn_operation_ids"
down_revision = "0062_pin_visual_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns",
        sa.Column(
            "operation_ids",
            postgresql.ARRAY(sa.UUID(as_uuid=True)),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("conversation_turns", "operation_ids")
