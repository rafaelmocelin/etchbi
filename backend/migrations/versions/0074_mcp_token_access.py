"""Scope personal assistant credentials without upgrading any existing token."""

import sqlalchemy as sa
from alembic import op

revision = "0074_mcp_token_access"
down_revision = "0073_file_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mcp_tokens",
        sa.Column("access", sa.Text(), nullable=False, server_default="read"),
    )
    op.create_check_constraint(
        "ck_mcp_tokens_access", "mcp_tokens", "access IN ('read', 'analyze', 'draft')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_mcp_tokens_access", "mcp_tokens", type_="check")
    op.drop_column("mcp_tokens", "access")
