"""Pins freeze a recipe of named statements, not a single statement.

A comparison pill is normally computed from a *second* query, while a Pin froze
exactly one. The widget's remapper therefore needed a second column that a
single-metric query never returns, so those tiles failed their shape check on
every refresh, forever — a whole class of answers that could be pinned but
never refreshed.

`statements` holds the named SQL a Pin needs (`primary`, and `comparison` when
there is one); `projection` records the proven arithmetic that rebuilds
the pill. Both are nullable: `statements IS NULL` means a single-statement Pin,
which is every Pin that exists today and still the common case. `pins.sql`
remains the primary statement, so the trace debugger, "view SQL", the safety
harness and every legacy read are untouched.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0037_pin_statements"
down_revision = "0036_connection_probes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pins", sa.Column("statements", JSONB, nullable=True))
    op.add_column("pins", sa.Column("projection", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("pins", "projection")
    op.drop_column("pins", "statements")
