"""Personal MCP credentials belong to a single workspace membership."""

import sqlalchemy as sa
from alembic import op

revision = "0071_mcp_tokens"
down_revision = "0070_model_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_mcp_tokens_owner", "mcp_tokens", ["workspace_id", "user_id"])


def downgrade() -> None:
    op.drop_table("mcp_tokens")
