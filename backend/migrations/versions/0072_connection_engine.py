"""Store the database engine and whether StarRocks requires verified TLS."""

import sqlalchemy as sa
from alembic import op

revision = "0072_connection_engine"
down_revision = "0071_mcp_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "connections",
        sa.Column(
            "engine", sa.String(length=32), nullable=False, server_default="postgresql"
        ),
    )
    op.add_column(
        "connections",
        sa.Column("tls", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("connections", "tls")
    op.drop_column("connections", "engine")
