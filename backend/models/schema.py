from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

import sqlalchemy as sa
from sqlalchemy import Computed
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, column_property

if TYPE_CHECKING:
    from backend.query.connection_validator import ConnectionEngine


class WorkspaceTagging(enum.StrEnum):
    INTERNAL = "internal"
    EXTERNAL = "external"


class WorkspaceRole(enum.StrEnum):
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class DashboardVisibility(enum.StrEnum):
    PRIVATE = "private"
    DATASET = "dataset"
    WORKSPACE = "workspace"


class JobState(enum.StrEnum):
    PENDING = "pending"
    CLAIMED = "claimed"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PinOrigin(enum.StrEnum):
    HARVESTED = "harvested"
    GENERATED = "generated"
    MANUAL = "manual"
    KEPT_ANSWER_GROUP = "kept_answer_group"


metadata = sa.MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

WORKSPACE_TAGGING_VALUES = ", ".join(f"'{value.value}'" for value in WorkspaceTagging)
WORKSPACE_ROLE_VALUES = ", ".join(f"'{value.value}'" for value in WorkspaceRole)
DASHBOARD_VISIBILITY_VALUES = ", ".join(
    f"'{value.value}'" for value in DashboardVisibility
)
JOB_STATE_VALUES = ", ".join(f"'{value.value}'" for value in JobState)
PIN_ORIGIN_VALUES = ", ".join(f"'{value.value}'" for value in PinOrigin)
CONFIGURATOR_SESSION_STATUS_VALUES = "'active', 'waiting', 'error', 'finalized'"
CONFIGURATOR_EVENT_TYPE_VALUES = (
    "'question', 'answer', 'decision', 'unresolved', 'progress', "
    "'error', 'finalized', 'model_call'"
)


workspaces_table = sa.Table(
    "workspaces",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("name", sa.String(length=255), nullable=False),
    sa.Column("slug", sa.String(length=255), nullable=False),
    sa.Column("tagging", sa.String(length=32), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        f"tagging IN ({WORKSPACE_TAGGING_VALUES})",
        name="workspace_tagging",
    ),
)

users_table = sa.Table(
    "users",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("email", sa.String(length=320), nullable=False),
    sa.Column("display_name", sa.String(length=255), nullable=False),
    sa.Column("hashed_password", sa.String(length=255), nullable=False),
    sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
)

password_resets_table = sa.Table(
    "password_resets",
    metadata,
    sa.Column(
        "user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("digest", sa.LargeBinary(), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
)

ended_browser_sessions_table = sa.Table(
    "ended_browser_sessions",
    metadata,
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("session_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("discard_at", sa.DateTime(timezone=True), nullable=False, index=True),
)

# Recent password failures per sign-in identity, shared by every API process.
# Distinct HMAC domains for the sign-in email and the long authenticator
# budget for a user. Neither identifier is stored in plaintext.
sign_in_throttles_table = sa.Table(
    "sign_in_throttles",
    metadata,
    sa.Column("identity_key", sa.String(length=64), primary_key=True),
    sa.Column(
        "failed_at",
        sa.ARRAY(sa.DateTime(timezone=True)),
        nullable=False,
        server_default=sa.text("'{}'"),
    ),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
)

workspace_members_table = sa.Table(
    "workspace_members",
    metadata,
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("role", sa.String(length=32), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        f"role IN ({WORKSPACE_ROLE_VALUES})",
        name="workspace_role",
    ),
)

invitations_table = sa.Table(
    "invitations",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("email", sa.String(length=320), nullable=False),
    sa.Column("role", sa.String(length=32), nullable=False),
    sa.Column("token_hash", sa.String(length=255), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "invited_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id"),
        nullable=True,
    ),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        f"role IN ({WORKSPACE_ROLE_VALUES})",
        name="workspace_role",
    ),
)

audit_log_entries_table = sa.Table(
    "audit_log_entries",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "actor_user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("event_type", sa.String(length=255), nullable=False),
    sa.Column("target_type", sa.String(length=255), nullable=False),
    sa.Column("target_id", sa.String(length=255), nullable=False),
    sa.Column(
        "payload",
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
)

llm_calls_table = sa.Table(
    "llm_calls",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("turn_id", UUID(as_uuid=True), nullable=True),
    sa.Column("configurator_session_id", UUID(as_uuid=True), nullable=True),
    sa.Column("purpose", sa.String(length=255), nullable=False),
    sa.Column("model_id", sa.String(length=255), nullable=False),
    sa.Column("pricing_version", sa.String(length=255), nullable=False),
    sa.Column("system_prompt_hash", sa.String(length=255), nullable=False),
    sa.Column(
        "prompt_token_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "completion_token_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "cache_read_token_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "cache_write_token_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "cost_usd_estimated",
        sa.Numeric(18, 6),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "usage_unknown",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "cost_unknown",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column("cost_category", sa.String(length=255), nullable=False),
    sa.Column(
        "tool_calls",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column("output", sa.Text(), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("error_code", sa.String(length=255), nullable=True),
    sa.Column("skill_role", sa.String(length=255), nullable=True),
    sa.Column("skill_version", sa.String(length=255), nullable=True),
    sa.Column(
        "context_manifest",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("context_policy_version", sa.Text(), nullable=True),
    sa.Column("function_name", sa.Text(), nullable=True),
    sa.Column("parent_span_id", sa.Text(), nullable=True),
    sa.Column("provider_trace_uuid", sa.Text(), nullable=True),
    sa.Column("resolved_model", sa.Text(), nullable=True),
    sa.Column("cost_usd_reported", sa.Numeric(18, 6), nullable=True),
    sa.Column(
        "guard_findings",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column("output_hash", sa.Text(), nullable=True),
    sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
    sa.Column("first_byte_ms", sa.Integer(), nullable=True),
    sa.Column("first_reasoning_ms", sa.Integer(), nullable=True),
    sa.Column("first_content_ms", sa.Integer(), nullable=True),
    sa.Column("stream_end_ms", sa.Integer(), nullable=True),
    sa.Column("reasoning_token_count", sa.Integer(), nullable=True),
    sa.Column("transport_attempts", sa.Integer(), nullable=True),
    sa.Column(
        "tool_metadata",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name="fk_llm_calls_conversation_id_conversations",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["turn_id"],
        ["conversation_turns.id"],
        name="fk_llm_calls_turn_id_conversation_turns",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["configurator_session_id"],
        ["configurator_sessions.id"],
        name="fk_llm_calls_configurator_session_id_configurator_sessions",
        ondelete="SET NULL",
    ),
)

llm_calls_turn_idx = sa.Index("ix_llm_calls_turn_id", llm_calls_table.c.turn_id)
llm_calls_configurator_session_idx = sa.Index(
    "ix_llm_calls_configurator_session_id",
    llm_calls_table.c.configurator_session_id,
)

query_executions_table = sa.Table(
    "query_executions",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("dataset_id", UUID(as_uuid=True), nullable=True),
    sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("sql_text", sa.Text(), nullable=False),
    sa.Column("sql_purpose", sa.String(length=255), nullable=False),
    sa.Column("row_count", sa.Integer(), nullable=True),
    sa.Column("duration_ms", sa.Integer(), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("error_code", sa.String(length=255), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name="fk_query_executions_conversation_id_conversations",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["dataset_id"],
        ["datasets.id"],
        name="fk_query_executions_dataset_id_datasets",
        ondelete="SET NULL",
    ),
)

connections_table = sa.Table(
    "connections",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("name", sa.String(length=255), nullable=False),
    sa.Column("host", sa.String(length=255), nullable=False),
    sa.Column("port", sa.Integer(), nullable=False),
    sa.Column("database_name", sa.String(length=255), nullable=False),
    sa.Column("username", sa.String(length=255), nullable=False),
    sa.Column(
        "engine", sa.String(length=32), nullable=False, server_default="postgresql"
    ),
    sa.Column("tls", sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column("tls_mode", sa.String(32), nullable=False, server_default="disabled"),
    sa.Column("tls_ca_pem", sa.Text()),
    sa.Column("password_ciphertext", sa.LargeBinary(), nullable=False),
    sa.Column("password_nonce", sa.LargeBinary(), nullable=False),
    sa.Column("password_key_version", sa.String(length=255), nullable=False),
    sa.Column(
        "is_sample",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    # Cached probe verdict (backend/query/connection_health.py). health_status
    # defaults to 'untested' — the absence of a probe, not a failed one — and
    # is never written by the classifier itself, only by save_health().
    sa.Column(
        "health_status",
        sa.String(length=32),
        nullable=False,
        server_default=sa.text("'untested'"),
    ),
    sa.Column("health_latency_ms", sa.Integer(), nullable=True),
    sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("health_server_version", sa.String(length=255), nullable=True),
    sa.Column("health_error_code", sa.String(length=255), nullable=True),
    sa.Column("health_error_detail", sa.Text(), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
)

# One model provider per workspace (ADR 0027). Secrets live only in the vault
# blob (secret_*); storage/model_providers.py is the only reader.
model_providers_table = sa.Table(
    "model_providers",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    sa.Column("kind", sa.Text(), nullable=False),
    sa.Column("preset", sa.Text(), nullable=True),
    sa.Column("base_url", sa.Text(), nullable=True),
    sa.Column("region", sa.Text(), nullable=True),
    sa.Column("auth_mode", sa.Text(), nullable=False),
    sa.Column("model_id", sa.Text(), nullable=False),
    sa.Column("reasoning_effort", sa.Text(), nullable=True),
    sa.Column(
        "max_output_tokens",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("32768"),
    ),
    sa.Column(
        "strict_tools", sa.Boolean(), nullable=False, server_default=sa.text("true")
    ),
    sa.Column(
        "cache_points", sa.Boolean(), nullable=False, server_default=sa.text("true")
    ),
    sa.Column("extra_request_fields", JSONB, nullable=True),
    sa.Column("price_input_per_mtok", sa.Numeric(18, 6), nullable=True),
    sa.Column("price_cached_input_per_mtok", sa.Numeric(18, 6), nullable=True),
    sa.Column("price_output_per_mtok", sa.Numeric(18, 6), nullable=True),
    sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=True),
    sa.Column("secret_nonce", sa.LargeBinary(), nullable=True),
    sa.Column("secret_key_version", sa.Text(), nullable=True),
    sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    sa.Column("updated_by", UUID(as_uuid=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.CheckConstraint("kind IN ('openai_compatible', 'bedrock')", name="kind"),
    sa.CheckConstraint(
        "auth_mode IN ('api_key', 'aws_keys', 'aws_role', 'none')",
        name="auth_mode",
    ),
    sa.CheckConstraint(
        "reasoning_effort IS NULL OR reasoning_effort IN "
        "('none', 'low', 'medium', 'high', 'max', 'xhigh')",
        name="reasoning_effort",
    ),
    sa.CheckConstraint("max_output_tokens > 0", name="max_output_tokens"),
)

# One row per model check (MP-6a). The workspace is the one that asked; the check itself
# runs against the built-in model-check data (backend/evaluation/model_check).
model_checks_table = sa.Table(
    "model_checks",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    sa.Column("config_fingerprint", sa.Text(), nullable=False),
    sa.Column("model_id", sa.Text(), nullable=False),
    sa.Column("state", sa.Text(), nullable=False),
    sa.Column("result", JSONB, nullable=True),
    sa.Column("total_cost", sa.Numeric(18, 6), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.CheckConstraint(
        "state IN ('queued', 'running', 'passed', 'failed', 'error', 'cancelled')",
        name="state",
    ),
)

connection_probes_table = sa.Table(
    "connection_probes",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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

datasets_table = sa.Table(
    "datasets",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("schema_name", sa.Text(), nullable=False),
    sa.Column("table_name", sa.Text(), nullable=False),
    sa.Column("kind", sa.Text(), nullable=False),
    sa.Column(
        "admin_only",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "is_sample",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "profiling",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column(
        "semantic_layer",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("quality_score", sa.Integer(), nullable=True),
    sa.Column("starter_questions", JSONB, nullable=True),
    sa.Column(
        "schema_version",
        sa.Text(),
        nullable=False,
        server_default=sa.text("'v1'"),
    ),
    sa.Column(
        "configurator_state",
        sa.Text(),
        nullable=False,
        server_default=sa.text("'pending'"),
    ),
    sa.Column("drift_detected_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("drift_summary", JSONB, nullable=True),
    sa.Column("latest_data_date", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "latest_data_date_computed_at", sa.DateTime(timezone=True), nullable=True
    ),
    sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        "kind IN ('table', 'view')",
        name="dataset_kind",
    ),
    sa.UniqueConstraint("workspace_id", "id", name="uq_datasets_workspace_id_id"),
    sa.CheckConstraint(
        "configurator_state IN ('pending', 'profiling', 'clarifying', 'ready')",
        name="dataset_configurator_state",
    ),
    sa.UniqueConstraint(
        "workspace_id",
        "connection_id",
        "schema_name",
        "table_name",
    ),
)

# RESTRICT prevents a generic cascade from leaving the import and login orphaned.
file_sources_table = sa.Table(
    "file_sources",
    metadata,
    sa.Column("dataset_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
    sa.Column("source", JSONB, nullable=False),
    sa.ForeignKeyConstraint(
        ["workspace_id", "dataset_id"],
        ["datasets.workspace_id", "datasets.id"],
        ondelete="RESTRICT",
        name="fk_file_sources_dataset",
    ),
)

configurator_sessions_table = sa.Table(
    "configurator_sessions",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
    sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    sa.Column(
        "resumable_state",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("last_error", sa.Text(), nullable=True),
    sa.Column("resume_owner", UUID(as_uuid=True), nullable=True),
    sa.Column("resume_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        f"status IN ({CONFIGURATOR_SESSION_STATUS_VALUES})",
        name="configurator_session_status",
    ),
    sa.CheckConstraint("version >= 0", name="configurator_session_version"),
)

configurator_sessions_scope_idx = sa.Index(
    "ix_configurator_sessions_workspace_id_dataset_id",
    configurator_sessions_table.c.workspace_id,
    configurator_sessions_table.c.dataset_id,
)
configurator_sessions_one_open_idx = sa.Index(
    "uq_configurator_sessions_open_dataset",
    configurator_sessions_table.c.workspace_id,
    configurator_sessions_table.c.dataset_id,
    unique=True,
    postgresql_where=configurator_sessions_table.c.status != "finalized",
)

configurator_session_events_table = sa.Table(
    "configurator_session_events",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "session_id",
        UUID(as_uuid=True),
        sa.ForeignKey("configurator_sessions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("seq", sa.Integer(), nullable=False),
    sa.Column("event_type", sa.Text(), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("idempotency_key", sa.Text(), nullable=True),
    sa.Column(
        "created_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint("seq >= 1", name="configurator_session_event_seq"),
    sa.CheckConstraint(
        f"event_type IN ({CONFIGURATOR_EVENT_TYPE_VALUES})",
        name="configurator_session_event_type",
    ),
    sa.UniqueConstraint("session_id", "seq"),
    sa.UniqueConstraint("session_id", "idempotency_key"),
)

configurator_session_events_session_seq_idx = sa.Index(
    "ix_configurator_session_events_session_id_seq",
    configurator_session_events_table.c.session_id,
    configurator_session_events_table.c.seq,
)

dataset_members_table = sa.Table(
    "dataset_members",
    metadata,
    sa.Column(
        "dataset_id",
        UUID(as_uuid=True),
        sa.ForeignKey("datasets.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "can_view",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("true"),
    ),
    sa.Column(
        "can_chat",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column(
        "granted_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        "can_chat = false OR can_view = true",
        name="dataset_member_chat_requires_view",
    ),
    sa.ForeignKeyConstraint(
        ["workspace_id", "user_id"],
        ["workspace_members.workspace_id", "workspace_members.user_id"],
        name="fk_dataset_members_membership",
        ondelete="CASCADE",
    ),
)

dataset_members_workspace_user_idx = sa.Index(
    "ix_dataset_members_workspace_id_user_id",
    dataset_members_table.c.workspace_id,
    dataset_members_table.c.user_id,
)

conversations_table = sa.Table(
    "conversations",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("title", sa.Text(), nullable=True),
    sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
)

conversation_turns_table = sa.Table(
    "conversation_turns",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "conversation_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("sequence", sa.Integer(), nullable=False),
    sa.Column("role", sa.Text(), nullable=False),
    sa.Column("content", sa.Text(), nullable=True),
    sa.Column(
        "sql_runs",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column("widget_spec", JSONB, nullable=True),
    sa.Column("visuals", JSONB, nullable=True),
    sa.Column(
        "operation_ids",
        sa.ARRAY(UUID(as_uuid=True)),
        nullable=False,
        server_default=sa.text("'{}'::uuid[]"),
    ),
    sa.Column("semantic_layer_version", sa.Text(), nullable=True),
    sa.Column("context_policy_version", sa.Text(), nullable=True),
    sa.Column(
        "seeded_from_pin_id",
        UUID(as_uuid=True),
        sa.ForeignKey("pins.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("seeded_mode", sa.Text(), nullable=True),
    sa.Column(
        "thinking_trace",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column(
        "follow_ups",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column("state", sa.Text(), nullable=False),
    # Which surface produced this turn. NULL means the conversation's own
    # surface (chat, or the authoring panel itself). 'tile_build' marks an
    # Insight turn the dashboard build ran for one tile: it lives in the
    # dashboard's authoring conversation so the tile has a durable trace to
    # link to, but it is not part of the authoring dialogue and never renders
    # as a panel message or feeds the planner its own prior turns.
    sa.Column("origin", sa.Text(), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        "role IN ('user', 'assistant')",
        name="conversation_turn_role",
    ),
    sa.CheckConstraint(
        "origin IS NULL OR origin IN ('tile_build')",
        name="conversation_turn_origin",
    ),
    sa.CheckConstraint(
        "state IN ('streaming', 'complete', 'incomplete')",
        name="conversation_turn_state",
    ),
    sa.CheckConstraint(
        "seeded_mode IS NULL OR seeded_mode IN ('open', 'regenerate')",
        name="conversation_turn_seeded_mode",
    ),
    sa.UniqueConstraint("conversation_id", "sequence"),
)

conversation_turns_seeded_from_pin_idx = sa.Index(
    "ix_conversation_turns_seeded_from_pin_id",
    conversation_turns_table.c.seeded_from_pin_id,
    postgresql_where=conversation_turns_table.c.seeded_from_pin_id.is_not(None),
)

conversation_turns_origin_idx = sa.Index(
    "ix_conversation_turns_origin",
    conversation_turns_table.c.conversation_id,
    conversation_turns_table.c.origin,
    postgresql_where=conversation_turns_table.c.origin.is_not(None),
)

# A client submission identity is separate from a turn identity: one submission
# owns its user and assistant turns and remains stable across HTTP retries.
message_submissions_table = sa.Table(
    "message_submissions",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("request_id", UUID(as_uuid=True), nullable=False),
    sa.Column("body_hash", sa.String(length=64), nullable=False),
    sa.Column(
        "user_turn_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversation_turns.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "assistant_turn_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversation_turns.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.UniqueConstraint(
        "workspace_id", "conversation_id", "request_id",
        name="uq_message_submissions_request",
    ),
)

memory_entries_table = sa.Table(
    "memory_entries",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("logical_id", sa.Text(), nullable=False),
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
        "conversation_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column(
        "report_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column(
        "actor_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("scope_kind", sa.Text(), nullable=False),
    sa.Column("category", sa.Text(), nullable=False),
    sa.Column("key", sa.Text(), nullable=False),
    sa.Column(
        "content_json",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("source_kind", sa.Text(), nullable=False),
    sa.Column("trust_level", sa.Text(), nullable=False),
    sa.Column("source_turn_id", UUID(as_uuid=True), nullable=True),
    sa.Column("source_turn_sequence", sa.BigInteger(), nullable=True),
    sa.Column("semantic_layer_version", sa.Text(), nullable=True),
    sa.Column("artifact_kind", sa.Text(), nullable=True),
    sa.Column("artifact_id", sa.Text(), nullable=True),
    sa.Column("result_fingerprint", sa.Text(), nullable=True),
    sa.Column("artifact_label", sa.Text(), nullable=True),
    sa.Column("supersedes_logical_id", sa.Text(), nullable=True),
    sa.Column("superseded_by_logical_id", sa.Text(), nullable=True),
    sa.Column(
        "valid_from",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "search_tsv",
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(key, '') || ' ' "
            "|| coalesce(content_json::text, ''))",
            persisted=True,
        ),
    ),
    sa.UniqueConstraint("workspace_id", "logical_id"),
)

memory_cursors_table = sa.Table(
    "memory_cursors",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("scope_kind", sa.Text(), nullable=False),
    sa.Column("scope_key", sa.Text(), nullable=False),
    sa.Column(
        "conversation_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column(
        "report_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=True,
    ),
    sa.Column("actor_id", UUID(as_uuid=True), nullable=True),
    sa.Column(
        "last_processed_turn_sequence",
        sa.BigInteger(),
        nullable=False,
        server_default=sa.text("-1"),
    ),
    sa.Column(
        "optimistic_version",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.UniqueConstraint("workspace_id", "dataset_id", "scope_key"),
)

memory_derivations_table = sa.Table(
    "memory_derivations",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("source_kind", sa.Text(), nullable=False),
    sa.Column("source_id", sa.Text(), nullable=False),
    sa.Column("derived_kind", sa.Text(), nullable=False),
    sa.Column("derived_id", sa.Text(), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
    sa.UniqueConstraint(
        "workspace_id",
        "source_kind",
        "source_id",
        "derived_kind",
        "derived_id",
    ),
)

pins_table = sa.Table(
    "pins",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("turn_id", UUID(as_uuid=True), nullable=True),
    # Which of the turn's visuals this Pin keeps (migration 0062). NULL is a Pin
    # made before visuals existed, read as the answer visual.
    sa.Column("visual_id", sa.String(length=64), nullable=True),
    sa.Column(
        "origin",
        sa.String(length=32),
        nullable=False,
        server_default=sa.text("'manual'"),
    ),
    sa.Column("title", sa.Text(), nullable=False),
    sa.Column("original_question", sa.Text(), nullable=False),
    sa.Column("sql", sa.Text(), nullable=False),
    sa.Column(
        "widget_spec",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("prose", sa.Text(), nullable=True),
    sa.Column("semantic_layer_version", sa.Text(), nullable=True),
    sa.Column("context_policy_version", sa.Text(), nullable=True),
    sa.Column("widget_catalog_version", sa.Text(), nullable=False),
    sa.Column("skill_version", sa.Text(), nullable=False),
    sa.Column("time_reference_mode", sa.Text(), nullable=False),
    # The Pin's recipe: the named SQL it re-runs. NULL means one statement,
    # `sql` — which is every Pin created before migration 0037 and still the
    # common case. A comparison pill adds a second, because the delta was
    # computed from a second query and cannot be recovered from the first.
    sa.Column("statements", JSONB, nullable=True),
    # Vestigial as of migration 0039: this held a derived recipe for reading a
    # widget back out of its rows, which the widget spec now declares itself.
    # Nothing reads it. Left in place rather than dropped in the same release
    # that stopped writing it.
    sa.Column("projection", JSONB, nullable=True),
    # Why the pinned answer's comparison pill is not on the Pin: set when no
    # saved query could recompute the delta, so the number was kept alone.
    sa.Column("comparison_unavailable_reason", sa.Text(), nullable=True),
    # A report view's default period (ADR 0024, migration 0059): the PeriodSpec
    # the model asked for, filled into the view's `{{period_*}}` slots. NULL for
    # a Kept Answer outside a report.
    sa.Column("period_default", JSONB, nullable=True),
    # What the view's Reading was written for: `{written_at, period_start,
    # period_end, previous_start, previous_end, filters}`. NULL outside a report.
    sa.Column("reading_label", JSONB, nullable=True),
    # The columns a reader can group a report view by (migration 0064):
    # `{options: [{column, label?}], default}`, filled into `{{breakdown}}`.
    sa.Column("breakdown", JSONB, nullable=True),
    sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_refresh_started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_result_rows", JSONB, nullable=True),
    sa.Column("last_refresh_error", sa.Text(), nullable=True),
    sa.Column(
        "consecutive_failures",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "refresh_paused",
        sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    ),
    sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("created_by", UUID(as_uuid=True), nullable=True),
    # Kept Answer versioning (P8). `current_version_id` is the recipe in force;
    # a Pin reachable without one is a bug (create_pin writes both in the same
    # transaction). `last_result_version_id` names which version's meaning
    # produced the cached `last_result_rows` — refresh and revise both keep it
    # in lockstep with the row it describes. Both point at
    # `kept_answer_versions`, defined below this table, so the FK is declared
    # with `use_alter=True`: the two tables reference each other and one side
    # of the cycle has to be deferred for metadata operations (e.g.
    # `storage/metadata_backup.py`'s `sorted_tables`) to order it at all.
    sa.Column("current_version_id", UUID(as_uuid=True), nullable=True),
    sa.Column("last_result_version_id", UUID(as_uuid=True), nullable=True),
    sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "verification_status",
        sa.Text(),
        nullable=False,
        server_default=sa.text("'none'"),
    ),
    sa.Column("verified_version_id", UUID(as_uuid=True), nullable=True),
    sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("verified_by", UUID(as_uuid=True), nullable=True),
    sa.Column("verified_semantic_layer_version", sa.Text(), nullable=True),
    sa.Column(
        "accepted_paraphrases",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name="fk_pins_conversation_id_conversations",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["created_by"],
        ["users.id"],
        name="fk_pins_created_by_users",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["verified_by"],
        ["users.id"],
        name="fk_pins_verified_by_users",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["current_version_id"],
        ["kept_answer_versions.id"],
        name="fk_pins_current_version_id_kept_answer_versions",
        ondelete="SET NULL",
        use_alter=True,
    ),
    sa.ForeignKeyConstraint(
        ["last_result_version_id"],
        ["kept_answer_versions.id"],
        name="fk_pins_last_result_version_id_kept_answer_versions",
        ondelete="SET NULL",
        use_alter=True,
    ),
    sa.ForeignKeyConstraint(
        ["verified_version_id"],
        ["kept_answer_versions.id"],
        name="fk_pins_verified_version_id_kept_answer_versions",
        ondelete="SET NULL",
        use_alter=True,
    ),
    sa.CheckConstraint(
        f"origin IN ({PIN_ORIGIN_VALUES})",
        name="pin_origin",
    ),
    sa.CheckConstraint(
        "verification_status IN ('none', 'verified', 'needs_reverification')",
        name="pin_verification_status",
    ),
    sa.UniqueConstraint(
        "workspace_id", "id", "dataset_id", name="uq_pins_workspace_id_id_dataset_id"
    ),
)

pins_workspace_dataset_idx = sa.Index(
    "ix_pins_workspace_id_dataset_id",
    pins_table.c.workspace_id,
    pins_table.c.dataset_id,
)

# A Kept Answer's recipe history (P8). Immutable: a row is written once by
# `create_pin` (version 1) or `revise_pin_recipe` (version N+1) and never
# updated after — refresh rewrites the *cache* on `pins`, never a version row.
# The fingerprint that names a version's meaning is derived at read time by
# `backend.kept_answers.recipe`, never stored, so it can't disagree with the
# recipe fields it names.
kept_answer_versions_table = sa.Table(
    "kept_answer_versions",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "pin_id",
        UUID(as_uuid=True),
        sa.ForeignKey("pins.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("sql", sa.Text(), nullable=False),
    sa.Column("statements", JSONB, nullable=True),
    sa.Column("widget_spec", JSONB, nullable=False),
    sa.Column("semantic_layer_version", sa.Text(), nullable=True),
    sa.Column("widget_catalog_version", sa.Text(), nullable=False),
    sa.Column("skill_version", sa.Text(), nullable=False),
    sa.Column("time_reference_mode", sa.Text(), nullable=False),
    # 'created' | 'regenerated' | 'edited'. Free text like
    # dashboard_operations.op_type: a new reason is a code-level versioning
    # event, not a migration.
    sa.Column("change_reason", sa.Text(), nullable=True),
    sa.Column(
        "changed_fields",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "created_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.UniqueConstraint(
        "pin_id", "version", name="uq_kept_answer_versions_pin_version"
    ),
    sa.UniqueConstraint(
        "workspace_id",
        "pin_id",
        "id",
        name="uq_kept_answer_versions_workspace_pin_id",
    ),
)

kept_answer_versions_workspace_pin_idx = sa.Index(
    "ix_kept_answer_versions_workspace_id_pin_id",
    kept_answer_versions_table.c.workspace_id,
    kept_answer_versions_table.c.pin_id,
)

# A complete Kept Answer preserves the source Answer and references the exact
# immutable recipe version used by each independently refreshable visual.
kept_answer_groups_table = sa.Table(
    "kept_answer_groups",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
    sa.Column("dataset_id", UUID(as_uuid=True), nullable=False),
    sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("turn_id", UUID(as_uuid=True), nullable=True),
    sa.Column("title", sa.Text(), nullable=False),
    sa.Column("original_question", sa.Text(), nullable=False),
    sa.Column("original_markdown", sa.Text(), nullable=False),
    sa.Column(
        "source_provenance",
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
    sa.Column("created_by", UUID(as_uuid=True), nullable=True),
    sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(
        ["workspace_id", "dataset_id"],
        ["datasets.workspace_id", "datasets.id"],
        name="fk_kept_answer_groups_workspace_dataset",
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name="fk_kept_answer_groups_conversation",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["turn_id"],
        ["conversation_turns.id"],
        name="fk_kept_answer_groups_turn",
        ondelete="SET NULL",
    ),
    sa.ForeignKeyConstraint(
        ["created_by"],
        ["users.id"],
        name="fk_kept_answer_groups_created_by",
        ondelete="SET NULL",
    ),
    sa.UniqueConstraint(
        "workspace_id",
        "id",
        "dataset_id",
        name="uq_kept_answer_groups_workspace_id_id_dataset_id",
    ),
)

kept_answer_groups_live_turn_idx = sa.Index(
    "uq_kept_answer_groups_live_turn",
    kept_answer_groups_table.c.workspace_id,
    kept_answer_groups_table.c.turn_id,
    unique=True,
    postgresql_where=sa.and_(
        kept_answer_groups_table.c.turn_id.is_not(None),
        kept_answer_groups_table.c.archived_at.is_(None),
        kept_answer_groups_table.c.soft_deleted_at.is_(None),
    ),
)

kept_answer_group_items_table = sa.Table(
    "kept_answer_group_items",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
    sa.Column("group_id", UUID(as_uuid=True), nullable=False),
    sa.Column("dataset_id", UUID(as_uuid=True), nullable=False),
    sa.Column("visual_id", sa.String(length=64), nullable=False),
    sa.Column("ordinal", sa.Integer(), nullable=False),
    sa.Column("pin_id", UUID(as_uuid=True), nullable=False),
    sa.Column("saved_pin_version_id", UUID(as_uuid=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["workspace_id", "group_id", "dataset_id"],
        [
            "kept_answer_groups.workspace_id",
            "kept_answer_groups.id",
            "kept_answer_groups.dataset_id",
        ],
        name="fk_kept_answer_group_items_group",
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ["workspace_id", "pin_id", "dataset_id"],
        ["pins.workspace_id", "pins.id", "pins.dataset_id"],
        name="fk_kept_answer_group_items_pin",
        ondelete="NO ACTION",
        deferrable=True,
        initially="DEFERRED",
    ),
    sa.ForeignKeyConstraint(
        ["workspace_id", "pin_id", "saved_pin_version_id"],
        [
            "kept_answer_versions.workspace_id",
            "kept_answer_versions.pin_id",
            "kept_answer_versions.id",
        ],
        name="fk_kept_answer_group_items_version",
        ondelete="NO ACTION",
        deferrable=True,
        initially="DEFERRED",
    ),
    sa.UniqueConstraint(
        "group_id", "ordinal", name="uq_kept_answer_group_items_group_ordinal"
    ),
    sa.UniqueConstraint(
        "group_id", "visual_id", name="uq_kept_answer_group_items_group_visual"
    ),
    sa.CheckConstraint("ordinal >= 0", name="kept_answer_group_item_ordinal"),
)

kept_answer_group_items_group_idx = sa.Index(
    "ix_kept_answer_group_items_workspace_group_ordinal",
    kept_answer_group_items_table.c.workspace_id,
    kept_answer_group_items_table.c.group_id,
    kept_answer_group_items_table.c.ordinal,
)

dashboards_table = sa.Table(
    "dashboards",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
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
    sa.Column("title", sa.Text(), nullable=False),
    sa.Column(
        "visibility",
        sa.String(length=32),
        nullable=False,
        server_default=sa.text("'dataset'"),
    ),
    sa.Column(
        "layout",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    # Declared control bar (filters + cascade; parameters in slice 5).
    # NULL = no controls declared. Version-stamped blob validated by
    # backend/storage/dashboard_controls.py.
    sa.Column("controls", JSONB, nullable=True),
    # Persisted conversational-authoring thread (reuses conversation_turns).
    # NULL = never authored conversationally. See ADR 0006.
    sa.Column(
        "authoring_conversation_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "version",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("1"),
    ),
    sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("created_by", UUID(as_uuid=True), nullable=True),
    sa.ForeignKeyConstraint(
        ["created_by"],
        ["users.id"],
        name="fk_dashboards_created_by_users",
        ondelete="SET NULL",
    ),
    sa.CheckConstraint(
        f"visibility IN ({DASHBOARD_VISIBILITY_VALUES})",
        name="dashboard_visibility",
    ),
    # Failed tile specs (ProposedTile dicts) covering a requested_section that
    # did not build successfully.  Cleared when a retry succeeds for that
    # section. Default [] (no pending work). See slice 20.
    sa.Column(
        "pending_sections",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    # The immutable publication viewers read. Draft columns above continue to
    # autosave independently after publication.
    sa.Column(
        "published_version_id",
        UUID(as_uuid=True),
        sa.ForeignKey("report_versions.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "freshness_policy_seconds",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("86400"),
    ),
    sa.Column(
        "refresh_schedule",
        sa.String(length=16),
        nullable=False,
        server_default=sa.text("'off'"),
    ),
    sa.CheckConstraint(
        "freshness_policy_seconds >= 300",
        name="dashboards_freshness_policy_seconds",
    ),
    sa.CheckConstraint(
        "refresh_schedule IN ('off', 'daily')",
        name="dashboards_refresh_schedule",
    ),
    # The title an editor last explicitly accepted (REP-012 / UX 8.1) — set
    # ONLY by the direct editor PATCH/update-dashboard endpoint, never by
    # Keep, apply/reuse, the authoring agent, a conversation retitle op, or
    # undo. NULL = never accepted. Publishing requires `accepted_title` to
    # equal the current (stripped) `title`; any other title writer changing
    # `title` without touching this column automatically invalidates
    # acceptance. See `backend.storage.report_versions`.
    sa.Column("accepted_title", sa.Text(), nullable=True),
)

dashboards_workspace_dataset_idx = sa.Index(
    "ix_dashboards_workspace_id_dataset_id",
    dashboards_table.c.workspace_id,
    dashboards_table.c.dataset_id,
)

dashboards_live_authoring_conversation_idx = sa.Index(
    "uq_dashboards_live_authoring_conversation",
    dashboards_table.c.workspace_id,
    dashboards_table.c.authoring_conversation_id,
    unique=True,
    postgresql_where=sa.and_(
        dashboards_table.c.authoring_conversation_id.is_not(None),
        dashboards_table.c.soft_deleted_at.is_(None),
        dashboards_table.c.archived_at.is_(None),
    ),
)

report_versions_table = sa.Table(
    "report_versions",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "dashboard_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("source_dashboard_version", sa.Integer(), nullable=False),
    sa.Column("title", sa.Text(), nullable=False),
    sa.Column("layout", JSONB, nullable=False),
    sa.Column("controls", JSONB, nullable=True),
    # Display/provenance fields are copied here so later draft Pin edits cannot
    # leak into a published view. Analytical meaning remains referenced by the
    # immutable kept_answer_version_id in each item.
    sa.Column(
        "tile_snapshots",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column(
        "acknowledged_gaps",
        JSONB,
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_refresh_error", sa.Text(), nullable=True),
    sa.Column("refresh_started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column(
        "published_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "published_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.CheckConstraint("version >= 1", name="report_versions_version"),
    sa.CheckConstraint(
        "source_dashboard_version >= 1",
        name="report_versions_source_dashboard_version",
    ),
    sa.UniqueConstraint("dashboard_id", "version"),
)

report_versions_scope_idx = sa.Index(
    "ix_report_versions_workspace_id_dashboard_id",
    report_versions_table.c.workspace_id,
    report_versions_table.c.dashboard_id,
)

report_version_results_table = sa.Table(
    "report_version_results",
    metadata,
    sa.Column(
        "report_version_id",
        UUID(as_uuid=True),
        sa.ForeignKey("report_versions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("tile_id", sa.Text(), primary_key=True),
    sa.Column(
        "kept_answer_version_id",
        UUID(as_uuid=True),
        sa.ForeignKey("kept_answer_versions.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("result_rows", JSONB, nullable=True),
    sa.Column("widget_spec", JSONB, nullable=True),
    sa.Column("refreshed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("refresh_error", sa.Text(), nullable=True),
)

dashboard_members_table = sa.Table(
    "dashboard_members",
    metadata,
    sa.Column(
        "dashboard_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "granted_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.ForeignKeyConstraint(
        ["workspace_id", "user_id"],
        ["workspace_members.workspace_id", "workspace_members.user_id"],
        name="fk_dashboard_members_membership",
        ondelete="CASCADE",
    ),
)

dashboard_members_workspace_user_idx = sa.Index(
    "ix_dashboard_members_workspace_id_user_id",
    dashboard_members_table.c.workspace_id,
    dashboard_members_table.c.user_id,
)

dashboard_share_links_table = sa.Table(
    "dashboard_share_links",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "dashboard_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("token_hash", sa.String(length=255), nullable=False),
    sa.Column("saved_view", JSONB, nullable=True),
    sa.Column(
        "created_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
)

dashboard_share_links_live_idx = sa.Index(
    "ix_dashboard_share_links_live_lookup",
    dashboard_share_links_table.c.dashboard_id,
    dashboard_share_links_table.c.workspace_id,
    postgresql_where=dashboard_share_links_table.c.revoked_at.is_(None),
)

dashboard_share_links_token_hash_idx = sa.Index(
    "uq_dashboard_share_links_token_hash",
    dashboard_share_links_table.c.token_hash,
    unique=True,
)

dashboard_audit_table = sa.Table(
    "dashboard_audit",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "dashboard_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("event", sa.Text(), nullable=False),
    sa.Column(
        "payload",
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
    sa.Column("created_by", UUID(as_uuid=True), nullable=True),
    sa.ForeignKeyConstraint(
        ["created_by"],
        ["users.id"],
        name="fk_dashboard_audit_created_by_users",
        ondelete="SET NULL",
    ),
    sa.CheckConstraint(
        "event IN ("
        "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed',"
        " 'tile_failed', 'dashboard.visibility_changed',"
        " 'dashboard.viewer_granted', 'dashboard.viewer_revoked',"
        " 'dashboard.share_link_created', 'dashboard.share_link_revoked',"
        " 'dashboard_op_applied', 'dashboard_op_undone',"
        " 'dashboard_quality_reviewed', 'tile_preview_proposed',"
        " 'dashboard.published', 'dashboard.version_restored',"
        " 'dashboard.published_refreshed', 'dashboard.exported',"
        " 'dashboard.publication_revoked'"
        ")",
        name="dashboard_audit_event",
    ),
)

dashboard_audit_workspace_dashboard_idx = sa.Index(
    "ix_dashboard_audit_workspace_id_dashboard_id",
    dashboard_audit_table.c.workspace_id,
    dashboard_audit_table.c.dashboard_id,
)

# Structured dashboard operation history — source of truth for the authoring
# timeline, undo, audit, and compact AI context (dashboard AI editing
# workspace PRD). One row per structural edit, AI or manual, with scoped
# previous/next state snapshots. See backend/storage/dashboard_operations.py.
dashboard_operations_table = sa.Table(
    "dashboard_operations",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "dashboard_id",
        UUID(as_uuid=True),
        sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
    sa.Column("turn_id", UUID(as_uuid=True), nullable=True),
    sa.Column("seq", sa.Integer(), nullable=False),
    sa.Column("op_type", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False),
    sa.Column("source", sa.Text(), nullable=False, server_default="ai"),
    sa.Column(
        "payload",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("previous_state", JSONB, nullable=True),
    sa.Column("next_state", JSONB, nullable=True),
    sa.Column("summary", sa.Text(), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
    # op_type stays unconstrained text (new op types are a code-level
    # versioning event, not a migration); status/source are closed.
    sa.CheckConstraint(
        "status IN ('applied', 'undone', 'failed', 'noop')",
        name="dashboard_operations_status",
    ),
    sa.CheckConstraint(
        "source IN ('ai', 'manual')",
        name="dashboard_operations_source",
    ),
)

dashboard_operations_dashboard_seq_idx = sa.Index(
    "uq_dashboard_operations_dashboard_id_seq",
    dashboard_operations_table.c.dashboard_id,
    dashboard_operations_table.c.seq,
    unique=True,
)

dashboard_operations_workspace_dashboard_idx = sa.Index(
    "ix_dashboard_operations_workspace_id_dashboard_id",
    dashboard_operations_table.c.workspace_id,
    dashboard_operations_table.c.dashboard_id,
)

feedback_table = sa.Table(
    "feedback",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id"),
        nullable=False,
    ),
    sa.Column(
        "conversation_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "turn_id",
        UUID(as_uuid=True),
        sa.ForeignKey("conversation_turns.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("rating", sa.SmallInteger(), nullable=False),
    sa.Column("reason_code", sa.Text(), nullable=True),
    sa.Column("comment", sa.Text(), nullable=True),
    sa.Column(
        "submitted_by",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id"),
        nullable=False,
    ),
    sa.Column(
        "submitted_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        "rating IN (-1, 1)",
        name="feedback_rating",
    ),
    sa.CheckConstraint(
        "reason_code IN ('wrong_number', 'wrong_interpretation',"
        " 'bad_visual', 'other') OR reason_code IS NULL",
        name="feedback_reason_code",
    ),
    sa.UniqueConstraint("turn_id", "submitted_by"),
)
feedback_workspace_idx = sa.Index(
    "ix_feedback_workspace_id",
    feedback_table.c.workspace_id,
)

workspace_cost_daily_table = sa.Table(
    "workspace_cost_daily",
    metadata,
    sa.Column(
        "workspace_id",
        UUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("day", sa.Date(), primary_key=True),
    sa.Column("cost_category", sa.String(length=255), primary_key=True),
    sa.Column(
        "cost_usd_total",
        sa.Numeric(18, 6),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "llm_call_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "unknown_cost_call_count",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
)

jobs_table = sa.Table(
    "jobs",
    metadata,
    sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    sa.Column("kind", sa.String(length=255), nullable=False),
    sa.Column(
        "payload",
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column(
        "state",
        sa.String(length=32),
        nullable=False,
        server_default=sa.text("'pending'"),
    ),
    sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    sa.Column("max_attempts", sa.Integer(), nullable=False),
    sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
    sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("claimed_by", sa.String(length=255), nullable=True),
    sa.Column("last_error", sa.Text(), nullable=True),
    # Exception class name parsed off the front of last_error, e.g.
    # "ConnectionDoesNotExistError". backend/jobs/error_signature.py.
    sa.Column("error_code", sa.String(length=255), nullable=True),
    # sha256[:16] of the normalised last_error (ids/hosts/numbers stripped).
    # Jobs sharing one fingerprint are one incident — see error_signature.py.
    sa.Column("error_fingerprint", sa.String(length=64), nullable=True),
    # Admin-initiated retries, counted separately from `attempts` so a manual
    # retry never burns the queue's own backoff budget.
    sa.Column(
        "manual_retries",
        sa.Integer(),
        nullable=False,
        server_default=sa.text("0"),
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
    sa.CheckConstraint(
        f"state IN ({JOB_STATE_VALUES})",
        name="job_state",
    ),
)

jobs_error_fingerprint_failed_idx = sa.Index(
    "ix_jobs_error_fingerprint",
    jobs_table.c.error_fingerprint,
    # Only failed jobs are grouped into incidents; keeps the partial index
    # small and immutable per Postgres's partial-index predicate rules.
    postgresql_where=sa.text("state = 'failed'"),
)

worker_heartbeats_table = sa.Table(
    "worker_heartbeats",
    metadata,
    sa.Column("worker_id", sa.String(length=255), primary_key=True),
    sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    # Deliberately NOT a foreign key. This is a diagnostic breadcrumb on a
    # liveness cache — "what was this worker last seen working on" — not a
    # relational invariant. An FK here would make every purge of old jobs and
    # every test that truncates `jobs` cascade into the heartbeat table for no
    # integrity benefit; a stale id resolving to nothing is a fine outcome.
    sa.Column("claimed_job_id", UUID(as_uuid=True), nullable=True),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    ),
)

audit_log_entries_workspace_created_at_idx = sa.Index(
    "ix_audit_log_entries_workspace_id_created_at",
    audit_log_entries_table.c.workspace_id,
    audit_log_entries_table.c.created_at,
)
llm_calls_workspace_created_at_idx = sa.Index(
    "ix_llm_calls_workspace_id_created_at",
    llm_calls_table.c.workspace_id,
    llm_calls_table.c.created_at,
)
query_executions_workspace_created_at_idx = sa.Index(
    "ix_query_executions_workspace_id_created_at",
    query_executions_table.c.workspace_id,
    query_executions_table.c.created_at,
)
jobs_pending_ready_idx = sa.Index(
    "ix_jobs_pending_ready",
    jobs_table.c.run_after,
    # Postgres requires partial-index predicates to be immutable.
    postgresql_where=sa.text("state = 'pending'"),
)
invitations_workspace_email_pending_idx = sa.Index(
    "uq_invitations_workspace_email_pending",
    invitations_table.c.workspace_id,
    sa.func.lower(invitations_table.c.email),
    unique=True,
    postgresql_where=sa.and_(
        invitations_table.c.accepted_at.is_(None),
        invitations_table.c.revoked_at.is_(None),
    ),
)

PHASE_ZERO_TABLES = (
    workspaces_table,
    users_table,
    workspace_members_table,
    invitations_table,
    audit_log_entries_table,
    llm_calls_table,
    query_executions_table,
    workspace_cost_daily_table,
    jobs_table,
)

PHASE_ZERO_INDEXES = (
    audit_log_entries_workspace_created_at_idx,
    llm_calls_workspace_created_at_idx,
    query_executions_workspace_created_at_idx,
    jobs_pending_ready_idx,
    invitations_workspace_email_pending_idx,
)


class Base(DeclarativeBase):
    metadata = metadata


class Workspace(Base):
    __table__ = workspaces_table


class User(Base):
    __table__ = users_table


class WorkspaceMember(Base):
    __table__ = workspace_members_table


class Invitation(Base):
    __table__ = invitations_table


class AuditLogEntry(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    actor_user_id: uuid.UUID | None
    event_type: str
    target_type: str
    target_id: str
    payload: dict[str, object]
    created_at: datetime

    __table__ = audit_log_entries_table


class LlmCall(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    configurator_session_id: uuid.UUID | None
    purpose: str
    model_id: str
    pricing_version: str
    system_prompt_hash: str
    prompt_token_count: int
    completion_token_count: int
    cache_read_token_count: int
    cache_write_token_count: int
    cost_usd_estimated: Decimal
    usage_unknown: bool
    cost_unknown: bool
    cost_category: str
    tool_calls: list[dict[str, object]]
    output: str | None
    started_at: datetime
    completed_at: datetime | None
    error_code: str | None
    skill_role: str | None
    skill_version: str | None
    context_manifest: dict[str, object]
    context_policy_version: str | None
    function_name: str | None
    parent_span_id: str | None
    provider_trace_uuid: str | None
    resolved_model: str | None
    cost_usd_reported: Decimal | None
    guard_findings: list[dict[str, object]]
    output_hash: str | None
    reasoning_effort: str | None
    first_byte_ms: int | None
    first_reasoning_ms: int | None
    first_content_ms: int | None
    stream_end_ms: int | None
    reasoning_token_count: int | None
    transport_attempts: int | None
    tool_metadata: list[dict[str, object]]
    created_at: datetime

    __table__ = llm_calls_table


class QueryExecution(Base):
    __table__ = query_executions_table


class Connection(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    host: str
    port: int
    database_name: str
    username: str
    engine: ConnectionEngine
    tls: bool
    tls_mode: Literal["verify_identity", "required", "disabled"]
    tls_ca_pem: str | None
    password_ciphertext: bytes
    password_nonce: bytes
    password_key_version: str
    is_sample: bool
    health_status: str
    health_latency_ms: int | None
    health_checked_at: datetime | None
    health_server_version: str | None
    health_error_code: str | None
    health_error_detail: str | None
    created_at: datetime

    __table__ = connections_table


class ModelProvider(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: str
    preset: str | None
    base_url: str | None
    region: str | None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None
    max_output_tokens: int
    strict_tools: bool
    cache_points: bool
    extra_request_fields: dict[str, object] | None
    price_input_per_mtok: Decimal | None
    price_cached_input_per_mtok: Decimal | None
    price_output_per_mtok: Decimal | None
    secret_ciphertext: bytes | None
    secret_nonce: bytes | None
    secret_key_version: str | None
    version: int
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    __table__ = model_providers_table


class ModelCheck(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    config_fingerprint: str
    model_id: str
    state: str
    result: dict[str, object] | None
    total_cost: Decimal | None
    started_at: datetime | None
    finished_at: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    __table__ = model_checks_table


class ConnectionProbe(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    probed_at: datetime
    ok: bool
    latency_ms: int | None
    health_status: str
    error_code: str | None

    __table__ = connection_probes_table


class Dataset(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str
    admin_only: bool
    is_sample: bool
    profiling: dict[str, object]
    semantic_layer: dict[str, object]
    quality_score: int | None
    starter_questions: list[str] | None
    schema_version: str
    configurator_state: str
    drift_detected_at: datetime | None
    drift_summary: dict[str, object] | None
    latest_data_date: datetime | None
    latest_data_date_computed_at: datetime | None
    soft_deleted_at: datetime | None
    created_at: datetime

    __table__ = datasets_table
    # Resolve the identity with the Dataset, including workspace on both joins.
    engine = column_property(
        sa.select(connections_table.c.engine).where(
            connections_table.c.id == datasets_table.c.connection_id,
            connections_table.c.workspace_id == datasets_table.c.workspace_id,
        ).correlate_except(connections_table).scalar_subquery()
    )
    file_source = column_property(
        sa.select(file_sources_table.c.source).where(
            file_sources_table.c.dataset_id == datasets_table.c.id,
            file_sources_table.c.workspace_id == datasets_table.c.workspace_id,
        ).correlate_except(file_sources_table).scalar_subquery()
    )


class ConfiguratorSession(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    status: str
    version: int
    resumable_state: dict[str, object]
    last_error: str | None
    resume_owner: uuid.UUID | None
    resume_lease_expires_at: datetime | None
    finalized_at: datetime | None
    created_at: datetime
    updated_at: datetime

    __table__ = configurator_sessions_table


class ConfiguratorSessionEvent(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    session_id: uuid.UUID
    seq: int
    event_type: str
    payload: dict[str, object]
    idempotency_key: str | None
    created_by: uuid.UUID | None
    created_at: datetime

    __table__ = configurator_session_events_table


class DatasetMember(Base):
    __allow_unmapped__ = True

    dataset_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    can_view: bool
    can_chat: bool
    granted_by: uuid.UUID | None
    created_at: datetime

    __table__ = dataset_members_table


class Pin(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    visual_id: str | None
    origin: str
    title: str
    original_question: str
    sql: str
    widget_spec: dict[str, object]
    prose: str | None
    semantic_layer_version: str | None
    context_policy_version: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    statements: list[dict[str, object]] | None
    comparison_unavailable_reason: str | None
    period_default: dict[str, object] | None
    reading_label: dict[str, object] | None
    breakdown: dict[str, object] | None
    last_refreshed_at: datetime | None
    last_refresh_started_at: datetime | None
    last_result_rows: list[dict[str, object]] | None
    last_refresh_error: str | None
    consecutive_failures: int
    refresh_paused: bool
    soft_deleted_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    current_version_id: uuid.UUID | None
    last_result_version_id: uuid.UUID | None
    archived_at: datetime | None
    verification_status: str
    verified_version_id: uuid.UUID | None
    verified_at: datetime | None
    verified_by: uuid.UUID | None
    verified_semantic_layer_version: str | None
    accepted_paraphrases: list[str]

    __table__ = pins_table


class KeptAnswerVersion(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    pin_id: uuid.UUID
    version: int
    sql: str
    statements: list[dict[str, object]] | None
    widget_spec: dict[str, object]
    semantic_layer_version: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    change_reason: str | None
    changed_fields: list[str]
    created_at: datetime
    created_by: uuid.UUID | None

    __table__ = kept_answer_versions_table


class KeptAnswerGroup(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    title: str
    original_question: str
    original_markdown: str
    source_provenance: dict[str, object]
    created_at: datetime
    created_by: uuid.UUID | None
    archived_at: datetime | None
    soft_deleted_at: datetime | None

    __table__ = kept_answer_groups_table


class KeptAnswerGroupItem(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    dataset_id: uuid.UUID
    visual_id: str
    ordinal: int
    pin_id: uuid.UUID
    saved_pin_version_id: uuid.UUID

    __table__ = kept_answer_group_items_table


class ConversationRecord(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str | None
    soft_deleted_at: datetime | None
    archived_at: datetime | None
    created_at: datetime

    __table__ = conversations_table


class ConversationTurnRecord(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    conversation_id: uuid.UUID
    sequence: int
    role: str
    content: str | None
    sql_runs: list[dict[str, object]]
    widget_spec: dict[str, object] | None
    visuals: list[dict[str, object]] | None
    operation_ids: list[uuid.UUID]
    semantic_layer_version: str | None
    context_policy_version: str | None
    seeded_from_pin_id: uuid.UUID | None
    seeded_mode: str | None
    thinking_trace: list[dict[str, object]]
    follow_ups: list[dict[str, object]]
    state: str
    origin: str | None
    created_at: datetime

    __table__ = conversation_turns_table


class FeedbackRecord(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    rating: int
    reason_code: str | None
    comment: str | None
    submitted_by: uuid.UUID
    submitted_at: datetime

    __table__ = feedback_table


class WorkspaceCostDaily(Base):
    __allow_unmapped__ = True

    workspace_id: uuid.UUID
    day: date
    cost_category: str
    cost_usd_total: Decimal
    llm_call_count: int
    unknown_cost_call_count: int

    __table__ = workspace_cost_daily_table


class Dashboard(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    visibility: str
    layout: list[dict[str, object]]
    controls: dict[str, object] | None
    authoring_conversation_id: uuid.UUID | None
    version: int
    soft_deleted_at: datetime | None
    archived_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    pending_sections: list[dict[str, object]]
    published_version_id: uuid.UUID | None
    freshness_policy_seconds: int
    refresh_schedule: str
    accepted_title: str | None

    __table__ = dashboards_table


class ReportVersionRecord(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dashboard_id: uuid.UUID
    version: int
    source_dashboard_version: int
    title: str
    layout: list[dict[str, object]]
    controls: dict[str, object] | None
    tile_snapshots: dict[str, object]
    acknowledged_gaps: list[dict[str, object]]
    last_refreshed_at: datetime | None
    last_refresh_error: str | None
    refresh_started_at: datetime | None
    published_at: datetime
    published_by: uuid.UUID | None

    __table__ = report_versions_table


class DashboardAuditRecord(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dashboard_id: uuid.UUID
    event: str
    payload: dict[str, object]
    created_at: datetime
    created_by: uuid.UUID | None

    __table__ = dashboard_audit_table


class DashboardOperationRecordModel(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    workspace_id: uuid.UUID
    dashboard_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    seq: int
    op_type: str
    status: str
    source: str
    payload: dict[str, object]
    previous_state: dict[str, object] | None
    next_state: dict[str, object] | None
    summary: str
    created_at: datetime
    undone_at: datetime | None

    __table__ = dashboard_operations_table


class Job(Base):
    __allow_unmapped__ = True

    id: uuid.UUID
    kind: str
    payload: dict[str, object]
    state: str
    attempts: int
    max_attempts: int
    run_after: datetime
    claimed_at: datetime | None
    claimed_by: str | None
    last_error: str | None
    error_code: str | None
    error_fingerprint: str | None
    manual_retries: int
    created_at: datetime
    updated_at: datetime

    __table__ = jobs_table


class WorkerHeartbeat(Base):
    __allow_unmapped__ = True

    worker_id: str
    last_seen_at: datetime
    claimed_job_id: uuid.UUID | None
    updated_at: datetime

    __table__ = worker_heartbeats_table


# Authenticator second factor per User. A row with `enabled_at` NULL is a pending
# enrollment that expires at `pending_expires_at`. The seed is AES-GCM encrypted
# and bound to its User; `last_used_step` refuses a repeated or older code.
user_mfa_table = sa.Table(
    "user_mfa",
    metadata,
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("seed_ciphertext", sa.LargeBinary(), nullable=False),
    sa.Column("seed_nonce", sa.LargeBinary(), nullable=False),
    sa.Column("key_version", sa.String(length=32), nullable=False),
    sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_used_step", sa.BigInteger(), nullable=True),
    sa.CheckConstraint(
        "(enabled_at IS NULL) <> (pending_expires_at IS NULL)",
        name="enabled_or_pending",
    ),
)

# Keyed digests of single-use backup codes; the codes themselves are never stored.
user_mfa_backup_codes_table = sa.Table(
    "user_mfa_backup_codes",
    metadata,
    sa.Column(
        "user_id",
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("code_digest", sa.LargeBinary(), primary_key=True),
    sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
)
