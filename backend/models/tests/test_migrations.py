from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest
from alembic import command, util
from alembic.config import Config

from backend.models import PHASE_ZERO_INDEXES, PHASE_ZERO_TABLES, metadata


def make_alembic_config(*, output_buffer: StringIO | None = None) -> Config:
    backend_dir = Path(__file__).resolve().parents[2]
    return Config(
        file_=str(backend_dir / "alembic.ini"),
        output_buffer=output_buffer,
    )


def test_initial_migration_renders_phase_zero_schema() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE workspaces" in sql
    assert "CREATE TABLE jobs" in sql


def test_install_accepts_blank_bootstrap_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    output = StringIO()
    command.upgrade(make_alembic_config(output_buffer=output), "head", sql=True)
    sql = output.getvalue()
    assert "11111111-1111-1111-1111-111111111111" in sql
    assert "22222222-2222-2222-2222-222222222222" in sql


def test_head_migration_renders_phase_one_bootstrap_seed_sql() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "INSERT INTO workspaces" in sql
    assert "INSERT INTO users" in sql
    assert "INSERT INTO workspace_members" in sql
    assert sql.count("ON CONFLICT DO NOTHING") >= 3


def test_head_migration_renders_bootstrap_password_upgrade_sql() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "UPDATE users" in sql
    assert "admin@etchbi.local" in sql
    assert "pbkdf2_sha256$600000$0fc445e3d3d7738e9cf3f0da94b26840$" in sql


def test_head_migration_renders_connections_table_with_encrypted_fields() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE connections" in sql
    assert "password_ciphertext" in sql
    assert "password_nonce" in sql
    assert "password_key_version" in sql
    assert (
        "ALTER TABLE connections ADD COLUMN engine VARCHAR(32) "
        "DEFAULT 'postgresql' NOT NULL" in sql
    )
    assert (
        "ALTER TABLE connections ADD COLUMN tls BOOLEAN DEFAULT false NOT NULL" in sql
    )


def test_head_migration_renders_datasets_table() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE datasets" in sql
    assert "CREATE TABLE file_sources" in sql
    assert "fk_file_sources_dataset" in sql
    assert "connection_id" in sql
    assert "schema_name" in sql
    assert "table_name" in sql
    assert "configurator_state" in sql


def test_head_migration_renders_conversation_tables() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE conversations" in sql
    assert "CREATE TABLE conversation_turns" in sql
    assert "sql_runs" in sql
    assert "thinking_trace" in sql


def test_head_migration_renders_turn_follow_ups_column() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert (
        "ALTER TABLE conversation_turns ADD COLUMN"
        " follow_ups JSONB DEFAULT '[]'::jsonb NOT NULL"
    ) in sql


def test_head_migration_renders_seeded_turn_columns_and_dashboard_audit() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "ALTER TABLE conversation_turns ADD COLUMN seeded_from_pin_id UUID" in sql
    assert "ALTER TABLE conversation_turns ADD COLUMN seeded_mode TEXT" in sql
    assert "CREATE TABLE dashboard_audit" in sql
    assert "CREATE INDEX ix_dashboard_audit_workspace_id_dashboard_id" in sql
    assert "CREATE INDEX ix_conversation_turns_seeded_from_pin_id" in sql
    assert "WHERE seeded_from_pin_id IS NOT NULL" in sql
    assert "CONSTRAINT ck_dashboard_audit_dashboard_audit_event CHECK" in sql
    assert "tile_failed" in sql
    assert "dashboard.visibility_changed" in sql
    assert "dashboard_quality_reviewed" in sql


def test_head_migration_renders_feedback_table_and_summary_columns() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE feedback" in sql
    assert "workspace_id UUID NOT NULL" in sql
    assert "conversation_id UUID NOT NULL" in sql
    assert "turn_id UUID NOT NULL" in sql
    assert "rating SMALLINT NOT NULL" in sql
    assert "reason_code TEXT" in sql
    assert "comment TEXT" in sql
    assert "submitted_by UUID NOT NULL" in sql
    assert "submitted_at TIMESTAMP WITH TIME ZONE" in sql
    assert "CONSTRAINT ck_feedback_feedback_rating CHECK (rating IN (-1, 1))" in sql
    assert "CONSTRAINT ck_feedback_feedback_reason_code CHECK" in sql
    assert "'wrong_number', 'wrong_interpretation', 'bad_visual', 'other'" in sql
    assert "CONSTRAINT uq_feedback_turn_id_submitted_by UNIQUE" in sql
    assert (
        "CONSTRAINT fk_feedback_conversation_id_conversations"
        " FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        " ON DELETE CASCADE"
    ) in sql
    assert (
        "CONSTRAINT fk_feedback_turn_id_conversation_turns"
        " FOREIGN KEY(turn_id) REFERENCES conversation_turns (id)"
        " ON DELETE CASCADE"
    ) in sql
    assert (
        "CONSTRAINT fk_feedback_submitted_by_users"
        " FOREIGN KEY(submitted_by) REFERENCES users (id)"
    ) in sql
    assert (
        "CONSTRAINT fk_feedback_workspace_id_workspaces"
        " FOREIGN KEY(workspace_id) REFERENCES workspaces (id)"
    ) in sql
    assert "CREATE INDEX ix_feedback_workspace_id ON feedback (workspace_id)" in sql
    assert "summary TEXT" in sql
    assert "summary_through_turn_seq BIGINT" in sql


def test_head_migration_renders_set_null_for_conversation_trace_fks() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert (
        "ALTER TABLE query_executions ADD CONSTRAINT"
        " fk_query_executions_conversation_id_conversations"
        " FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        " ON DELETE SET NULL"
    ) in sql
    assert (
        "ALTER TABLE llm_calls ADD CONSTRAINT"
        " fk_llm_calls_conversation_id_conversations"
        " FOREIGN KEY(conversation_id) REFERENCES conversations (id)"
        " ON DELETE SET NULL"
    ) in sql


def test_head_migration_renders_workspace_invitation_lifecycle_columns() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert (
        "ALTER TABLE invitations ADD COLUMN created_at TIMESTAMP WITH TIME ZONE" in sql
    )
    assert "ALTER TABLE invitations ADD COLUMN invited_by UUID" in sql
    assert (
        "ALTER TABLE invitations ADD COLUMN revoked_at TIMESTAMP WITH TIME ZONE" in sql
    )
    assert "CREATE UNIQUE INDEX uq_invitations_workspace_email_pending" in sql
    assert "lower(email)" in sql
    assert "accepted_at IS NULL AND revoked_at IS NULL" in sql


def test_head_migration_renders_dataset_member_grants_table_and_backfill() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE dataset_members" in sql
    assert "dataset_id UUID NOT NULL" in sql
    assert "user_id UUID NOT NULL" in sql
    assert "workspace_id UUID NOT NULL" in sql
    assert "can_view BOOLEAN DEFAULT true NOT NULL" in sql
    assert "can_chat BOOLEAN DEFAULT false NOT NULL" in sql
    assert "granted_by UUID" in sql
    assert (
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL" in sql
    )
    assert (
        "CONSTRAINT ck_dataset_members_dataset_member_chat_requires_view CHECK"
        " (can_chat = false OR can_view = true)"
    ) in sql
    assert "CREATE INDEX ix_dataset_members_workspace_id_user_id" in sql
    assert "INSERT INTO dataset_members" in sql
    assert "FROM datasets" in sql
    assert "JOIN workspace_members" in sql
    assert "workspace_members.role = 'member'" in sql
    assert "workspace_members.role <> 'admin'" in sql


def test_head_migration_renders_dashboard_visibility_column() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert (
        "ALTER TABLE dashboards ADD COLUMN visibility VARCHAR(32) DEFAULT"
        " 'dataset' NOT NULL"
    ) in sql
    assert (
        "CONSTRAINT ck_dashboards_dashboard_visibility CHECK "
        "(visibility IN ('private', 'dataset', 'workspace'))"
    ) in sql


def test_head_migration_renders_dashboard_members_table() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE dashboard_members" in sql
    assert "dashboard_id UUID NOT NULL" in sql
    assert "user_id UUID NOT NULL" in sql
    assert "workspace_id UUID NOT NULL" in sql
    assert "granted_by UUID" in sql
    assert "CREATE INDEX ix_dashboard_members_workspace_id_user_id" in sql
    assert "dashboard.viewer_granted" in sql
    assert "dashboard.viewer_revoked" in sql


def test_head_migration_renders_dashboard_share_links_table() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE dashboard_share_links" in sql
    assert "token_hash VARCHAR(255) NOT NULL" in sql
    assert "CREATE UNIQUE INDEX uq_dashboard_share_links_token_hash" in sql
    assert "CREATE INDEX ix_dashboard_share_links_live_lookup" in sql
    assert "revoked_at IS NULL" in sql
    assert "dashboard.share_link_created" in sql
    assert "dashboard.share_link_revoked" in sql


def test_head_migration_renders_ops_schema_role_and_admin_only_datasets() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert (
        "ALTER TABLE datasets ADD COLUMN admin_only BOOLEAN DEFAULT false NOT NULL"
        in sql
    )
    assert "CREATE SCHEMA IF NOT EXISTS etchbi_ops" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_agent_cache_hit AS" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_chat_turn_stats AS" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_configurator_completion AS" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_cost_daily AS" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_drift_events AS" in sql
    assert "CREATE OR REPLACE VIEW etchbi_ops.v_quality_by_dataset AS" in sql
    assert "workspace_tagging" in sql
    assert "cache_hit_ratio = cache_read_token_count" in sql
    assert "ttft_seconds proxies time-to-first-token" in sql
    assert "CREATE ROLE etchbi_ops_reader LOGIN PASSWORD" in sql
    assert "GRANT USAGE ON SCHEMA etchbi_ops TO etchbi_ops_reader" in sql
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA etchbi_ops TO etchbi_ops_reader" in sql


def test_metadata_defines_pending_invitation_uniqueness_index() -> None:
    invitations = metadata.tables["invitations"]

    assert "uq_invitations_workspace_email_pending" in {
        index.name for index in invitations.indexes
    }


def test_metadata_defines_feedback_workspace_index() -> None:
    feedback = metadata.tables["feedback"]

    assert "ix_feedback_workspace_id" in {index.name for index in feedback.indexes}


def test_alembic_environment_can_generate_future_revisions(
    tmp_path: Path,
) -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    template = backend_dir / "migrations" / "script.py.mako"
    destination = tmp_path / "revision.py"

    util.template_to_file(
        template,
        destination,
        "utf-8",
        up_revision="test_revision",
        down_revision="0001_initial",
        branch_labels=None,
        depends_on=None,
        create_date="2026-04-30",
        comma=util.format_as_comma,
        message="test revision",
        imports="",
        upgrades="pass",
        downgrades="pass",
    )

    rendered = destination.read_text()
    compile(rendered, str(destination), "exec")
    assert "revision = 'test_revision'" in rendered


def test_head_migration_renders_dashboards_table() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()

    assert "CREATE TABLE dashboards" in sql
    assert "ix_dashboards_workspace_id_dataset_id" in sql


def test_head_migration_renders_quality_context_and_dashboard_briefs() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "ALTER TABLE llm_calls ADD COLUMN turn_id UUID" in sql
    assert "context_manifest JSONB DEFAULT '{}'::jsonb NOT NULL" in sql
    assert "analysis_contract JSONB" in sql
    assert "structured_memory JSONB" in sql
    assert "evidence_fingerprint TEXT" in sql
    assert "CREATE TABLE dashboard_briefs" in sql
    assert "CONSTRAINT uq_dashboard_briefs_dashboard_id_version UNIQUE" in sql
    assert "ALTER TABLE dashboards ADD COLUMN active_brief_id UUID" in sql


def test_head_migration_renders_durable_configurator_sessions() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "CREATE TABLE configurator_sessions" in sql
    assert "CREATE TABLE configurator_session_events" in sql
    assert "resumable_state JSONB DEFAULT '{}'::jsonb NOT NULL" in sql
    assert "uq_configurator_sessions_open_dataset" in sql
    assert "uq_configurator_session_events_session_id_idempotency_key" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN configurator_session_id UUID" in sql
    assert "ix_llm_calls_configurator_session_id" in sql


def test_phase_zero_metadata_defines_expected_tables_and_composite_keys() -> None:
    assert tuple(table.name for table in PHASE_ZERO_TABLES) == (
        "workspaces",
        "users",
        "workspace_members",
        "invitations",
        "audit_log_entries",
        "llm_calls",
        "query_executions",
        "workspace_cost_daily",
        "jobs",
    )
    assert tuple(metadata.tables["workspace_members"].primary_key.columns.keys()) == (
        "workspace_id",
        "user_id",
    )
    assert tuple(
        metadata.tables["workspace_cost_daily"].primary_key.columns.keys()
    ) == ("workspace_id", "day", "cost_category")


def test_phase_zero_metadata_defines_required_indexes_and_foreign_keys() -> None:
    llm_calls = metadata.tables["llm_calls"]
    workspace_fk_columns = {
        tuple(foreign_key.parent.name for foreign_key in constraint.elements)
        for constraint in llm_calls.foreign_key_constraints
    }
    assert ("workspace_id",) in workspace_fk_columns

    index_names = {index.name for index in PHASE_ZERO_INDEXES}
    assert index_names == {
        "ix_audit_log_entries_workspace_id_created_at",
        "ix_llm_calls_workspace_id_created_at",
        "ix_query_executions_workspace_id_created_at",
        "ix_jobs_pending_ready",
        "uq_invitations_workspace_email_pending",
    }

    jobs_index = next(
        index for index in PHASE_ZERO_INDEXES if index.name == "ix_jobs_pending_ready"
    )
    assert tuple(column.name for column in jobs_index.columns) == ("run_after",)
    assert str(jobs_index.dialect_options["postgresql"]["where"]) == "state = 'pending'"

    invitations_index = next(
        index
        for index in PHASE_ZERO_INDEXES
        if index.name == "uq_invitations_workspace_email_pending"
    )
    assert invitations_index.unique is True


def test_head_migration_renders_llm_call_runtime_metadata() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "ALTER TABLE llm_calls ADD COLUMN function_name TEXT" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN parent_span_id TEXT" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN provider_trace_uuid TEXT" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN resolved_model TEXT" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN cost_usd_reported" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN guard_findings JSONB" in sql
    assert "ALTER TABLE llm_calls ADD COLUMN output_hash TEXT" in sql


def test_head_migration_renders_typed_memory_tables() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "CREATE TABLE memory_entries" in sql
    assert "CREATE TABLE memory_cursors" in sql
    assert "CREATE TABLE memory_derivations" in sql
    assert "search_tsv" in sql
    assert "ix_memory_entries_search_tsv" in sql


def test_head_migration_renders_build_run_tables() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)

    command.upgrade(config, "head", sql=True)

    sql = output.getvalue()
    assert "CREATE TABLE build_runs" in sql
    assert "CREATE TABLE build_items" in sql
    assert "CREATE TABLE build_events" in sql
    assert "uq_build_runs_workspace_id_idempotency_key" in sql
    assert "uq_build_runs_active_report_revision" in sql
    assert "CREATE TABLE report_proposals" in sql
    assert "uq_report_proposals_waiting_conversation" in sql
    assert "uq_build_items_run_id_contract_id" in sql
    assert "'held'" in sql
    assert "('queued', 'running', 'completed', 'held')" in sql


def test_0066_offline_sql_checks_duplicates_before_creating_the_unique_index() -> None:
    output = StringIO()
    config = make_alembic_config(output_buffer=output)
    command.upgrade(config, "0065_group_pin_origin:head", sql=True)
    sql = output.getvalue()
    assert "DO $$ BEGIN" in sql
    assert "HAVING count(*) > 1" in sql
    assert "RAISE EXCEPTION 'Migration 0066: duplicate live Reports." in sql
    assert "array_agg" not in sql  # The online Python preflight must not execute here.
    assert sql.index("RAISE EXCEPTION") < sql.index(
        "CREATE UNIQUE INDEX uq_dashboards_live_authoring_conversation"
    )


def test_merged_migration_renders_missing_schema_from_either_parent() -> None:
    cases = (
        ("0066_chat_submission_report", "ALTER TABLE pins ADD COLUMN breakdown"),
        ("0064_pin_breakdown", "CREATE TABLE kept_answer_groups"),
    )
    for parent, missing_schema in cases:
        output = StringIO()
        command.upgrade(
            make_alembic_config(output_buffer=output), f"{parent}:head", sql=True
        )
        assert missing_schema in output.getvalue()
        assert "0067_merge_answer_breakdown" in output.getvalue()
