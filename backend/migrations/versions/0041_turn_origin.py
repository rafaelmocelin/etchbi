"""Give a generated tile a turn of its own to point at.

"View trace" is the answer to "why did the agent say that", and for a tile the
dashboard build authored it could not be answered at all. The build ran its
Insight turn against a throwaway conversation, never wrote the turn, and
soft-deleted the conversation on the way out; the Pin was then stamped with the
authoring conversation's latest assistant turn, which is the *plan* turn — no
SQL, no result, no thinking trace, nothing about the tile in front of you.

The build turn now lands in the dashboard's own authoring conversation, which is
durable and already the Pin's `conversation_id`, so the trace endpoint and the
Pin pointer both work unchanged. That raises one question this column answers:
those turns are not part of the authoring dialogue. Replaying them as panel
messages would print the transcript the build receipt exists to replace, and
feeding them back as the planner's prior turns would hand it eight tile builds
as conversational context.

So a turn says which surface produced it. NULL is the conversation's own surface
(chat, or the authoring panel), which is every turn written before this
migration and every turn a person can see. 'tile_build' is durable provenance
that the dialogue reads past.

Revision ID: 0041_turn_origin
Revises: 0040_pin_declared_window
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0041_turn_origin"
down_revision = "0040_pin_declared_window"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns",
        sa.Column("origin", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "conversation_turn_origin",
        "conversation_turns",
        "origin IS NULL OR origin IN ('tile_build')",
    )
    # Every read that walks a dialogue filters these turns out, so the index
    # that matters is the one over the turns a surface keeps: partial on the
    # tag, so the common `origin IS NULL` scan stays on the sequence index.
    op.create_index(
        "ix_conversation_turns_origin",
        "conversation_turns",
        ["conversation_id", "origin"],
        postgresql_where=sa.text("origin IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_conversation_turns_origin", table_name="conversation_turns")
    op.drop_constraint(
        "conversation_turn_origin",
        "conversation_turns",
        type_="check",
    )
    op.drop_column("conversation_turns", "origin")
