"""Semantic recomposition that never moves user-placed tiles."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from backend.api.plan_layout import GRID_COLS, plan_time_height, widget_min_size

__all__ = ["recompose_layout"]

_SEMANTIC_RANK = {
    "section_heading": 0,
    "single_number": 1,
    "time_trend": 2,
    "ranked_breakdown": 3,
    "tabular": 4,
    "pivot_table": 4,
    "prose": 5,
}


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def recompose_layout(
    layout: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    """Re-place system tiles in reading order; sticky tiles keep geometry."""
    items = [dict(item) for item in layout]
    sticky = [item for item in items if item.get("user_placed") is True]
    fluid = [item for item in items if item.get("user_placed") is not True]
    if not fluid:
        return items

    fluid.sort(key=_semantic_key)
    placed: list[dict[str, object]] = [dict(item) for item in sticky]
    cursor_y = 0
    if sticky:
        # Pack fluid below sticky tiles so a user-placed tile never moves.
        cursor_y = max(
            _as_int(item.get("y", 0)) + _as_int(item.get("h", 0)) for item in sticky
        )

    row: list[dict[str, object]] = []
    row_width = 0
    row_rank: int | None = None

    def flush_row() -> None:
        nonlocal row, row_width, row_rank, cursor_y
        if not row:
            return
        x = 0
        row_h = max(_as_int(item["h"]) for item in row)
        for item in row:
            item["x"] = x
            item["y"] = cursor_y
            x += _as_int(item["w"])
            placed.append(item)
        cursor_y += row_h
        row = []
        row_width = 0
        row_rank = None

    for item in fluid:
        next_item = dict(item)
        widget = _widget_type(next_item)
        rank = _SEMANTIC_RANK.get(widget, 9)
        min_w, _min_h = widget_min_size(widget)
        height = _as_int(next_item.get("h") or plan_time_height(widget))
        width = _width_for(widget, min_w)
        next_item["w"] = width
        next_item["h"] = height
        next_item["user_placed"] = False

        same_kpi_row = rank == 1 and row_rank == 1 and row_width + width <= GRID_COLS
        paired_breakdown = (
            rank == 3 and row_rank == 3 and row_width + width <= GRID_COLS
        )
        if row and not (same_kpi_row or paired_breakdown):
            flush_row()
        if row_width + width > GRID_COLS:
            flush_row()
        row.append(next_item)
        row_width += width
        row_rank = rank
        if rank not in {1, 3}:
            flush_row()
    flush_row()
    return placed


def _semantic_key(item: Mapping[str, object]) -> tuple[int, str]:
    return (_SEMANTIC_RANK.get(_widget_type(item), 9), str(item.get("i", "")))


def _widget_type(item: Mapping[str, object]) -> str:
    raw = item.get("widget_type")
    if isinstance(raw, str) and raw:
        return raw
    spec = item.get("widget_spec")
    if isinstance(spec, Mapping):
        widget = spec.get("widget")
        if isinstance(widget, str):
            return widget.split("@", maxsplit=1)[0]
    return ""


def _width_for(widget: str, min_w: int) -> int:
    if widget == "single_number":
        return max(min_w, 3)
    if widget == "ranked_breakdown":
        return max(min_w, 6)
    return GRID_COLS
