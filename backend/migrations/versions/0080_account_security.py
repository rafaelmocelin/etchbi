"""Invalidate an account's prior sign-ins and store one outstanding reset digest."""

import sqlalchemy as sa
from alembic import op

revision = "0080_account_security"
down_revision = "0079_sign_in_throttles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "password_resets",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("digest", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    # Hold the check and the destructive DDL under the same transaction lock.
    op.execute("LOCK TABLE users, password_resets IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM users WHERE auth_version <> 0)
              OR EXISTS (SELECT FROM password_resets) THEN
                RAISE EXCEPTION 'Cannot downgrade 0080 with account changes';
            END IF;
        END $$;
    """)
    op.drop_table("password_resets")
    op.drop_column("users", "auth_version")
