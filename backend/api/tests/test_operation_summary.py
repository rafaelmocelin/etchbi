"""Operation/result summarization — pure deep-module tests.

Covers the five outcome classes from the PRD Testing Decisions:
structural-only, tile-build-only, mixed, failed, and no-op — plus the
compact timeline items. No I/O, no database, no LLM.
"""

from __future__ import annotations

from backend.api.operation_summary import (
    TileBuildOutcome,
    completion_copy,
    timeline_item,
    timeline_items,
)
from backend.storage.dashboard_operations import (
    AddControlOp,
    AddHeadingOp,
    AddTileOp,
    DashboardOperation,
    EditControlOp,
    FailedOp,
    MoveResizeTileOp,
    NoopOp,
    ReadingUpdatedOp,
    RemoveControlOp,
    RemoveHeadingOp,
    RemoveTileOp,
    ReorderTileColumnsOp,
    ReplaceTileOp,
    ReportEditedOp,
    RetitleDashboardOp,
    RetitleTileOp,
    SwapWidgetOp,
)

_CONTROLS = {"version": 1, "filters": [], "parameters": []}


# ── Structural-only ──────────────────────────────────────────────────────────


def test_structural_only_summarizes_operations_not_tile_counts() -> None:
    copy = completion_copy(
        [
            RetitleTileOp(
                tile_id="p1", previous_title="Revenue", new_title="Net revenue"
            ),
            RemoveControlOp(column="site_tag", new_controls=_CONTROLS),
        ]
    )
    assert copy == "Renamed 'Revenue' to 'Net revenue' and removed 1 control."
    assert "Built 0 tiles" not in copy
    assert "0 tiles" not in copy


def test_structural_only_single_operation() -> None:
    copy = completion_copy(
        [RetitleDashboardOp(previous_title="Old", new_title="Q3 revenue")]
    )
    assert copy == "Renamed the dashboard to 'Q3 revenue'."


def test_structural_only_aggregates_multiple_control_edits() -> None:
    copy = completion_copy(
        [
            AddControlOp(column="site_tag", new_controls=_CONTROLS),
            AddControlOp(column="vertical", new_controls=_CONTROLS),
            EditControlOp(column="region", new_controls=_CONTROLS),
        ]
    )
    assert copy == "Added 2 controls and updated 1 control."


def test_structural_only_three_clauses_use_serial_join() -> None:
    copy = completion_copy(
        [
            RetitleDashboardOp(previous_title="A", new_title="B"),
            RemoveTileOp(
                tile_id="t1",
                tile_title="Old trend",
                layout_index=0,
                layout_item={"i": "t1"},
            ),
            RemoveControlOp(column="region", new_controls=_CONTROLS),
        ]
    )
    assert copy == (
        "Renamed the dashboard to 'B', removed tile 'Old trend', "
        "and removed 1 control."
    )


# ── Tile-build-only ──────────────────────────────────────────────────────────


def test_tile_build_only_reports_built_count() -> None:
    assert completion_copy([], TileBuildOutcome(built=3)) == "Built 3 tiles."
    assert completion_copy([], TileBuildOutcome(built=1)) == "Built 1 tile."


def test_tile_build_with_partial_failure_explains_why() -> None:
    copy = completion_copy(
        [],
        TileBuildOutcome(
            built=2,
            failed=1,
            failure_reasons=("the SQL for 'FTD trend' timed out",),
        ),
    )
    assert copy.startswith("Built 2 tiles.")
    assert "1 tile failed to build" in copy
    assert "the SQL for 'FTD trend' timed out" in copy


# ── Mixed ────────────────────────────────────────────────────────────────────


def test_mixed_structural_and_build_outcomes() -> None:
    copy = completion_copy(
        [RetitleDashboardOp(previous_title="Old", new_title="Q3 revenue")],
        TileBuildOutcome(built=2),
    )
    assert copy == "Renamed the dashboard to 'Q3 revenue' and built 2 tiles."


def test_mixed_with_failures_keeps_applied_work_visible() -> None:
    copy = completion_copy(
        [RemoveControlOp(column="site_tag", new_controls=_CONTROLS)],
        TileBuildOutcome(built=0, failed=1, failure_reasons=("no date column",)),
    )
    assert copy.startswith("Removed 1 control.")
    assert "1 tile failed to build" in copy
    assert "no date column" in copy
    assert "Built 0 tiles" not in copy


# ── Failed ───────────────────────────────────────────────────────────────────


def test_failed_only_explains_in_plain_language() -> None:
    copy = completion_copy(
        [
            FailedOp(
                attempted="swap the tile to a forecast",
                reason="that widget type is not supported",
            )
        ]
    )
    assert copy.startswith("Nothing was changed.")
    assert "could not swap the tile to a forecast" in copy.lower()
    assert "that widget type is not supported" in copy
    assert "Built 0 tiles" not in copy


def test_all_tiles_failed_never_says_built_zero() -> None:
    copy = completion_copy(
        [],
        TileBuildOutcome(
            built=0, failed=2, failure_reasons=("timeout", "no rows")
        ),
    )
    assert copy.startswith("Nothing was changed.")
    assert "2 tiles failed to build" in copy
    assert "timeout" in copy
    assert "no rows" in copy
    assert "Built 0 tiles" not in copy


# ── No-op ────────────────────────────────────────────────────────────────────


def test_noop_is_transparent() -> None:
    copy = completion_copy([NoopOp(request="make it pop")])
    assert copy == (
        "No change — I couldn't turn that into a dashboard edit. To change a "
        "tile, select it and describe the change, or switch to Explore to ask "
        "a data question."
    )


def test_noop_with_reason_leads_with_explanation() -> None:
    copy = completion_copy(
        [NoopOp(reason="no tile matches 'the funnel chart'")]
    )
    # A specific reason leads and carries its own guidance; the generic
    # fallback is not appended on top of it.
    assert copy == "No tile matches 'the funnel chart'."


def test_empty_turn_is_a_noop() -> None:
    expected = (
        "No change — I couldn't turn that into a dashboard edit. To change a "
        "tile, select it and describe the change, or switch to Explore to ask "
        "a data question."
    )
    assert completion_copy([]) == expected
    assert completion_copy([], TileBuildOutcome()) == expected


# ── Timeline items ───────────────────────────────────────────────────────────


def test_timeline_items_cover_every_operation_type() -> None:
    operations: list[DashboardOperation] = [
        AddTileOp(tile_id="t1", tile_title="Daily clicks", layout_item={"i": "t1"}),
        RemoveTileOp(
            tile_id="t2",
            tile_title="Old trend",
            layout_index=1,
            layout_item={"i": "t2"},
        ),
        RetitleTileOp(tile_id="p1", previous_title="Revenue", new_title="Net revenue"),
        ReorderTileColumnsOp(
            tile_id="p1",
            tile_title="Operators",
            previous_column_order=["operator", "ftds"],
            new_column_order=["ftds", "operator"],
        ),
        RetitleDashboardOp(previous_title="Old", new_title="Q3 revenue"),
        SwapWidgetOp(
            tile_id="t3",
            tile_title="FTDs",
            new_widget_override={"widget": "time_trend", "version": 1},
        ),
        AddControlOp(column="site_tag", new_controls=_CONTROLS),
        EditControlOp(column="site_tag", new_controls=_CONTROLS),
        RemoveControlOp(column="site_tag", new_controls=_CONTROLS),
        AddHeadingOp(heading_id="h1", text="Conversion", layout_item={"i": "h1"}),
        RemoveHeadingOp(
            heading_id="h1",
            text="Conversion",
            layout_index=0,
            layout_item={"i": "h1"},
        ),
        MoveResizeTileOp(
            tile_id="t4",
            tile_title="Signups",
            previous_geometry={"x": 0, "y": 0, "w": 6, "h": 8},
            new_geometry={"x": 6, "y": 0, "w": 6, "h": 8},
        ),
        ReplaceTileOp(
            previous_tile_id="t5",
            new_tile_id="t6",
            previous_tile_title="Old table",
            new_tile_title="New table",
            previous_layout_item={"i": "t5"},
            new_layout_item={"i": "t6"},
        ),
    ]
    items = timeline_items(operations)
    assert items == [
        "Added tile 'Daily clicks'",
        "Removed tile 'Old trend'",
        "Renamed 'Revenue' to 'Net revenue'",
        "Reordered columns on 'Operators'",
        "Renamed the dashboard to 'Q3 revenue'",
        "Swapped 'FTDs' to a time trend",
        "Added the filter on site_tag",
        "Updated the filter on site_tag",
        "Removed the filter on site_tag",
        "Added heading 'Conversion'",
        "Removed heading 'Conversion'",
        "Moved 'Signups'",
        "Replaced 'Old table' with 'New table'",
    ]


def test_timeline_item_for_noop_and_failed_are_visible_events() -> None:
    assert timeline_item(NoopOp(reason="nothing matched")) == (
        "No change — nothing matched"
    )
    assert timeline_item(
        FailedOp(attempted="add a forecast tile", reason="unsupported widget")
    ) == "Failed to add a forecast tile — unsupported widget"
    assert timeline_item(FailedOp(reason="the SQL timed out")) == (
        "Failed — the SQL timed out"
    )


def test_move_resize_verbs_are_specific() -> None:
    moved = MoveResizeTileOp(
        tile_id="t1",
        previous_geometry={"x": 0, "y": 0, "w": 6, "h": 8},
        new_geometry={"x": 6, "y": 0, "w": 6, "h": 8},
    )
    resized = MoveResizeTileOp(
        tile_id="t1",
        previous_geometry={"x": 0, "y": 0, "w": 6, "h": 8},
        new_geometry={"x": 0, "y": 0, "w": 12, "h": 8},
    )
    both = MoveResizeTileOp(
        tile_id="t1",
        previous_geometry={"x": 0, "y": 0, "w": 6, "h": 8},
        new_geometry={"x": 6, "y": 2, "w": 12, "h": 10},
    )
    assert timeline_item(moved) == "Moved a tile"
    assert timeline_item(resized) == "Resized a tile"
    assert timeline_item(both) == "Moved and resized a tile"


def test_copy_uses_sentence_case_and_no_emoji() -> None:
    copies = [
        completion_copy(
            [RetitleDashboardOp(previous_title="A", new_title="B")]
        ),
        completion_copy([], TileBuildOutcome(built=2)),
        completion_copy([NoopOp()]),
        completion_copy([FailedOp(reason="timeout")]),
    ]
    for copy in copies:
        assert copy[0].isupper() or copy[0] == "I"
        assert copy.isascii() or "—" in copy  # no emoji; em dash allowed


# ── Report edits and Update reading ──────────────────────────────────────────


def _edited(**fields: object) -> ReportEditedOp:
    return ReportEditedOp(**fields)  # type: ignore[arg-type]


def test_a_report_edit_summarizes_views_period_and_title_together() -> None:
    """Views, period and rename are one line, joined by "; "."""
    op = _edited(
        changes=[
            {"action": "add", "view_id": "n", "title": "A"},
            {"action": "update", "view_id": "u", "new_view_id": "v", "title": "B"},
            {"action": "remove", "view_id": "r", "title": "C"},
        ],
        previous_period={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
        new_period={"kind": "fixed", "start": "2026-07-01", "end": "2026-08-01"},
        previous_title="Old",
        new_title="July report",
    )

    assert timeline_item(op) == (
        "Edited the report: added 1 view, updated 1, removed 1; "
        "changed the report's period to Jul 2026; renamed the report to 'July report'"
    )


def test_a_report_edit_names_only_what_it_did() -> None:
    views_only = _edited(
        changes=[
            {"action": "update", "view_id": "a", "new_view_id": "b", "title": "T"},
            {"action": "update", "view_id": "c", "new_view_id": "d", "title": "U"},
        ],
        previous_period={"kind": "preset", "preset": "last_month"},
        new_period={"kind": "preset", "preset": "last_month"},
    )
    assert timeline_item(views_only) == "Edited the report: updated 2 views"

    period_only = _edited(
        previous_period={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
        new_period={"kind": "fixed", "start": "2026-08-01", "end": "2026-08-16"},
    )
    assert (
        timeline_item(period_only)
        == "Changed the report's period to 1 Aug 2026 to 15 Aug 2026"
    )

    preset = _edited(
        previous_period=None, new_period={"kind": "preset", "preset": "last_month"}
    )
    assert timeline_item(preset) == "Changed the report's period to last month"

    rename = _edited(previous_title="Old", new_title="New")
    assert timeline_item(rename) == "Renamed the report to 'New'"
    assert completion_copy([rename]) == "Renamed the report to 'New'."


def test_updating_a_reading_names_the_view() -> None:
    op = ReadingUpdatedOp(
        tile_id="t",
        tile_title="Revenue, July vs June",
        previous_title="Revenue, August vs July",
        new_title="Revenue, July vs June",
        previous_prose="Old.",
        new_prose="New.",
    )
    assert timeline_item(op) == "Updated the reading of 'Revenue, July vs June'"
    untitled = ReadingUpdatedOp(
        tile_id="t", previous_title="A", new_title="B", new_prose="New."
    )
    assert timeline_item(untitled) == "Updated the reading of a tile"
