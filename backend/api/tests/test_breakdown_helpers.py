"""Breakdown helpers of the report-view routes: the selection is resolved and
refused early, a non-default column is redrawn from its chart, and display SQL
fills the chosen column. Pure: no database."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from backend.api.routes.dashboards import (
    _filled_sql,
    _parse_tile_breakdowns,
    _redraw_for_breakdown,
    _resolve_breakdown,
)
from backend.storage.pins import StoredPin
from backend.widgets.from_result import widget_from_result

DECLARATION: dict[str, object] = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}


def _pin(
    breakdown: dict[str, object] | None = None, sql: str = "SELECT 1"
) -> StoredPin:
    """A stored Pin carrying only what the breakdown helpers read."""
    return StoredPin(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        conversation_id=None,
        turn_id=None,
        title="Revenue by group",
        original_question="Revenue?",
        sql=sql,
        widget_spec={"widget": "tabular", "version": 1},
        prose=None,
        widget_catalog_version="v1",
        skill_version="v1",
        time_reference_mode="as_written",
        last_refreshed_at=None,
        last_refresh_started_at=None,
        last_result_rows=None,
        last_refresh_error=None,
        consecutive_failures=0,
        refresh_paused=False,
        soft_deleted_at=None,
        created_at=datetime(2026, 10, 28, tzinfo=UTC),
        created_by=None,
        dashboard_count=0,
        breakdown=breakdown,
    )


def test_no_choice_resolves_to_the_declared_default() -> None:
    spec, selected = _resolve_breakdown(_pin(DECLARATION), None)

    assert spec is not None
    assert selected == "region"


def test_a_declared_option_is_the_selection() -> None:
    _spec, selected = _resolve_breakdown(_pin(DECLARATION), "operator")

    assert selected == "operator"


def test_an_undeclared_column_falls_back_to_the_default() -> None:
    _spec, selected = _resolve_breakdown(_pin(DECLARATION), "salary")

    assert selected == "region"


def test_a_choice_on_a_view_without_a_declaration_is_ignored() -> None:
    assert _resolve_breakdown(_pin(None), "operator") == (None, None)


def test_no_choice_and_no_declaration_resolves_to_nothing() -> None:
    assert _resolve_breakdown(_pin(None), None) == (None, None)
    assert _resolve_breakdown(_pin(None), "") == (None, None)


def test_redraw_swaps_the_default_column_for_the_chosen_one() -> None:
    rows = [{"operator": "Acme", "cur": 5}, {"operator": "Beta", "cur": 9}]
    source = widget_from_result(
        [{"region": "North", "cur": 7}, {"region": "South", "cur": 3}],
        {"type": "bar", "x": "region", "y": ["cur"]},
        "Deposits by channel",
    )
    assert source is not None

    redrawn = _redraw_for_breakdown(
        source,
        rows,
        title="Deposits by channel",
        default_column="region",
        selected="operator",
    )

    assert redrawn is not None
    text = json.dumps(redrawn)
    assert "operator" in text
    assert "region" not in text


def test_redraw_without_a_usable_selection_draws_nothing() -> None:
    assert (
        _redraw_for_breakdown(
            {"widget": "table"},
            [{"operator": "Acme"}],
            title="t",
            default_column=None,
            selected="operator",
        )
        is None
    )


def test_display_sql_fills_the_chosen_column() -> None:
    sql = "SELECT {{breakdown}}, SUM(x) AS cur FROM orders GROUP BY {{breakdown}}"

    filled = _filled_sql(_pin(DECLARATION, sql), None, "operator")

    assert filled == (
        'SELECT "operator", SUM(x) AS cur FROM orders GROUP BY "operator"'
    )


def test_display_sql_without_a_selection_fills_the_default() -> None:
    sql = "SELECT {{breakdown}}, SUM(x) AS cur FROM orders GROUP BY {{breakdown}}"

    assert '"region"' in _filled_sql(_pin(DECLARATION, sql), None, None)


def test_tile_breakdown_query_params_are_parsed_per_tile() -> None:
    parsed = _parse_tile_breakdowns(["tile-a:operator", "tile-b: region "])

    assert parsed == {"tile-a": "operator", "tile-b": "region"}


@pytest.mark.parametrize("bad", ["no-colon", ":operator", "tile-a:"])
def test_a_malformed_tile_breakdown_param_is_a_400(bad: str) -> None:
    with pytest.raises(HTTPException) as raised:
        _parse_tile_breakdowns([bad])

    assert raised.value.status_code == 400
