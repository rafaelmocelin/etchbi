"""Drop the tables and columns only the pre-rebuild path wrote (RB-7, ADR 0024).

The analysis contract, evidence, grounding verdicts, Dashboard briefs, durable
construction runs, report proposals, Parameters, declared date presets and
history-compaction summaries are gone from the product. Nothing reads or writes
them any more, so the schema stops carrying them.

Dropped:

- tables ``dashboard_briefs``, ``build_runs``, ``build_items``, ``build_events``
  and ``report_proposals``;
- ``dashboards.active_brief_id`` and ``report_versions.brief_id`` /
  ``brief_version`` (the foreign keys to ``dashboard_briefs``);
- ``conversation_turns.analysis_contract`` / ``contract_validation``;
- ``pins`` and ``kept_answer_versions``: ``parameter_bindings``,
  ``declared_date_preset``, ``analysis_contract``, ``contract_validation`` and
  ``evidence_fingerprint``;
- ``conversations.summary`` / ``summary_through_turn_seq``.

Kept on purpose: ``dashboards.pending_sections`` (publication acknowledged gaps
still read and write it) and everything the Lasting preferences use.

``downgrade`` puts the columns and tables back as nullable columns with their
original types, and recreates the foreign keys and indexes. It does not restore
data.

Revision ID: 0060_drop_pre_rebuild_columns
Revises: 0059_report_period_slots
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0060_drop_pre_rebuild_columns"
down_revision = "0059_report_period_slots"
branch_labels = None
depends_on = None

_PIN_COLUMNS = (
    "parameter_bindings",
    "declared_date_preset",
    "analysis_contract",
    "contract_validation",
    "evidence_fingerprint",
)
_KEPT_VERSION_COLUMNS = _PIN_COLUMNS


def _pin_column(name: str) -> sa.Column:
    if name in {"declared_date_preset", "evidence_fingerprint"}:
        return sa.Column(name, sa.Text(), nullable=True)
    return sa.Column(name, JSONB, nullable=True)


def upgrade() -> None:
    # Foreign keys into dashboard_briefs go first, with their columns.
    op.drop_column("dashboards", "active_brief_id")
    op.drop_column("report_versions", "brief_version")
    op.drop_column("report_versions", "brief_id")

    # Children before parents.
    op.drop_table("build_events")
    op.drop_table("build_items")
    op.drop_table("build_runs")
    op.drop_table("report_proposals")
    op.drop_table("dashboard_briefs")

    op.drop_column("conversation_turns", "contract_validation")
    op.drop_column("conversation_turns", "analysis_contract")
    for name in _PIN_COLUMNS:
        op.drop_column("pins", name)
    for name in _KEPT_VERSION_COLUMNS:
        op.drop_column("kept_answer_versions", name)
    op.drop_column("conversations", "summary_through_turn_seq")
    op.drop_column("conversations", "summary")


def downgrade() -> None:
    op.add_column("conversations", sa.Column("summary", sa.Text(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("summary_through_turn_seq", sa.BigInteger(), nullable=True),
    )
    for name in _KEPT_VERSION_COLUMNS:
        op.add_column("kept_answer_versions", _pin_column(name))
    for name in _PIN_COLUMNS:
        op.add_column("pins", _pin_column(name))
    op.add_column(
        "conversation_turns", sa.Column("analysis_contract", JSONB, nullable=True)
    )
    op.add_column(
        "conversation_turns", sa.Column("contract_validation", JSONB, nullable=True)
    )

    op.create_table(
        "dashboard_briefs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dataset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dashboard_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("version >= 1", name="dashboard_briefs_version"),
        sa.UniqueConstraint("dashboard_id", "version"),
    )
    op.create_index(
        "ix_dashboard_briefs_workspace_id_dashboard_id",
        "dashboard_briefs",
        ["workspace_id", "dashboard_id"],
    )
    op.add_column(
        "report_versions",
        sa.Column(
            "brief_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboard_briefs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "report_versions", sa.Column("brief_version", sa.Integer(), nullable=True)
    )
    op.add_column(
        "dashboards",
        sa.Column(
            "active_brief_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboard_briefs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    op.create_table(
        "build_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column(
            "dataset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("report_revision", sa.Integer(), nullable=False),
        sa.Column("brief_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "requested_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("root_trace_id", sa.Text(), nullable=True),
        sa.Column(
            "cancellation_requested_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("report_revision >= 1", name="build_runs_report_revision"),
        sa.CheckConstraint("brief_version >= 1", name="build_runs_brief_version"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'cancelling', 'cancelled', "
            "'completed', 'failed')",
            name="build_runs_status",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "idempotency_key",
            name="uq_build_runs_workspace_id_idempotency_key",
        ),
    )
    op.create_table(
        "build_items",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("build_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dependency_ids",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "intent_json",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("contract_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("artifact_version_id", sa.Text(), nullable=True),
        sa.Column("result_fingerprint", sa.Text(), nullable=True),
        sa.Column("failure_json", JSONB, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', "
            "'cancelled', 'superseded', 'held')",
            name="build_items_status",
        ),
    )
    op.create_table(
        "build_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("build_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            UUID(as_uuid=True),
            sa.ForeignKey("build_items.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("public_type", sa.Text(), nullable=False),
        sa.Column(
            "payload_json",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("compacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "run_id", "sequence", name="uq_build_events_run_id_sequence"
        ),
    )
    op.create_index(
        "ix_build_runs_workspace_id_report_id",
        "build_runs",
        ["workspace_id", "report_id"],
    )
    op.create_index(
        "uq_build_runs_active_report_revision",
        "build_runs",
        ["report_id", "report_revision"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'cancelling')"),
    )
    op.create_index("ix_build_items_run_id_status", "build_items", ["run_id", "status"])
    op.create_index(
        "uq_build_items_run_id_contract_id",
        "build_items",
        ["run_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text(
            "contract_id IS NOT NULL AND status IN "
            "('queued', 'running', 'completed', 'held')"
        ),
    )
    op.create_index(
        "ix_build_events_run_id_sequence", "build_events", ["run_id", "sequence"]
    )

    op.create_table(
        "report_proposals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("pacing_action", sa.Text(), nullable=False),
        sa.Column("restatement", sa.Text(), nullable=False),
        sa.Column("scope_json", JSONB, nullable=False),
        sa.Column(
            "revision", sa.Integer(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("supersedes_id", UUID(as_uuid=True), nullable=True),
        sa.Column("run_id", UUID(as_uuid=True), nullable=True),
        sa.Column("authorizing_turn_id", UUID(as_uuid=True), nullable=True),
        sa.Column("acceptance_source", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "status IN ('waiting', 'confirmed', 'discarded')",
            name="report_proposals_status",
        ),
        sa.CheckConstraint(
            "acceptance_source IS NULL OR acceptance_source IN "
            "('explicit_request', 'user_agreement')",
            name="report_proposals_acceptance_source",
        ),
    )
    op.create_index(
        "uq_report_proposals_waiting_conversation",
        "report_proposals",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'waiting'"),
    )
