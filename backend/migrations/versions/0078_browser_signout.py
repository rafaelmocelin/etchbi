"""End one browser sign-in across workspace changes."""

import sqlalchemy as sa
from alembic import op

revision = "0078_browser_signout"
down_revision = "0077_mcp_web_clients"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ended_browser_sessions",
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("session_id", sa.UUID(), primary_key=True),
        sa.Column("discard_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_ended_browser_sessions_discard_at", "ended_browser_sessions", ["discard_at"]
    )


def downgrade() -> None:
    op.drop_table("ended_browser_sessions")
