from __future__ import annotations

import os
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0002_phase1_bootstrap"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

DEFAULT_WORKSPACE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
DEFAULT_USER_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def upgrade() -> None:
    workspace_id = _bootstrap_uuid(
        "ETCHBI_BOOTSTRAP_WORKSPACE_ID",
        default=DEFAULT_WORKSPACE_ID,
    )
    user_id = _bootstrap_uuid(
        "ETCHBI_BOOTSTRAP_USER_ID",
        default=DEFAULT_USER_ID,
    )

    op.execute(
        sa.text(
            f"""
            INSERT INTO workspaces (id, name, slug, tagging)
            VALUES (
                '{workspace_id}'::uuid,
                'Bootstrap Workspace',
                'bootstrap',
                'internal'
            )
            ON CONFLICT DO NOTHING
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            INSERT INTO users (id, email, display_name, hashed_password)
            VALUES (
                '{user_id}'::uuid,
                'admin@etchbi.local',
                'Bootstrap Admin',
                'auth-stub'
            )
            ON CONFLICT DO NOTHING
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            INSERT INTO workspace_members (workspace_id, user_id, role)
            VALUES (
                '{workspace_id}'::uuid,
                '{user_id}'::uuid,
                'admin'
            )
            ON CONFLICT DO NOTHING
            """
        )
    )


def downgrade() -> None:
    workspace_id = _bootstrap_uuid(
        "ETCHBI_BOOTSTRAP_WORKSPACE_ID",
        default=DEFAULT_WORKSPACE_ID,
    )
    user_id = _bootstrap_uuid(
        "ETCHBI_BOOTSTRAP_USER_ID",
        default=DEFAULT_USER_ID,
    )

    op.execute(
        sa.text(
            f"""
            DELETE FROM workspace_members
            WHERE workspace_id = '{workspace_id}'::uuid
              AND user_id = '{user_id}'::uuid
            """
        )
    )
    op.execute(
        sa.text(f"DELETE FROM users WHERE id = '{user_id}'::uuid")
    )
    op.execute(
        sa.text(f"DELETE FROM workspaces WHERE id = '{workspace_id}'::uuid")
    )


def _bootstrap_uuid(env_name: str, *, default: uuid.UUID) -> uuid.UUID:
    raw = os.getenv(env_name)
    if not raw:
        return default
    return uuid.UUID(raw)
