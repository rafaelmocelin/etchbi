from __future__ import annotations

import pytest

from backend.query.predicate_injector import (
    Predicate,
    inject_predicates,
    validate_scalar_expression,
)
from backend.shared.errors import ParameterInjectionError


@pytest.mark.parametrize(
    ("pin_sql", "predicates", "table_name", "expected_substrings", "expected_applied"),
    [
        pytest.param(
            "SELECT COUNT(*) AS total_orders FROM orders",
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["FROM orders WHERE region = 'apac'"],
            ("region",),
            id="simple_select",
        ),
        pytest.param(
            "SELECT SUM(total) FROM orders WHERE status = 'shipped'",
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["WHERE status = 'shipped' AND region = 'apac'"],
            ("region",),
            id="existing_where",
        ),
        pytest.param(
            (
                "SELECT date_trunc('day', ordered_at) AS day, "
                "SUM(total) FROM orders GROUP BY day"
            ),
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["FROM orders WHERE region = 'apac' GROUP BY day"],
            ("region",),
            id="group_by",
        ),
        pytest.param(
            (
                "WITH daily AS (SELECT total, region FROM orders) "
                "SELECT SUM(total) FROM daily"
            ),
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["WITH daily AS (SELECT total, region FROM orders WHERE region = 'apac')"],
            ("region",),
            id="cte_body",
        ),
        pytest.param(
            "SELECT AVG(x) FROM (SELECT total AS x, region FROM orders) AS s",
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["FROM (SELECT total AS x, region FROM orders WHERE region = 'apac') AS s"],
            ("region",),
            id="subquery_in_from",
        ),
        pytest.param(
            "SELECT ordered_at, revenue FROM orders",
            [
                Predicate(column="ordered_at", op=">=", value="2026-05-01"),
                Predicate(column="ordered_at", op="<", value="2026-06-01"),
            ],
            "orders",
            ["ordered_at >= '2026-05-01'", "ordered_at < '2026-06-01'"],
            ("ordered_at",),
            id="date_range",
        ),
        pytest.param(
            'SELECT "region count" FROM orders /* GROUP BY day */',
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["SELECT \"region count\" FROM orders WHERE region = 'apac'"],
            ("region",),
            id="quoted_identifier_and_comment",
        ),
        pytest.param(
            "SeLeCt total\nFROM orders\nWHERE status = 'shipped'",
            [Predicate(column="region", op="=", value="apac")],
            "orders",
            ["FROM orders WHERE status = 'shipped' AND region = 'apac'"],
            ("region",),
            id="mixed_case_multiline",
        ),
        pytest.param(
            "SELECT COUNT(*) FROM orders",
            [Predicate(column="region", op="=", value="apac")],
            "customers",
            ["SELECT COUNT(*) FROM orders"],
            (),
            id="target_table_absent",
        ),
        pytest.param(
            "SELECT COUNT(*) AS total_orders FROM orders",
            [Predicate(column="operator", op="in", values=("duckyluck",))],
            "orders",
            ["FROM orders WHERE operator IN ('duckyluck')"],
            ("operator",),
            id="in_single_value",
        ),
        pytest.param(
            "SELECT COUNT(*) AS total_orders FROM orders",
            [Predicate(column="operator", op="in", values=("duckyluck", "bovada"))],
            "orders",
            ["FROM orders WHERE operator IN ('duckyluck', 'bovada')"],
            ("operator",),
            id="in_multiple_values",
        ),
        pytest.param(
            "SELECT COUNT(*) FROM orders",
            [Predicate(column="operator", op="in", values=("o'brien", "bovada"))],
            "orders",
            ["FROM orders WHERE operator IN ('o''brien', 'bovada')"],
            ("operator",),
            id="in_value_with_quote_survives_raw_stream",
        ),
        pytest.param(
            "SELECT SUM(total) FROM orders WHERE status = 'shipped'",
            [Predicate(column="operator", op="in", values=("duckyluck", "bovada"))],
            "orders",
            ["WHERE status = 'shipped' AND operator IN ('duckyluck', 'bovada')"],
            ("operator",),
            id="in_with_existing_where",
        ),
        pytest.param(
            "SELECT operator, SUM(clicks) AS clicks FROM orders GROUP BY operator",
            [
                Predicate(column="region", op="=", value="apac"),
                Predicate(column="operator", op="in", values=("duckyluck", "bovada")),
            ],
            "orders",
            ["WHERE region = 'apac' AND operator IN ('duckyluck', 'bovada')"],
            ("region", "operator"),
            id="mixed_equality_and_in",
        ),
    ],
)
def test_inject_predicates_rewrites_supported_sql_shapes(
    pin_sql: str,
    predicates: list[Predicate],
    table_name: str,
    expected_substrings: list[str],
    expected_applied: tuple[str, ...],
) -> None:
    result = inject_predicates(pin_sql, predicates, table_name=table_name)

    assert result.applied_columns == expected_applied
    assert result.skipped_columns == tuple(
        predicate.column
        for predicate in predicates
        if predicate.column not in expected_applied
    )
    for expected_substring in expected_substrings:
        assert expected_substring in result.rewritten_sql


def test_inject_predicates_qualifies_columns_with_matching_alias() -> None:
    result = inject_predicates(
        "SELECT o.region FROM orders o JOIN customers c ON c.id = o.customer_id",
        [Predicate(column="region", op="=", value="apac")],
        table_name="orders",
    )

    assert result.applied_columns == ("region",)
    assert "WHERE o.region = 'apac'" in result.rewritten_sql


_PIVOT_ROLLUP_SQL = (
    "SELECT sitemap, operator, SUM(clicks) AS clicks, SUM(ftds) AS ftds, "
    "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0) AS c2d, "
    "CASE WHEN GROUPING(sitemap) = 1 THEN 'total' "
    "WHEN GROUPING(operator) = 1 THEN 'subtotal' ELSE 'detail' END AS row_role "
    "FROM orders GROUP BY ROLLUP (sitemap, operator)"
)


def test_in_filter_on_rollup_pin_injects_before_aggregation() -> None:
    """Core decision #2 (ADR 0003): filters compose pre-aggregation.

    The IN predicate must land in the WHERE of the statement that reads the
    dataset table — before GROUP BY ROLLUP — so detail rows, subtotals, AND
    the grand total all recompute without the filtered-out operators.
    """
    result = inject_predicates(
        _PIVOT_ROLLUP_SQL,
        [Predicate(column="operator", op="in", values=("duckyluck", "bovada"))],
        table_name="orders",
    )

    assert result.applied_columns == ("operator",)
    assert (
        "FROM orders WHERE operator IN ('duckyluck', 'bovada') "
        "GROUP BY ROLLUP (sitemap, operator)"
    ) in result.rewritten_sql


def test_in_filter_on_wrapped_rollup_pin_injects_into_inner_statement() -> None:
    """A subquery-wrapped pivot still gets the predicate pre-aggregation.

    Only the inner SelectStmt references the dataset table, so injection must
    land in the inner WHERE (recomputing totals) and never on the outer
    wrapper (which would merely drop already-aggregated rows).
    """
    wrapped_sql = f"SELECT * FROM ({_PIVOT_ROLLUP_SQL}) AS _t"

    result = inject_predicates(
        wrapped_sql,
        [Predicate(column="operator", op="in", values=("duckyluck", "bovada"))],
        table_name="orders",
    )

    assert result.applied_columns == ("operator",)
    assert (
        "FROM orders WHERE operator IN ('duckyluck', 'bovada') "
        "GROUP BY ROLLUP (sitemap, operator)"
    ) in result.rewritten_sql
    assert "AS _t WHERE" not in result.rewritten_sql


@pytest.mark.parametrize(
    "expression_sql",
    [
        pytest.param("MAX(position)", id="most_recent"),
        pytest.param("AVG(position)", id="average"),
        pytest.param("MIN(position)", id="lowest"),
    ],
)
def test_validate_scalar_expression_accepts_pure_scalar_expressions(
    expression_sql: str,
) -> None:
    # The save-time gate must not reject a valid expression.
    validate_scalar_expression(expression_sql)


@pytest.mark.parametrize(
    "expression_sql",
    [
        pytest.param("(SELECT count(*) FROM users)", id="cross_table_subquery"),
        pytest.param("MAX(position) FROM users", id="stray_from"),
        pytest.param("AVG(position); DROP TABLE orders", id="second_statement"),
        pytest.param("pg_sleep(5)", id="disallowed_function"),
    ],
)
def test_validate_scalar_expression_rejects_unsafe_expressions(
    expression_sql: str,
) -> None:
    # The save-time gate rejects before the expression is ever persisted.
    with pytest.raises(ParameterInjectionError):
        validate_scalar_expression(expression_sql)


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"column": "c", "op": "in"}, id="in_requires_values"),
        pytest.param({"column": "c", "op": "in", "values": ()}, id="in_empty_values"),
        pytest.param(
            {"column": "c", "op": "in", "value": "x", "values": ("x",)},
            id="in_rejects_scalar_value",
        ),
        pytest.param({"column": "c", "op": "="}, id="equality_requires_value"),
        pytest.param(
            {"column": "c", "op": "=", "value": "x", "values": ("x",)},
            id="equality_rejects_values_tuple",
        ),
    ],
)
def test_predicate_construction_rejects_mismatched_shapes(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        Predicate(**kwargs)  # type: ignore[arg-type]


def test_inject_predicates_never_removes_a_condition_the_model_wrote() -> None:
    sql = "SELECT SUM(ftd) FROM orders WHERE squad IN ('North', 'South')"

    result = inject_predicates(
        sql,
        [Predicate(column="squad", op="=", value="North")],
        table_name="orders",
    )

    assert "squad IN ('North', 'South')" in result.rewritten_sql
    assert "AND squad = 'North'" in result.rewritten_sql


def test_inject_predicates_qualifies_each_read_of_a_self_joined_table() -> None:
    result = inject_predicates(
        "SELECT a.ftd, b.ftd FROM orders a JOIN orders b ON a.day = b.day + 7",
        [Predicate(column="squad", op="=", value="North")],
        table_name="orders",
    )

    assert result.applied_columns == ("squad",)
    assert "a.squad = 'North'" in result.rewritten_sql
    assert "b.squad = 'North'" in result.rewritten_sql
