"""Persist immutable, versioned Dashboard Briefs."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0031_dashboard_briefs"
down_revision = "0030_quality_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_briefs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("dataset_id", sa.UUID(), nullable=False),
        sa.Column("dashboard_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("version >= 1", name="dashboard_briefs_version"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"], ["dashboards.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dashboard_id", "version"),
    )
    op.create_index(
        "ix_dashboard_briefs_workspace_id_dashboard_id",
        "dashboard_briefs",
        ["workspace_id", "dashboard_id"],
    )
    op.add_column(
        "dashboards", sa.Column("active_brief_id", sa.UUID(), nullable=True)
    )
    op.create_foreign_key(
        "fk_dashboards_active_brief_id_dashboard_briefs",
        "dashboards",
        "dashboard_briefs",
        ["active_brief_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_dashboards_active_brief_id_dashboard_briefs",
        "dashboards",
        type_="foreignkey",
    )
    op.drop_column("dashboards", "active_brief_id")
    op.drop_index(
        "ix_dashboard_briefs_workspace_id_dashboard_id",
        table_name="dashboard_briefs",
    )
    op.drop_table("dashboard_briefs")
