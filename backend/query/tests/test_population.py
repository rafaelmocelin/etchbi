"""Which rows a report view counts (RB-11)."""

from __future__ import annotations

import pytest

from backend.query.population import (
    population_conditions,
    views_counting_different_rows,
)

TABLE = '"public"."gold.daily_kpis"'


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        # The squad view of RB-10, with and without the manual rows.
        (
            f"SELECT squad, SUM(ftd) FROM {TABLE} WHERE date >= {{{{period_start}}}} "
            "AND date < {{period_end}} AND is_manual = FALSE "
            "AND squad IN ('South Hub', 'North Hub') GROUP BY 1",
            ["is_manual = false", "squad in ('North Hub', 'South Hub')"],
        ),
        (
            f"SELECT squad, SUM(ftd) FROM {TABLE} "
            "WHERE date >= {{period_start}} AND date < {{period_end}} GROUP BY 1",
            [],
        ),
        # Equivalent forms read the same.
        (f"SELECT 1 FROM {TABLE} WHERE NOT is_manual", ["is_manual = false"]),
        (f"SELECT 1 FROM {TABLE} t WHERE t.is_manual IS FALSE", ["is_manual = false"]),
        (f"SELECT 1 FROM {TABLE} WHERE is_manual <> true", ["is_manual = false"]),
        (f"SELECT 1 FROM {TABLE} WHERE is_manual", ["is_manual = true"]),
        (
            f"SELECT 1 FROM {TABLE} WHERE source NOT IN ('b', 'a')",
            ["source not in ('a', 'b')"],
        ),
        # The conditions of the grouped CTE a select reads row for row.
        (
            f"WITH a AS (SELECT site, SUM(x) AS rev FROM {TABLE} "
            "WHERE is_manual = false GROUP BY site) "
            "SELECT site, rev FROM a ORDER BY rev DESC LIMIT 5",
            ["is_manual = false"],
        ),
        # Period conditions belong to the Period control.
        (
            f"SELECT 1 FROM {TABLE} WHERE d >= DATE '2026-08-01' "
            "AND d > now() - INTERVAL '7 days' AND squad = 'North Hub'",
            ["squad = 'North Hub'"],
        ),
        (f"SELECT SUM(x) FILTER (WHERE d >= {{{{period_start}}}}) FROM {TABLE}", []),
        ("SELECT FROM WHERE (", []),
        ("", []),
    ],
)
def test_a_views_own_conditions_on_its_rows(sql: str, expected: list[str]) -> None:
    assert population_conditions(sql) == expected


MANUAL_OUT = f"SELECT 1 FROM {TABLE} WHERE is_manual = false"
MANUAL_OUT_TOO = f"SELECT 2 FROM {TABLE} WHERE NOT is_manual"
EVERY_ROW = f"SELECT 3 FROM {TABLE}"


def test_the_view_without_the_others_condition_is_named() -> None:
    views = [("a", MANUAL_OUT), ("b", MANUAL_OUT_TOO), ("c", EVERY_ROW)]
    assert views_counting_different_rows(views) == ["c"]


def test_views_that_agree_are_not_named() -> None:
    agreeing = [("a", MANUAL_OUT), ("b", MANUAL_OUT_TOO)]
    assert views_counting_different_rows(agreeing) == []
    assert views_counting_different_rows([("a", MANUAL_OUT)]) == []


def test_with_no_shared_majority_every_view_is_named() -> None:
    assert views_counting_different_rows([("a", MANUAL_OUT), ("b", EVERY_ROW)]) == [
        "a",
        "b",
    ]


# AV-14: only conditions on the table's own rows count.
R2_VIEW = (
    "WITH p AS ("
    "SELECT (date - DATE '2026-07-01') / 7 AS bucket, 'Current' AS period, "
    f"SUM(cpa) AS revenue FROM {TABLE} "
    "WHERE date >= DATE '2026-07-01' AND date < DATE '2026-08-01' GROUP BY 1 "
    "UNION ALL "
    "SELECT (date - DATE '2026-06-01') / 7, 'Previous', SUM(cpa) "
    f"FROM {TABLE} "
    "WHERE date >= DATE '2026-06-01' AND date < DATE '2026-07-01' GROUP BY 1) "
    "SELECT a.bucket, a.revenue, b.revenue AS previous FROM p a "
    "LEFT JOIN p b ON a.bucket = b.bucket AND b.period = 'Previous' "
    "WHERE a.period = 'Current' ORDER BY a.bucket"
)
R2_OTHER_VIEW = R2_VIEW.replace("a.period = 'Current'", "a.period = 'Current' ")
R2_PREVIOUS_VIEW = R2_VIEW.replace(
    "WHERE a.period = 'Current'", "WHERE a.period = 'Previous'"
)
R2_MANUAL_OUT = R2_VIEW.replace(
    "WHERE date >= DATE '2026-07-01'",
    "WHERE is_manual = false AND date >= DATE '2026-07-01'",
).replace(
    "WHERE date >= DATE '2026-06-01'",
    "WHERE is_manual = false AND date >= DATE '2026-06-01'",
)


def test_a_label_the_query_computes_is_not_a_condition_on_the_rows() -> None:
    assert population_conditions(R2_VIEW) == []
    assert population_conditions(R2_PREVIOUS_VIEW) == []
    assert (
        views_counting_different_rows(
            [
                ("a", R2_VIEW),
                ("b", R2_OTHER_VIEW),
                ("c", R2_PREVIOUS_VIEW),
                ("d", EVERY_ROW),
            ]
        )
        == []
    )


def test_a_real_condition_inside_the_cte_still_makes_the_view_differ() -> None:
    assert population_conditions(R2_MANUAL_OUT) == ["is_manual = false"]
    views = [("a", R2_VIEW), ("b", R2_PREVIOUS_VIEW), ("c", R2_MANUAL_OUT)]
    assert views_counting_different_rows(views) == ["c"]


def test_union_branches_with_the_same_condition_count_it_once() -> None:
    sql = (
        f"SELECT 'x' AS k, SUM(v) FROM {TABLE} WHERE NOT is_manual "
        f"UNION ALL SELECT 'y', SUM(v) FROM {TABLE} WHERE is_manual = false"
    )
    assert population_conditions(sql) == ["is_manual = false"]


def test_a_computed_column_filtered_in_an_outer_query_is_not_a_condition() -> None:
    sql = (
        f"SELECT * FROM (SELECT squad, SUM(v) AS total FROM {TABLE} GROUP BY 1) s "
        "WHERE s.total > 100 AND squad = 'North Hub'"
    )
    assert population_conditions(sql) == []
    cte = (
        f"WITH t AS (SELECT squad, v * 2 AS twice FROM {TABLE}) "
        "SELECT * FROM t WHERE twice > 4"
    )
    assert population_conditions(cte) == []


def test_a_condition_in_a_subquery_over_the_table_counts() -> None:
    sql = (
        f"SELECT squad, SUM(v) FROM (SELECT * FROM {TABLE} WHERE is_manual = false) s "
        "GROUP BY 1"
    )
    assert population_conditions(sql) == ["is_manual = false"]


def test_a_condition_on_another_relations_column_is_not_the_tables() -> None:
    sql = f"SELECT 1 FROM {TABLE} t WHERE o.is_manual = false"
    assert population_conditions(sql) == []
