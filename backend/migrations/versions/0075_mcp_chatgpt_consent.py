"""Keep approved ChatGPT access scoped to the same membership as personal tokens."""

import sqlalchemy as sa
from alembic import op

revision = "0075_mcp_chatgpt_consent"
down_revision = "0074_mcp_token_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_consents",
        sa.Column("request_hash", sa.LargeBinary(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("challenge", sa.Text(), nullable=False),
        sa.Column("code_hash", sa.LargeBinary(), unique=True),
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
    op.create_index("ix_mcp_consents_expiry", "mcp_consents", ["created_at"])
    op.add_column("mcp_tokens", sa.Column("oauth_resource", sa.Text()))
    op.add_column("mcp_tokens", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("mcp_tokens", sa.Column("refresh_hash", sa.LargeBinary()))
    op.create_check_constraint(
        "ck_mcp_oauth_read",
        "mcp_tokens",
        "(oauth_resource IS NULL AND expires_at IS NULL AND refresh_hash IS NULL) OR "
        "(oauth_resource IS NOT NULL AND expires_at IS NOT NULL "
        "AND refresh_hash IS NOT NULL AND access='read')",
    )


def downgrade() -> None:
    # Dropping expiry or resource checks must never prolong a bearer credential.
    op.execute("DELETE FROM mcp_tokens WHERE oauth_resource IS NOT NULL")
    op.drop_constraint("ck_mcp_oauth_read", "mcp_tokens", type_="check")
    op.drop_column("mcp_tokens", "refresh_hash")
    op.drop_column("mcp_tokens", "expires_at")
    op.drop_column("mcp_tokens", "oauth_resource")
    op.drop_table("mcp_consents")
