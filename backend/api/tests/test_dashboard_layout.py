"""Unit tests for compute_plan_layout — pure function, no DB required."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from backend.api.plan_layout import compute_plan_layout
from backend.reports.persist import LayoutHint, _default_layout_hint


@dataclass
class _Tile:
    widget_type: str
    index: int = 0


def _tiles(*widget_types: str) -> list[_Tile]:
    return [_Tile(wtype, i) for i, wtype in enumerate(widget_types)]


# ---------------------------------------------------------------------------
# single_number grouping
# ---------------------------------------------------------------------------


def test_single_kpi_full_width() -> None:
    slots = compute_plan_layout(_tiles("single_number"), [])
    assert len(slots) == 1
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 6}


def test_two_kpis_half_width() -> None:
    slots = compute_plan_layout(_tiles("single_number", "single_number"), [])
    assert len(slots) == 2
    assert slots[0] == {"x": 0, "y": 0, "w": 6, "h": 6}
    assert slots[1] == {"x": 6, "y": 0, "w": 6, "h": 6}


def test_three_kpis_third_width() -> None:
    tiles = _tiles("single_number", "single_number", "single_number")
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 3
    assert slots[0] == {"x": 0, "y": 0, "w": 4, "h": 6}
    assert slots[1] == {"x": 4, "y": 0, "w": 4, "h": 6}
    assert slots[2] == {"x": 8, "y": 0, "w": 4, "h": 6}


def test_four_kpis_quarter_width() -> None:
    tiles = _tiles("single_number", "single_number", "single_number", "single_number")
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 4
    assert slots[0]["x"] == 0
    assert slots[1]["x"] == 3
    assert slots[2]["x"] == 6
    assert slots[3]["x"] == 9
    for s in slots:
        assert s["w"] == 3
        assert s["h"] == 6
        assert s["y"] == 0


def test_five_kpis_split_rows() -> None:
    tiles = _tiles(*["single_number"] * 5)
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 5
    # First 4 in row 0 at h=6, then 1 in row 1 at y=6
    for s in slots[:4]:
        assert s["y"] == 0
        assert s["h"] == 6
    assert slots[4]["y"] == 6
    assert slots[4]["w"] == 12  # lone KPI in second row → full width


# ---------------------------------------------------------------------------
# time_trend
# ---------------------------------------------------------------------------


def test_time_trend_full_width() -> None:
    slots = compute_plan_layout(_tiles("time_trend"), [])
    assert len(slots) == 1
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 10}


def test_section_heading_full_width_short() -> None:
    slots = compute_plan_layout(_tiles("section_heading"), [])
    assert len(slots) == 1
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 2}


# ---------------------------------------------------------------------------
# ranked_breakdown pairing
# ---------------------------------------------------------------------------


def test_two_breakdowns_side_by_side() -> None:
    tiles = _tiles("ranked_breakdown", "ranked_breakdown")
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 2
    assert slots[0] == {"x": 0, "y": 0, "w": 6, "h": 10}
    assert slots[1] == {"x": 6, "y": 0, "w": 6, "h": 10}


def test_three_breakdowns_pair_plus_solo() -> None:
    tiles = _tiles("ranked_breakdown", "ranked_breakdown", "ranked_breakdown")
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 3
    # Pair shares row 0
    assert slots[0]["y"] == 0
    assert slots[0]["w"] == 6
    assert slots[1]["y"] == 0
    assert slots[1]["w"] == 6
    # Lone breakdown on next row, full width
    assert slots[2]["y"] == 10
    assert slots[2]["w"] == 12


def test_one_breakdown_full_width() -> None:
    slots = compute_plan_layout(_tiles("ranked_breakdown"), [])
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 10}


# ---------------------------------------------------------------------------
# tabular
# ---------------------------------------------------------------------------


def test_tabular_full_width() -> None:
    slots = compute_plan_layout(_tiles("tabular"), [])
    assert len(slots) == 1
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 14}


def test_pivot_table_full_width() -> None:
    slots = compute_plan_layout(_tiles("pivot_table"), [])
    assert len(slots) == 1
    assert slots[0] == {"x": 0, "y": 0, "w": 12, "h": 14}


def test_default_layout_hint_uses_pivot_table_size() -> None:
    hint = _default_layout_hint({"widget": "pivot_table", "version": 1})

    assert hint == LayoutHint(w=12, h=14)


# ---------------------------------------------------------------------------
# mixed canonical order
# ---------------------------------------------------------------------------


def test_mixed_canonical_order() -> None:
    """2 KPIs → trend → 2 breakdowns → table produces correct layout."""
    tiles = _tiles(
        "single_number",
        "single_number",
        "time_trend",
        "ranked_breakdown",
        "ranked_breakdown",
        "tabular",
    )
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == 6

    kpi_a, kpi_b = slots[0], slots[1]
    assert kpi_a["y"] == kpi_b["y"] == 0
    assert kpi_a["w"] == kpi_b["w"] == 6

    trend = slots[2]
    assert trend["y"] == 6  # after 1 KPI row of h=6
    assert trend["w"] == 12

    bd_a, bd_b = slots[3], slots[4]
    assert bd_a["y"] == bd_b["y"] == 16  # 6 + 10
    assert bd_a["w"] == bd_b["w"] == 6

    table = slots[5]
    assert table["y"] == 26  # 6 + 10 + 10
    assert table["w"] == 12
    assert table["h"] == 14


# ---------------------------------------------------------------------------
# existing layout offsets y
# ---------------------------------------------------------------------------


def test_existing_layout_offsets_y() -> None:
    existing = [{"i": "abc", "x": 0, "y": 0, "w": 12, "h": 20}]
    slots = compute_plan_layout(_tiles("single_number"), existing)
    assert slots[0]["y"] >= 20


# ---------------------------------------------------------------------------
# slot count invariant
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "widget_types",
    [
        ["single_number"] * 7,
        ["time_trend", "ranked_breakdown", "ranked_breakdown", "tabular"],
        ["single_number", "single_number", "time_trend", "ranked_breakdown", "tabular"],
    ],
)
def test_slot_count_matches_tile_count(widget_types: list[str]) -> None:
    tiles = _tiles(*widget_types)
    slots = compute_plan_layout(tiles, [])
    assert len(slots) == len(tiles)


# ---------------------------------------------------------------------------
# unknown widget type fallback
# ---------------------------------------------------------------------------


def test_unknown_widget_type_fallback() -> None:
    slots = compute_plan_layout(_tiles("funnel"), [])
    assert len(slots) == 1
    assert slots[0]["w"] == 6
    assert slots[0]["h"] == 8


def test_empty_tiles_returns_empty() -> None:
    assert compute_plan_layout([], []) == []
