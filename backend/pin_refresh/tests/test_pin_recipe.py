from __future__ import annotations

from typing import Any, cast

from backend.pin_refresh.pin_recipe import (
    check_spec_fidelity,
    select_widget_sql_run,
)
from backend.pin_refresh.shape_validator import PinShapeValidationError


def _single_number(
    comparison: dict[str, object] | None,
    *,
    value: str = "87",
    value_key: str = "ftds",
    row: tuple[str, str] | None = None,
) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Acquisition",
        "label": "ftds",
        "value": value,
        "value_key": value_key,
    }
    if row is not None:
        spec["row_key"], spec["row_value"] = row
    if comparison is not None:
        spec["comparison"] = comparison
    return spec


def test_spec_fidelity_accepts_the_same_numeric_claim_in_a_filled_format() -> None:
    authored = _single_number(None, value="42,000", value_key="revenue")
    rebuilt = {**authored, "value": "$42,000", "format": "currency"}

    verdict = check_spec_fidelity(authored, rebuilt, [{"revenue": 42000}])

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_accepts_integer_rounding_of_the_source_rows() -> None:
    """Keep of a live KPI: authored 4,420,946 against 4420946.31 in the rows."""
    authored = _single_number(
        {
            "direction": "up",
            "delta": "+$488K (+12.4%)",
            "label": "vs prior 30 days",
            "baseline_key": "prior_revenue",
        },
        value="4,420,946",
        value_key="current_revenue",
    )
    authored["format"] = "currency"
    rows = [{"current_revenue": "4420946.31", "prior_revenue": "3932717.95"}]
    rebuilt = {
        **authored,
        "value": "$4,420,946.31",
        "comparison": {
            **authored["comparison"],  # type: ignore[dict-item]
            "delta": "+$488.23K (+12.4%)",
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_accepts_currency_cents_rounded_to_the_painted_integer() -> None:
    """Keep of the live rewind KPI: authored $2,960,472 against 2960471.80."""
    authored = _single_number(None, value="$2,960,472", value_key="last_30d_revenue")
    authored["format"] = "currency"
    rebuilt = {**authored, "value": "$2,960,471.80"}
    rows = [{"last_30d_revenue": "2960471.80"}]

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_accepts_a_percent_kpi_rounded_to_the_painted_whole_point() -> (
    None
):
    """A percent KPI authored to the nearest whole point (``64%``) against a
    rebuild carrying the source row's exact rate (``64.48%``) is the same
    claim — percent gets its own precision, not the currency/count one.
    """
    authored = _single_number(None, value="64%", value_key="rate")
    authored["format"] = "percent"
    rebuilt = {**authored, "value": "64.48%"}
    rows = [{"rate": 0.6448}]

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_degrades_when_a_percent_kpi_is_materially_wrong() -> None:
    """A real gap this fix closes: comparing a percent KPI at the *percent*
    string's own decimal places (percentage points) against the *fraction*
    `parse_measure` returns for it made ``64%`` and ``72%`` both round to the
    same whole fraction and read as unchanged.
    """
    authored = _single_number(None, value="64%", value_key="rate")
    authored["format"] = "percent"
    rebuilt = {**authored, "value": "72%"}
    rows = [{"rate": 0.72}]

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_degrades_when_rebuild_changes_the_authored_claim() -> None:
    authored = _single_number(None, value="87")
    rebuilt = {**authored, "value": "94"}

    verdict = check_spec_fidelity(authored, rebuilt, [{"ftds": 94}])

    assert not verdict.ok
    assert verdict.degraded_reason is not None
    assert "different numeric claim" in verdict.degraded_reason


def test_spec_fidelity_degrades_when_a_comparison_claim_changes() -> None:
    authored = _single_number(
        {
            "direction": "up",
            "delta": "10%",
            "label": "vs prior",
            "baseline_key": "prior_ftds",
        },
        value="120",
    )
    rebuilt = {
        **authored,
        "comparison": {
            "direction": "up",
            "delta": "20%",
            "label": "vs prior",
            "baseline_key": "prior_ftds",
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, [{"ftds": 120, "prior_ftds": 100}])

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_degrades_when_a_comparison_delta_is_a_thousand_x_off() -> None:
    """The exact bug this guard exists for: Keep once persisted a delta the
    rebuild disagreed with by 1000x (an authored `+$0.49K` against rows that
    actually ground a `+$488.23K` change — same shape as the historical
    `+$488K` authored / `+$488,228K` rebuilt incident).
    """
    authored = _single_number(
        {
            "direction": "up",
            "delta": "+$0.49K (+12.4%)",
            "label": "vs prior 30 days",
            "baseline_key": "prior_revenue",
        },
        value="4,420,946",
        value_key="current_revenue",
    )
    authored["format"] = "currency"
    rows = [{"current_revenue": "4420946.31", "prior_revenue": "3932717.95"}]
    rebuilt = {
        **authored,
        "value": "$4,420,946.31",
        "comparison": {
            **authored["comparison"],  # type: ignore[dict-item]
            "delta": "+$488.23K (+12.4%)",
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_degrades_when_rebuild_adds_a_comparison_claim() -> None:
    authored = _single_number(None, value="120")
    rebuilt = {
        **authored,
        "comparison": {
            "direction": "up",
            "delta": "20%",
            "label": "vs prior",
            "baseline_key": "prior_ftds",
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, [{"ftds": 120, "prior_ftds": 100}])

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_degrades_when_persisted_claim_disagrees_with_rows() -> None:
    authored = _single_number(None, value="87")

    verdict = check_spec_fidelity(authored, authored, [{"ftds": 94}])

    assert not verdict.ok
    assert verdict.degraded_reason is not None
    assert "source rows" in verdict.degraded_reason


def test_spec_fidelity_accepts_a_pts_pill_when_relative_percent_spelling_differs() -> (
    None
):
    """Keep POST compares the point-gap claim, not the derived % spelling."""
    authored = _single_number(
        {
            "direction": "up",
            "delta": "+0.10 pts (+35.7%)",
            "label": "vs prior 7 days",
            "baseline_key": "prior_rate",
        },
        value="0.36%",
        value_key="rate",
    )
    authored["format"] = "percent"
    rows = [{"rate": 0.0036, "prior_rate": 0.0026}]
    rebuilt = {
        **authored,
        "comparison": {
            "direction": "up",
            "delta": "+0.10 pts (+38.5%)",
            "label": "vs prior 7 days",
            "baseline_key": "prior_rate",
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def _breakdown(
    items: list[dict[str, object]],
    *,
    label_key: str = "operator",
    value_key: str = "revenue",
    value_format: str = "currency",
) -> dict[str, object]:
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Ranking",
        "title": "Revenue by operator",
        "x_label": "Revenue",
        "label_key": label_key,
        "value_key": value_key,
        "value_format": value_format,
        "items": items,
    }


# --- Spec fidelity beyond the KPI `value` field: items / series / rows -----
#
# `_claims_match` used to compare `items`, `series`, and `rows` with exact
# equality while `value` alone got a display-precision comparison. Every
# non-KPI widget family was exposed to a false "different numeric claim"
# whenever a rebuild's raw float differed from the authored one in a digit no
# render ever shows — a `ranked_breakdown` conversion rate that survives a
# SQL round trip one ULP away from where it started is the live incident this
# section reproduces and guards against regressing.


def test_spec_fidelity_accepts_the_live_s2d_one_ulp_float_round_trip() -> None:
    """The exact live incident: a signup-to-deposit `ranked_breakdown` of four
    squads where the last item's raw float differs from its rebuild only in
    the 16th significant digit (``...2096982`` vs ``...2096981``). Both round
    to the same displayed ``64.48%`` — Keep must not decline a correct,
    contract-valid answer over a lossless float round-trip.
    """
    rows = [
        {"squad": "Squad A", "s2d_rate": 0.665993690851735},
        {"squad": "Squad B", "s2d_rate": 0.6590410529614541},
        {"squad": "Squad C", "s2d_rate": 0.6489491054368595},
        {"squad": "Squad D", "s2d_rate": 0.6448294122096981},
    ]
    authored = _breakdown(
        [
            {"label": "Squad A", "value": 0.665993690851735},
            {"label": "Squad B", "value": 0.6590410529614541},
            {"label": "Squad C", "value": 0.6489491054368595},
            {"label": "Squad D", "value": 0.6448294122096982},  # last-digit ULP off
        ],
        label_key="squad",
        value_key="s2d_rate",
        value_format="percent",
    )
    rebuilt = {
        **authored,
        "items": [{"label": row["squad"], "value": row["s2d_rate"]} for row in rows],
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_degrades_on_a_materially_wrong_breakdown_item() -> None:
    rows = [
        {"squad": "Squad A", "s2d_rate": 0.665993690851735},
        {"squad": "Squad D", "s2d_rate": 0.72},
    ]
    authored = _breakdown(
        [
            {"label": "Squad A", "value": 0.665993690851735},
            {"label": "Squad D", "value": 0.6448294122096982},
        ],
        label_key="squad",
        value_key="s2d_rate",
        value_format="percent",
    )
    rebuilt = {
        **authored,
        "items": [{"label": row["squad"], "value": row["s2d_rate"]} for row in rows],
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_ranked_breakdown_items_are_matched_by_label_not_position() -> (
    None
):
    """Sort order between the painted spec and the rebuild is not the claim."""
    rows = [
        {"operator": "GLD", "revenue": 100.0},
        {"operator": "APX", "revenue": 200.0},
    ]
    authored = _breakdown(
        [
            {"label": "APX", "value": 200.0},
            {"label": "GLD", "value": 100.0},
        ]
    )
    rebuilt = {
        **authored,
        "items": [{"label": row["operator"], "value": row["revenue"]} for row in rows],
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_accepts_a_breakdown_item_rounded_to_display_cents() -> None:
    """Same tolerance the KPI `value` already gets, now for a breakdown item."""
    rows = [{"operator": "Goldline", "revenue": 637211.18}]
    authored = _breakdown([{"label": "Goldline", "value": 637211.0}])
    rebuilt = {**authored, "items": [{"label": "Goldline", "value": 637211.18}]}

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_ignores_an_item_delta_the_rebuild_could_not_reproduce() -> None:
    """Per-item delta is excluded when the rebuild dropped it.

    Projection has no baseline column to recompute a bar pill from. Authored,
    dropped, then missed used to refuse every ranked breakdown that showed
    deltas — after the pills were already on screen.
    """
    rows = [{"operator": "Goldline", "revenue": 200.0}]
    authored = _breakdown(
        [
            {
                "label": "Goldline",
                "value": 200.0,
                "delta": {"direction": "up", "text": "+10%"},
            }
        ]
    )
    rebuilt = {**authored, "items": [{"label": "Goldline", "value": 200.0}]}

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_accepts_breakdown_labels_the_projection_used_to_rewrite() -> (
    None
):
    """Keep must not fail because we spelled `North America` as `north-america`."""
    rows = [
        {"region": "north-america", "revenue": 1040000},
        {"region": "europe", "revenue": 687000},
    ]
    authored = _breakdown(
        [
            {"label": "North America", "value": 1040000},
            {"label": "Europe", "value": 687000},
        ],
        label_key="region",
    )
    rebuilt = {
        **authored,
        "items": [{"label": row["region"], "value": row["revenue"]} for row in rows],
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def _time_trend(points: list[dict[str, object]]) -> dict[str, object]:
    return {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": "Revenue",
        "x_label": "Day",
        "y_label": "Revenue",
        "x_key": "day",
        "y_format": "currency",
        "series": {"name": "Revenue", "value_key": "revenue", "points": points},
    }


def test_spec_fidelity_accepts_a_time_trend_point_rounded_to_display_cents() -> None:
    rows = [
        {"day": "2026-01-01", "revenue": 100.0},
        {"day": "2026-01-02", "revenue": 4420946.31},
    ]
    authored = _time_trend(
        [
            {"x": "2026-01-01", "y": 100.0},
            {"x": "2026-01-02", "y": 4420946.0},
        ]
    )
    rebuilt = {
        **authored,
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": row["day"], "y": row["revenue"]} for row in rows],
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_degrades_when_a_time_trend_point_is_materially_wrong() -> None:
    rows = [
        {"day": "2026-01-01", "revenue": 100.0},
        {"day": "2026-01-02", "revenue": 5_000_000.0},
    ]
    authored = _time_trend(
        [
            {"x": "2026-01-01", "y": 100.0},
            {"x": "2026-01-02", "y": 4420946.0},
        ]
    )
    rebuilt = {
        **authored,
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": row["day"], "y": row["revenue"]} for row in rows],
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_spec_fidelity_accepts_trend_x_labels_the_projection_used_to_rewrite() -> None:
    """`May 28` vs `2026-05-28` is spelling, not a different series."""
    rows = [
        {"day": "2026-05-28", "revenue": 100.0},
        {"day": "2026-05-29", "revenue": 110.0},
    ]
    authored = _time_trend(
        [
            {"x": "May 28", "y": 100.0},
            {"x": "May 29", "y": 110.0},
        ]
    )
    rebuilt = {
        **authored,
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": row["day"], "y": row["revenue"]} for row in rows],
        },
    }

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def _tabular(rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Signups",
        "title": "Signups by squad",
        "columns": [
            {"key": "squad", "label": "Squad", "type": "string"},
            {
                "key": "signups",
                "label": "Signups",
                "type": "number",
                "format": "number",
            },
        ],
        "rows": rows,
    }


def test_spec_fidelity_accepts_a_tabular_count_cell_rounded_to_display_precision() -> (
    None
):
    """A `number`-formatted count column is the same claim within its own
    two-decimal display precision — the "count" case, distinct from percent
    and currency, each compared at its own declared format.
    """
    rows = [{"squad": "Squad A", "signups": 7925.004}]
    authored = _tabular([{"squad": "Squad A", "signups": 7925.0}])
    rebuilt = {**authored, "rows": rows}

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_spec_fidelity_degrades_when_a_tabular_cell_is_materially_wrong() -> None:
    rows = [{"squad": "Squad A", "signups": 9000.0}]
    authored = _tabular([{"squad": "Squad A", "signups": 7925.0}])
    rebuilt = {**authored, "rows": rows}

    verdict = check_spec_fidelity(authored, rebuilt, rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def _pivot(rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "widget": "pivot_table",
        "version": 1,
        "eyebrow": "Pivot",
        "title": "Clicks by sitemap",
        "group_label": "Sitemap",
        "group_key": "sitemap",
        "columns": [
            {"key": "operator", "label": "Operator", "format": "string"},
            {"key": "clicks", "label": "Clicks", "format": "number"},
        ],
        "rows": rows,
    }


def test_spec_fidelity_accepts_a_pivot_cell_rounded_to_display_precision() -> None:
    sql_rows = [
        {"row_role": "total", "sitemap": None, "operator": None, "clicks": 300.18}
    ]
    authored = _pivot(
        [
            {
                "row_role": "total",
                "group": None,
                "cells": {"operator": None, "clicks": 300.0},
            }
        ]
    )
    rebuilt = {
        **authored,
        "rows": [
            {
                "row_role": "total",
                "group": None,
                "cells": {"operator": None, "clicks": 300.18},
            }
        ],
    }

    verdict = check_spec_fidelity(authored, rebuilt, sql_rows)

    assert verdict.ok
    assert verdict.degraded_reason is None


def test_select_widget_sql_run_returns_the_published_spec() -> None:
    authored = _region_breakdown(6)
    rows = [
        {"region": name, "ftds": value}
        for name, value in [
            ("Nordics", 3312),
            ("DACH", 2200),
            ("LATAM", 1489),
            ("UKI", 1007),
            ("Iberia", 398),
            ("Benelux", 382),
        ]
    ]
    selected = select_widget_sql_run(authored, [_region_run(rows)])
    assert not isinstance(selected, PinShapeValidationError)
    assert selected.widget_spec["items"] == authored["items"]
    assert selected.rows == rows


def test_select_widget_sql_run_without_fidelity_returns_the_remapped_spec() -> None:
    authored = _region_breakdown(1)
    authored["items"] = [{"label": "Seed", "value": 1}]
    rows = [
        {"region": "EMEA", "ftds": 687000},
        {"region": "APAC", "ftds": 455000},
    ]
    selected = select_widget_sql_run(
        authored,
        [_region_run(rows)],
        enforce_claim_fidelity=False,
    )
    assert not isinstance(selected, PinShapeValidationError)
    assert selected.widget_spec["items"] == [
        {"label": "EMEA", "value": 687000},
        {"label": "APAC", "value": 455000},
    ]


def test_select_widget_sql_run_refuses_a_truncated_ranked_sample() -> None:
    authored = _region_breakdown(6)
    rows = [
        {"region": name, "ftds": value}
        for name, value in [
            ("Nordics", 3312),
            ("DACH", 2200),
            ("LATAM", 1489),
            ("UKI", 1007),
            ("Iberia", 398),
        ]
    ]
    selected = select_widget_sql_run(authored, [_region_run(rows)])
    assert isinstance(selected, PinShapeValidationError)
    assert selected.code == "spec_fidelity_mismatch"


def _region_breakdown(item_count: int = 6) -> dict[str, object]:
    regions = [
        ("Nordics", 3312),
        ("DACH", 2200),
        ("LATAM", 1489),
        ("UKI", 1007),
        ("Iberia", 398),
        ("Benelux", 382),
    ][:item_count]
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Region",
        "title": "FTDs by region",
        "x_label": "FTDs",
        "label_key": "region",
        "value_key": "ftds",
        "items": [{"label": name, "value": value} for name, value in regions],
    }


def _region_run(rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "sql": "SELECT region, SUM(ftd) AS ftds FROM t GROUP BY 1",
        "result_sample": rows,
        "designated": True,
    }


def test_spec_fidelity_degrades_when_a_pivot_cell_is_materially_wrong() -> None:
    sql_rows = [
        {"row_role": "total", "sitemap": None, "operator": None, "clicks": 450.0}
    ]
    authored = _pivot(
        [
            {
                "row_role": "total",
                "group": None,
                "cells": {"operator": None, "clicks": 300.0},
            }
        ]
    )
    rebuilt = {
        **authored,
        "rows": [
            {
                "row_role": "total",
                "group": None,
                "cells": {"operator": None, "clicks": 450.0},
            }
        ],
    }

    verdict = check_spec_fidelity(authored, rebuilt, sql_rows)

    assert not verdict.ok
    assert verdict.degraded_reason == (
        "The rebuilt widget makes a different numeric claim from the authored widget."
    )


def test_keep_accepts_a_number_card_whose_comparison_carries_its_baseline() -> None:
    """The published card (with `baseline`) and its remapped rebuild agree."""
    from backend.widgets.from_result import widget_from_result

    rows = [{"revenue": 4942150.43, "july_revenue": 3828691.37}]
    card = widget_from_result(
        rows,
        {
            "type": "number",
            "y": ["revenue"],
            "compare": "july_revenue",
            "compare_label": "July",
        },
        "Revenue · August 2026",
    )
    assert card is not None
    assert card["comparison"]["baseline"] == 3828691.37  # type: ignore[index]

    selected = select_widget_sql_run(
        card,
        [{"designated": True, "sql": "select 1", "result_rows": rows}],
    )

    assert not isinstance(selected, PinShapeValidationError), selected
    assert selected.widget_spec["comparison"]["baseline"] == 3828691.37  # type: ignore[index]
    assert selected.widget_spec["comparison"]["label"] == "July"  # type: ignore[index]


def test_keep_accepts_a_strip_of_cards() -> None:
    from backend.widgets.from_result import widget_from_result

    rows = [{"revenue": 4942150.43, "sessions": 106152, "deposit_rate": 0.1038}]
    strip = widget_from_result(
        rows, {"type": "number", "y": ["revenue", "sessions", "deposit_rate"]}, None
    )
    assert strip is not None and len(strip["cards"]) == 2  # type: ignore[arg-type]

    selected = select_widget_sql_run(
        strip, [{"designated": True, "sql": "select 1", "result_rows": rows}]
    )

    assert not isinstance(selected, PinShapeValidationError), selected
    cards = cast(list[dict[str, Any]], selected.widget_spec["cards"])
    assert [card["value"] for card in cards] == ["106,152", "10.38%"]


def test_keep_accepts_a_bar_chart_with_a_detail_and_a_comparison() -> None:
    from backend.widgets.from_result import widget_from_result

    rows = [
        {"site": "a", "revenue": 658660.0, "july": 535950.0, "change": 0.229},
        {"site": "b", "revenue": 583650.0, "july": 467300.0, "change": 0.249},
    ]
    bars = widget_from_result(
        rows,
        {
            "type": "bar",
            "x": "site",
            "y": ["revenue"],
            "compare": "july",
            "compare_label": "July",
            "detail": "change",
        },
        "Top sites",
    )
    assert bars is not None and bars["detail_key"] == "change"

    selected = select_widget_sql_run(
        bars, [{"designated": True, "sql": "select 1", "result_rows": rows}]
    )

    assert not isinstance(selected, PinShapeValidationError), selected
    kept = cast(list[dict[str, Any]], selected.widget_spec["items"])
    assert [item["detail"] for item in kept] == [0.229, 0.249]
    assert kept[0]["baseline"] == 535950.0


def test_keep_accepts_a_points_bar_and_a_points_card() -> None:
    from backend.widgets.from_result import widget_from_result

    rows = [{"operator": "Goldline", "gap": -0.0784, "july_gap": -0.035}]
    for chart in (
        {"type": "bar", "x": "operator", "y": ["gap"], "y_format": "points"},
        {
            "type": "number",
            "y": ["gap"],
            "compare": "july_gap",
            "y_format": "points",
        },
    ):
        built = widget_from_result(rows, chart, "Gap")
        assert built is not None

        selected = select_widget_sql_run(
            built, [{"designated": True, "sql": "select 1", "result_rows": rows}]
        )

        assert not isinstance(selected, PinShapeValidationError), (chart, selected)
        spec = selected.widget_spec
        assert (spec.get("value_format") or spec.get("format")) == "points"
