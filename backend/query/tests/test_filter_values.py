from __future__ import annotations

import pytest
from sqlglot import exp

from backend.query.dialect import Dialect
from backend.query.filter_values import FILTER_VALUES_CAP, build_filter_values_sql
from backend.query.predicate_injector import Predicate
from backend.query.safety import validate_select_only
from backend.query.starrocks_safety import validate_select_only as validate_starrocks


def test_builds_distinct_ordered_capped_statement_without_predicates() -> None:
    sql = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[],
    )

    assert sql == (
        'SELECT DISTINCT "site_name" FROM "public"."orders"'
        ' WHERE "site_name" IS NOT NULL'
        ' ORDER BY "site_name" NULLS LAST'
        f" LIMIT {FILTER_VALUES_CAP + 1}"
    )


def test_upstream_predicates_narrow_the_value_list() -> None:
    sql = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[Predicate(column="site_tag", op="=", value="OUSC")],
    )

    assert "SELECT DISTINCT site_name" in sql
    assert "site_name IS NOT NULL" in sql
    assert "site_tag = 'OUSC'" in sql
    assert f"LIMIT {FILTER_VALUES_CAP + 1}" in sql


def test_multi_value_upstream_predicate_uses_in_semantics() -> None:
    sql = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[
            Predicate(column="site_tag", op="in", values=("OUSC", "BTCGG")),
        ],
    )

    assert "site_tag IN ('OUSC', 'BTCGG')" in sql


def test_every_assembled_statement_passes_the_safety_harness() -> None:
    for predicates in (
        [],
        [Predicate(column="site_tag", op="=", value="OUSC")],
        [
            Predicate(column="site_tag", op="in", values=("a", "b")),
            Predicate(column="vertical", op="=", value="Casino"),
        ],
    ):
        sql = build_filter_values_sql(
            schema_name="public",
            table_name="orders",
            column="site_name",
            predicates=predicates,
        )
        validate_select_only(sql)


def test_hostile_identifiers_and_values_stay_quoted_data_not_sql() -> None:
    sql = build_filter_values_sql(
        schema_name=None,
        table_name='orders"; DROP TABLE x; --',
        column="col; DELETE FROM y",
        predicates=[],
    )

    # The hostile names are quoted identifiers inside a single SELECT — the
    # harness accepts exactly one SELECT statement, so nothing escaped.
    validate_select_only(sql)
    assert 'FROM "orders""; DROP TABLE x; --"' in sql

    hostile_value = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[
            Predicate(column="site_tag", op="=", value="x'; DELETE FROM y; --"),
        ],
    )
    validate_select_only(hostile_value)
    assert "DELETE" in hostile_value  # present only inside a string literal
    assert "site_tag = 'x''; DELETE FROM y; --'" in hostile_value


def test_custom_cap_is_reflected_as_cap_plus_one() -> None:
    sql = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[],
        cap=5,
    )

    assert sql.endswith("LIMIT 6")


def test_upstream_predicates_apply_to_the_target_relation() -> None:
    """Predicates must land on the dataset relation, not silently skip."""
    sql = build_filter_values_sql(
        schema_name="public",
        table_name="orders",
        column="site_name",
        predicates=[
            Predicate(column="site_tag", op="=", value="OUSC"),
            Predicate(column="vertical", op="=", value="Casino"),
        ],
    )

    assert "site_tag = 'OUSC'" in sql
    assert "vertical = 'Casino'" in sql


def test_in_predicate_requires_values() -> None:
    with pytest.raises(ValueError):
        Predicate(column="site_tag", op="in", values=())


def test_starrocks_filter_values_quote_names_and_round_trip_selected_values() -> None:
    values = ("north/south", "back\\slash", "back\\'quote; --")
    sql = build_filter_values_sql(
        schema_name="gold",
        table_name="daily`kpis",
        column="site`name",
        predicates=[
            Predicate(column="site`name", op="in", values=values),
            Predicate(column="squad", op="=", value="O'Neil"),
        ],
        dialect=Dialect.STARROCKS,
        cap=5,
    )

    query = validate_starrocks(sql)
    assert query.expressions[0].name == "site`name"
    table, selection = query.find(exp.Table), query.find(exp.In)
    assert table and table.name == "daily`kpis"
    assert selection and tuple(value.name for value in selection.expressions) == values
    assert "O'Neil" in [value.name for value in query.find_all(exp.Literal)]
    assert query.args["limit"].expression.name == "6"
    assert query.args["order"].expressions[0].this.name == "site`name"
    null_check = query.find(exp.Is)
    assert null_check and isinstance(null_check.expression, exp.Null)
