"""Version-bind report proposals so confirm/revise/decline cannot race.

A waiting brief used to be conversation-scoped: whichever row had
status='waiting' was "the" proposal, so a stale confirm and a fresh one were
indistinguishable once two showed up in the same turn. `revision` +
`supersedes_id` make a proposal a chain the model or button can point at by
id, and `run_id` / `authorizing_turn_id` / `acceptance_source` record what a
confirmation actually authorized and who authorized it, so a quoted or
retrieved "yes" in the conversation can never be mistaken for the live user
turn that clicked or spoke it.

Revision ID: 0046_report_proposal_revisions
Revises: 0045_tile_preview_audit
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0046_report_proposal_revisions"
down_revision = "0045_tile_preview_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "report_proposals",
        sa.Column(
            "revision",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.add_column(
        "report_proposals",
        sa.Column(
            "supersedes_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "report_proposals",
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "report_proposals",
        sa.Column(
            "authorizing_turn_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "report_proposals",
        sa.Column("acceptance_source", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "report_proposals_acceptance_source",
        "report_proposals",
        "acceptance_source IS NULL OR acceptance_source IN "
        "('explicit_request', 'user_agreement')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "report_proposals_acceptance_source",
        "report_proposals",
        type_="check",
    )
    op.drop_column("report_proposals", "acceptance_source")
    op.drop_column("report_proposals", "authorizing_turn_id")
    op.drop_column("report_proposals", "run_id")
    op.drop_column("report_proposals", "supersedes_id")
    op.drop_column("report_proposals", "revision")
