"""Authenticator second factor and single-use backup codes per User."""

import sqlalchemy as sa
from alembic import op

revision = "0081_mfa"
down_revision = "0080_account_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_mfa",
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("seed_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("seed_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.String(length=32), nullable=False),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "(enabled_at IS NULL) <> (pending_expires_at IS NULL)",
            name="enabled_or_pending",
        ),
    )
    op.create_table(
        "user_mfa_backup_codes",
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("code_digest", sa.LargeBinary(), primary_key=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    # Hold the check and the destructive DDL under the same transaction lock.
    op.execute("LOCK TABLE user_mfa, user_mfa_backup_codes IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM user_mfa) THEN
                RAISE EXCEPTION 'Cannot downgrade 0081 with authenticator records';
            END IF;
        END $$;
    """)
    op.drop_table("user_mfa_backup_codes")
    op.drop_table("user_mfa")
