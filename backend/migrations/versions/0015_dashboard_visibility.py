from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_dashboard_visibility"
down_revision = "0014_dataset_member_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dashboards",
        sa.Column(
            "visibility",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'dataset'"),
        ),
    )
    op.create_check_constraint(
        op.f("ck_dashboards_dashboard_visibility"),
        "dashboards",
        "visibility IN ('private', 'dataset', 'workspace')",
    )

    op.drop_constraint(
        op.f("ck_dashboard_audit_dashboard_audit_event"),
        "dashboard_audit",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_dashboard_audit_dashboard_audit_event"),
        "dashboard_audit",
        "event IN ("
        "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed',"
        " 'tile_failed', 'dashboard.visibility_changed'"
        ")",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_dashboard_audit_dashboard_audit_event"),
        "dashboard_audit",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_dashboard_audit_dashboard_audit_event"),
        "dashboard_audit",
        "event IN ("
        "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed',"
        " 'tile_failed'"
        ")",
    )

    op.drop_constraint(
        op.f("ck_dashboards_dashboard_visibility"),
        "dashboards",
        type_="check",
    )
    op.drop_column("dashboards", "visibility")
