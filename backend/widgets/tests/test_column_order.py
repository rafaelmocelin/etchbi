"""Column-order permutation is presentation only: same keys, same payloads."""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from backend.shared.errors import WidgetSpecError
from backend.widgets.column_order import column_keys, reorder_widget_columns


def _columns(spec: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw = spec["columns"]
    assert isinstance(raw, list)
    columns: list[Mapping[str, object]] = []
    for column in raw:
        assert isinstance(column, Mapping)
        columns.append(column)
    return columns


def _tabular(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Table",
        "title": "Operators",
        "columns": [
            {"key": "operator", "label": "Operator", "type": "string"},
            {
                "key": "ftds",
                "label": "FTDs",
                "type": "number",
                "format": "number",
            },
            {"key": "rate", "label": "Rate", "type": "number", "kind": "percent"},
        ],
        "rows": [{"operator": "A", "ftds": 12, "rate": 0.08}],
    }
    spec.update(overrides)
    return spec


def test_reorder_permutes_columns_and_leaves_everything_else() -> None:
    original = _tabular()
    reordered = reorder_widget_columns(original, ["rate", "operator", "ftds"])

    assert [column["key"] for column in _columns(reordered)] == [
        "rate",
        "operator",
        "ftds",
    ]
    assert _columns(reordered)[0]["kind"] == "percent"
    assert _columns(reordered)[2]["format"] == "number"
    assert reordered["rows"] == original["rows"]
    assert reordered["title"] == original["title"]
    assert _columns(original)[0]["key"] == "operator"


def test_identity_permutation_is_a_no_op_copy() -> None:
    original = _tabular()
    keys = column_keys(original)
    reordered = reorder_widget_columns(original, keys)
    assert [column["key"] for column in _columns(reordered)] == keys
    assert reordered["rows"] is original["rows"]


def test_rejects_missing_or_extra_keys() -> None:
    spec = _tabular()
    with pytest.raises(WidgetSpecError, match="permutation"):
        reorder_widget_columns(spec, ["operator", "ftds"])
    with pytest.raises(WidgetSpecError, match="permutation"):
        reorder_widget_columns(spec, ["operator", "ftds", "rate", "extra"])
    with pytest.raises(WidgetSpecError, match="permutation"):
        reorder_widget_columns(spec, ["operator", "ftds", "clicks"])


def test_rejects_non_table_widgets() -> None:
    with pytest.raises(WidgetSpecError, match="table"):
        column_keys({"widget": "single_number", "version": 1, "value": "1"})
    with pytest.raises(WidgetSpecError, match="table"):
        reorder_widget_columns(
            {"widget": "prose", "version": 1, "markdown": "Hi"},
            ["a"],
        )


def test_pivot_reorders_value_columns_and_keeps_group_key() -> None:
    spec: dict[str, object] = {
        "widget": "pivot_table",
        "version": 1,
        "eyebrow": "Pivot",
        "title": "By page type",
        "group_key": "page_type",
        "columns": [
            {"key": "clicks", "label": "Clicks", "format": "integer"},
            {"key": "ftds", "label": "FTDs", "format": "integer"},
        ],
        "rows": [],
    }
    reordered = reorder_widget_columns(spec, ["ftds", "clicks"])
    assert reordered["group_key"] == "page_type"
    assert [column["key"] for column in _columns(reordered)] == ["ftds", "clicks"]
