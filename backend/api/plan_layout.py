"""Planner layout compiler: rows + spans → x/y/w/h.

The planner is the page designer. EtchBI compiles spans onto the 12-col
grid. It does not redesign the page.

Craft only:
- 1–12 tiles per row (KPI minW=2 still caps a scorecard at 6)
- spans are positive integers that sum to at most 12
- span >= widget minW
- no unknown-only rows, no duplicate refs
- no overlap (row compilation guarantees this)

Recoverable numbering (1-based indexes) is shifted. A missing proposed
tile is appended below. Invalid composition is a tool error at propose
time; ``compute_plan_layout`` is last-resort only when layout is absent.

Planner owns width. After Insight builds, ``height_from_widget_spec`` sets
height from widget type + result shape; shared-row height is the taller
tile. Min sizes stay so nothing gets crushed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Literal

GRID_COLS = 12
MAX_TILES_PER_ROW = 12
_TABLE_WIDGETS = frozenset({"tabular", "pivot_table"})

# Plan-time heights (width is planner-owned; these are only a first guess
# so ghosts and the initial persist have a stable box before results exist).
_PLAN_HEIGHTS: dict[str, int] = {
    "section_heading": 2,
    "single_number": 6,
    "kpi_strip": 8,
    "prose": 8,
    "time_trend": 10,
    "ranked_breakdown": 10,
    "tabular": 14,
    "pivot_table": 14,
}

_MIN_SIZES: dict[str, tuple[int, int]] = {
    "section_heading": (12, 2),
    "single_number": (2, 5),
    "kpi_strip": (4, 7),
    "prose": (3, 4),
    "time_trend": (4, 8),
    "ranked_breakdown": (3, 6),
    "tabular": (5, 8),
    "pivot_table": (5, 8),
}

_DEFAULT_MIN = (3, 3)


@dataclass(frozen=True, slots=True)
class ResolvedPlanLayout:
    """One slot per proposed tile, aligned by tile index.

    ``existing_updates`` is set only on a full recompose (every existing
    tile id appears in the planner rows). Callers apply those x/y/w/h
    patches so "make this look better" can move tiles; place-new never
    populates it.
    """

    slots: list[dict[str, int]]
    source: Literal["planner", "fallback"]
    reason: str | None = None
    existing_updates: tuple[dict[str, object], ...] = ()



#: A row of number cards. It is laid out as a family of its own: the cards sit
#: side by side only when the tile is wide, and each carries a change and a
#: comparison, so a strip shares its row with nothing and is taller than one KPI.
KPI_STRIP = "kpi_strip"


def layout_family(widget: str, widget_spec: Mapping[str, object] | None) -> str:
    """The family a tile is laid out as: a strip of cards is not a lone KPI."""
    family = widget.split("@", maxsplit=1)[0]
    cards = widget_spec.get("cards") if widget_spec is not None else None
    if family == "single_number" and isinstance(cards, list) and cards:
        return KPI_STRIP
    return family


def widget_min_size(widget_type: str) -> tuple[int, int]:
    return _MIN_SIZES.get(widget_type, _DEFAULT_MIN)


def plan_time_height(widget_type: str) -> int:
    return _PLAN_HEIGHTS.get(widget_type, 8)


def height_from_widget_spec(
    widget_type: str,
    widget_spec: Mapping[str, object] | None = None,
) -> int:
    """Backend mirror of frontend ``defaultTileSize`` *height* only.

    Width stays planner-owned. Height adapts to the built result so the
    user can read the data without constantly resizing.
    """
    _min_w, min_h = widget_min_size(widget_type)
    fallback = plan_time_height(widget_type)
    if widget_type == "section_heading":
        return 2
    if widget_type == "single_number":
        return max(min_h, 7)
    if not widget_spec:
        return max(min_h, fallback)

    if widget_type == "prose":
        markdown = widget_spec.get("markdown")
        if not isinstance(markdown, str):
            return max(min_h, fallback)
        words = len(markdown.split())
        return _clamp(min_h, max(5, (words + 19) // 20), 14)

    if widget_type == "time_trend":
        series = widget_spec.get("series")
        first = series[0] if isinstance(series, list) and series else series
        points = first.get("points") if isinstance(first, Mapping) else None
        if not isinstance(points, list):
            return max(min_h, fallback)
        return 12

    if widget_type == "ranked_breakdown":
        items = widget_spec.get("items")
        if not isinstance(items, list):
            return max(min_h, fallback)
        return _clamp(min_h, 4 + len(items) * 2, 18)

    if widget_type in {"tabular", "pivot_table"}:
        rows = widget_spec.get("rows")
        if not isinstance(rows, list):
            return max(min_h, fallback)
        return _clamp(min_h, 4 + min(len(rows), 10), 18)

    return max(min_h, fallback)



def planner_rows_from_slots(
    slots: Sequence[Mapping[str, int]],
) -> list[dict[str, object]]:
    """Turn stacked x/y/w/h slots into finalize_plan row grammar.

    Review and ``resolve_plan_layout`` speak ``{tiles: [{index, span}]}``.
    After the plan compiler splits a packed tile, the planner's original
    rows are stale; this is how the fallback stacker writes the new page
    in that grammar so build-time compilation still sees a valid layout.
    """

    rows: list[dict[str, object]] = []
    current_y: int | None = None
    current: list[dict[str, int]] = []
    for index, slot in enumerate(slots):
        y = int(slot["y"])
        if current_y is not None and y != current_y:
            rows.append({"tiles": current})
            current = []
        current_y = y
        current.append({"index": index, "span": int(slot["w"])})
    if current:
        rows.append({"tiles": current})
    return rows


def compute_plan_layout(
    tiles: Sequence[object],
    existing_layout: list[dict[str, object]],
) -> list[dict[str, int]]:
    """Fallback type-grouping layout used when planner rows are missing/invalid."""
    y_offset = _bottom(existing_layout)
    slots: list[dict[str, int]] = []
    i = 0
    while i < len(tiles):
        wtype = str(getattr(tiles[i], "widget_type", ""))

        if wtype == "single_number":
            group: list[object] = []
            while i < len(tiles) and str(getattr(tiles[i], "widget_type", "")) == wtype:
                group.append(tiles[i])
                i += 1
            j = 0
            while j < len(group):
                chunk = group[j : j + 4]
                n = len(chunk)
                w = GRID_COLS // n
                h = 6
                for k in range(n):
                    slots.append({"x": k * w, "y": y_offset, "w": w, "h": h})
                y_offset += h
                j += n

        elif wtype == KPI_STRIP:
            slots.append({"x": 0, "y": y_offset, "w": 12, "h": 8})
            y_offset += 8
            i += 1

        elif wtype == "ranked_breakdown":
            group = []
            while i < len(tiles) and str(getattr(tiles[i], "widget_type", "")) == wtype:
                group.append(tiles[i])
                i += 1
            j = 0
            while j < len(group):
                pair = group[j : j + 2]
                if len(pair) == 2:
                    slots.append({"x": 0, "y": y_offset, "w": 6, "h": 10})
                    slots.append({"x": 6, "y": y_offset, "w": 6, "h": 10})
                else:
                    slots.append({"x": 0, "y": y_offset, "w": 12, "h": 10})
                y_offset += 10
                j += len(pair)

        elif wtype == "time_trend":
            slots.append({"x": 0, "y": y_offset, "w": 12, "h": 10})
            y_offset += 10
            i += 1

        elif wtype == "section_heading":
            slots.append({"x": 0, "y": y_offset, "w": 12, "h": 2})
            y_offset += 2
            i += 1

        elif wtype in {"tabular", "pivot_table"}:
            slots.append({"x": 0, "y": y_offset, "w": 12, "h": 14})
            y_offset += 14
            i += 1

        else:
            slots.append({"x": 0, "y": y_offset, "w": 6, "h": 8})
            y_offset += 8
            i += 1

    return slots


def resolve_plan_layout(
    tiles: Sequence[object],
    existing_layout: list[dict[str, object]],
    rows: object | None = None,
) -> ResolvedPlanLayout:
    """Compile planner rows, or fall back to ``compute_plan_layout``."""
    fallback_slots = compute_plan_layout(tiles, existing_layout)
    if not tiles:
        return ResolvedPlanLayout(slots=[], source="fallback", reason="no_tiles")
    if rows is None:
        return ResolvedPlanLayout(
            slots=fallback_slots, source="fallback", reason="missing"
        )

    compiled, reason, existing_updates = _try_compile(
        tiles, existing_layout, rows
    )
    if compiled is None:
        return ResolvedPlanLayout(
            slots=fallback_slots, source="fallback", reason=reason
        )
    return ResolvedPlanLayout(
        slots=compiled,
        source="planner",
        reason=None if reason == "ok" else reason,
        existing_updates=existing_updates,
    )


def planner_layout_error(
    tiles: Sequence[object],
    rows: object,
) -> str | None:
    """Why planner rows cannot compile, or None if they can.

    Propose-time tool error so the model retries instead of a silent stacker.
    """
    compiled, reason, _unused = _try_compile(tiles, [], rows)
    if compiled is None:
        return reason
    return None


def place_new_tile(
    existing_layout: list[dict[str, object]],
    *,
    widget_type: str,
    span: int | None = None,
    beside: dict[str, object] | None = None,
    height: int | None = None,
) -> dict[str, int]:
    """Place one new tile without moving existing items.

    Sit it in leftover space beside a related tile when that leftover is
    wide enough; otherwise open a new row below the current page.
    """
    min_w, min_h = widget_min_size(widget_type)
    placed_h = height if height is not None else plan_time_height(widget_type)
    width = span if isinstance(span, int) and span >= min_w else None

    needed_h = max(placed_h, min_h)
    if beside is not None:
        leftover = _leftover_beside(existing_layout, beside)
        if leftover is not None:
            free_x, free_w, row_y, row_h = leftover
            placed_w = width if width is not None and width <= free_w else free_w
            # Leftover that cannot fit this tile min/plan height must not
            # grow into tiles below. Open a new row instead of overlapping.
            if placed_w >= min_w and needed_h <= row_h:
                return {
                    "x": free_x,
                    "y": row_y,
                    "w": placed_w,
                    "h": max(needed_h, row_h),
                }

    default_w = _default_new_width(widget_type)
    placed_w = width if width is not None else max(min_w, default_w)
    placed_w = min(placed_w, GRID_COLS)
    return {
        "x": 0,
        "y": _bottom(existing_layout),
        "w": placed_w,
        "h": max(placed_h, min_h),
    }


def place_kept_tile(
    existing_layout: list[dict[str, object]],
    *,
    widget_type: str,
    widget_spec: Mapping[str, object] | None = None,
) -> tuple[dict[str, int], tuple[dict[str, object], ...]]:
    """Place a kept answer.

    A lone first KPI fills the row, matching ``compute_plan_layout``. A later
    KPI that would otherwise stack under a full-width system KPI shares that
    row equally instead. User-placed tiles are never moved.

    Height comes from the frozen spec (item count), not plan-time 10, so a
    six-region breakdown is tall enough to paint every bar.

    Returns ``(new_slot, patches)``. ``patches`` rewrite existing item
    geometry (``i``, ``x``, ``y``, ``w``, ``h``) the caller must persist.
    """
    family = layout_family(widget_type, widget_spec)
    spec_h = height_from_widget_spec(family, widget_spec)
    if not existing_layout:
        slots = compute_plan_layout(
            [SimpleNamespace(widget_type=family)],
            [],
        )
        slot = dict(slots[0])
        slot["h"] = spec_h
        return slot, ()

    shared = _share_system_kpi_row(existing_layout, family)
    if shared is not None:
        return shared

    placed = place_new_tile(
        existing_layout,
        widget_type=family,
        beside=existing_layout[-1],
        height=spec_h,
    )
    return placed, ()


def _share_system_kpi_row(
    layout: list[dict[str, object]],
    family: str,
) -> tuple[dict[str, int], tuple[dict[str, object], ...]] | None:
    if family != "single_number" or not layout:
        return None
    max_y = max(_grid_int(item.get("y"), 0) for item in layout)
    row = [item for item in layout if _grid_int(item.get("y"), 0) == max_y]
    if not row or any(item.get("user_placed") is True for item in row):
        return None
    n = len(row) + 1
    if n > 4:
        return None
    # KPI rows are short. A table or trend on the last row must not be crushed.
    for item in row:
        height = _grid_int(item.get("h"), 0)
        if height < 5 or height > 7:
            return None
    width = GRID_COLS // n
    height = max(_grid_int(item.get("h"), 6) for item in row)
    y = _grid_int(row[0].get("y"), 0)
    ordered = sorted(row, key=lambda item: _grid_int(item.get("x"), 0))
    patches = tuple(
        {
            "i": item.get("i"),
            "x": index * width,
            "y": y,
            "w": width,
            "h": height,
        }
        for index, item in enumerate(ordered)
    )
    new_slot = {"x": (n - 1) * width, "y": y, "w": width, "h": height}
    return new_slot, patches


def apply_row_heights(
    slots: Sequence[Mapping[str, int]],
    heights: Sequence[int],
    *,
    y_offset: int = 0,
) -> list[dict[str, int]]:
    """Equalize height within each shared-y row and restack rows.

    ``heights[i]`` is the data-driven height for ``slots[i]``. Tiles that
    share a ``y`` (a planner row) take the max; later rows shift down.
    Widths are preserved.
    """
    if len(slots) != len(heights):
        raise ValueError("heights must align with slots")
    if not slots:
        return []

    groups: list[list[int]] = []
    current: list[int] = []
    current_y: int | None = None
    for index, slot in enumerate(slots):
        slot_y = slot["y"]
        if current_y is None or slot_y != current_y:
            if current:
                groups.append(current)
            current = [index]
            current_y = slot_y
        else:
            current.append(index)
    if current:
        groups.append(current)

    result = [dict(slot) for slot in slots]
    y = y_offset
    for group in groups:
        row_h = max(heights[i] for i in group)
        for i in group:
            result[i]["y"] = y
            result[i]["h"] = row_h
        y += row_h
    return result


def reflow_row_for_type_change(
    row: Sequence[Mapping[str, object]],
    *,
    changed_index: int,
    new_widget_type: str,
    new_spec: Mapping[str, object] | None = None,
) -> list[dict[str, object]]:
    """Keep planner widths; bump the changed tile to minW if crushed.

    If the row then overflows 12, overflow tiles move to a new row below.
    Shared-row height becomes the taller tile after the type change.
    Extra keys (including ``i``) are preserved so callers can pair by id.
    """
    if not row or not (0 <= changed_index < len(row)):
        return [dict(slot) for slot in row]

    min_w, min_h = widget_min_size(new_widget_type)
    new_h = max(min_h, height_from_widget_spec(new_widget_type, new_spec))
    updated = [dict(slot) for slot in row]
    changed = updated[changed_index]
    changed["w"] = max(_grid_int(changed["w"]), min_w)
    changed["h"] = new_h

    y = min(_grid_int(slot["y"]) for slot in updated)
    kept: list[dict[str, object]] = []
    overflow: list[dict[str, object]] = []
    x = 0
    for slot in sorted(updated, key=lambda item: _grid_int(item["x"])):
        width = _grid_int(slot["w"])
        if x + width > GRID_COLS:
            overflow.append(slot)
            continue
        slot["x"] = x
        slot["y"] = y
        kept.append(slot)
        x += width

    row_h = max((_grid_int(slot["h"]) for slot in kept), default=new_h)
    for slot in kept:
        extra = min_h if slot is changed else 0
        slot["h"] = max(_grid_int(slot["h"]), row_h, extra)

    if overflow:
        next_y = y + row_h
        ox = 0
        overflow_h = max(_grid_int(slot["h"]) for slot in overflow)
        for slot in overflow:
            width = _grid_int(slot["w"])
            if ox > 0 and ox + width > GRID_COLS:
                ox = 0
                next_y += overflow_h
            slot["x"] = ox
            slot["y"] = next_y
            slot["h"] = overflow_h
            ox += width
            if ox >= GRID_COLS:
                ox = 0
                next_y += overflow_h
    return kept + overflow


def _lift_table_off_shared_row(
    layout: list[dict[str, object]],
    target: dict[str, object],
    row_items: Sequence[dict[str, object]],
    new_widget_type: str,
    new_spec: Mapping[str, object] | None,
) -> list[dict[str, object]]:
    """Keep scorecard peers in place; put the table on its own full-width row."""
    min_w, min_h = widget_min_size(new_widget_type)
    new_h = max(min_h, height_from_widget_spec(new_widget_type, new_spec))
    row_y = _grid_int(target.get("y"))
    old_row_h = max((_grid_int(item.get("h")) for item in row_items), default=0)
    old_bottom = row_y + old_row_h
    siblings = [
        item
        for item in row_items
        if str(item.get("i")) != str(target.get("i"))
    ]
    sib_h = max((_grid_int(item.get("h")) for item in siblings), default=old_row_h)
    for item in siblings:
        item["y"] = row_y
        item["h"] = sib_h
    table_y = row_y + sib_h
    target["x"] = 0
    target["y"] = table_y
    target["w"] = max(GRID_COLS, min_w)
    target["h"] = new_h
    new_bottom = table_y + new_h
    _shift_items_below(layout, row_items, old_bottom, new_bottom)
    return layout


def apply_type_change_to_layout(
    layout: list[dict[str, object]],
    pin_id: str,
    new_widget_type: str,
    new_spec: Mapping[str, object] | None = None,
) -> list[dict[str, object]]:
    """Reflow the pin row, write back by id, and shift tiles below."""
    current = [dict(item) for item in layout]
    target = next((item for item in current if str(item.get("i")) == pin_id), None)
    if target is None:
        return current
    row_y = _grid_int(target.get("y"))
    row_items = [item for item in current if _grid_int(item.get("y")) == row_y]
    old_row_h = max((_grid_int(item.get("h")) for item in row_items), default=0)
    old_bottom = row_y + old_row_h
    changed_index = next(
        (i for i, item in enumerate(row_items) if str(item.get("i")) == pin_id),
        0,
    )
    if new_widget_type in _TABLE_WIDGETS and len(row_items) > 1:
        return _lift_table_off_shared_row(
            current,
            target,
            row_items,
            new_widget_type,
            new_spec,
        )
    reflowed = reflow_row_for_type_change(
        row_items,
        changed_index=changed_index,
        new_widget_type=new_widget_type,
        new_spec=new_spec,
    )
    _write_slots_by_id(row_items, reflowed)
    new_bottom = max(
        (_grid_int(slot["y"]) + _grid_int(slot["h"]) for slot in reflowed),
        default=old_bottom,
    )
    _shift_items_below(current, row_items, old_bottom, new_bottom)
    return current


def apply_equalized_row_heights(
    layout: list[dict[str, object]],
    pin_id: str,
    built_h: int,
) -> list[dict[str, object]]:
    """Equalize the pin row using max(h) as the old height; shift below."""
    current = [dict(item) for item in layout]
    target = next((item for item in current if str(item.get("i")) == pin_id), None)
    if target is None:
        return current
    row_y = _grid_int(target.get("y"))
    row_items = [item for item in current if _grid_int(item.get("y")) == row_y]
    old_row_h = max((_grid_int(item.get("h")) for item in row_items), default=0)
    row_slots = [
        {
            "i": item.get("i"),
            "x": _grid_int(item.get("x")),
            "y": _grid_int(item.get("y")),
            "w": _grid_int(item.get("w")),
            "h": _grid_int(item.get("h")),
        }
        for item in row_items
    ]
    heights = [
        built_h if str(item.get("i")) == pin_id else _grid_int(item.get("h"))
        for item in row_items
    ]
    equalized = apply_row_heights(
        [
            {
                "x": _grid_int(slot["x"]),
                "y": _grid_int(slot["y"]),
                "w": _grid_int(slot["w"]),
                "h": _grid_int(slot["h"]),
            }
            for slot in row_slots
        ],
        heights,
        y_offset=row_y,
    )
    equalized_by_id = {
        str(original.get("i")): slot
        for original, slot in zip(row_slots, equalized, strict=True)
        if original.get("i") is not None
    }
    if len(equalized_by_id) != len(equalized):
        raise ValueError("row slots must include i for pairing")
    for item in row_items:
        slot = equalized_by_id.get(str(item.get("i")))
        if slot is None:
            continue
        item["w"] = slot["w"]
        item["h"] = slot["h"]
        item["y"] = slot["y"]
    new_row_h = max((_grid_int(item.get("h")) for item in row_items), default=old_row_h)
    _shift_items_below(current, row_items, row_y + old_row_h, row_y + new_row_h)
    return current


def slots_after_recompose_persist(
    resolved: ResolvedPlanLayout,
    tiles: Sequence[object],
    current_layout: list[dict[str, object]],
    *,
    persist_succeeded: bool,
) -> list[dict[str, int]]:
    """If existing tiles did not move, stack new tiles below the current page."""
    if resolved.existing_updates and not persist_succeeded:
        return compute_plan_layout(tiles, current_layout)
    return [dict(slot) for slot in resolved.slots]


def _write_slots_by_id(
    items: list[dict[str, object]],
    slots: Sequence[Mapping[str, object]],
) -> None:
    by_id = {
        str(slot.get("i")): slot
        for slot in slots
        if slot.get("i") is not None
    }
    if len(by_id) != len(slots):
        raise ValueError("reflowed slots must include i for pairing")
    for item in items:
        slot = by_id.get(str(item.get("i")))
        if slot is None:
            continue
        item["x"] = slot["x"]
        item["y"] = slot["y"]
        item["w"] = slot["w"]
        item["h"] = slot["h"]


def _shift_items_below(
    layout: list[dict[str, object]],
    row_items: Sequence[Mapping[str, object]],
    old_bottom: int,
    new_bottom: int,
) -> None:
    delta = new_bottom - old_bottom
    if not delta:
        return
    row_ids = {str(item.get("i")) for item in row_items if item.get("i") is not None}
    for item in layout:
        if str(item.get("i")) in row_ids:
            continue
        item_y = _grid_int(item.get("y"))
        if item_y >= old_bottom:
            item["y"] = item_y + delta




def _shift_one_based_indices(
    parsed: list[list[dict[str, int | str]]],
    tile_count: int,
) -> tuple[list[list[dict[str, int | str]]], bool]:
    """Shift 1-based planner indices to 0-based when the set is {1..n}."""
    if tile_count < 1:
        return parsed, False
    numbers: list[int] = []
    for row in parsed:
        for tile in row:
            ref = str(tile["ref"])
            if not ref.isdigit():
                return parsed, False
            numbers.append(int(ref))
    if not numbers:
        return parsed, False
    if min(numbers) != 1 or any(n < 1 or n > tile_count for n in numbers):
        return parsed, False
    if len(numbers) != len(set(numbers)):
        return parsed, False
    shifted = [
        [{**tile, "ref": str(int(str(tile["ref"])) - 1)} for tile in row]
        for row in parsed
    ]
    return shifted, True


def _append_missing_proposed(
    parsed: list[list[dict[str, int | str]]],
    proposed_refs: Sequence[str],
) -> tuple[list[list[dict[str, int | str]]], bool]:
    mentioned = {str(tile["ref"]) for row in parsed for tile in row}
    if not any(ref in mentioned for ref in proposed_refs):
        return parsed, False
    missing = [ref for ref in proposed_refs if ref not in mentioned]
    if not missing:
        return parsed, False
    output = list(parsed)
    for ref in missing:
        output.append([{"ref": ref, "span": GRID_COLS}])
    return output, True


def _coerce_parsed_rows(
    parsed: list[list[dict[str, int | str]]],
    tiles: Sequence[object],
    existing_layout: list[dict[str, object]],
) -> tuple[list[list[dict[str, int | str]]], str]:
    del existing_layout
    proposed = _proposed_index(tiles)
    reasons: list[str] = []
    parsed, shifted = _shift_one_based_indices(parsed, len(tiles))
    if shifted:
        reasons.append("coerced_index_base")
    parsed, appended = _append_missing_proposed(parsed, list(proposed))
    if appended:
        reasons.append("appended_missing")
    return parsed, "+".join(reasons) if reasons else "ok"


def _try_compile(
    tiles: Sequence[object],
    existing_layout: list[dict[str, object]],
    rows: object,
) -> tuple[list[dict[str, int]] | None, str, tuple[dict[str, object], ...]]:
    parsed, reason = _parse_rows(rows)
    if parsed is None:
        return None, reason, ()
    parsed, coerce_reason = _coerce_parsed_rows(parsed, tiles, existing_layout)

    proposed = _proposed_index(tiles)
    existing_ids = {
        str(item.get("i"))
        for item in existing_layout
        if isinstance(item.get("i"), str)
    }
    refs_in_rows: list[str] = []
    for row in parsed:
        refs_in_rows.extend(str(tile["ref"]) for tile in row)

    if len(refs_in_rows) != len(set(refs_in_rows)):
        return None, "duplicate_ref", ()

    proposed_refs = set(proposed)
    kept_refs = proposed_refs | existing_ids
    leftover_refs = [ref for ref in refs_in_rows if ref not in kept_refs]
    # Leftover refs from a shrunk tile set stay as x-gaps. A row that
    # names only unknown refs is still unknown_ref.
    mentioned_proposed = [ref for ref in refs_in_rows if ref in proposed_refs]
    if set(mentioned_proposed) != proposed_refs:
        if leftover_refs and not mentioned_proposed:
            return None, "unknown_ref", ()
        return None, "missing_proposed", ()

    mentioned_existing = {ref for ref in refs_in_rows if ref in existing_ids}
    recompose = bool(existing_ids) and existing_ids <= mentioned_existing

    type_by_ref = dict(proposed)
    height_by_ref: dict[str, int] = {}
    for item in existing_layout:
        item_id = item.get("i")
        if isinstance(item_id, str):
            wtype = item.get("widget_type")
            if isinstance(wtype, str) and wtype:
                type_by_ref[item_id] = wtype
            item_h = _as_int(item.get("h"))
            if item_h is not None:
                height_by_ref[item_id] = item_h

    for row in parsed:
        if not 1 <= len(row) <= MAX_TILES_PER_ROW:
            return None, "row_arity", ()
        spans = [int(tile["span"]) for tile in row]
        span_total = sum(spans)
        if span_total < 1 or span_total > GRID_COLS:
            return None, "span_sum", ()
        for tile in row:
            ref = str(tile["ref"])
            if ref not in kept_refs:
                continue
            wtype = type_by_ref.get(ref, "")
            min_w, _min_h = widget_min_size(wtype)
            if int(tile["span"]) < min_w:
                return None, "min_width", ()

    slots_by_ref: dict[str, dict[str, int]]
    if recompose or not existing_layout:
        slots_by_ref = _compile_rows(
            parsed,
            type_by_ref,
            y_offset=0,
            height_by_ref=height_by_ref,
            kept_refs=kept_refs,
        )
    else:
        placed, place_reason = _compile_place_new(
            parsed,
            type_by_ref,
            existing_layout,
            existing_ids,
            proposed_refs=proposed_refs,
            kept_refs=kept_refs,
        )
        if placed is None:
            return None, place_reason, ()
        slots_by_ref = placed

    aligned: list[dict[str, int]] = []
    for proposed_tile in tiles:
        ref = str(getattr(proposed_tile, "index", None))
        slot = slots_by_ref.get(ref)
        if slot is None:
            return None, "missing_proposed", ()
        aligned.append(
            {"x": slot["x"], "y": slot["y"], "w": slot["w"], "h": slot["h"]}
        )
    existing_updates: tuple[dict[str, object], ...] = ()
    if recompose:
        existing_updates = tuple(
            {
                "i": ref,
                "x": slot["x"],
                "y": slot["y"],
                "w": slot["w"],
                "h": slot["h"],
            }
            for ref, slot in slots_by_ref.items()
            if ref in existing_ids
        )
    return aligned, coerce_reason, existing_updates


def _compile_rows(
    rows: list[list[dict[str, int | str]]],
    type_by_ref: dict[str, str],
    *,
    y_offset: int,
    height_by_ref: dict[str, int] | None = None,
    kept_refs: set[str] | None = None,
) -> dict[str, dict[str, int]]:
    known_h = height_by_ref or {}
    slots: dict[str, dict[str, int]] = {}
    y = y_offset
    for row in rows:
        row_h = 0
        x = 0
        pending: list[tuple[str, int, int]] = []
        has_kept = False
        for tile in row:
            ref = str(tile["ref"])
            span = int(tile["span"])
            if kept_refs is not None and ref not in kept_refs:
                x += span
                continue
            has_kept = True
            wtype = type_by_ref.get(ref, "")
            height = known_h.get(ref, plan_time_height(wtype))
            row_h = max(row_h, height)
            pending.append((ref, x, span))
            x += span
        if not has_kept:
            continue
        for ref, x, span in pending:
            slots[ref] = {"x": x, "y": y, "w": span, "h": row_h}
        y += row_h
    return slots


def _compile_place_new(
    rows: list[list[dict[str, int | str]]],
    type_by_ref: dict[str, str],
    existing_layout: list[dict[str, object]],
    existing_ids: set[str],
    *,
    proposed_refs: set[str],
    kept_refs: set[str],
) -> tuple[dict[str, dict[str, int]] | None, str]:
    slots: dict[str, dict[str, int]] = {}
    y_cursor = _bottom(existing_layout)
    occupied = [dict(item) for item in existing_layout]

    for row in rows:
        existing_in_row = [tile for tile in row if str(tile["ref"]) in existing_ids]
        new_in_row = [tile for tile in row if str(tile["ref"]) in proposed_refs]
        if not new_in_row:
            return None, "empty_new_row"
        if existing_in_row:
            if len(existing_in_row) != 1:
                return None, "place_new_multi_anchor"
            anchor_id = str(existing_in_row[0]["ref"])
            anchor = next(
                (item for item in occupied if str(item.get("i")) == anchor_id),
                None,
            )
            if anchor is None:
                return None, "unknown_ref"
            leftover = _leftover_beside(occupied, anchor)
            if leftover is None:
                return None, "no_leftover"
            free_x, free_w, row_y, row_h = leftover
            needed = sum(int(tile["span"]) for tile in new_in_row)
            if needed > free_w:
                return None, "no_leftover"
            needed_h = max(
                plan_time_height(type_by_ref.get(str(tile["ref"]), ""))
                for tile in new_in_row
            )
            if needed_h > row_h:
                compiled = _compile_rows(
                    [new_in_row],
                    type_by_ref,
                    y_offset=y_cursor,
                    kept_refs=kept_refs,
                )
                slots.update(compiled)
                for ref, slot in compiled.items():
                    occupied.append({"i": ref, **slot})
                    y_cursor = max(y_cursor, slot["y"] + slot["h"])
                continue
            x = free_x
            row_height = row_h
            for tile in new_in_row:
                ref = str(tile["ref"])
                span = int(tile["span"])
                wtype = type_by_ref.get(ref, "")
                height = max(plan_time_height(wtype), row_h)
                row_height = max(row_height, height)
                slots[ref] = {"x": x, "y": row_y, "w": span, "h": row_height}
                occupied.append(
                    {"i": ref, "x": x, "y": row_y, "w": span, "h": row_height}
                )
                x += span
            y_cursor = max(y_cursor, row_y + row_height)
        else:
            compiled = _compile_rows(
                [row], type_by_ref, y_offset=y_cursor, kept_refs=kept_refs
            )
            slots.update(compiled)
            for ref, slot in compiled.items():
                occupied.append({"i": ref, **slot})
                y_cursor = max(y_cursor, slot["y"] + slot["h"])
    return slots, "ok"


def _parse_rows(
    rows: object,
) -> tuple[list[list[dict[str, int | str]]] | None, str]:
    if not isinstance(rows, list) or not rows:
        return None, "missing"
    parsed: list[list[dict[str, int | str]]] = []
    for row in rows:
        tiles_raw: object
        if isinstance(row, Mapping) and "tiles" in row:
            tiles_raw = row.get("tiles")
        elif isinstance(row, list):
            tiles_raw = row
        else:
            return None, "row_shape"
        if not isinstance(tiles_raw, list) or not tiles_raw:
            return None, "row_shape"
        tiles: list[dict[str, int | str]] = []
        for item in tiles_raw:
            if not isinstance(item, Mapping):
                return None, "tile_shape"
            ref = item.get(
                "ref", item.get("id", item.get("index", item.get("tile_index")))
            )
            span = item.get("span", item.get("w"))
            if ref is None or span is None:
                return None, "tile_shape"
            if isinstance(ref, bool) or isinstance(span, bool):
                return None, "tile_shape"
            if isinstance(span, float) and span.is_integer():
                span = int(span)
            if isinstance(ref, float) and ref.is_integer():
                ref = int(ref)
            if isinstance(ref, int):
                ref = str(ref)
            if not isinstance(ref, str) or not ref:
                return None, "tile_shape"
            if not isinstance(span, int) or span < 1 or span > GRID_COLS:
                return None, "span_range"
            tiles.append({"ref": ref, "span": span})
        parsed.append(tiles)
    return parsed, "ok"


def _proposed_index(tiles: Sequence[object]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for offset, tile in enumerate(tiles):
        index = getattr(tile, "index", offset)
        mapping[str(index)] = str(getattr(tile, "widget_type", ""))
    return mapping


def _bottom(layout: Sequence[Mapping[str, object]]) -> int:
    bottom = 0
    for item in layout:
        y = _as_int(item.get("y"))
        h = _as_int(item.get("h"))
        if y is not None and h is not None:
            bottom = max(bottom, y + h)
    return bottom


def _leftover_beside(
    layout: Sequence[Mapping[str, object]],
    beside: Mapping[str, object],
) -> tuple[int, int, int, int] | None:
    """Largest free horizontal segment on the beside tile's row."""
    row_y = _as_int(beside.get("y"))
    row_h = _as_int(beside.get("h"))
    if row_y is None or row_h is None:
        return None
    occupied: list[tuple[int, int]] = []
    for item in layout:
        item_y = _as_int(item.get("y"))
        item_h = _as_int(item.get("h"))
        item_x = _as_int(item.get("x"))
        item_w = _as_int(item.get("w"))
        if item_y is None or item_h is None or item_x is None or item_w is None:
            continue
        if item_y < row_y + row_h and item_y + item_h > row_y:
            occupied.append((item_x, item_x + item_w))
    occupied.sort()
    merged: list[tuple[int, int]] = []
    for start, end in occupied:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    gaps: list[tuple[int, int]] = []
    cursor = 0
    for start, end in merged:
        if start > cursor:
            gaps.append((cursor, start - cursor))
        cursor = max(cursor, end)
    if cursor < GRID_COLS:
        gaps.append((cursor, GRID_COLS - cursor))
    if not gaps:
        return None
    free_x, free_w = max(gaps, key=lambda gap: gap[1])
    if free_w <= 0:
        return None
    return free_x, free_w, row_y, row_h


def _default_new_width(widget_type: str) -> int:
    if widget_type in {
        "section_heading",
        "time_trend",
        "tabular",
        "pivot_table",
        KPI_STRIP,
    }:
        return 12
    if widget_type == "single_number":
        return 6
    if widget_type == "ranked_breakdown":
        return 6
    return 6


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _grid_int(value: object, default: int = 0) -> int:
    """Grid coordinate read out of a layout mapping typed as ``object``."""
    coerced = _as_int(value)
    return default if coerced is None else coerced


def _clamp(min_val: int, val: int, max_val: int) -> int:
    return min(max(min_val, val), max_val)
