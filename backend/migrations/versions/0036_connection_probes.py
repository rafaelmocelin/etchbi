"""Probe history — backs the connection detail redesign's verdict block.

Every health probe (``POST /{id}/test`` and the re-probe inside a credential
PATCH) now appends a row here, via ``storage.connections.save_health`` so no
call site can forget it. ``backend/query/probe_history.py`` turns the raw rows
into the 24h bucketed strip, the "failing since" timestamp, and the
consecutive-failure count — all pure, no I/O.

``workspace_id`` gets the same FK-and-cascade treatment every other
workspace-scoped table in this schema has (``connections``, ``datasets``,
``dashboards``, ``pins``, ``audit_log_entries``), even though it isn't
strictly required for correctness here (the ``connection_id`` cascade alone
would delete these rows when the connection goes) — consistency with the rest
of the schema, and cheap insurance against an orphaned workspace_id if a
connection is ever repointed.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0036_connection_probes"
down_revision = "0035_job_incidents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connection_probes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "connection_id",
            UUID(as_uuid=True),
            sa.ForeignKey("connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("probed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("health_status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_connection_probes_connection_id_probed_at",
        "connection_probes",
        ["connection_id", sa.text("probed_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_connection_probes_connection_id_probed_at",
        table_name="connection_probes",
    )
    op.drop_table("connection_probes")
