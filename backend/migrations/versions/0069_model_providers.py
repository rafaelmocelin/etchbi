"""Per-workspace model provider records, with secrets in the credential vault.

Revision ID: 0069_model_providers
Revises: 0068_llm_call_cost_unknown
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0069_model_providers"
down_revision = "0068_llm_call_cost_unknown"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_providers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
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
            server_default=sa.text("32768"),
            nullable=False,
        ),
        sa.Column(
            "strict_tools",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "cache_points",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "extra_request_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("price_input_per_mtok", sa.Numeric(18, 6), nullable=True),
        sa.Column("price_cached_input_per_mtok", sa.Numeric(18, 6), nullable=True),
        sa.Column("price_output_per_mtok", sa.Numeric(18, 6), nullable=True),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("secret_key_version", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_providers"),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_model_providers_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("workspace_id", name="uq_model_providers_workspace_id"),
        sa.CheckConstraint(
            "kind IN ('openai_compatible', 'bedrock')",
            name="ck_model_providers_kind",
        ),
        sa.CheckConstraint(
            "auth_mode IN ('api_key', 'aws_keys', 'aws_role', 'none')",
            name="ck_model_providers_auth_mode",
        ),
        sa.CheckConstraint(
            "reasoning_effort IS NULL OR reasoning_effort IN "
            "('none', 'low', 'medium', 'high', 'max', 'xhigh')",
            name="ck_model_providers_reasoning_effort",
        ),
        sa.CheckConstraint(
            "max_output_tokens > 0",
            name="ck_model_providers_max_output_tokens",
        ),
    )


def downgrade() -> None:
    op.drop_table("model_providers")
