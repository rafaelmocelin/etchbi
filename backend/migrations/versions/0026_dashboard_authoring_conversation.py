from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0026_authoring_conversation"
down_revision = "0025_share_link_saved_view"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Links the persisted conversational-authoring thread to the dashboard
    # (reuses conversation_turns; see ADR 0006). Nullable: NULL means the
    # dashboard was never authored by the builder agent. SET NULL on delete so
    # purging a conversation never cascades into dashboards.
    op.add_column(
        "dashboards",
        sa.Column(
            "authoring_conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("dashboards", "authoring_conversation_id")
