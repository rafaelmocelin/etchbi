"""Give a queued tile intent a stable identity per run, at the database.

`_enqueue_missing_brief_items` (backend/construction/orchestrate.py) already
guards double-enqueue in Python: it reads the run's existing items, computes
which frozen tile intents are missing, then inserts. That guard is not
atomic — two concurrent proposals can both read the same "not yet queued"
snapshot, both pass the check, and both insert a row for the same
`build_items.contract_id`. That is a second route to the same view being
duplicated on the canvas, alongside the lease/completion race the rest of
this milestone closes off on the worker side.

`uq_build_items_run_id_contract_id` makes the occupancy rule atomic instead
of advisory. Its predicate mirrors the Python rule in
`_enqueue_missing_brief_items` exactly: only a `queued`/`running`/`completed`
item occupies its `contract_id`, so a superseded or failed intent may still
legitimately be re-queued as a new row in the same run. A future change to
one of these rules without the other reintroduces the defect this index
exists to prevent.

This upgrade does not attempt to deduplicate an already-duplicated database.
If a `(run_id, contract_id)` pair already occupies more than one row under
`queued`/`running`/`completed`, `CREATE UNIQUE INDEX` fails loudly and the
migration stops there — the honest outcome. Silently deleting one of two
already-built tiles to make the index creation succeed would destroy a
user's built view to fix a bookkeeping constraint, so this migration never
does that; an operator who hits this must resolve the duplicate by hand.

Revision ID: 0047_build_item_identity
Revises: 0046_report_proposal_revisions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0047_build_item_identity"
down_revision = "0046_report_proposal_revisions"
branch_labels = None
depends_on = None

_INDEX = "uq_build_items_run_id_contract_id"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "build_items",
        ["run_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text(
            "contract_id IS NOT NULL AND status IN "
            "('queued', 'running', 'completed')"
        ),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="build_items")
