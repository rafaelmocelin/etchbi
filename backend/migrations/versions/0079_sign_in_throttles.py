"""Share recent password failures per sign-in identity across API processes."""

import sqlalchemy as sa
from alembic import op

revision = "0079_sign_in_throttles"
down_revision = "0078_browser_signout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sign_in_throttles",
        sa.Column("identity_key", sa.String(length=64), primary_key=True),
        sa.Column(
            "failed_at",
            sa.ARRAY(sa.DateTime(timezone=True)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_sign_in_throttles_expires_at", "sign_in_throttles", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_table("sign_in_throttles")
