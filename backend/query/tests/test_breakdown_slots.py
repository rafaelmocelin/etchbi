"""The breakdown slot: the reader's chosen column, filled into the model's SQL."""

from __future__ import annotations

import pytest

from backend.query.breakdown_slots import (
    BreakdownSlotError,
    fill_breakdown,
    has_breakdown_slot,
    parse_breakdown_spec,
    selected_column,
)
from backend.query.dialect import Dialect
from backend.query.period_slots import PeriodSlotError, period_slots_in

DECLARED = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}
SQL = 'SELECT {{breakdown}}, SUM(ftd) AS ftd FROM "t" GROUP BY {{breakdown}}'


def test_the_default_column_fills_every_slot_quoted() -> None:
    assert fill_breakdown(SQL, DECLARED) == (
        'SELECT "region", SUM(ftd) AS ftd FROM "t" GROUP BY "region"'
    )


def test_a_declared_choice_fills_the_slot() -> None:
    assert '"operator"' in fill_breakdown(SQL, DECLARED, "operator")
    assert "{{" not in fill_breakdown(SQL, DECLARED, "operator")


def test_a_quoted_slot_is_filled_as_an_identifier() -> None:
    assert fill_breakdown("SELECT '{{ breakdown }}' FROM t", DECLARED) == (
        'SELECT "region" FROM t'
    )


def test_a_choice_that_is_not_declared_is_refused() -> None:
    with pytest.raises(BreakdownSlotError):
        fill_breakdown(SQL, DECLARED, 'region"; DROP TABLE t; --')


def test_sql_without_the_slot_is_unchanged_with_or_without_a_declaration() -> None:
    plain = "SELECT 1"
    assert fill_breakdown(plain, None) == plain
    assert fill_breakdown(plain, DECLARED, "operator") == plain


def test_the_slot_without_a_declaration_is_an_error_for_the_model() -> None:
    with pytest.raises(BreakdownSlotError, match="declares no `breakdown`"):
        fill_breakdown(SQL, None)


def test_a_breakdown_error_is_a_slot_error() -> None:
    assert issubclass(BreakdownSlotError, PeriodSlotError)


@pytest.mark.parametrize(
    "raw",
    [
        {"options": [{"column": "region"}], "default": "region"},
        {"options": [{"column": "a"}, {"column": "b"}], "default": "c"},
        {"options": [{"column": "a"}, {"column": "a"}], "default": "a"},
        {"options": [{"column": ""}, {"column": "b"}], "default": "b"},
        "region",
    ],
)
def test_a_malformed_declaration_is_an_error(raw: object) -> None:
    with pytest.raises(BreakdownSlotError):
        parse_breakdown_spec(raw)


def test_a_declaration_round_trips_as_json() -> None:
    spec = parse_breakdown_spec(DECLARED)
    assert spec is not None
    assert spec.as_json() == DECLARED
    assert spec.label_for("region") == "Region"
    assert spec.label_for("operator") is None


def test_selected_column_defaults_and_validates() -> None:
    spec = parse_breakdown_spec(DECLARED)
    assert spec is not None
    assert selected_column(spec, None) == "region"
    assert selected_column(spec, "operator") == "operator"
    with pytest.raises(BreakdownSlotError):
        selected_column(spec, "brand")


def test_the_breakdown_slot_is_not_a_period_slot() -> None:
    assert has_breakdown_slot(SQL)
    assert period_slots_in(SQL) == set()


def test_starrocks_fills_a_breakdown_as_a_quoted_identifier() -> None:
    declared = {
        "options": [{"column": "site`name"}, {"column": "operator"}],
        "default": "site`name",
    }
    sql = fill_breakdown(
        "SELECT '{{breakdown}}' FROM `t`", declared, dialect=Dialect.STARROCKS
    )
    assert sql == "SELECT `site``name` FROM `t`"
    Dialect.STARROCKS.check(sql)
    assert period_slots_in(SQL + " WHERE d >= {{period_start}}") == {"period_start"}
