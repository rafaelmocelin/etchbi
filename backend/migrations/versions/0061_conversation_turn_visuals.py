"""Answer turns carry their visuals: ``conversation_turns.visuals``.

An answer is the model's markdown with visuals placed in it (`[[visual:<id>]]`).
``visuals`` holds them in the order the model submitted them, each
``{id, title, sql, chart, query_id, widget_spec}``; ``widget_spec`` stays the
answer visual's spec (Keep, the trace and history read it). ``NULL`` means a turn
written before visual blocks: it draws its text, then its one ``widget_spec``.

Revision ID: 0061_conversation_turn_visuals
Revises: 0060_drop_pre_rebuild_columns
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0061_conversation_turn_visuals"
down_revision = "0060_drop_pre_rebuild_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_turns", sa.Column("visuals", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("conversation_turns", "visuals")
