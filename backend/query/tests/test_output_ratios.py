"""Tests for ratio_output_columns detection from SQL AST."""

from __future__ import annotations

import pytest

from backend.query.output_ratios import ratio_output_columns

LIVE_S2D_SQL_1 = """
SELECT squad,
       SUM(signups) AS signups,
       SUM(ftd) AS ftds,
       SUM(ftd)::numeric / NULLIF(SUM(signups), 0) AS s2d
FROM "public"."gold.daily_kpis"
WHERE date >= '2026-08-01'::date
  AND date <= '2026-08-31'::date
  AND is_manual = false
GROUP BY squad
ORDER BY s2d DESC
"""

LIVE_S2D_SQL_2 = """
SELECT squad,
       SUM(signups) AS signups,
       SUM(ftd) AS ftd,
       SUM(ftd)::numeric / NULLIF(SUM(signups), 0) AS s2d
FROM "public"."gold.daily_kpis"
WHERE date >= DATE '2026-08-01' AND date <= DATE '2026-08-31'
  AND is_manual = false
GROUP BY squad
ORDER BY s2d DESC
"""

LIVE_S2D_SQL_3 = """
SELECT squad,
       SUM(signups) AS signups,
       SUM(ftd) AS ftd,
       SUM(ftd)::numeric / NULLIF(SUM(signups), 0) AS s2d
FROM "public"."gold.daily_kpis"
WHERE date >= DATE '2026-08-01'
  AND date <= DATE '2026-08-31'
  AND is_manual = false
GROUP BY squad
ORDER BY s2d DESC
"""

REVENUE_SQL = """
SELECT SUM(cpa)+SUM(rs)+SUM(sls)+SUM(adj) AS total_revenue
FROM "public"."gold.daily_kpis"
WHERE date >= DATE '2026-08-01' AND date <= DATE '2026-08-31'
"""

ROUND_PCT_SQL = """
SELECT round(100.0 * sum(ftd) / nullif(sum(signups), 0), 2) AS s2d_pct
FROM "public"."gold.daily_kpis"
"""

CTE_SQL = """
WITH b AS (
    SELECT squad, sum(ftd)::numeric / nullif(sum(signups), 0) AS s2d
    FROM data
    GROUP BY squad
)
SELECT squad, s2d FROM b
"""

SIGNUPS_SQL = "SELECT sum(signups) AS signups FROM data"


@pytest.mark.parametrize(
    "sql, expected",
    [
        (LIVE_S2D_SQL_1, frozenset({"s2d"})),
        (LIVE_S2D_SQL_2, frozenset({"s2d"})),
        (LIVE_S2D_SQL_3, frozenset({"s2d"})),
        (ROUND_PCT_SQL, frozenset({"s2d_pct"})),
        (CTE_SQL, frozenset({"s2d"})),
        (REVENUE_SQL, frozenset()),
        (SIGNUPS_SQL, frozenset()),
        ("UNPARSABLE NOT SQL", frozenset()),
        ("", frozenset()),
    ],
)
def test_ratio_output_columns(sql: str, expected: frozenset[str]) -> None:
    assert ratio_output_columns(sql) == expected
