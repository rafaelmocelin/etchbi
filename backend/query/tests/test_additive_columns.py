from __future__ import annotations

from decimal import Decimal

import pytest

from backend.query.additive_columns import (
    additive_output_columns,
    column_totals,
    covers_every_group,
    plain_number,
    share_columns,
    share_ratio_columns,
)

TABLE = '"gold"."daily_kpis"'


def test_the_journey_query_total_is_additive() -> None:
    sql = (
        "SELECT date_trunc('week', date)::date AS week_start, "
        "SUM(cpa) + SUM(rs) + SUM(sls) + SUM(adj) AS total_revenue "
        f"FROM {TABLE} WHERE date >= DATE '2026-08-01' AND date < DATE '2026-09-01' "
        "AND NOT manual GROUP BY 1 ORDER BY 1"
    )
    assert additive_output_columns(sql) == {"total_revenue"}


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (
            f"SELECT date, SUM(signups) AS signups FROM {TABLE} GROUP BY date",
            {"signups"},
        ),
        (
            f"SELECT squad, COUNT(*) AS rows_n, COUNT(ftd) AS ftds FROM {TABLE} "
            "GROUP BY squad",
            {"rows_n", "ftds"},
        ),
        (
            f"SELECT squad, SUM(x) FILTER (WHERE manual) AS manual_x FROM {TABLE} "
            "GROUP BY squad",
            {"manual_x"},
        ),
        (
            f"SELECT squad, SUM(a) - SUM(b) AS net FROM {TABLE} GROUP BY squad",
            {"net"},
        ),
        (
            f"SELECT squad, 100 * SUM(a) AS scaled, SUM(a) * 0.5 AS half "
            f"FROM {TABLE} GROUP BY squad",
            {"scaled", "half"},
        ),
        (
            f"SELECT squad, COALESCE(SUM(a), 0)::numeric AS a FROM {TABLE} "
            "GROUP BY squad",
            {"a"},
        ),
        # Unaliased aggregates are named after the function, as in the result.
        (
            f"SELECT squad, SUM(a), COUNT(*) FROM {TABLE} GROUP BY squad",
            {"sum", "count"},
        ),
        ('SELECT squad, SUM(a) AS "Total A" FROM t GROUP BY squad', {"total a"}),
    ],
)
def test_additive_columns(sql: str, expected: set[str]) -> None:
    assert additive_output_columns(sql) == expected


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT squad, SUM(a) / SUM(b) AS rate FROM {TABLE} GROUP BY squad",
        f"SELECT squad, AVG(a) AS mean FROM {TABLE} GROUP BY squad",
        f"SELECT squad, MIN(a) AS low, MAX(a) AS high FROM {TABLE} GROUP BY squad",
        f"SELECT squad, COUNT(DISTINCT user_id) AS users FROM {TABLE} GROUP BY squad",
        f"SELECT squad, SUM(DISTINCT a) AS a FROM {TABLE} GROUP BY squad",
        f"SELECT squad, SUM(a) OVER () AS grand FROM {TABLE} GROUP BY squad, a",
        f"SELECT squad, CASE WHEN SUM(a) > 0 THEN 1 END AS flag FROM {TABLE} "
        "GROUP BY squad",
        f"SELECT squad, ROUND(SUM(a), 2) AS a FROM {TABLE} GROUP BY squad",
        f"SELECT squad, SUM(a)::bigint AS a FROM {TABLE} GROUP BY squad",
        f"SELECT squad, SUM(a) + 5 AS a FROM {TABLE} GROUP BY squad",
        f"SELECT squad FROM {TABLE} GROUP BY squad",
        # Two columns under one name are one key in a row.
        f"SELECT SUM(a) AS n, COUNT(*) AS n FROM {TABLE} GROUP BY squad",
    ],
)
def test_columns_that_do_not_add_up_are_excluded(sql: str) -> None:
    assert additive_output_columns(sql) == frozenset()


@pytest.mark.parametrize(
    "sql",
    [
        # Its rows already hold the totals.
        f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY ROLLUP (squad)",
        f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY CUBE (squad)",
        f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY GROUPING SETS ((squad), ())",
        (
            f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY squad "
            f"UNION ALL SELECT 'Total', SUM(a) FROM {TABLE}"
        ),
        # No GROUP BY: one row, or rows that are not groups.
        f"SELECT SUM(a) AS a FROM {TABLE}",
        f"SELECT date, a FROM {TABLE}",
        # A select on top of a grouped CTE that changes which rows there are.
        (
            f"WITH w AS (SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY squad) "
            "SELECT squad, a FROM w WHERE a > 5"
        ),
        (
            f"WITH w AS (SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY squad) "
            "SELECT DISTINCT a FROM w"
        ),
        # A CTE of raw rows: its columns are not groups.
        f"WITH w AS (SELECT squad, a FROM {TABLE}) SELECT squad, a FROM w",
        "SELECT SUM(",
        "",
        "INSERT INTO t VALUES (1)",
    ],
)
def test_queries_whose_rows_are_not_plain_groups_have_no_additive_columns(
    sql: str,
) -> None:
    assert additive_output_columns(sql) == frozenset()


def test_a_cte_feeding_a_grouped_select_still_reads_the_top_level_columns() -> None:
    sql = (
        f"WITH w AS (SELECT * FROM {TABLE} WHERE NOT manual) "
        "SELECT squad, SUM(a) AS a FROM w GROUP BY squad"
    )
    assert additive_output_columns(sql) == {"a"}


def test_a_select_passing_a_grouped_cte_on_row_for_row_keeps_its_totals() -> None:
    # RB-10: the model added a week-over-week column on top of its weekly sums,
    # lost the totals, and added the weeks in its head ($3.50M for $4.78M).
    sql = (
        "WITH agg AS (SELECT date_trunc('week', date)::date AS week_start, "
        f"SUM(cpa) + SUM(rs) AS rev FROM {TABLE} GROUP BY 1) "
        "SELECT week_start, rev AS week_rev, LAG(rev) OVER (ORDER BY week_start) "
        "AS prev_week_rev, rev / LAG(rev) OVER (ORDER BY week_start) - 1 AS wow "
        "FROM agg ORDER BY week_start"
    )
    assert additive_output_columns(sql) == {"week_rev"}
    assert covers_every_group(sql) is True

    subquery = (
        f"SELECT w.squad, w.a FROM (SELECT squad, SUM(a) AS a FROM {TABLE} "
        "GROUP BY squad) w"
    )
    assert additive_output_columns(subquery) == {"a"}

    # The grouped source's own LIMIT makes the rows a subset.
    limited = (
        f"WITH w AS (SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY squad "
        "ORDER BY a DESC LIMIT 3) SELECT squad, a FROM w"
    )
    assert additive_output_columns(limited) == {"a"}
    assert covers_every_group(limited) is False


SQL = f"SELECT squad, SUM(a) AS a, AVG(b) AS b FROM {TABLE} GROUP BY squad"


def test_totals_sum_all_rows_exactly() -> None:
    rows = [
        {"squad": "N", "a": Decimal("0.10"), "b": Decimal("1")},
        {"squad": "S", "a": Decimal("0.20"), "b": Decimal("2")},
        {"squad": "E", "a": Decimal("1000000.01"), "b": Decimal("3")},
    ]
    assert column_totals(SQL, rows) == {"a": 1000000.31}


def test_whole_totals_are_integers_and_mixed_numbers_add() -> None:
    rows = [{"squad": "N", "a": 2}, {"squad": "S", "a": Decimal("3.0")}]
    totals = column_totals(f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1", rows)
    assert totals == {"a": 5}
    assert isinstance(totals["a"], int)


def test_totals_need_two_rows_and_an_additive_column() -> None:
    assert column_totals(SQL, [{"squad": "N", "a": 1, "b": 2}]) == {}
    assert column_totals(SQL, []) == {}
    rows = [{"squad": "N", "b": 1}, {"squad": "S", "b": 2}]
    assert (
        column_totals(f"SELECT squad, AVG(b) AS b FROM {TABLE} GROUP BY squad", rows)
        == {}
    )


def test_a_column_with_a_non_number_is_left_out_and_nulls_are_skipped() -> None:
    sql = f"SELECT squad, SUM(a) AS a, SUM(b) AS b, SUM(c) AS c FROM {TABLE} GROUP BY 1"
    rows: list[dict[str, object]] = [
        {"squad": "N", "a": 1, "b": 1, "c": None},
        {"squad": "S", "a": "2", "b": None, "c": None},
        {"squad": "E", "a": 3, "b": 4, "c": None},
    ]
    assert column_totals(sql, rows) == {"b": 5}


def test_totals_match_column_names_case_insensitively() -> None:
    rows = [{"Total A": 1}, {"Total A": 2}]
    sql = 'SELECT squad, SUM(a) AS "Total A" FROM t GROUP BY squad'
    assert column_totals(sql, rows) == {"Total A": 3}


def test_plain_number_matches_how_the_model_reads_decimals() -> None:
    assert plain_number(Decimal("12.0")) == 12
    assert isinstance(plain_number(Decimal("12.0")), int)
    assert plain_number(Decimal("12.5")) == 12.5


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY squad", True),
        (f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1 ORDER BY 2 DESC", True),
        (f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1 LIMIT 10", False),
        (f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1 OFFSET 2", False),
        (
            f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1 "
            "ORDER BY 2 DESC FETCH FIRST 3 ROWS ONLY",
            False,
        ),
        (
            f"SELECT squad, SUM(a) AS a FROM {TABLE} GROUP BY 1 HAVING SUM(a) > 5",
            False,
        ),
        # Only the outermost select counts: a LIMIT inside a CTE or subquery does not.
        (
            f"WITH x AS (SELECT * FROM {TABLE} LIMIT 100) "
            "SELECT squad, SUM(a) AS a FROM x GROUP BY 1",
            True,
        ),
        (
            f"SELECT squad, SUM(a) AS a FROM (SELECT * FROM {TABLE} LIMIT 9) s "
            "GROUP BY 1",
            True,
        ),
        ("SELECT squad FROM t UNION ALL SELECT squad FROM u", False),
        ("SELECT 1; SELECT 2", False),
        ("SELECT FROM WHERE (", False),
        ("", False),
    ],
)
def test_a_query_covers_every_group_unless_its_top_level_select_cuts_rows(
    sql: str, expected: bool
) -> None:
    assert covers_every_group(sql) is expected


GROUPED = f"SELECT squad, SUM(a) AS a, SUM(b) AS b FROM {TABLE} GROUP BY squad"


def test_every_total_column_of_a_full_grouped_result_may_carry_shares() -> None:
    rows = [{"squad": "N", "a": 1, "b": 0}, {"squad": "S", "a": 3, "b": 5}]
    totals = column_totals(GROUPED, rows)
    assert share_columns(GROUPED, rows, totals) == ["a", "b"]


def test_no_shares_when_the_rows_may_be_a_subset() -> None:
    rows = [{"squad": "N", "a": 1, "b": 2}, {"squad": "S", "a": 3, "b": 5}]
    totals = column_totals(GROUPED, rows)
    assert share_columns(GROUPED + " LIMIT 2", rows, totals) == []
    assert share_columns(GROUPED + " HAVING SUM(a) > 0", rows, totals) == []


def test_a_column_with_a_negative_value_or_a_zero_total_gets_no_shares() -> None:
    rows = [{"squad": "N", "a": 4, "b": -1}, {"squad": "S", "a": 0, "b": 3}]
    totals = column_totals(GROUPED, rows)
    assert share_columns(GROUPED, rows, totals) == ["a"]

    zero = [{"squad": "N", "a": 0, "b": 1}, {"squad": "S", "a": 0, "b": 1}]
    assert share_columns(GROUPED, zero, column_totals(GROUPED, zero)) == ["b"]


def test_nulls_do_not_disqualify_a_column_but_text_does() -> None:
    rows: list[dict[str, object]] = [
        {"squad": "N", "a": 2, "b": None},
        {"squad": "S", "a": None, "b": 3},
        {"squad": "E", "a": 2, "b": 1},
    ]
    assert share_columns(GROUPED, rows, {"a": 4, "b": 4}) == ["a", "b"]
    assert share_columns(GROUPED, [{"a": "x"}, {"a": 1}], {"a": 1}) == []


def test_no_totals_means_no_shares() -> None:
    assert share_columns(GROUPED, [{"squad": "N", "a": 1}], {}) == []


# --- a share of the total over the returned rows (RB-11) --------------------

TOP_SITES = (
    "SELECT site, SUM(cpa) + SUM(rs) AS rev, "
    "(SUM(cpa) + SUM(rs)) / SUM(SUM(cpa) + SUM(rs)) OVER () AS share "
    f"FROM {TABLE} GROUP BY site ORDER BY rev DESC LIMIT 10"
)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (TOP_SITES, {"share"}),
        (
            "SELECT site, SUM(x)::numeric / NULLIF(SUM(SUM(x)) OVER (), 0) AS share "
            f"FROM {TABLE} GROUP BY site LIMIT 10",
            {"share"},
        ),
        (
            f"WITH a AS (SELECT site, SUM(x) AS rev FROM {TABLE} GROUP BY site) "
            "SELECT site, rev, rev / SUM(rev) OVER () AS share FROM a "
            "ORDER BY rev DESC LIMIT 5",
            {"share"},
        ),
        # Shares within a partition, or of another expression, are not one
        # share of one total.
        (
            "SELECT site, SUM(x) / SUM(SUM(x)) OVER (PARTITION BY region) AS share "
            f"FROM {TABLE} GROUP BY site, region LIMIT 3",
            set(),
        ),
        (
            "SELECT site, SUM(x) / SUM(SUM(y)) OVER () AS share "
            f"FROM {TABLE} GROUP BY site LIMIT 3",
            set(),
        ),
        (f"SELECT site, SUM(a) / SUM(b) AS rate FROM {TABLE} GROUP BY site", set()),
        ("SELECT FROM WHERE (", set()),
    ],
)
def test_a_share_of_the_whole_is_recognised(sql: str, expected: set[str]) -> None:
    assert share_ratio_columns(sql) == expected


def test_the_top_rows_combined_share_is_a_total_of_the_returned_rows() -> None:
    # RB-10: "82.4% of the $4.51M total" for the top 10 sites (77.8% of $4.78M).
    rows = [
        {"site": "a", "rev": Decimal("647710.61"), "share": Decimal("0.5")},
        {"site": "b", "rev": Decimal("557029.38"), "share": Decimal("0.278")},
    ]
    assert column_totals(TOP_SITES, rows) == {"rev": 1204739.99, "share": 0.778}


def test_a_share_over_every_group_gets_no_total_and_no_shares_of_its_own() -> None:
    every_group = TOP_SITES.replace(" ORDER BY rev DESC LIMIT 10", "")
    rows = [
        {"site": "a", "rev": 3, "share": Decimal("0.6")},
        {"site": "b", "rev": 2, "share": Decimal("0.4")},
    ]
    totals = column_totals(every_group, rows)
    assert totals == {"rev": 5}
    assert share_columns(every_group, rows, totals) == ["rev"]
