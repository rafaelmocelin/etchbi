"""Allow the publication-revoked-by-erasure audit event.

UX 10.2: "Permanent erasure shows dependencies. Affected publications become
unavailable until the artifact is replaced or removed and the report is
republished." When a permanently erased Kept Answer was part of a
Dashboard's CURRENT publication, `permanently_erase_pin` clears
`published_version_id` so viewers get the ordinary pre-first-publish denial
until an editor republishes — and records that as a `dashboard_audit` row so
the disappearance is never silent. The append-only dashboard audit's `event`
CHECK is what kept this new event out.

Revision ID: 0052_publication_revoked
Revises: 0051_report_title_acceptance
"""

from __future__ import annotations

from alembic import op

revision = "0052_publication_revoked"
down_revision = "0051_report_title_acceptance"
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
    "tile_preview_proposed",
    "dashboard.published",
    "dashboard.version_restored",
    "dashboard.published_refreshed",
    "dashboard.exported",
)
_NEW = "dashboard.publication_revoked"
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
    op.execute(f"DELETE FROM dashboard_audit WHERE event = '{_NEW}'")
    op.drop_constraint(_CONSTRAINT, "dashboard_audit", type_="check")
    op.create_check_constraint(_CONSTRAINT, "dashboard_audit", _check(_EVENTS))
