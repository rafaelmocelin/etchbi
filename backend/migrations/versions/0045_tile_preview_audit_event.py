"""Allow the tile-preview audit event.

A conversational metric change is preview-gated: the preview builds the
replacement pin and the confirm points the slot at it. The two are separate
requests, so which replacement was staged has to survive between them. The
append-only dashboard audit already records what happened to a dashboard, and
its `event` CHECK is what kept this out.

Revision ID: 0045_tile_preview_audit
Revises: 0044_build_runs
"""

from __future__ import annotations

from alembic import op

revision = "0045_tile_preview_audit"
down_revision = "0044_build_runs"
branch_labels = None
depends_on = None

_EVENTS = (
    "tile_added",
    "tile_regenerated",
    "tile_removed",
    "plan_completed",
    "tile_failed",
    "dashboard.visibility_changed",
    "dashboard.viewer_granted",
    "dashboard.viewer_revoked",
    "dashboard.share_link_created",
    "dashboard.share_link_revoked",
    "dashboard_op_applied",
    "dashboard_op_undone",
    "dashboard_quality_reviewed",
)
_NEW = "tile_preview_proposed"
_CONSTRAINT = "dashboard_audit_event"


def _check(events: tuple[str, ...]) -> str:
    return "event IN (" + ", ".join(f"'{name}'" for name in events) + ")"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "dashboard_audit", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "dashboard_audit",
        _check((*_EVENTS, _NEW)),
    )


def downgrade() -> None:
    # Staged previews are transient; dropping their rows is what lets the
    # narrower constraint come back.
    op.execute(f"DELETE FROM dashboard_audit WHERE event = '{_NEW}'")
    op.drop_constraint(_CONSTRAINT, "dashboard_audit", type_="check")
    op.create_check_constraint(_CONSTRAINT, "dashboard_audit", _check(_EVENTS))
