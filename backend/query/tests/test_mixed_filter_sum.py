"""`mixed_filter_sum`: a sum that adds FILTERed and unfiltered aggregates (RB-5).

A FILTER applies only to the aggregate right before it, so
`SUM(a) + SUM(b) FILTER (WHERE ...)` reads every row for `SUM(a)`.
"""

import pytest

from backend.query.safety import mixed_filter_sum


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT SUM(a) + SUM(b) FILTER (WHERE d >= DATE '2026-08-01') FROM t",
            id="two-terms",
        ),
        pytest.param(
            "SELECT SUM(a) + SUM(b) + SUM(c) FILTER (WHERE d > 1) FROM t",
            id="three-terms",
        ),
        pytest.param(
            "SELECT SUM(a) FILTER (WHERE x) + SUM(b) + SUM(c) FILTER (WHERE y) FROM t",
            id="filtered-around-an-unfiltered",
        ),
        pytest.param(
            "SELECT CASE WHEN k THEN SUM(a) + SUM(b) FILTER (WHERE d > 1) END FROM t",
            id="inside-a-case",
        ),
        pytest.param(
            "SELECT (SELECT SUM(a) + SUM(b) FILTER (WHERE d > 1) FROM t) FROM u",
            id="inside-a-subquery",
        ),
        pytest.param(
            "SELECT COALESCE(SUM(a), 0) + SUM(b) FILTER (WHERE d > 1) FROM t",
            id="coalesce-wrapped",
        ),
        pytest.param(
            "SELECT SUM(a)::numeric + SUM(b) FILTER (WHERE d > 1) FROM t",
            id="cast-wrapped",
        ),
        pytest.param(
            "SELECT NULLIF(SUM(a), 0) + SUM(b) FILTER (WHERE d > 1) FROM t",
            id="nullif-wrapped",
        ),
        pytest.param(
            "SELECT COUNT(*) + COUNT(*) FILTER (WHERE d > 1) FROM t", id="count-star"
        ),
    ],
)
def test_a_sum_of_filtered_and_unfiltered_aggregates_is_flagged(sql: str) -> None:
    """At least one FILTERed and one unfiltered aggregate in a `+` chain is flagged."""
    found = mixed_filter_sum(sql)

    assert found is not None
    assert "FILTER" in found
    assert len(found) <= 200


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT SUM(a) FILTER (WHERE x) + SUM(b) FILTER (WHERE y) FROM t",
            id="every-term-filtered-even-differently",
        ),
        pytest.param("SELECT SUM(a) + SUM(b) FROM t", id="no-filter-at-all"),
        pytest.param(
            "SELECT SUM(a) - SUM(b) FILTER (WHERE d > 1) FROM t", id="minus-is-a-rest"
        ),
        pytest.param(
            "SELECT SUM(a) / SUM(b) FILTER (WHERE d > 1) FROM t",
            id="division-is-a-share",
        ),
        pytest.param(
            "SELECT SUM(a) * SUM(b) FILTER (WHERE d > 1) FROM t", id="multiplication"
        ),
        pytest.param(
            "SELECT SUM(a) OVER () + SUM(b) FILTER (WHERE d > 1) FROM t",
            id="window-function-is-not-counted",
        ),
        pytest.param(
            "SELECT 1 + SUM(x) FILTER (WHERE d > 1) FROM t",
            id="a-non-aggregate-plus-a-filtered-aggregate",
        ),
        pytest.param(
            "SELECT lower(a) || 'x', SUM(x) FILTER (WHERE d > 1) FROM t",
            id="not-a-plus-chain",
        ),
    ],
)
def test_other_shapes_are_not_flagged(sql: str) -> None:
    """`-`, `/`, `*`, windows, all-filtered and no-filter sums are legitimate."""
    assert mixed_filter_sum(sql) is None


def test_unparseable_sql_is_left_to_the_safety_harness() -> None:
    """A parse failure returns None; the harness reports parse errors itself."""
    assert mixed_filter_sum("SELECT (") is None


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT SUM(ftd)::numeric / NULLIF(SUM(signups) FILTER "
            "(WHERE date >= DATE '2026-08-01'), 0) FROM t",
            id="rb5-benchmark-miss",
        ),
        pytest.param(
            "SELECT SUM(a) / SUM(b) FILTER (WHERE d > 1) FROM t",
            id="plain",
        ),
        pytest.param(
            "SELECT 100.0 * SUM(a) / SUM(b) FILTER (WHERE d > 1) FROM t",
            id="scaled-numerator",
        ),
    ],
)
def test_flags_an_unfiltered_numerator_over_a_filtered_denominator(sql: str) -> None:
    """The FILTER covers only the denominator; the numerator reads every row."""
    from backend.query.safety import mixed_filter_ratio

    assert mixed_filter_ratio(sql) is not None


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT SUM(a) FILTER (WHERE d > 1) / SUM(a) FROM t", id="share-of-total"
        ),
        pytest.param(
            "SELECT SUM(a) FILTER (WHERE d > 1) / SUM(b) FILTER (WHERE d > 1) FROM t",
            id="both-filtered",
        ),
        pytest.param("SELECT SUM(a) / SUM(b) FROM t", id="neither-filtered"),
        pytest.param(
            "SELECT SUM(a) / NULLIF(COUNT(*), 0) FROM t", id="no-filter-anywhere"
        ),
        pytest.param("not sql at all", id="unparseable"),
    ],
)
def test_leaves_shares_and_consistent_ratios_alone(sql: str) -> None:
    """Shares of a total and ratios filtered alike on both sides are fine."""
    from backend.query.safety import mixed_filter_ratio

    assert mixed_filter_ratio(sql) is None
