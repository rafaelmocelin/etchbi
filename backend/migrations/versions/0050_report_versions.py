"""Immutable published report versions and version-bound result caches.

Revision ID: 0050_report_versions
Revises: 0049_kept_answer_versions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0050_report_versions"
down_revision = "0049_kept_answer_versions"
branch_labels = None
depends_on = None

_AUDIT_CONSTRAINT = "dashboard_audit_event"
_OLD_AUDIT_EVENTS = (
    "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed',"
    " 'tile_failed', 'dashboard.visibility_changed',"
    " 'dashboard.viewer_granted', 'dashboard.viewer_revoked',"
    " 'dashboard.share_link_created', 'dashboard.share_link_revoked',"
    " 'dashboard_op_applied', 'dashboard_op_undone',"
    " 'dashboard_quality_reviewed', 'tile_preview_proposed'"
)
_NEW_AUDIT_EVENTS = (
    _OLD_AUDIT_EVENTS + ", 'dashboard.published', 'dashboard.version_restored',"
    " 'dashboard.published_refreshed', 'dashboard.exported'"
)


def upgrade() -> None:
    op.create_table(
        "report_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("dashboard_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_dashboard_version", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("layout", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("controls", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("brief_id", sa.UUID(), nullable=True),
        sa.Column("brief_version", sa.Integer(), nullable=True),
        sa.Column(
            "tile_snapshots",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "acknowledged_gaps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_refresh_error", sa.Text(), nullable=True),
        sa.Column("refresh_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("published_by", sa.UUID(), nullable=True),
        sa.CheckConstraint("version >= 1", name="report_versions_version"),
        sa.CheckConstraint(
            "source_dashboard_version >= 1",
            name="report_versions_source_dashboard_version",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"], ["dashboards.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["brief_id"], ["dashboard_briefs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dashboard_id", "version"),
    )
    op.create_index(
        "ix_report_versions_workspace_id_dashboard_id",
        "report_versions",
        ["workspace_id", "dashboard_id"],
    )
    op.create_table(
        "report_version_results",
        sa.Column("report_version_id", sa.UUID(), nullable=False),
        sa.Column("tile_id", sa.Text(), nullable=False),
        sa.Column("kept_answer_version_id", sa.UUID(), nullable=True),
        sa.Column(
            "result_rows", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "widget_spec", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("refreshed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["report_version_id"], ["report_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["kept_answer_version_id"],
            ["kept_answer_versions.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("report_version_id", "tile_id"),
    )
    op.add_column(
        "dashboards", sa.Column("published_version_id", sa.UUID(), nullable=True)
    )
    op.add_column(
        "dashboards",
        sa.Column(
            "freshness_policy_seconds",
            sa.Integer(),
            server_default=sa.text("86400"),
            nullable=False,
        ),
    )
    op.add_column(
        "dashboards",
        sa.Column(
            "refresh_schedule",
            sa.String(length=16),
            server_default=sa.text("'off'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "dashboards_freshness_policy_seconds",
        "dashboards",
        "freshness_policy_seconds >= 300",
    )
    op.create_check_constraint(
        "dashboards_refresh_schedule",
        "dashboards",
        "refresh_schedule IN ('off', 'daily')",
    )
    op.create_foreign_key(
        "fk_dashboards_published_version_id_report_versions",
        "dashboards",
        "report_versions",
        ["published_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint(_AUDIT_CONSTRAINT, "dashboard_audit", type_="check")
    op.create_check_constraint(
        "dashboard_audit_event",
        "dashboard_audit",
        f"event IN ({_NEW_AUDIT_EVENTS})",
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM dashboard_audit WHERE event IN ("
        "'dashboard.published', 'dashboard.version_restored',"
        " 'dashboard.published_refreshed', 'dashboard.exported'"
        ")"
    )
    op.drop_constraint(_AUDIT_CONSTRAINT, "dashboard_audit", type_="check")
    op.create_check_constraint(
        "dashboard_audit_event",
        "dashboard_audit",
        f"event IN ({_OLD_AUDIT_EVENTS})",
    )
    op.drop_constraint(
        "fk_dashboards_published_version_id_report_versions",
        "dashboards",
        type_="foreignkey",
    )
    # During P9 development an earlier shape of this still-unreleased
    # migration may already be present in a disposable test database.
    op.execute(
        "ALTER TABLE dashboards DROP CONSTRAINT IF EXISTS "
        "ck_dashboards_dashboards_refresh_schedule"
    )
    op.execute(
        "ALTER TABLE dashboards DROP CONSTRAINT IF EXISTS "
        "ck_dashboards_dashboards_freshness_policy_seconds"
    )
    op.execute("ALTER TABLE dashboards DROP COLUMN IF EXISTS refresh_schedule")
    op.execute(
        "ALTER TABLE dashboards DROP COLUMN IF EXISTS freshness_policy_seconds"
    )
    op.drop_column("dashboards", "published_version_id")
    op.drop_table("report_version_results")
    op.drop_index(
        "ix_report_versions_workspace_id_dashboard_id",
        table_name="report_versions",
    )
    op.drop_table("report_versions")
