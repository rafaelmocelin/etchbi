"""Unit tests for the planner layout compiler — pure, no DB."""

from __future__ import annotations

from dataclasses import dataclass

from backend.api.plan_layout import (
    apply_row_heights,
    height_from_widget_spec,
    place_new_tile,
    reflow_row_for_type_change,
    resolve_plan_layout,
)


@dataclass
class _Tile:
    widget_type: str
    index: int = 0


def _tiles(*widget_types: str) -> list[_Tile]:
    return [_Tile(wtype, i) for i, wtype in enumerate(widget_types)]


def _n(value: object) -> int:
    """Grid coordinate read back out of a layout dict typed as ``object``."""
    assert isinstance(value, int), f"expected an int grid value, got {value!r}"
    return value


def test_valid_rows_compile_to_xywh() -> None:
    tiles = _tiles("single_number", "single_number", "time_trend", "tabular")
    rows = [
        {"tiles": [{"ref": "0", "span": 6}, {"ref": "1", "span": 6}]},
        {"tiles": [{"ref": "2", "span": 12}]},
        {"tiles": [{"ref": "3", "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots == [
        {"x": 0, "y": 0, "w": 6, "h": 6},
        {"x": 6, "y": 0, "w": 6, "h": 6},
        {"x": 0, "y": 6, "w": 12, "h": 10},
        {"x": 0, "y": 16, "w": 12, "h": 14},
    ]


def test_mixed_types_in_one_row_share_taller_plan_height() -> None:
    tiles = _tiles("single_number", "ranked_breakdown")
    rows = [{"tiles": [{"ref": "0", "span": 4}, {"ref": "1", "span": 8}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["h"] == resolved.slots[1]["h"] == 10
    assert resolved.slots[0]["w"] == 4
    assert resolved.slots[1]["w"] == 8


def test_missing_rows_fall_back_to_type_policy() -> None:
    tiles = _tiles("single_number", "single_number")
    resolved = resolve_plan_layout(tiles, [], None)
    assert resolved.source == "fallback"
    assert resolved.reason == "missing"
    assert resolved.slots == [
        {"x": 0, "y": 0, "w": 6, "h": 6},
        {"x": 6, "y": 0, "w": 6, "h": 6},
    ]


def test_invalid_span_sum_falls_back() -> None:
    tiles = _tiles("single_number", "single_number")
    rows = [{"tiles": [{"ref": "0", "span": 8}, {"ref": "1", "span": 8}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "span_sum"


def test_six_kpis_across_compile() -> None:
    tiles = _tiles(*["single_number"] * 6)
    rows = [
        {
            "tiles": [
                {"ref": str(i), "span": 2} for i in range(6)
            ]
        }
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert [slot["x"] for slot in resolved.slots] == [0, 2, 4, 6, 8, 10]
    assert all(slot["w"] == 2 and slot["y"] == 0 for slot in resolved.slots)


def test_one_based_indices_are_shifted_not_discarded() -> None:
    tiles = _tiles("single_number", "single_number", "tabular")
    rows = [
        {"tiles": [{"ref": "1", "span": 6}, {"ref": "2", "span": 6}]},
        {"tiles": [{"ref": "3", "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.reason == "coerced_index_base"
    assert resolved.slots[0]["x"] == 0
    assert resolved.slots[2]["w"] == 12


def test_missing_proposed_tile_is_appended() -> None:
    tiles = _tiles("single_number", "time_trend")
    rows = [{"tiles": [{"ref": "0", "span": 12}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.reason == "appended_missing"
    assert resolved.slots[0] == {"x": 0, "y": 0, "w": 12, "h": 6}
    assert resolved.slots[1] == {"x": 0, "y": 6, "w": 12, "h": 10}


def test_designed_scorecard_then_table_compiles() -> None:
    tiles = _tiles(
        "single_number",
        "single_number",
        "single_number",
        "single_number",
        "tabular",
    )
    rows = [
        {
            "tiles": [
                {"index": 0, "span": 3},
                {"index": 1, "span": 3},
                {"index": 2, "span": 3},
                {"index": 3, "span": 3},
            ]
        },
        {"tiles": [{"index": 4, "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.reason is None
    assert [slot["x"] for slot in resolved.slots[:4]] == [0, 3, 6, 9]
    assert all(slot["y"] == 0 and slot["w"] == 3 for slot in resolved.slots[:4])
    assert resolved.slots[4] == {"x": 0, "y": 6, "w": 12, "h": 14}


def test_table_in_scorecard_is_invalid_not_rebound() -> None:
    """A table numbered into a KPI row is invalid; EtchBI does not redesign it."""
    tiles = _tiles(
        "single_number",
        "tabular",
        "single_number",
        "single_number",
        "single_number",
    )
    rows = [
        {
            "tiles": [
                {"index": 0, "span": 3},
                {"index": 1, "span": 3},
                {"index": 2, "span": 3},
                {"index": 3, "span": 3},
            ]
        },
        {"tiles": [{"index": 4, "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "min_width"


def test_table_mixed_into_kpi_row_is_invalid() -> None:
    tiles = _tiles(
        "single_number",
        "single_number",
        "tabular",
        "single_number",
    )
    rows = [
        {
            "tiles": [
                {"ref": "0", "span": 3},
                {"ref": "1", "span": 3},
                {"ref": "2", "span": 3},
                {"ref": "3", "span": 3},
            ]
        }
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "min_width"


def test_mixed_scorecard_does_not_steal_a_full_width_trend() -> None:
    tiles = _tiles("single_number", "tabular", "single_number", "time_trend")
    rows = [
        {
            "tiles": [
                {"index": 0, "span": 4},
                {"index": 1, "span": 4},
                {"index": 2, "span": 4},
            ]
        },
        {"tiles": [{"index": 3, "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "min_width"


def test_affiliate_bakeoff_one_based_mixed_row_is_invalid() -> None:
    """93795273 finalize_plan: 1-based indices, table mixed into the KPI row."""
    tiles = _tiles(
        "single_number",
        "single_number",
        "single_number",
        "single_number",
        "single_number",
        "tabular",
        "single_number",
        "single_number",
        "single_number",
    )
    rows = [
        {
            "tiles": [
                {"index": 1, "span": 2},
                {"index": 2, "span": 2},
                {"index": 3, "span": 2},
                {"index": 4, "span": 2},
                {"index": 5, "span": 2},
                {"index": 6, "span": 2},
            ]
        },
        {"tiles": [{"index": 8, "span": 6}, {"index": 9, "span": 6}]},
        {"tiles": [{"index": 7, "span": 12}]},
    ]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "min_width"


def test_span_below_min_width_falls_back() -> None:
    tiles = _tiles("time_trend", "single_number")
    rows = [{"tiles": [{"ref": "0", "span": 3}, {"ref": "1", "span": 9}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "min_width"


def test_unknown_ref_falls_back() -> None:
    tiles = _tiles("single_number")
    rows = [{"tiles": [{"ref": "9", "span": 12}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "unknown_ref"


def test_trend_and_table_on_one_row_is_not_lifted() -> None:
    tiles = _tiles("time_trend", "tabular")
    rows = [{"tiles": [{"ref": "0", "span": 6}, {"ref": "1", "span": 6}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.reason is None
    assert resolved.slots[0]["y"] == resolved.slots[1]["y"] == 0
    assert resolved.slots[0]["w"] == resolved.slots[1]["w"] == 6


def test_place_new_stacks_below_existing_without_moving_them() -> None:
    tiles = _tiles("ranked_breakdown")
    existing = [{"i": "kept", "x": 0, "y": 0, "w": 12, "h": 8}]
    rows = [{"tiles": [{"ref": "0", "span": 12}]}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["y"] == 8
    assert resolved.slots[0]["w"] == 12


def test_place_new_sits_in_leftover_beside_related_tile() -> None:
    tiles = _tiles("single_number")
    # A second existing tile keeps this from being a full recompose.
    existing = [
        {"i": "kpi-a", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "table", "x": 0, "y": 6, "w": 12, "h": 14},
    ]
    rows = [{"tiles": [{"ref": "kpi-a", "span": 6}, {"ref": "0", "span": 6}]}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "planner"
    assert resolved.slots[0] == {"x": 6, "y": 0, "w": 6, "h": 6}
    assert resolved.existing_updates == ()


def test_place_new_without_leftover_falls_back() -> None:
    tiles = _tiles("single_number")
    existing = [
        {"i": "full", "x": 0, "y": 0, "w": 12, "h": 6},
        {"i": "other", "x": 0, "y": 6, "w": 12, "h": 8},
    ]
    rows = [{"tiles": [{"ref": "full", "span": 6}, {"ref": "0", "span": 6}]}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "fallback"
    assert resolved.reason == "no_leftover"
    assert resolved.slots[0]["y"] >= 14


def test_recompose_may_move_existing_when_all_ids_are_listed() -> None:
    tiles = _tiles("time_trend")
    existing = [
        {
            "i": "old-kpi",
            "x": 0,
            "y": 0,
            "w": 12,
            "h": 6,
            "widget_type": "single_number",
        }
    ]
    rows = [
        {"tiles": [{"ref": "old-kpi", "span": 6}, {"ref": "0", "span": 6}]},
    ]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "planner"
    assert resolved.slots[0] == {"x": 6, "y": 0, "w": 6, "h": 10}
    assert resolved.existing_updates == (
        {"i": "old-kpi", "x": 0, "y": 0, "w": 6, "h": 10},
    )


def test_height_from_spec_uses_result_shape() -> None:
    assert height_from_widget_spec("single_number", {"widget": "single_number"}) == 7
    assert (
        height_from_widget_spec(
            "ranked_breakdown",
            {"items": [{"label": "a", "value": 1}] * 3},
        )
        == 10
    )
    assert (
        height_from_widget_spec(
            "tabular",
            {"columns": [{"key": "a"}], "rows": [{}] * 12},
        )
        == 14
    )
    assert height_from_widget_spec("section_heading", {}) == 2


def test_apply_row_heights_equalizes_and_restacks() -> None:
    slots = [
        {"x": 0, "y": 0, "w": 6, "h": 6},
        {"x": 6, "y": 0, "w": 6, "h": 6},
        {"x": 0, "y": 6, "w": 12, "h": 10},
    ]
    updated = apply_row_heights(slots, [7, 12, 14])
    assert updated[0]["h"] == updated[1]["h"] == 12
    assert updated[0]["y"] == updated[1]["y"] == 0
    assert updated[2]["y"] == 12
    assert updated[2]["h"] == 14
    assert updated[0]["w"] == 6


def test_reflow_row_expands_crushed_tile_and_overflows() -> None:
    row = [
        {"x": 0, "y": 4, "w": 3, "h": 6},
        {"x": 3, "y": 4, "w": 3, "h": 6},
        {"x": 6, "y": 4, "w": 3, "h": 6},
        {"x": 9, "y": 4, "w": 3, "h": 6},
    ]
    # tabular minW is 5 — the changed tile no longer fits a 3-span row of 4
    reflowed = reflow_row_for_type_change(
        row,
        changed_index=0,
        new_widget_type="tabular",
        new_spec={"columns": [{"key": "a"}], "rows": [{}] * 4},
    )
    assert _n(reflowed[0]["w"]) >= 5
    assert sum(_n(slot["w"]) for slot in reflowed if slot["y"] == 4) <= 12
    assert any(_n(slot["y"]) > 4 for slot in reflowed)


def test_place_new_tile_helper_uses_leftover_then_new_row() -> None:
    existing = [{"i": "a", "x": 0, "y": 0, "w": 6, "h": 6}]
    beside = place_new_tile(
        existing,
        widget_type="single_number",
        span=6,
        beside=existing[0],
    )
    assert beside == {"x": 6, "y": 0, "w": 6, "h": 6}

    stacked = place_new_tile(
        [{"i": "a", "x": 0, "y": 0, "w": 12, "h": 8}],
        widget_type="time_trend",
    )
    assert stacked["y"] == 8
    assert stacked["w"] == 12
