from __future__ import annotations

from alembic import op

revision = "0011_dashboard_audit_tile_failed"
down_revision = "0010_seeded_turns_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
        "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed'"
        ")",
    )
