"""Allow persisted dashboard quality review audit events."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0033_dashboard_quality_audit"
down_revision = "0032_configurator_sessions"
branch_labels = None
depends_on = None


_PREVIOUS_EVENTS = (
    "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed',"
    " 'tile_failed', 'dashboard.visibility_changed',"
    " 'dashboard.viewer_granted', 'dashboard.viewer_revoked',"
    " 'dashboard.share_link_created', 'dashboard.share_link_revoked',"
    " 'dashboard_op_applied', 'dashboard_op_undone'"
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE dashboard_audit DROP CONSTRAINT IF EXISTS "
            "ck_dashboard_audit_dashboard_audit_event"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE dashboard_audit DROP CONSTRAINT IF EXISTS "
            "dashboard_audit_event"
        )
    )
    op.create_check_constraint(
        "dashboard_audit_event",
        "dashboard_audit",
        f"event IN ({_PREVIOUS_EVENTS}, 'dashboard_quality_reviewed')",
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE dashboard_audit DROP CONSTRAINT IF EXISTS "
            "ck_dashboard_audit_dashboard_audit_event"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE dashboard_audit DROP CONSTRAINT IF EXISTS "
            "dashboard_audit_event"
        )
    )
    op.create_check_constraint(
        "dashboard_audit_event",
        "dashboard_audit",
        f"event IN ({_PREVIOUS_EVENTS})",
    )
