"""Planner row compile, fallback, edit placement, and row reflow."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.api.plan_layout import (
    apply_row_heights,
    compute_plan_layout,
    height_from_widget_spec,
    place_kept_tile,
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


def _rows(*rows: list[tuple[int, int]]) -> list[dict[str, object]]:
    return [
        {"tiles": [{"index": idx, "span": span} for idx, span in row]} for row in rows
    ]


def _overlap(items: Sequence[Mapping[str, Any]]) -> bool:
    parsed = [(s["x"], s["y"], s["w"], s["h"]) for s in items]
    for i, (ax, ay, aw, ah) in enumerate(parsed):
        for bx, by, bw, bh in parsed[i + 1 :]:
            if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                return True
    return False


def test_compile_planner_rows_to_xywh() -> None:
    tiles = _tiles("single_number", "single_number", "time_trend", "tabular")
    rows = _rows([(0, 6), (1, 6)], [(2, 12)], [(3, 12)])
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots == [
        {"x": 0, "y": 0, "w": 6, "h": 6},
        {"x": 6, "y": 0, "w": 6, "h": 6},
        {"x": 0, "y": 6, "w": 12, "h": 10},
        {"x": 0, "y": 16, "w": 12, "h": 14},
    ]
    assert not _overlap(resolved.slots)


def test_compile_mixed_types_share_row_taller_height() -> None:
    tiles = _tiles("single_number", "ranked_breakdown")
    rows = _rows([(0, 4), (1, 8)])
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    slots = resolved.slots
    assert slots[0]["x"] == 0
    assert slots[1]["x"] == 4
    assert slots[0]["w"] == 4
    assert slots[1]["w"] == 8
    assert slots[0]["y"] == slots[1]["y"] == 0
    assert slots[0]["h"] == slots[1]["h"] == 10


def test_missing_layout_falls_back() -> None:
    tiles = _tiles("single_number", "single_number", "time_trend")
    fallback = compute_plan_layout(tiles, [])
    missing = resolve_plan_layout(tiles, [], None)
    empty = resolve_plan_layout(tiles, [], [])
    assert missing.source == "fallback"
    assert empty.source == "fallback"
    assert missing.slots == fallback
    assert empty.slots == fallback


def test_invalid_spans_fall_back() -> None:
    tiles = _tiles("single_number", "time_trend")
    rows = _rows([(0, 8), (1, 8)])
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"
    assert resolved.slots == compute_plan_layout(tiles, [])


def test_five_kpis_across_compile() -> None:
    tiles = _tiles(*["single_number"] * 5)
    rows = _rows([(0, 2), (1, 2), (2, 2), (3, 3), (4, 3)])
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert [slot["x"] for slot in resolved.slots] == [0, 2, 4, 6, 9]


def test_below_min_width_falls_back() -> None:
    tiles = _tiles("time_trend", "single_number")
    rows = _rows([(0, 3), (1, 9)])
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "fallback"


def test_duplicate_ref_falls_back_missing_is_appended() -> None:
    tiles = _tiles("single_number", "time_trend")
    missing = resolve_plan_layout(tiles, [], _rows([(0, 12)]))
    assert missing.source == "planner"
    assert missing.reason == "appended_missing"
    assert resolve_plan_layout(tiles, [], _rows([(0, 6), (0, 6)])).source == "fallback"


def test_edit_places_beside_related_without_moving_existing() -> None:
    existing = [
        {"i": "user-kpi", "x": 0, "y": 0, "w": 6, "h": 10},
        {"i": "user-table", "x": 0, "y": 10, "w": 12, "h": 14},
    ]
    frozen = [dict(item) for item in existing]
    slot = place_new_tile(
        existing,
        widget_type="ranked_breakdown",
        beside={"x": 0, "y": 0, "w": 6, "h": 10},
    )
    assert existing == frozen
    assert slot == {"x": 6, "y": 0, "w": 6, "h": 10}
    existing_slots = [
        {"x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]}
        for item in existing
    ]
    assert not _overlap(existing_slots + [slot])


def test_edit_opens_new_row_when_related_row_is_full() -> None:
    existing = [
        {"i": "a", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "b", "x": 6, "y": 0, "w": 6, "h": 6},
    ]
    frozen = [dict(item) for item in existing]
    slot = place_new_tile(
        existing,
        widget_type="tabular",
        beside={"x": 0, "y": 0, "w": 6, "h": 6},
    )
    assert existing == frozen
    assert slot["y"] >= 6
    assert slot["x"] == 0
    assert slot["w"] == 12
    combined = [
        {"x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]}
        for item in existing
    ] + [slot]
    assert not _overlap(combined)


def test_shared_row_height_uses_taller_tile() -> None:
    slots = [
        {"x": 0, "y": 0, "w": 4, "h": 6},
        {"x": 4, "y": 0, "w": 8, "h": 6},
        {"x": 0, "y": 6, "w": 12, "h": 14},
    ]
    updated = apply_row_heights(slots, [7, 12, 14])
    assert updated[0]["h"] == updated[1]["h"] == 12
    assert updated[0]["y"] == updated[1]["y"] == 0
    assert updated[2]["y"] == 12
    assert updated[2]["h"] == 14
    assert not _overlap(updated)


def test_type_change_reflows_that_row() -> None:
    row = [
        {"x": 0, "y": 0, "w": 6, "h": 6},
        {"x": 6, "y": 0, "w": 6, "h": 6},
    ]
    updated = reflow_row_for_type_change(
        row,
        changed_index=0,
        new_widget_type="time_trend",
        new_spec={"series": [{"points": [1, 2, 3]}]},
    )
    assert updated[0]["h"] == updated[1]["h"] == 12
    assert updated[0]["w"] == 6
    assert updated[1]["x"] == 6
    assert not _overlap(updated)


def test_type_change_unknown_index_is_noop() -> None:
    row = [{"x": 0, "y": 0, "w": 12, "h": 6}]
    assert reflow_row_for_type_change(
        row, changed_index=4, new_widget_type="tabular"
    ) == row


def test_height_from_spec_matches_result_shape() -> None:
    assert height_from_widget_spec("single_number", {"widget": "single_number"}) == 7
    assert height_from_widget_spec("time_trend", {"series": [{"points": [1, 2]}]}) == 12
    assert height_from_widget_spec("ranked_breakdown", {"items": [{}] * 5}) == 14
    assert (
        height_from_widget_spec("tabular", {"columns": ["a"], "rows": [{}] * 8})
        == 12
    )


def test_existing_layout_offsets_compiled_rows() -> None:
    tiles = _tiles("single_number", "single_number")
    rows = _rows([(0, 6), (1, 6)])
    existing = [{"i": "old", "x": 0, "y": 0, "w": 12, "h": 20}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["y"] == 20
    assert resolved.slots[1]["y"] == 20
    assert resolved.slots[0]["x"] == 0
    assert resolved.slots[1]["x"] == 6


def test_first_kept_kpi_fills_the_row() -> None:
    slot, patches = place_kept_tile([], widget_type="single_number")
    assert slot == {"x": 0, "y": 0, "w": 12, "h": 7}
    assert patches == ()


def test_kept_ranked_breakdown_height_follows_six_items() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "items": [
            {"label": "Nordics", "value": 3312},
            {"label": "DACH", "value": 2200},
            {"label": "LATAM", "value": 1489},
            {"label": "UKI", "value": 1007},
            {"label": "Iberia", "value": 398},
            {"label": "Benelux", "value": 382},
        ],
    }
    slot, patches = place_kept_tile(
        [],
        widget_type="ranked_breakdown",
        widget_spec=spec,
    )
    assert patches == ()
    assert slot["w"] == 12
    assert slot["h"] == height_from_widget_spec("ranked_breakdown", spec)
    assert slot["h"] == 16


def test_second_kept_kpi_shares_a_full_width_partner() -> None:
    existing = [{"i": "kpi-1", "x": 0, "y": 0, "w": 12, "h": 6, "user_placed": False}]
    slot, patches = place_kept_tile(existing, widget_type="single_number")
    assert slot == {"x": 6, "y": 0, "w": 6, "h": 6}
    assert patches == (
        {"i": "kpi-1", "x": 0, "y": 0, "w": 6, "h": 6},
    )
    assert existing[0]["w"] == 12


def test_kept_kpi_does_not_move_a_user_placed_partner() -> None:
    existing = [{"i": "kpi-1", "x": 0, "y": 0, "w": 12, "h": 6, "user_placed": True}]
    slot, patches = place_kept_tile(existing, widget_type="single_number")
    assert patches == ()
    assert slot["y"] >= 6
    assert slot["x"] == 0


# --- a strip of cards is laid out as a row of its own -------------------------

_STRIP_SPEC = {
    "widget": "single_number",
    "cards": [{"value_key": "b"}, {"value_key": "c"}],
}


def test_a_single_number_with_cards_is_laid_out_as_a_strip() -> None:
    from backend.api.plan_layout import layout_family

    assert layout_family("single_number", _STRIP_SPEC) == "kpi_strip"
    assert layout_family("single_number", {"widget": "single_number"}) == (
        "single_number"
    )
    assert layout_family("time_trend", _STRIP_SPEC) == "time_trend"
    assert layout_family("single_number@1", None) == "single_number"


def test_a_strip_takes_a_full_width_row_and_does_not_share_it_with_a_kpi() -> None:
    from types import SimpleNamespace

    from backend.api.plan_layout import compute_plan_layout

    slots = compute_plan_layout(
        [
            SimpleNamespace(widget_type="single_number"),
            SimpleNamespace(widget_type="kpi_strip"),
            SimpleNamespace(widget_type="single_number"),
        ],
        [],
    )

    assert [(s["x"], s["w"]) for s in slots] == [(0, 12), (0, 12), (0, 12)]
    assert slots[1]["h"] == 8
    assert slots[1]["y"] == slots[0]["y"] + slots[0]["h"]


def test_a_kept_strip_is_placed_full_width_and_tall_enough_for_its_cards() -> None:
    from backend.api.plan_layout import place_kept_tile

    slot, patches = place_kept_tile(
        [], widget_type="single_number", widget_spec=_STRIP_SPEC
    )
    assert (slot["w"], slot["h"]) == (12, 8)
    assert patches == ()

    later, later_patches = place_kept_tile(
        [{"i": "k", "x": 0, "y": 0, "w": 12, "h": 6}],
        widget_type="single_number",
        widget_spec=_STRIP_SPEC,
    )
    assert later["w"] == 12
    assert later["h"] == 8
    assert later_patches == ()
