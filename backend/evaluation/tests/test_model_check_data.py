"""
MP-6a: the model check's generated table is deterministic and matches the seed script's
rows.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import cast

from backend.evaluation.model_check import data

# Pinned: a change to the generator or the canonical form must be deliberate, because
# the stored
# scenario references were computed from these rows.
GOLDEN_ROW_COUNT = 5674
GOLDEN_CHECKSUM = "0ea4a9f157b1c43f693bb2ff44cccc93e268a7ed0983eaa94d6df98450658221"


def test_generator_is_deterministic() -> None:
    first = data.generate_rows()
    second = data.generate_rows()

    assert first == second
    assert len(first) == GOLDEN_ROW_COUNT


def test_rows_have_one_value_per_column_and_unique_ids() -> None:
    rows = data.generate_rows()

    assert all(len(row) == len(data.COLUMNS) for row in rows)
    ids = [row[0] for row in rows]
    assert len(set(ids)) == len(ids)
    assert all(uuid.UUID(str(i)) for i in ids)


def test_rows_cover_the_fixed_date_range() -> None:
    rows = data.generate_rows()
    dates = [cast(datetime.date, row[1]) for row in rows]

    assert min(dates) == data.START == datetime.date(2026, 6, 1)
    assert max(dates) == data.END == datetime.date(2026, 9, 4)


def test_checksum_is_pinned_and_ignores_row_order() -> None:
    rows = data.generate_rows()

    assert data.rows_checksum(rows) == GOLDEN_CHECKSUM
    assert data.rows_checksum(list(reversed(rows))) == GOLDEN_CHECKSUM


def test_checksum_is_the_same_for_database_shaped_values() -> None:
    row = (
        "id-1",
        datetime.date(2026, 8, 1),
        "tracker",
        None,
        12,
        Decimal("40.00"),
        True,
        datetime.datetime(2026, 9, 4, 12, 0, tzinfo=datetime.UTC),
    )
    # Postgres returns numeric(14, 2) with two decimals and timestamptz in UTC; the
    # generator's
    # Decimal("40") and naive-equivalent UTC must canonicalise to the same text.
    generated = (
        "id-1",
        datetime.date(2026, 8, 1),
        "tracker",
        None,
        12,
        Decimal("40"),
        True,
        datetime.datetime(
            2026, 9, 4, 14, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=2))
        ),
    )

    assert data.rows_checksum([row]) == data.rows_checksum([generated])


def test_create_table_sql_targets_the_given_schema_and_is_idempotent() -> None:
    sql = data.create_table_sql("etchbi_model_check")

    assert 'CREATE TABLE IF NOT EXISTS "etchbi_model_check"."gold.daily_kpis"' in sql
    assert "DROP" not in sql
    assert "GRANT" not in sql
    assert "CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_date" in sql
