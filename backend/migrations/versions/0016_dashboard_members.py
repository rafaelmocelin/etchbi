from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0016_dashboard_members"
down_revision = "0015_dashboard_visibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_members",
        sa.Column("dashboard_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("granted_by", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboards.id"],
            name=op.f("fk_dashboard_members_dashboard_id_dashboards"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name=op.f("fk_dashboard_members_granted_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_dashboard_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_dashboard_members_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "dashboard_id",
            "user_id",
            name=op.f("pk_dashboard_members"),
        ),
    )
    op.create_index(
        "ix_dashboard_members_workspace_id_user_id",
        "dashboard_members",
        ["workspace_id", "user_id"],
        unique=False,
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
        " 'tile_failed', 'dashboard.visibility_changed',"
        " 'dashboard.viewer_granted', 'dashboard.viewer_revoked'"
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
        " 'tile_failed', 'dashboard.visibility_changed'"
        ")",
    )

    op.drop_index(
        "ix_dashboard_members_workspace_id_user_id",
        table_name="dashboard_members",
    )
    op.drop_table("dashboard_members")
