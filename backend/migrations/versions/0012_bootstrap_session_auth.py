from __future__ import annotations

import os
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0012_bootstrap_session_auth"
down_revision = "0011_dashboard_audit_tile_failed"
branch_labels = None
depends_on = None

DEFAULT_USER_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")
BOOTSTRAP_PASSWORD_HASH = (
    "pbkdf2_sha256$600000$0fc445e3d3d7738e9cf3f0da94b26840$"
    "96923bf318f3bd037b05c8e1ee415ddd7e1cf05ce108bece6a4a69a03d0d9e11"
)


def upgrade() -> None:
    user_id = _bootstrap_uuid("ETCHBI_BOOTSTRAP_USER_ID", default=DEFAULT_USER_ID)
    op.execute(
        sa.text(
            f"""
            UPDATE users
            SET hashed_password = '{BOOTSTRAP_PASSWORD_HASH}'
            WHERE id = '{user_id}'::uuid
              AND email = 'admin@etchbi.local'
              AND hashed_password = 'auth-stub'
            """
        )
    )


def downgrade() -> None:
    user_id = _bootstrap_uuid("ETCHBI_BOOTSTRAP_USER_ID", default=DEFAULT_USER_ID)
    op.execute(
        sa.text(
            f"""
            UPDATE users
            SET hashed_password = 'auth-stub'
            WHERE id = '{user_id}'::uuid
              AND email = 'admin@etchbi.local'
              AND hashed_password = '{BOOTSTRAP_PASSWORD_HASH}'
            """
        )
    )


def _bootstrap_uuid(env_name: str, *, default: uuid.UUID) -> uuid.UUID:
    raw = os.getenv(env_name)
    if not raw:
        return default
    return uuid.UUID(raw)
