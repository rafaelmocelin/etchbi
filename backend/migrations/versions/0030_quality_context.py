"""Quality context, turn attribution, contracts, evidence, and memory."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0030_quality_context"
down_revision = "0029_dashboard_operations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("turn_id", sa.UUID(), nullable=True))
    op.add_column(
        "llm_calls",
        sa.Column(
            "context_manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "llm_calls", sa.Column("context_policy_version", sa.Text(), nullable=True)
    )
    op.create_foreign_key(
        "fk_llm_calls_turn_id_conversation_turns",
        "llm_calls",
        "conversation_turns",
        ["turn_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_llm_calls_turn_id", "llm_calls", ["turn_id"])

    op.add_column(
        "conversation_turns",
        sa.Column(
            "analysis_contract",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "conversation_turns",
        sa.Column(
            "contract_validation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "conversation_turns",
        sa.Column("semantic_layer_version", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversation_turns",
        sa.Column("context_policy_version", sa.Text(), nullable=True),
    )

    op.add_column(
        "conversations",
        sa.Column(
            "structured_memory",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("memory_through_turn_seq", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("memory_version", sa.Integer(), nullable=True),
    )

    op.add_column(
        "pins",
        sa.Column(
            "analysis_contract",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "pins",
        sa.Column(
            "contract_validation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column("pins", sa.Column("evidence_fingerprint", sa.Text(), nullable=True))
    op.add_column(
        "pins", sa.Column("semantic_layer_version", sa.Text(), nullable=True)
    )
    op.add_column(
        "pins", sa.Column("context_policy_version", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("pins", "context_policy_version")
    op.drop_column("pins", "semantic_layer_version")
    op.drop_column("pins", "evidence_fingerprint")
    op.drop_column("pins", "contract_validation")
    op.drop_column("pins", "analysis_contract")

    op.drop_column("conversations", "memory_version")
    op.drop_column("conversations", "memory_through_turn_seq")
    op.drop_column("conversations", "structured_memory")

    op.drop_column("conversation_turns", "context_policy_version")
    op.drop_column("conversation_turns", "semantic_layer_version")
    op.drop_column("conversation_turns", "contract_validation")
    op.drop_column("conversation_turns", "analysis_contract")

    op.drop_index("ix_llm_calls_turn_id", table_name="llm_calls")
    op.drop_constraint(
        "fk_llm_calls_turn_id_conversation_turns",
        "llm_calls",
        type_="foreignkey",
    )
    op.drop_column("llm_calls", "context_policy_version")
    op.drop_column("llm_calls", "context_manifest")
    op.drop_column("llm_calls", "turn_id")
