"""Versioned Kept Answer recipes and reuse-governance state on pins.

A Kept Answer's recipe (the SQL, its Analysis Contract, semantic-layer
version, parameter bindings, declared date preset) becomes an immutable
version row on every meaning change, so "why did this number change" has an
answer independent of a re-run. `widget_spec` rides along on each version for
inspection, but is never what decides whether a new version is minted --
`backend/pin_refresh/engine.py` rewrites it on every successful refresh.

Backfill gives every existing pin (soft-deleted ones included -- their
history is still history) a version 1 that copies its current recipe fields,
then points `current_version_id` at it and `last_result_version_id` at it
wherever the pin already had a cached result. No fingerprint is computed or
stored here: `backend.kept_answers.recipe.recipe_fingerprint` derives it from
the version's own fields, at read time, forever.

Revision ID: 0049_kept_answer_versions
Revises: 0048_build_item_held
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0049_kept_answer_versions"
down_revision = "0048_build_item_held"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kept_answer_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("pin_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("statements", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "widget_spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "parameter_bindings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("declared_date_preset", sa.Text(), nullable=True),
        sa.Column(
            "analysis_contract", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "contract_validation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("evidence_fingerprint", sa.Text(), nullable=True),
        sa.Column("semantic_layer_version", sa.Text(), nullable=True),
        sa.Column("widget_catalog_version", sa.Text(), nullable=False),
        sa.Column("skill_version", sa.Text(), nullable=False),
        sa.Column("time_reference_mode", sa.Text(), nullable=False),
        # 'created' | 'regenerated' | 'edited'. Free text like
        # dashboard_operations.op_type: a new reason is a code-level
        # versioning event, not a migration.
        sa.Column("change_reason", sa.Text(), nullable=True),
        sa.Column(
            "changed_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["pin_id"], ["pins.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_kept_answer_versions_pin_version",
        "kept_answer_versions",
        ["pin_id", "version"],
        unique=True,
    )
    op.create_index(
        "ix_kept_answer_versions_workspace_id_pin_id",
        "kept_answer_versions",
        ["workspace_id", "pin_id"],
    )

    op.add_column("pins", sa.Column("current_version_id", sa.UUID(), nullable=True))
    op.add_column("pins", sa.Column("last_result_version_id", sa.UUID(), nullable=True))
    op.add_column(
        "pins", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "pins",
        sa.Column(
            "verification_status",
            sa.Text(),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
    )
    op.add_column("pins", sa.Column("verified_version_id", sa.UUID(), nullable=True))
    op.add_column(
        "pins", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("pins", sa.Column("verified_by", sa.UUID(), nullable=True))
    op.add_column(
        "pins", sa.Column("verified_semantic_layer_version", sa.Text(), nullable=True)
    )
    op.add_column(
        "pins",
        sa.Column(
            "accepted_paraphrases",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "pin_verification_status",
        "pins",
        "verification_status IN ('none', 'verified', 'needs_reverification')",
    )

    # One version 1 per existing pin, copying its current recipe. Every pin,
    # including soft-deleted ones -- their history is still history.
    op.execute(
        """
        INSERT INTO kept_answer_versions (
            id, workspace_id, pin_id, version, sql, statements, widget_spec,
            parameter_bindings, declared_date_preset, analysis_contract,
            contract_validation, evidence_fingerprint, semantic_layer_version,
            widget_catalog_version, skill_version, time_reference_mode,
            change_reason, changed_fields, created_at, created_by
        )
        SELECT
            gen_random_uuid(), pins.workspace_id, pins.id, 1, pins.sql,
            pins.statements, pins.widget_spec, pins.parameter_bindings,
            pins.declared_date_preset, pins.analysis_contract,
            pins.contract_validation, pins.evidence_fingerprint,
            pins.semantic_layer_version, pins.widget_catalog_version,
            pins.skill_version, pins.time_reference_mode,
            'created', '[]'::jsonb, pins.created_at, pins.created_by
        FROM pins
        """
    )
    op.execute(
        """
        UPDATE pins
           SET current_version_id = kav.id
          FROM kept_answer_versions AS kav
         WHERE kav.pin_id = pins.id
           AND kav.version = 1
        """
    )
    op.execute(
        """
        UPDATE pins
           SET last_result_version_id = kav.id
          FROM kept_answer_versions AS kav
         WHERE kav.pin_id = pins.id
           AND kav.version = 1
           AND pins.last_result_rows IS NOT NULL
        """
    )

    op.create_foreign_key(
        "fk_pins_current_version_id_kept_answer_versions",
        "pins",
        "kept_answer_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_pins_last_result_version_id_kept_answer_versions",
        "pins",
        "kept_answer_versions",
        ["last_result_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_pins_verified_version_id_kept_answer_versions",
        "pins",
        "kept_answer_versions",
        ["verified_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_pins_verified_by_users",
        "pins",
        "users",
        ["verified_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_pins_verified_by_users", "pins", type_="foreignkey")
    op.drop_constraint(
        "fk_pins_verified_version_id_kept_answer_versions", "pins", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_pins_last_result_version_id_kept_answer_versions",
        "pins",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_pins_current_version_id_kept_answer_versions", "pins", type_="foreignkey"
    )
    op.drop_constraint("pin_verification_status", "pins", type_="check")
    op.drop_column("pins", "accepted_paraphrases")
    op.drop_column("pins", "verified_semantic_layer_version")
    op.drop_column("pins", "verified_by")
    op.drop_column("pins", "verified_at")
    op.drop_column("pins", "verified_version_id")
    op.drop_column("pins", "verification_status")
    op.drop_column("pins", "archived_at")
    op.drop_column("pins", "last_result_version_id")
    op.drop_column("pins", "current_version_id")
    op.drop_index(
        "ix_kept_answer_versions_workspace_id_pin_id",
        table_name="kept_answer_versions",
    )
    op.drop_index(
        "uq_kept_answer_versions_pin_version", table_name="kept_answer_versions"
    )
    op.drop_table("kept_answer_versions")
