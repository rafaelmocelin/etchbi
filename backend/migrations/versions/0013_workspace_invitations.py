from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0013_workspace_invitations"
down_revision = "0012_bootstrap_session_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "invitations",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.add_column(
        "invitations",
        sa.Column("invited_by", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "invitations",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_invitations_invited_by_users"),
        "invitations",
        "users",
        ["invited_by"],
        ["id"],
    )
    op.create_index(
        "uq_invitations_workspace_email_pending",
        "invitations",
        ["workspace_id", sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text(
            "accepted_at IS NULL AND revoked_at IS NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_invitations_workspace_email_pending", table_name="invitations")
    op.drop_constraint(
        op.f("fk_invitations_invited_by_users"),
        "invitations",
        type_="foreignkey",
    )
    op.drop_column("invitations", "revoked_at")
    op.drop_column("invitations", "invited_by")
    op.drop_column("invitations", "created_at")
