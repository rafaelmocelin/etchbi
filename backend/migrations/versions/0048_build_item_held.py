"""Allow a queued tile to be held while a revision waits for agreement.

Held occupies the intent the same way queued/running/completed do, so a
replacement cannot double-insert the same contract_id while a material
revision is waiting, and unrelated queued work can keep running. The
check constraint and the unique-index predicate must stay in lockstep
with `OCCUPYING_ITEM_STATUSES` in backend/storage/build_runs.py.

Revision ID: 0048_build_item_held
Revises: 0047_build_item_identity
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0048_build_item_held"
down_revision = "0047_build_item_identity"
branch_labels = None
depends_on = None

_INDEX = "uq_build_items_run_id_contract_id"
_STATUS_CHECK = "build_items_status"


def upgrade() -> None:
    op.drop_constraint(_STATUS_CHECK, "build_items", type_="check")
    op.create_check_constraint(
        _STATUS_CHECK,
        "build_items",
        "status IN ('queued', 'running', 'completed', 'failed', "
        "'cancelled', 'superseded', 'held')",
    )
    op.drop_index(_INDEX, table_name="build_items")
    op.create_index(
        _INDEX,
        "build_items",
        ["run_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text(
            "contract_id IS NOT NULL AND status IN "
            "('queued', 'running', 'completed', 'held')"
        ),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="build_items")
    op.create_index(
        _INDEX,
        "build_items",
        ["run_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text(
            "contract_id IS NOT NULL AND status IN ('queued', 'running', 'completed')"
        ),
    )
    op.drop_constraint(_STATUS_CHECK, "build_items", type_="check")
    op.create_check_constraint(
        _STATUS_CHECK,
        "build_items",
        "status IN ('queued', 'running', 'completed', 'failed', "
        "'cancelled', 'superseded')",
    )
