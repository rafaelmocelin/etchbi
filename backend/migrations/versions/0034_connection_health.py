"""Connection health cache + is_sample flag (connections page redesign)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0034_connection_health"
down_revision = "0033_dashboard_quality_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "connections",
        sa.Column(
            "is_sample",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "connections",
        sa.Column(
            "health_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'untested'"),
        ),
    )
    op.add_column(
        "connections",
        sa.Column("health_latency_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "connections",
        sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "connections",
        sa.Column("health_server_version", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "connections",
        sa.Column("health_error_code", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "connections",
        sa.Column("health_error_detail", sa.Text(), nullable=True),
    )

    # Backfill the one connection that is genuinely auto-provisioned but
    # predates this column: `provision_sample_dataset` creates exactly one,
    # named 'Sample e-commerce', under a deterministic uuid5 id. Without the
    # backfill it keeps `is_sample = false` and the sample roll-up group never
    # forms for workspaces that onboarded before this migration.
    #
    # Deliberately NOT matched: 'Sample Orders <hash>'. Those look like sample
    # residue but are e2e-smoke artifacts, and 048333a made that script clean
    # up after itself, so they no longer accumulate. The survivors in a dev
    # database are kept on purpose (one is the only drifted dataset, the
    # fixture that exercises the drift badge). Filing them under
    # "Auto-provisioned" would mislabel deliberately-kept work to populate a
    # group that no longer needs populating.
    op.execute(
        sa.text(
            "UPDATE connections SET is_sample = true "
            "WHERE name = 'Sample e-commerce'"
        )
    )


def downgrade() -> None:
    op.drop_column("connections", "health_error_detail")
    op.drop_column("connections", "health_error_code")
    op.drop_column("connections", "health_server_version")
    op.drop_column("connections", "health_checked_at")
    op.drop_column("connections", "health_latency_ms")
    op.drop_column("connections", "health_status")
    op.drop_column("connections", "is_sample")
