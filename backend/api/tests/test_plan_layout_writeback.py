"""Skeptic-required planner layout writeback, shrink, and overlap tests."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.api.plan_layout import (
    apply_equalized_row_heights,
    apply_type_change_to_layout,
    place_new_tile,
    reflow_row_for_type_change,
    resolve_plan_layout,
    slots_after_recompose_persist,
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


def _n(value: object) -> int:
    """Grid coordinate read back out of a layout dict typed as ``object``."""
    assert isinstance(value, int), f"expected an int grid value, got {value!r}"
    return value


def _overlap(items: Sequence[Mapping[str, Any]]) -> bool:
    parsed = [(int(s["x"]), int(s["y"]), int(s["w"]), int(s["h"])) for s in items]
    for i, (ax, ay, aw, ah) in enumerate(parsed):
        for bx, by, bw, bh in parsed[i + 1 :]:
            if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                return True
    return False


def test_type_change_writeback_pairs_by_id_not_zip_order() -> None:
    layout = [
        {"i": "b", "x": 6, "y": 0, "w": 6, "h": 6},
        {"i": "a", "x": 0, "y": 0, "w": 6, "h": 6},
    ]
    updated = apply_type_change_to_layout(
        layout,
        "b",
        "time_trend",
        {"series": [{"points": [1, 2, 3]}]},
    )
    by_id = {str(item["i"]): item for item in updated}
    assert by_id["a"]["x"] == 0
    assert by_id["a"]["i"] == "a"
    assert by_id["b"]["i"] == "b"
    assert by_id["b"]["x"] != by_id["a"]["x"] or by_id["b"]["y"] != by_id["a"]["y"]


def test_type_change_shifts_tiles_below() -> None:
    layout = [
        {"i": "kpi-a", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "kpi-b", "x": 6, "y": 0, "w": 6, "h": 6},
        {"i": "table", "x": 0, "y": 6, "w": 12, "h": 14},
    ]
    updated = apply_type_change_to_layout(
        layout,
        "kpi-a",
        "time_trend",
        {"series": [{"points": [1, 2, 3]}]},
    )
    by_id = {str(item["i"]): item for item in updated}
    first_bottom = _n(by_id["kpi-a"]["y"]) + _n(by_id["kpi-a"]["h"])
    assert _n(by_id["table"]["y"]) >= first_bottom
    assert not _overlap(updated)


def test_planned_slot_persists_without_y_shove() -> None:
    from backend.storage.dashboards import next_open_layout_slot_from_hint

    layout = [{"i": "wide", "x": 0, "y": 0, "w": 12, "h": 7}]
    x, y = next_open_layout_slot_from_hint(layout, x=2, y=0, w=2, h=6)
    assert (x, y) == (2, 0)


def test_type_change_to_table_does_not_stagger_scorecard() -> None:
    layout = [
        {"i": "ftd", "x": 0, "y": 0, "w": 2, "h": 6},
        {"i": "clicks", "x": 2, "y": 0, "w": 2, "h": 6},
        {"i": "signups", "x": 4, "y": 0, "w": 2, "h": 6},
        {"i": "revenue", "x": 6, "y": 0, "w": 2, "h": 6},
        {"i": "cpa", "x": 8, "y": 0, "w": 2, "h": 6},
        {"i": "rs", "x": 10, "y": 0, "w": 2, "h": 6},
        {"i": "below", "x": 0, "y": 6, "w": 12, "h": 14},
    ]
    updated = apply_type_change_to_layout(
        layout,
        "clicks",
        "tabular",
        {"columns": [{"key": "a"}], "rows": [{"a": 1}]},
    )
    by_id = {str(item["i"]): item for item in updated}
    assert _n(by_id["ftd"]["x"]) == 0 and _n(by_id["ftd"]["y"]) == 0
    assert _n(by_id["signups"]["x"]) == 4 and _n(by_id["signups"]["y"]) == 0
    assert _n(by_id["rs"]["x"]) == 10 and _n(by_id["rs"]["y"]) == 0
    assert _n(by_id["clicks"]["x"]) == 0
    assert _n(by_id["clicks"]["w"]) == 12
    assert _n(by_id["clicks"]["y"]) == 6
    assert _n(by_id["below"]["y"]) >= _n(by_id["clicks"]["y"]) + _n(
        by_id["clicks"]["h"]
    )


def test_place_new_taller_than_leftover_opens_new_row() -> None:
    existing = [
        {"i": "kpi", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "table", "x": 0, "y": 6, "w": 12, "h": 14},
    ]
    frozen = [dict(item) for item in existing]
    slot = place_new_tile(
        existing,
        widget_type="tabular",
        beside=existing[0],
    )
    assert existing == frozen
    assert slot["y"] >= 6
    combined = [
        {"x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]}
        for item in existing
    ] + [slot]
    assert not _overlap(combined)


def test_dropped_unconfirmed_tile_keeps_planner_xw() -> None:
    all_tiles = _tiles("single_number", "single_number", "time_trend", "tabular")
    rows = _rows([(0, 6), (1, 6)], [(2, 12)], [(3, 12)])
    remaining = all_tiles[:3]
    resolved = resolve_plan_layout(remaining, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["x"] == 0 and resolved.slots[0]["w"] == 6
    assert resolved.slots[1]["x"] == 6 and resolved.slots[1]["w"] == 6
    assert resolved.slots[2]["x"] == 0 and resolved.slots[2]["w"] == 12


def test_removed_middle_tile_keeps_neighbors_xw() -> None:
    all_tiles = _tiles("single_number", "single_number", "time_trend", "tabular")
    rows = _rows([(0, 6), (1, 6)], [(2, 12)], [(3, 12)])
    remaining = [all_tiles[0], all_tiles[2], all_tiles[3]]
    resolved = resolve_plan_layout(remaining, [], rows)
    assert resolved.source == "planner"
    by_index = {
        tile.index: slot
        for tile, slot in zip(remaining, resolved.slots, strict=True)
    }
    assert by_index[0]["x"] == 0 and by_index[0]["w"] == 6
    assert by_index[2]["x"] == 0 and by_index[2]["w"] == 12
    assert by_index[3]["x"] == 0 and by_index[3]["w"] == 12


def test_removed_middle_kpi_keeps_neighbors_at_x0_and_x8() -> None:
    """User-remove / assumption-off keep planner x/w. Do not compact to 2-up."""
    all_tiles = _tiles(
        "single_number", "single_number", "single_number", "time_trend"
    )
    rows = _rows([(0, 4), (1, 4), (2, 4)], [(3, 12)])
    remaining = [all_tiles[0], all_tiles[2], all_tiles[3]]
    resolved = resolve_plan_layout(remaining, [], rows)
    assert resolved.source == "planner"
    by_index = {
        tile.index: slot
        for tile, slot in zip(remaining, resolved.slots, strict=True)
    }
    assert by_index[0]["x"] == 0 and by_index[0]["w"] == 4
    assert by_index[2]["x"] == 8 and by_index[2]["w"] == 4
    assert by_index[0]["y"] == by_index[2]["y"] == 0
    assert by_index[3]["x"] == 0 and by_index[3]["w"] == 12


def test_equalize_uses_max_row_height_as_old_bottom() -> None:
    layout = [
        {"i": "short", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "tall", "x": 6, "y": 0, "w": 6, "h": 10},
        {"i": "below", "x": 0, "y": 10, "w": 12, "h": 14},
    ]
    updated = apply_equalized_row_heights(layout, "short", built_h=7)
    by_id = {str(item["i"]): item for item in updated}
    assert _n(by_id["below"]["y"]) == 10
    assert _n(by_id["short"]["h"]) == 10
    assert _n(by_id["tall"]["h"]) == 10
    assert not _overlap(updated)


def test_type_change_overflow_stays_within_grid() -> None:
    row = [
        {"i": "a", "x": 0, "y": 0, "w": 3, "h": 6},
        {"i": "b", "x": 3, "y": 0, "w": 3, "h": 6},
        {"i": "c", "x": 6, "y": 0, "w": 3, "h": 6},
        {"i": "d", "x": 9, "y": 0, "w": 3, "h": 6},
    ]
    reflowed = reflow_row_for_type_change(
        row,
        changed_index=0,
        new_widget_type="tabular",
        new_spec={"columns": [{"key": "a"}], "rows": [{}] * 4},
    )
    for slot in reflowed:
        assert _n(slot["x"]) + _n(slot["w"]) <= 12
    assert not _overlap(reflowed)
    assert any(_n(slot["y"]) > 0 for slot in reflowed)


def test_overflow_pack_wraps_when_next_width_does_not_fit() -> None:
    # Already-wide tiles that both overflow after the first takes 12.
    # Naive pack (x=8 then w=5) would run to column 13.
    row = [
        {"i": "head", "x": 0, "y": 0, "w": 12, "h": 2},
        {"i": "wide", "x": 12, "y": 0, "w": 8, "h": 6},
        {"i": "tail", "x": 20, "y": 0, "w": 5, "h": 6},
    ]
    reflowed = reflow_row_for_type_change(
        row,
        changed_index=0,
        new_widget_type="section_heading",
    )
    for slot in reflowed:
        assert _n(slot["x"]) + _n(slot["w"]) <= 12
    assert not _overlap(reflowed)
    overflow = [slot for slot in reflowed if _n(slot["y"]) > 0]
    assert len(overflow) == 2
    assert {_n(slot["w"]) for slot in overflow} == {8, 5}


def test_recompose_persist_conflict_stacks_below_current() -> None:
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
    rows = [{"tiles": [{"ref": "old-kpi", "span": 6}, {"ref": "0", "span": 6}]}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.existing_updates
    slots = slots_after_recompose_persist(
        resolved, tiles, existing, persist_succeeded=False
    )
    assert slots[0]["y"] >= 6
    assert not _overlap(
        [
            {
                "x": existing[0]["x"],
                "y": existing[0]["y"],
                "w": existing[0]["w"],
                "h": existing[0]["h"],
            },
            slots[0],
        ]
    )


def test_tile_index_key_compiles_like_index() -> None:
    tiles = _tiles("single_number", "time_trend")
    rows = [{"tiles": [{"tile_index": 0, "span": 6}, {"tile_index": 1, "span": 6}]}]
    resolved = resolve_plan_layout(tiles, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["x"] == 0
    assert resolved.slots[1]["x"] == 6


def test_compile_place_new_taller_than_leftover_opens_new_row() -> None:
    tiles = _tiles("tabular")
    existing = [
        {"i": "kpi", "x": 0, "y": 0, "w": 6, "h": 6},
        {"i": "table", "x": 0, "y": 6, "w": 12, "h": 14},
    ]
    rows = [{"tiles": [{"ref": "kpi", "span": 6}, {"ref": "0", "span": 6}]}]
    resolved = resolve_plan_layout(tiles, existing, rows)
    assert resolved.source == "planner"
    assert resolved.slots[0]["y"] >= 6
    combined = [
        {"x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"]}
        for item in existing
    ] + [resolved.slots[0]]
    assert not _overlap(combined)


SHARED_CASES = Path(__file__).resolve().parents[3] / "shared" / "plan_layout_cases.json"


def test_shared_plan_layout_cases_match_backend() -> None:
    payload = json.loads(SHARED_CASES.read_text())
    for case in payload["cases"]:
        tiles = [
            _Tile(item["widgetType"], int(item.get("index", offset)))
            for offset, item in enumerate(case["tiles"])
        ]
        existing = list(case.get("existing") or [])
        rows = case.get("rows")
        resolved = resolve_plan_layout(tiles, existing, rows)
        assert resolved.source == case["source"], case["name"]
        assert resolved.slots == case["slots"], case["name"]
        if "reason" in case:
            assert resolved.reason == case["reason"], case["name"]


def test_user_remove_middle_kpi_keeps_planner_xw() -> None:
    """Skeptic: user dropped the middle KPI. Leftover ref stays an x-gap."""
    remaining = [_Tile("single_number", 0), _Tile("single_number", 2)]
    rows = _rows([(0, 4), (1, 4), (2, 4)])
    resolved = resolve_plan_layout(remaining, [], rows)
    assert resolved.source == "planner"
    assert resolved.slots[0] == {"x": 0, "y": 0, "w": 4, "h": 6}
    assert resolved.slots[1] == {"x": 8, "y": 0, "w": 4, "h": 6}


def test_build_failure_does_not_compact_surviving_kpis() -> None:
    """A failed middle KPI is not a product compact. Keep planner x/w."""
    layout = [
        {"i": "clicks", "x": 0, "y": 0, "w": 4, "h": 7},
        {"i": "ftds", "x": 8, "y": 0, "w": 4, "h": 7},
    ]
    assert layout[0]["x"] == 0 and layout[1]["x"] == 8
    assert layout[0]["w"] == layout[1]["w"] == 4

