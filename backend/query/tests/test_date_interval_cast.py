from __future__ import annotations

import pytest

from backend.query.date_interval_cast import cast_untyped_date_interval_operands

FAILING_CHAT_SQL = (
    "SELECT SUM(cpa) + SUM(rs) + SUM(sls) + SUM(adj) AS total_revenue, "
    "SUM(CASE WHEN date >= '2026-08-06' - INTERVAL '30 days' "
    "AND date < '2026-08-06' THEN cpa + rs + sls + adj END) AS prior_revenue "
    'FROM "public"."gold.daily_kpis" '
    "WHERE date >= ('2026-09-04'::date - INTERVAL '29 days') "
    "AND date <= '2026-09-04'::date"
)


def _has_temporal_cast(sql: str, literal: str, type_name: str) -> bool:
    lowered = sql.lower()
    return (
        f"cast('{literal.lower()}' as {type_name})" in lowered
        or f"'{literal.lower()}'::{type_name}" in lowered
    )


def test_casts_the_failing_chat_date_minus_interval() -> None:
    rewritten = cast_untyped_date_interval_operands(FAILING_CHAT_SQL)

    assert rewritten != FAILING_CHAT_SQL
    assert _has_temporal_cast(rewritten, "2026-08-06", "date")
    assert "gold.daily_kpis" in rewritten
    assert "INTERVAL" in rewritten.upper() or "interval" in rewritten.lower()
    assert rewritten == cast_untyped_date_interval_operands(rewritten)


@pytest.mark.parametrize(
    ("sql", "literal", "type_name"),
    [
        ("SELECT '2026-08-06' + INTERVAL '1 day'", "2026-08-06", "date"),
        ("SELECT INTERVAL '30 days' + '2026-08-06'", "2026-08-06", "date"),
        (
            "SELECT '2026-08-06 00:00:00' - INTERVAL '1 hour'",
            "2026-08-06 00:00:00",
            "timestamp",
        ),
    ],
)
def test_casts_plus_and_swapped_interval_operands(
    sql: str, literal: str, type_name: str
) -> None:
    rewritten = cast_untyped_date_interval_operands(sql)
    assert rewritten != sql
    assert _has_temporal_cast(rewritten, literal, type_name)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT '2026-09-04'::date - INTERVAL '29 days'",
        "SELECT DATE '2026-08-06' - INTERVAL '30 days'",
        "SELECT CURRENT_DATE - INTERVAL '30 days'",
        "SELECT date - INTERVAL '30 days' FROM t",
        "SELECT '30 days' - INTERVAL '1 day'",
        "SELECT '2026-08-06' - '2026-07-01'",
        "SELECT 1",
    ],
)
def test_leaves_safe_and_non_date_forms_unchanged(sql: str) -> None:
    assert cast_untyped_date_interval_operands(sql) == sql


def test_unparseable_sql_is_returned_unchanged() -> None:
    sql = "not a select"
    assert cast_untyped_date_interval_operands(sql) == sql
