from __future__ import annotations

from typing import cast

from backend.pin_refresh.shape_validator import validate_pin_shape


def test_validate_pin_shape_accepts_ranked_breakdown_rows() -> None:
    result = validate_pin_shape(
        {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "label_key": "region",
            "value_key": "revenue",
            "items": [{"label": "Seed", "value": 1}],
        },
        [
            {"region": "EMEA", "revenue": 687000},
            {"region": "APAC", "revenue": 455000},
        ],
    )

    assert result.ok is True
    assert result.error is None
    assert result.widget_spec == {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Breakdown",
        "title": "Revenue by region",
        "x_label": "Revenue",
        "label_key": "region",
        "value_key": "revenue",
        # The resolver fills an omitted currency format from the column rather
        # than printing 687000 bare. The spec declared none, so the remap
        # supplies one — asserting its absence described the behaviour that
        # shipped before omitted $ and % were filled on charts.
        "value_format": "currency",
        "items": [
            {"label": "EMEA", "value": 687000},
            {"label": "APAC", "value": 455000},
        ],
    }


def test_validate_pin_shape_rejects_tabular_when_a_spec_column_is_absent() -> None:
    # Real drift: the spec needs ``region`` but the result no longer carries it.
    # That is the only tabular shape failure that should remain — incidental
    # differences (extra/reordered columns) are tolerated below.
    result = validate_pin_shape(
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Revenue table",
            "columns": [
                {"key": "region", "label": "Region", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"region": "Seed", "revenue": 1}],
        },
        [{"country": "BR", "revenue": 100}],
    )

    assert result.ok is False
    assert result.widget_spec is None
    assert result.error is not None
    assert result.error.code == "shape_mismatch"
    assert result.error.widget == "tabular"
    assert result.error.result_columns == ["country", "revenue"]
    assert "missing expected column" in result.error.message
    assert "region" in result.error.message


def _tabular_spec(columns: list[dict[str, str]]) -> dict[str, object]:
    return {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Table",
        "title": "Daily conversion",
        "columns": columns,
        "rows": [{c["key"]: 1 if c["type"] == "number" else "seed" for c in columns}],
    }


def test_validate_pin_shape_tolerates_extra_result_columns() -> None:
    # ADR 0007 / 0009: result-shaped synthesis drops hidden helper columns, so the
    # re-run SQL legitimately returns more columns than the spec declares. The spec
    # is a projection — extra result columns are ignored, not a failure. (This is
    # the exact case that failed the live Daily Conversion build.)
    result = validate_pin_shape(
        _tabular_spec(
            [
                {"key": "clicks", "label": "Clicks", "type": "number"},
                {"key": "signups", "label": "Signups", "type": "number"},
                {"key": "ftd", "label": "FTD", "type": "number"},
            ]
        ),
        [{"clicks": 1200, "signups": 340, "ftd": 88, "sort_helper": 1}],
    )

    assert result.ok is True
    assert result.error is None
    assert result.widget_spec is not None
    assert [
        c["key"] for c in cast("list[dict[str, object]]", result.widget_spec["columns"])
    ] == [
        "clicks",
        "signups",
        "ftd",
    ]
    assert result.widget_spec["rows"] == [{"clicks": 1200, "signups": 340, "ftd": 88}]


def test_validate_pin_shape_tolerates_reordered_result_columns() -> None:
    # The synthesizer floats ``required_aliases`` to the front, so the spec order
    # need not match the SQL SELECT order. Selection is by key, in spec order.
    result = validate_pin_shape(
        _tabular_spec(
            [
                {"key": "ftd", "label": "FTD", "type": "number"},
                {"key": "signups", "label": "Signups", "type": "number"},
                {"key": "clicks", "label": "Clicks", "type": "number"},
            ]
        ),
        [{"clicks": 1200, "signups": 340, "ftd": 88}],  # SELECT order differs
    )

    assert result.ok is True
    assert result.widget_spec is not None
    assert [
        c["key"] for c in cast("list[dict[str, object]]", result.widget_spec["columns"])
    ] == [
        "ftd",
        "signups",
        "clicks",
    ]
    assert result.widget_spec["rows"] == [{"ftd": 88, "signups": 340, "clicks": 1200}]


def test_validate_pin_shape_accepts_pivot_table_rows() -> None:
    result = validate_pin_shape(
        {
            "widget": "pivot_table",
            "version": 1,
            "eyebrow": "Pivot",
            "title": "Operators by sitemap",
            "group_label": "Sitemap",
            "group_key": "sitemap",
            "columns": [
                {"key": "operator", "label": "Operator", "format": "string"},
                {"key": "clicks", "label": "Clicks", "format": "integer"},
            ],
            "rows": [
                {
                    "row_role": "total",
                    "group": None,
                    "cells": {"operator": None, "clicks": 0},
                }
            ],
        },
        [
            {
                "row_role": "detail",
                "sitemap": "Best Casinos",
                "operator": "duckyluck",
                "clicks": 300,
            },
            {
                "row_role": "subtotal",
                "sitemap": "Best Casinos",
                "operator": None,
                "clicks": 300,
            },
            {
                "row_role": "total",
                "sitemap": None,
                "operator": None,
                "clicks": 300,
            },
        ],
    )

    assert result.ok is True
    assert result.error is None
    assert result.widget_spec is not None
    assert result.widget_spec["rows"] == [
        {
            "row_role": "detail",
            "group": "Best Casinos",
            "cells": {"operator": "duckyluck", "clicks": 300},
        },
        {
            "row_role": "subtotal",
            "group": "Best Casinos",
            "cells": {"operator": None, "clicks": 300},
        },
        {
            "row_role": "total",
            "group": None,
            "cells": {"operator": None, "clicks": 300},
        },
    ]


def test_validate_pin_shape_rejects_ranked_breakdown_with_empty_rows() -> None:
    """Still rejected at pin time, but for the reason that is actually true.

    An empty result and a malformed widget are different failures. Reporting
    both as `shape_mismatch` is what made an aged-out relative window accuse
    its own widget of a defect it did not have.
    """
    result = validate_pin_shape(
        {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "label_key": "region",
            "value_key": "revenue",
            "items": [{"label": "Seed", "value": 1}],
        },
        [],
    )

    assert result.ok is False
    assert result.widget_spec is None
    assert result.error is not None
    assert result.error.code == "empty_result"
    assert result.error.widget == "ranked_breakdown"
    assert result.error.result_columns == []


def test_validate_pin_shape_rejects_tabular_with_empty_rows() -> None:
    """Empty is empty — not a frozen-column-keys mismatch."""
    # TabularWidgetSpec requires min_length=1 rows; re-validation after remap rejects empty.  # noqa: E501
    result = validate_pin_shape(
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Revenue table",
            "columns": [
                {"key": "region", "label": "Region", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"region": "Seed", "revenue": 1}],
        },
        [],
    )

    assert result.ok is False
    assert result.widget_spec is None
    assert result.error is not None
    assert result.error.code == "empty_result"
    assert result.error.widget == "tabular"
    assert result.error.result_columns == []


def test_validate_pin_shape_accepts_prose_with_empty_rows() -> None:
    result = validate_pin_shape(
        {
            "widget": "prose",
            "version": 1,
            "markdown": "Revenue climbed in Q2.",
        },
        [],
    )

    assert result.ok is True
    assert result.error is None
    assert result.widget_spec is not None
    assert result.widget_spec["markdown"] == "Revenue climbed in Q2."

