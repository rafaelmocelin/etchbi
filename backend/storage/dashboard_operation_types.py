from __future__ import annotations

from types import MappingProxyType

REFINE_TOOL_TO_OPERATION_TYPE = MappingProxyType(
    {
        "retitle": "retitle_dashboard",
        "remove_tile": "remove_tile",
        "swap_widget": "swap_widget",
        "upsert_filter_control": "edit_control",
        "remove_filter_control": "remove_control",
        "upsert_grouping_parameter": "add_control",
        "add_tile": "add_tile",
        # edit_tile rebuilds an existing tile's content and lands via the
        # replace-tile apply path (a ReplaceTileOp is recorded only on Apply,
        # never inline in the refine loop).
        "edit_tile": "replace_tile",
        "add_heading": "add_heading",
    }
)

DASHBOARD_OPERATION_TO_SSE_OP = MappingProxyType(
    {
        "add_tile": "add_tile",
        "remove_tile": "remove_tile",
        "retitle_tile": "retitle_tile",
        "reorder_tile_columns": "reorder_tile_columns",
        "retitle_dashboard": "retitle",
        "swap_widget": "swap_widget",
        "add_control": "add_control",
        "edit_control": "edit_control",
        "remove_control": "remove_control",
        "add_heading": "add_heading",
        "remove_heading": "remove_heading",
        "move_resize_tile": "move_resize_tile",
        "replace_tile": "replace_tile",
        "report_built": "report_built",
        "report_edited": "report_edited",
        "reading_updated": "reading_updated",
        # Never emitted over SSE — restore is a synchronous REST endpoint, not
        # part of the refine/authoring stream. Mapped anyway because this
        # table's keys are asserted to cover every op_type in the
        # DashboardOperation union (test_dashboard_operation_to_sse_mapping_
        # covers_storage_union).
        "restore_version": "restore_version",
        "noop": "noop",
        "failed": "failed",
    }
)

DASHBOARD_SSE_OPS = tuple(
    dict.fromkeys([*DASHBOARD_OPERATION_TO_SSE_OP.values(), "undo"])
)
