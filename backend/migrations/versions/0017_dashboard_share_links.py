from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0017_dashboard_share_links"
down_revision = "0016_dashboard_members"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_share_links",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("dashboard_id", UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=255), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_dashboard_share_links_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboards.id"],
            name=op.f("fk_dashboard_share_links_dashboard_id_dashboards"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_dashboard_share_links_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboard_share_links")),
    )
    op.create_index(
        "ix_dashboard_share_links_live_lookup",
        "dashboard_share_links",
        ["dashboard_id", "workspace_id"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "uq_dashboard_share_links_token_hash",
        "dashboard_share_links",
        ["token_hash"],
        unique=True,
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
        " 'dashboard.viewer_granted', 'dashboard.viewer_revoked',"
        " 'dashboard.share_link_created', 'dashboard.share_link_revoked'"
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
        " 'tile_failed', 'dashboard.visibility_changed',"
        " 'dashboard.viewer_granted', 'dashboard.viewer_revoked'"
        ")",
    )

    op.drop_index(
        "uq_dashboard_share_links_token_hash",
        table_name="dashboard_share_links",
    )
    op.drop_index(
        "ix_dashboard_share_links_live_lookup",
        table_name="dashboard_share_links",
    )
    op.drop_table("dashboard_share_links")
