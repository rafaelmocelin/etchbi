"""A Pin names the visual it keeps: ``pins.visual_id``.

An answer holds several visuals (``conversation_turns.visuals``) and each can be
kept on its own, so Keep is idempotent per (turn, visual) rather than per turn.
``NULL`` is a Pin made before visuals existed; it reads as the answer visual.

Revision ID: 0062_pin_visual_id
Revises: 0061_conversation_turn_visuals
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0062_pin_visual_id"
down_revision = "0061_conversation_turn_visuals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pins", sa.Column("visual_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("pins", "visual_id")
