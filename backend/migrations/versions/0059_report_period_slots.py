"""Report views carry their period: ``pins.period_default`` and ``pins.reading_label``.

A report view's SQL is written against period slots (ADR 0024). The default
period the model asked for lives on the view, and the Reading is labelled with
what it was written for (when, which period and previous period, which
filters), so the canvas can say when a Reading no longer matches the selection.

Both columns are nullable: a Kept Answer outside a report has neither. The
report-level Period control is a ``period`` key in the existing
``dashboards.controls`` JSON, which is read tolerantly, so it needs no column.

Revision ID: 0059_report_period_slots
Revises: 0058_llm_call_timing
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0059_report_period_slots"
down_revision = "0058_llm_call_timing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pins", sa.Column("period_default", JSONB, nullable=True))
    op.add_column("pins", sa.Column("reading_label", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("pins", "reading_label")
    op.drop_column("pins", "period_default")
