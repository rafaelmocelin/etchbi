"""Dashboard operation recording + undo — external-behavior tests.

Exercises the narrow interface of ``backend.storage.dashboard_operations``
against the test database: record → timeline → undo restores state →
double-undo refused → drifted-state undo refused → noop/failed visible but
not undoable.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Literal, get_args, get_origin

import pytest
from sqlalchemy import text

from backend.shared.db import metadata_session
from backend.shared.errors import (
    OperationNotFoundError,
    OperationNotUndoableError,
    OperationStateConflictError,
)
from backend.storage.dashboard_operation_types import (
    DASHBOARD_OPERATION_TO_SSE_OP,
    DASHBOARD_SSE_OPS,
    REFINE_TOOL_TO_OPERATION_TYPE,
)
from backend.storage.dashboard_operations import (
    AddControlOp,
    DashboardOperation,
    FailedOp,
    NoopOp,
    RemoveTileOp,
    RetitleDashboardOp,
    RetitleTileOp,
    SwapWidgetOp,
    get_operation,
    list_operations,
    record_operation,
    undo_operation,
)
from backend.storage.dashboards import (
    DashboardDraft,
    StoredDashboard,
    create_dashboard,
    get_dashboard,
    set_controls,
    update_dashboard,
)
from backend.storage.pins import PinDraft, create_pin, get_pin, update_pin
from backend.widgets.column_order import column_keys


def _dashboard_operation_type_names() -> set[str]:
    operation_union = get_args(DashboardOperation)[0]
    names: set[str] = set()
    for model in get_args(operation_union):
        annotation = model.model_fields["op_type"].annotation
        assert get_origin(annotation) is Literal
        (name,) = get_args(annotation)
        names.add(name)
    return names


def _dashboard_sse_op_names() -> set[str]:
    from backend.shared.sse_events import DashboardOpApplied

    annotation = DashboardOpApplied.model_fields["op"].annotation
    assert get_origin(annotation) is Literal
    return set(get_args(annotation))


def test_dashboard_operation_to_sse_mapping_covers_storage_union() -> None:
    assert set(DASHBOARD_OPERATION_TO_SSE_OP) == _dashboard_operation_type_names()


def test_dashboard_sse_ops_are_known_operation_names() -> None:
    """`dashboard_op_applied` carries only what the answer loop applies (a built
    or edited report); every op it can name is a canonical operation name."""
    assert _dashboard_sse_op_names() <= set(DASHBOARD_SSE_OPS)
    assert {"report_built", "report_edited"} <= _dashboard_sse_op_names()


def test_refine_tool_mapping_targets_known_operation_types() -> None:
    assert set(REFINE_TOOL_TO_OPERATION_TYPE.values()) <= set(
        DASHBOARD_OPERATION_TO_SSE_OP
    )


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Ops', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"ops-{workspace_id.hex[:12]}"},
        )
        await session.commit()


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id, workspace_id, name, host, port,
                    database_name, username,
                    password_ciphertext, password_nonce, password_key_version
                ) VALUES (
                    :id, :workspace_id, 'Warehouse', 'warehouse.internal', 5432,
                    'analytics', 'readonly',
                    :ciphertext, :nonce, 'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ciphertext",
                "nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'sales', 'orders', 'table'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.commit()


async def _seed(
    title: str = "Ops dashboard",
) -> tuple[uuid.UUID, uuid.UUID, StoredDashboard]:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    await _seed_workspace(workspace_id)
    await _seed_connection(workspace_id, connection_id)
    await _seed_dataset(workspace_id, connection_id, dataset_id)
    dashboard = await create_dashboard(
        workspace_id,
        DashboardDraft(dataset_id=dataset_id, title=title, created_by=None),
    )
    return workspace_id, dataset_id, dashboard


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        for table in (
            "dashboard_operations",
            "dashboards",
            "pins",
            "datasets",
            "connections",
            "workspaces",
        ):
            column = "id" if table == "workspaces" else "workspace_id"
            await session.execute(
                text(f"DELETE FROM {table} WHERE {column} = :workspace_id"),
                {"workspace_id": workspace_id},
            )
        await session.commit()


async def _undo(workspace_id: uuid.UUID, operation_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await undo_operation(session, operation_id, workspace_id=workspace_id)


def test_record_list_timeline_and_statuses() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed(title="After")
        try:
            first = await record_operation(
                workspace_id,
                dashboard.id,
                RetitleDashboardOp(previous_title="Before", new_title="After"),
                summary="Renamed the dashboard to 'After'",
                source="ai",
            )
            second = await record_operation(
                workspace_id,
                dashboard.id,
                NoopOp(request="make it pop", reason="no matching change"),
                summary="No change — no matching change",
            )
            third = await record_operation(
                workspace_id,
                dashboard.id,
                FailedOp(
                    attempted="add a forecast tile",
                    reason="widget not supported",
                ),
                summary="Failed to add a forecast tile — widget not supported",
            )

            assert (first.seq, second.seq, third.seq) == (1, 2, 3)
            assert first.status == "applied"
            assert second.status == "noop"
            assert third.status == "failed"

            items, next_cursor = await list_operations(workspace_id, dashboard.id)
            assert next_cursor is None
            assert [item.seq for item in items] == [3, 2, 1]
            assert [item.op_type for item in items] == [
                "failed",
                "noop",
                "retitle_dashboard",
            ]
            assert [item.undoable for item in items] == [False, False, True]
            assert items[2].summary == "Renamed the dashboard to 'After'"

            fetched = await get_operation(workspace_id, first.id)
            assert fetched is not None
            assert fetched.payload["op_type"] == "retitle_dashboard"
            assert fetched.previous_state == {"title": "Before"}
            assert fetched.next_state == {"title": "After"}
            assert fetched.undoable
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_list_operations_cursor_pagination() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            for index in range(5):
                await record_operation(
                    workspace_id,
                    dashboard.id,
                    NoopOp(reason=f"attempt {index}"),
                    summary=f"No change — attempt {index}",
                )
            page_one, cursor_one = await list_operations(
                workspace_id, dashboard.id, limit=2
            )
            assert [item.seq for item in page_one] == [5, 4]
            assert cursor_one == "4"

            page_two, cursor_two = await list_operations(
                workspace_id, dashboard.id, limit=2, cursor=cursor_one
            )
            assert [item.seq for item in page_two] == [3, 2]
            assert cursor_two == "2"

            page_three, cursor_three = await list_operations(
                workspace_id, dashboard.id, limit=2, cursor=cursor_two
            )
            assert [item.seq for item in page_three] == [1]
            assert cursor_three is None
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_seq_is_monotonic_per_dashboard() -> None:
    async def main() -> None:
        workspace_id, dataset_id, dashboard_a = await _seed()
        dashboard_b = await create_dashboard(
            workspace_id,
            DashboardDraft(dataset_id=dataset_id, title="Second", created_by=None),
        )
        try:
            a1 = await record_operation(
                workspace_id, dashboard_a.id, NoopOp(), summary="No change"
            )
            b1 = await record_operation(
                workspace_id, dashboard_b.id, NoopOp(), summary="No change"
            )
            a2 = await record_operation(
                workspace_id, dashboard_a.id, NoopOp(), summary="No change"
            )
            assert (a1.seq, a2.seq) == (1, 2)
            assert b1.seq == 1
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_retitle_dashboard_restores_title() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed(title="Before")
        try:
            await update_dashboard(workspace_id, dashboard.id, title="After")
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RetitleDashboardOp(previous_title="Before", new_title="After"),
                summary="Renamed the dashboard to 'After'",
            )

            await _undo(workspace_id, record.id)

            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            assert restored.title == "Before"

            undone = await get_operation(workspace_id, record.id)
            assert undone is not None
            assert undone.status == "undone"
            assert undone.undone_at is not None
            assert not undone.undoable

            items, _ = await list_operations(workspace_id, dashboard.id)
            assert items[0].status == "undone"
            assert not items[0].undoable
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_double_undo_is_refused() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed(title="Before")
        try:
            await update_dashboard(workspace_id, dashboard.id, title="After")
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RetitleDashboardOp(previous_title="Before", new_title="After"),
                summary="Renamed the dashboard to 'After'",
            )
            await _undo(workspace_id, record.id)

            with pytest.raises(OperationNotUndoableError):
                await _undo(workspace_id, record.id)

            # The first undo's restoration stands.
            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            assert restored.title == "Before"
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_drifted_state_undo_is_refused() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed(title="Before")
        try:
            await update_dashboard(workspace_id, dashboard.id, title="After")
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RetitleDashboardOp(previous_title="Before", new_title="After"),
                summary="Renamed the dashboard to 'After'",
            )
            # Someone renames again after the operation was recorded.
            await update_dashboard(workspace_id, dashboard.id, title="Even newer")

            with pytest.raises(OperationStateConflictError):
                await _undo(workspace_id, record.id)

            # Nothing was modified: the newer title stands and the operation
            # is still recorded as applied (so it stays visible + undoable
            # once the conflict is resolved).
            current = await get_dashboard(workspace_id, dashboard.id)
            assert current is not None
            assert current.title == "Even newer"
            unchanged = await get_operation(workspace_id, record.id)
            assert unchanged is not None
            assert unchanged.status == "applied"
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_noop_and_failed_are_not_undoable() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            noop = await record_operation(
                workspace_id, dashboard.id, NoopOp(), summary="No change"
            )
            failed = await record_operation(
                workspace_id,
                dashboard.id,
                FailedOp(reason="the SQL timed out"),
                summary="Failed — the SQL timed out",
            )
            for record in (noop, failed):
                with pytest.raises(OperationNotUndoableError):
                    await _undo(workspace_id, record.id)
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_unknown_operation_raises_not_found() -> None:
    async def main() -> None:
        workspace_id, _, _ = await _seed()
        try:
            with pytest.raises(OperationNotFoundError):
                await _undo(workspace_id, uuid.uuid4())
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_remove_tile_restores_layout_entry() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            tile_id = str(uuid.uuid4())
            item = {"i": tile_id, "x": 0, "y": 0, "w": 6, "h": 8}
            await update_dashboard(workspace_id, dashboard.id, layout=[item])
            # Forward edit: remove the tile.
            await update_dashboard(workspace_id, dashboard.id, layout=[])
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RemoveTileOp(
                    tile_id=tile_id,
                    tile_title="Daily clicks",
                    layout_index=0,
                    layout_item=item,
                ),
                summary="Removed tile 'Daily clicks'",
                source="manual",
            )

            await _undo(workspace_id, record.id)

            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            assert restored.layout == [item]
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_remove_tile_after_layout_shift_restores_at_clamped_index() -> None:
    """Deliberate restore-with-clamp: if the layout shifted since the removal,
    undo still restores the tile (worst case one slot off) instead of
    refusing with a conflict — a stranded tile is worse than a cosmetic
    placement drift."""

    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            removed_id = str(uuid.uuid4())
            other_id = str(uuid.uuid4())
            removed_item = {"i": removed_id, "x": 6, "y": 0, "w": 6, "h": 8}
            other_item = {"i": other_id, "x": 0, "y": 0, "w": 6, "h": 8}
            await update_dashboard(
                workspace_id, dashboard.id, layout=[other_item, removed_item]
            )
            # Forward edit: remove the second tile (recorded at index 1).
            await update_dashboard(workspace_id, dashboard.id, layout=[other_item])
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RemoveTileOp(
                    tile_id=removed_id,
                    tile_title="Daily clicks",
                    layout_index=1,
                    layout_item=removed_item,
                ),
                summary="Removed tile 'Daily clicks'",
                source="manual",
            )
            # The layout shifts before the undo: the other tile is removed
            # too, so the recorded index 1 now exceeds the layout length.
            await update_dashboard(workspace_id, dashboard.id, layout=[])

            await _undo(workspace_id, record.id)

            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            # Restored at the clamped position — present, never refused.
            assert restored.layout == [removed_item]
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_remove_tile_refused_when_tile_was_readded() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            tile_id = str(uuid.uuid4())
            item = {"i": tile_id, "x": 0, "y": 0, "w": 6, "h": 8}
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RemoveTileOp(
                    tile_id=tile_id, layout_index=0, layout_item=item
                ),
                summary="Removed a tile",
            )
            # The tile comes back before the undo runs.
            await update_dashboard(workspace_id, dashboard.id, layout=[item])

            with pytest.raises(OperationStateConflictError):
                await _undo(workspace_id, record.id)
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_swap_widget_restores_override() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            tile_id = str(uuid.uuid4())
            swapped_spec = {"widget": "time_trend", "version": 1}
            item = {
                "i": tile_id,
                "x": 0,
                "y": 0,
                "w": 6,
                "h": 8,
                "widget_override": swapped_spec,
            }
            await update_dashboard(workspace_id, dashboard.id, layout=[item])
            record = await record_operation(
                workspace_id,
                dashboard.id,
                SwapWidgetOp(
                    tile_id=tile_id,
                    tile_title="Daily clicks",
                    previous_widget_override=None,
                    new_widget_override=swapped_spec,
                ),
                summary="Swapped 'Daily clicks' to a time trend",
            )

            await _undo(workspace_id, record.id)

            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            assert restored.layout == [
                {"i": tile_id, "x": 0, "y": 0, "w": 6, "h": 8}
            ]
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_add_control_restores_controls_blob() -> None:
    async def main() -> None:
        workspace_id, _, dashboard = await _seed()
        try:
            new_controls = {
                "version": 1,
                "filters": [{"column": "site_tag", "kind": "multi_select"}],
                "parameters": [],
            }
            await set_controls(workspace_id, dashboard.id, new_controls)
            record = await record_operation(
                workspace_id,
                dashboard.id,
                AddControlOp(
                    column="site_tag",
                    previous_controls=None,
                    new_controls=new_controls,
                ),
                summary="Added the filter on site_tag",
            )

            await _undo(workspace_id, record.id)

            restored = await get_dashboard(workspace_id, dashboard.id)
            assert restored is not None
            assert restored.controls is None
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_retitle_tile_restores_pin_title() -> None:
    async def main() -> None:
        workspace_id, dataset_id, dashboard = await _seed()
        try:
            pin = await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Revenue",
                    original_question="What is revenue?",
                    sql="SELECT 1 AS revenue",
                    widget_spec={"widget": "single_number", "version": 1},
                    prose=None,
                    widget_catalog_version="1",
                    skill_version="v1",
                    time_reference_mode="relative",
                    created_by=None,
                ),
            )
            await update_pin(workspace_id, pin.id, title="Net revenue")
            record = await record_operation(
                workspace_id,
                dashboard.id,
                RetitleTileOp(
                    tile_id=str(pin.id),
                    previous_title="Revenue",
                    new_title="Net revenue",
                ),
                summary="Renamed 'Revenue' to 'Net revenue'",
                source="manual",
            )

            await _undo(workspace_id, record.id)

            restored = await get_pin(workspace_id, pin.id)
            assert restored is not None
            assert restored.title == "Revenue"
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())


def test_undo_reorder_tile_columns_restores_pin_column_order() -> None:
    async def main() -> None:
        workspace_id, dataset_id, dashboard = await _seed()
        try:
            from backend.storage.dashboard_operations import ReorderTileColumnsOp

            original_columns = [
                {"key": "operator", "label": "Operator", "type": "string"},
                {"key": "ftds", "label": "FTDs", "type": "number"},
            ]
            tabular = {
                "widget": "tabular",
                "version": 1,
                "eyebrow": "Table",
                "title": "Operators",
                "columns": original_columns,
                "rows": [{"operator": "A", "ftds": 1}],
            }
            pin = await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Operators",
                    original_question="Operators?",
                    sql="SELECT operator, ftds FROM t",
                    widget_spec=tabular,
                    prose=None,
                    widget_catalog_version="1",
                    skill_version="v1",
                    time_reference_mode="relative",
                    created_by=None,
                ),
            )
            reordered = {
                **tabular,
                "columns": list(reversed(original_columns)),
            }
            await update_pin(workspace_id, pin.id, widget_spec=reordered)
            record = await record_operation(
                workspace_id,
                dashboard.id,
                ReorderTileColumnsOp(
                    tile_id=str(pin.id),
                    tile_title="Operators",
                    previous_column_order=["operator", "ftds"],
                    new_column_order=["ftds", "operator"],
                ),
                summary="Reordered columns on 'Operators'",
                source="manual",
            )

            await _undo(workspace_id, record.id)

            restored = await get_pin(workspace_id, pin.id)
            assert restored is not None
            assert column_keys(restored.widget_spec) == ["operator", "ftds"]
            assert restored.sql == "SELECT operator, ftds FROM t"
        finally:
            await _cleanup(workspace_id)

    asyncio.run(main())
