from __future__ import annotations

from typing import cast

import pytest

from backend.shared.errors import WidgetSpecError
from backend.widgets.registry import WidgetRegistry
from backend.widgets.swap import swap_options, synthesize_swap_spec


def test_synthesize_swap_spec_converts_ranked_breakdown_to_tabular() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "tabular",
        {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "items": [{"label": "Old", "value": 0}],
        },
        [
            {"region": "North America", "revenue": 1040000},
            {"region": "EMEA", "revenue": 687000},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "tabular"
    assert swapped["columns"] == [
        {"key": "region", "label": "Region", "type": "string"},
        {
            "key": "revenue",
            "label": "Revenue",
            "type": "number",
            "format": "currency",
        },
    ]
    assert swapped["rows"] == [
        {"region": "North America", "revenue": 1040000},
        {"region": "EMEA", "revenue": 687000},
    ]


def test_synthesize_swap_spec_converts_tabular_to_ranked_breakdown() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "ranked_breakdown",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Top regions",
            "columns": [
                {"key": "region", "label": "Region", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"region": "Seed", "revenue": 1}],
        },
        [
            {"region": "North America", "revenue": 1040000},
            {"region": "EMEA", "revenue": 687000},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "ranked_breakdown"
    assert swapped["x_label"] == "Revenue"
    assert swapped["items"] == [
        {"label": "North America", "value": 1040000},
        {"label": "EMEA", "value": 687000},
    ]


def test_synthesize_swap_spec_uses_tabular_metadata_for_ranked_columns() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "ranked_breakdown",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Top regions",
            "columns": [
                {"key": "rank", "label": "Rank", "type": "number"},
                {"key": "region", "label": "Region", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"rank": 1, "region": "Seed", "revenue": 1}],
        },
        [
            {"rank": 1, "region": "North America", "revenue": 1040000},
            {"rank": 2, "region": "EMEA", "revenue": 687000},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "ranked_breakdown"
    assert swapped["items"] == [
        {"label": "North America", "value": 1040000},
        {"label": "EMEA", "value": 687000},
    ]


def test_swap_options_marks_time_trend_incompatible_without_date_column() -> None:
    options = swap_options("tabular", ["region", "revenue"])

    assert options == [
        {
            "widget": "prose",
            "compatible": False,
            "reason": "Not compatible with this widget",
        },
        {
            "widget": "single_number",
            "compatible": False,
            "reason": "Not compatible with this widget",
        },
        {
            "widget": "time_trend",
            "compatible": False,
            "reason": "No date column in this pin",
        },
        {"widget": "ranked_breakdown", "compatible": True, "reason": None},
        {"widget": "tabular", "compatible": False, "reason": "Current widget"},
        {"widget": "pivot_table", "compatible": True, "reason": None},
    ]


def test_swap_options_marks_time_trend_compatible_with_date_column() -> None:
    options = swap_options("tabular", ["created_date", "revenue"])

    time_trend = next(o for o in options if o["widget"] == "time_trend")
    assert time_trend == {"widget": "time_trend", "compatible": True, "reason": None}


def test_synthesize_swap_spec_converts_tabular_to_time_trend() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "time_trend",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Monthly revenue",
            "columns": [
                {"key": "month", "label": "Month", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"month": "Jan", "revenue": 1000}],
        },
        [
            {"month": "Jan", "revenue": 1000},
            {"month": "Feb", "revenue": 1200},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "time_trend"
    assert swapped["x_label"] == "Month"
    assert swapped["y_label"] == "Revenue"
    series = cast(dict[str, object], swapped["series"])
    assert len(cast(list[object], series["points"])) == 2


def test_synthesize_swap_spec_projects_time_trend_columns_in_required_order() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "time_trend",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Monthly revenue",
            "columns": [
                {"key": "revenue", "label": "Revenue", "type": "number"},
                {"key": "month", "label": "Month", "type": "string"},
            ],
            "rows": [{"revenue": 1000, "month": "Jan"}],
        },
        [
            {"revenue": 1000, "month": "Jan"},
            {"revenue": 1200, "month": "Feb"},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "time_trend"
    series = cast(dict[str, object], swapped["series"])
    assert series["points"] == [
        {"x": "Jan", "y": 1000},
        {"x": "Feb", "y": 1200},
    ]


def test_synthesize_swap_spec_converts_multiple_numeric_to_ranked_breakdown_series(
) -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "ranked_breakdown",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Signups and FTDs by operator",
            "columns": [
                {"key": "operator", "label": "Operator", "type": "string"},
                {"key": "signups", "label": "Signups", "type": "number"},
                {"key": "ftds", "label": "FTDs", "type": "number"},
            ],
            "rows": [{"operator": "Seed", "signups": 1, "ftds": 1}],
        },
        [
            {"operator": "duckyluck", "signups": 182, "ftds": 34},
            {"operator": "bovada", "signups": 121, "ftds": 28},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "ranked_breakdown"
    assert swapped["x_label"] == "Signups / Ftds"
    assert swapped["label_key"] == "operator"
    assert swapped["items"] == [
        {
            "label": "duckyluck",
            "series": [
                {"name": "Signups", "value_key": "signups", "value": 182},
                {"name": "Ftds", "value_key": "ftds", "value": 34},
            ],
        },
        {
            "label": "bovada",
            "series": [
                {"name": "Signups", "value_key": "signups", "value": 121},
                {"name": "Ftds", "value_key": "ftds", "value": 28},
            ],
        },
    ]


def test_a_swap_to_bars_over_funnel_columns_charts_one_measure_not_three() -> None:
    """The columns of a funnel differ by 341x, so bars cannot carry them all.

    The user asked for a breakdown and gets one — of the leading measure. Three
    grouped bars where two sit on the renderer's minimum-width floor would be a
    chart that answers nothing while looking like it answers something.
    """
    swapped = synthesize_swap_spec(
        "ranked_breakdown",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Funnel by operator",
            "columns": [
                {"key": "operator", "label": "Operator", "type": "string"},
                {"key": "clicks", "label": "Clicks", "type": "number"},
                {"key": "signups", "label": "Signups", "type": "number"},
                {"key": "ftds", "label": "FTDs", "type": "number"},
            ],
            "rows": [{"operator": "Seed", "clicks": 1, "signups": 1, "ftds": 1}],
        },
        [
            {"operator": "duckyluck", "clicks": 341, "signups": 12, "ftds": 1},
            {"operator": "bovada", "clicks": 181, "signups": 8, "ftds": 1},
        ],
    )

    assert swapped["widget"] == "ranked_breakdown"
    assert swapped["value_key"] == "clicks"
    assert swapped["items"] == [
        {"label": "duckyluck", "value": 341},
        {"label": "bovada", "value": 181},
    ]


def test_synthesize_swap_spec_converts_multiple_numeric_columns_to_time_trend_series(
) -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "time_trend",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Daily funnel",
            "columns": [
                {"key": "day", "label": "Day", "type": "string"},
                {"key": "clicks", "label": "Clicks", "type": "number"},
                {"key": "signups", "label": "Signups", "type": "number"},
                {"key": "ftds", "label": "FTDs", "type": "number"},
            ],
            "rows": [{"day": "2026-04-01", "clicks": 1, "signups": 1, "ftds": 1}],
        },
        [
            {"day": "2026-04-01", "clicks": 1240, "signups": 182, "ftds": 34},
            {"day": "2026-04-02", "clicks": 1380, "signups": 201, "ftds": 41},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "time_trend"
    assert swapped["y_label"] == "Clicks / Signups / Ftds"
    assert swapped["x_key"] == "day"
    assert swapped["series"] == [
        {
            "name": "Clicks",
            "value_key": "clicks",
            "points": [
                {"x": "2026-04-01", "y": 1240},
                {"x": "2026-04-02", "y": 1380},
            ],
        },
        {
            "name": "Signups",
            "value_key": "signups",
            "points": [
                {"x": "2026-04-01", "y": 182},
                {"x": "2026-04-02", "y": 201},
            ],
        },
        {
            "name": "Ftds",
            "value_key": "ftds",
            "points": [
                {"x": "2026-04-01", "y": 34},
                {"x": "2026-04-02", "y": 41},
            ],
        },
    ]


def test_synthesize_swap_spec_rejects_incompatible_widget_pair() -> None:
    with pytest.raises(WidgetSpecError, match="not compatible"):
        synthesize_swap_spec(
            "time_trend",
            {
                "widget": "ranked_breakdown",
                "version": 1,
                "eyebrow": "Breakdown",
                "title": "Revenue by region",
                "x_label": "Revenue",
                "items": [{"label": "Old", "value": 0}],
            },
            [{"region": "North America", "revenue": 1040000}],
        )


def test_swap_options_returns_empty_for_prose_and_single_number() -> None:
    incompatible = "Not compatible with this widget"
    assert swap_options("prose", ["text"]) == [
        {"widget": "prose", "compatible": False, "reason": "Current widget"},
        {"widget": "single_number", "compatible": False, "reason": incompatible},
        {"widget": "time_trend", "compatible": False, "reason": incompatible},
        {"widget": "ranked_breakdown", "compatible": False, "reason": incompatible},
        {"widget": "tabular", "compatible": False, "reason": incompatible},
        {"widget": "pivot_table", "compatible": False, "reason": incompatible},
    ]

    assert swap_options("single_number", ["value"]) == [
        {"widget": "prose", "compatible": False, "reason": incompatible},
        {"widget": "single_number", "compatible": False, "reason": "Current widget"},
        {"widget": "time_trend", "compatible": False, "reason": incompatible},
        {"widget": "ranked_breakdown", "compatible": False, "reason": incompatible},
        {"widget": "tabular", "compatible": False, "reason": incompatible},
        {"widget": "pivot_table", "compatible": False, "reason": incompatible},
    ]


_PIVOT_SOURCE_SPEC = {
    "widget": "pivot_table",
    "version": 1,
    "eyebrow": "Pivot",
    "title": "Operators by sitemap",
    "group_label": "Sitemap",
    "group_key": "sitemap",
    "columns": [
        {"key": "operator", "label": "Operator", "format": "string"},
        {"key": "op_clicks", "label": "Op. clicks", "format": "integer"},
        {"key": "c2d", "label": "C2D", "format": "ratio"},
    ],
    "rows": [
        {
            "row_role": "detail",
            "group": "Best Online Casinos",
            "cells": {"operator": "duckyluck", "op_clicks": 341, "c2d": 341.0},
        },
        {
            "row_role": "detail",
            "group": "Bitcoin Casinos",
            "cells": {"operator": "bovada", "op_clicks": 181, "c2d": None},
        },
        {
            "row_role": "subtotal",
            "group": "Bitcoin Casinos",
            "cells": {"operator": None, "op_clicks": 181, "c2d": None},
        },
        {
            "row_role": "total",
            "group": None,
            "cells": {"operator": None, "op_clicks": 522, "c2d": 261.0},
        },
    ],
}


def test_synthesize_swap_spec_flattens_pivot_table_detail_rows_to_tabular() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec("tabular", _PIVOT_SOURCE_SPEC, [])

    parsed = registry.parse(swapped)
    assert parsed.widget == "tabular"
    assert swapped["columns"] == [
        {"key": "sitemap", "label": "Sitemap", "type": "string"},
        {"key": "operator", "label": "Operator", "type": "string"},
        {"key": "op_clicks", "label": "Op. clicks", "type": "number"},
        {"key": "c2d", "label": "C2D", "type": "number"},
    ]
    # Subtotal/grand-total rows are dropped: in a flat table they would read
    # as ordinary data rows. The group value becomes a leading column instead.
    assert swapped["rows"] == [
        {
            "sitemap": "Best Online Casinos",
            "operator": "duckyluck",
            "op_clicks": 341,
            "c2d": 341.0,
        },
        {
            "sitemap": "Bitcoin Casinos",
            "operator": "bovada",
            "op_clicks": 181,
            "c2d": None,
        },
    ]


def test_synthesize_swap_spec_rejects_pivot_without_detail_rows() -> None:
    source = dict(_PIVOT_SOURCE_SPEC)
    source["rows"] = [
        {
            "row_role": "total",
            "group": None,
            "cells": {"operator": None, "op_clicks": 522, "c2d": 261.0},
        }
    ]

    with pytest.raises(WidgetSpecError, match="at least one detail row"):
        synthesize_swap_spec("tabular", source, [])


def test_synthesize_swap_spec_lifts_tabular_to_single_group_pivot() -> None:
    registry = WidgetRegistry()

    swapped = synthesize_swap_spec(
        "pivot_table",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Top regions",
            "columns": [
                {"key": "region", "label": "Region", "type": "string"},
                {"key": "revenue", "label": "Revenue", "type": "number"},
            ],
            "rows": [{"region": "Seed", "revenue": 1}],
        },
        [
            {"region": "North America", "revenue": 1040000},
            {"region": "EMEA", "revenue": 687000},
        ],
    )

    parsed = registry.parse(swapped)
    assert parsed.widget == "pivot_table"
    assert swapped["group_label"] == "Group"
    assert swapped["group_key"] == "group"
    assert swapped["columns"] == [
        {"key": "region", "label": "Region", "format": "string"},
        {"key": "revenue", "label": "Revenue", "format": "currency"},
    ]
    # Degenerate single-group case: every row is detail and no subtotal or
    # grand-total rows are synthesized — totals only ever come from SQL.
    assert swapped["rows"] == [
        {
            "row_role": "detail",
            "group": "All rows",
            "cells": {"region": "North America", "revenue": 1040000},
        },
        {
            "row_role": "detail",
            "group": "All rows",
            "cells": {"region": "EMEA", "revenue": 687000},
        },
    ]


def test_synthesize_swap_spec_pivot_group_key_avoids_column_collisions() -> None:
    swapped = synthesize_swap_spec(
        "pivot_table",
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Groups",
            "columns": [
                {"key": "group", "label": "Group", "type": "string"},
                {"key": "count", "label": "Count", "type": "number"},
            ],
            "rows": [{"group": "Seed", "count": 1}],
        },
        [{"group": "A", "count": 2}],
    )

    assert swapped["group_key"] == "_group"
    rows = cast(list[dict[str, object]], swapped["rows"])
    assert rows[0]["cells"] == {"group": "A", "count": 2}


def test_synthesize_swap_spec_requires_at_least_one_row() -> None:
    with pytest.raises(WidgetSpecError, match="at least one result row"):
        synthesize_swap_spec(
            "tabular",
            {
                "widget": "ranked_breakdown",
                "version": 1,
                "eyebrow": "Breakdown",
                "title": "Revenue",
                "x_label": "Revenue",
                "items": [{"label": "Old", "value": 0}],
            },
            [],
        )
