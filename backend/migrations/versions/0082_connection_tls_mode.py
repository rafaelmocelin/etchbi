"""Persist connection TLS policy and optional public CA bundle."""

import sqlalchemy as sa
from alembic import op

revision = "0082_connection_tls_mode"
down_revision = "0081_mfa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "connections",
        sa.Column("tls_mode", sa.String(32), nullable=False, server_default="disabled"),
    )
    op.add_column("connections", sa.Column("tls_ca_pem", sa.Text()))
    op.execute("UPDATE connections SET tls_mode = 'verify_identity' WHERE tls")


def downgrade() -> None:
    bind = op.get_bind()
    unsupported = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM connections "
            "WHERE tls_mode = 'required' OR tls_ca_pem IS NOT NULL"
        )
    ).scalar_one()
    if unsupported:
        raise RuntimeError(
            "Cannot downgrade 0082_connection_tls_mode while connections use "
            "tls_mode='required' or tls_ca_pem; migrate or remove them first."
        )
    op.drop_column("connections", "tls_ca_pem")
    op.drop_column("connections", "tls_mode")
