"""Let a Pin say which window it was written against.

A Pin's SQL is the query the agent wrote and validated, date predicate included.
Re-executing that text months later reproduces the same *literal* window, which
is the one thing a rolling window must not do: a tile built for "the last 30
days" of May keeps answering for May while the warehouse advances into August,
and its caption is a lie by autumn.

`time_anchor` already solved this for a query that asks Postgres what today is —
it rewrites `CURRENT_DATE` and `now()` against `datasets.latest_data_date`. It
cannot help a query that baked a literal, because a literal carries no intent:
`date >= '2026-05-11'` could be a rolling thirty days or a deliberate fixed
report, and nothing in the text distinguishes them.

So the intent gets recorded next to the query. A Pin created under a dashboard's
declared date preset stores that preset here, and a refresh re-derives the window
from it rather than replaying the text. A Pin with no preset (every Pin created
before this migration, and every one pinned outside a dashboard's date control)
keeps running exactly as written, which is what a fixed report should do.

Nullable on purpose: absent means "as written", and that is a real answer rather
than a missing one.

Revision ID: 0040_pin_declared_window
Revises: 0039_pin_comparison_note
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040_pin_declared_window"
down_revision = "0039_pin_comparison_note"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pins",
        sa.Column("declared_date_preset", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pins", "declared_date_preset")
