"""apply_report_edit: pins, layout, period, title and the operation, atomically."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any, cast

import pytest
from sqlalchemy import text

from backend.query.period_slots import FixedPeriod, PeriodWindow
from backend.reports.build import build_report
from backend.reports.edit import (
    apply_report_edit,
    chart_suggestion_from_spec,
)
from backend.reports.tests.test_build_report import (
    PERIOD,
    SLOT_SQL,
    WINDOW,
    _cleanup,
    _seed,
    number_view,
    run_db,
    table_view,
    trend_view,
)
from backend.reports.view_run import ReportEditToApply, ViewChange
from backend.shared.db import metadata_session
from backend.shared.errors import OperationStateConflictError, ReportBuildRefused
from backend.storage.conversations import create_conversation
from backend.storage.dashboard_operations import (
    RetitleTileOp,
    get_operation,
    list_operations,
    record_operation,
    undo_operation,
)
from backend.storage.dashboards import get_dashboard
from backend.storage.pins import get_pin

JULY = FixedPeriod(start=date(2026, 7, 1), end=date(2026, 8, 1))
JULY_WINDOW = PeriodWindow(
    date(2026, 7, 1), date(2026, 8, 1), date(2026, 6, 1), date(2026, 7, 1)
)


async def _built(workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID):
    """A report of a number, a trend and a table, as `submit_report` builds it."""
    await _seed(workspace_id, user_id, dataset_id)
    conversation = await create_conversation(workspace_id, dataset_id)
    built = await build_report(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        dataset_id=dataset_id,
        question="August report",
        period=PERIOD,
        window=WINDOW,
        views=[number_view("Signups"), trend_view("Trend"), table_view("By squad")],
    )
    titles = {str(pin.id): pin.title for pin in built.pins}
    return conversation, built, titles


async def _edit(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    changes: list[ViewChange],
    period: FixedPeriod | None = None,
    title: str | None = None,
    window: PeriodWindow = WINDOW,
    initiating_request_id: uuid.UUID | None = None,
    submission_request_id: uuid.UUID | None = None,
    source_ids: tuple[str, ...] = (),
    expected_version: int | None = None,
):
    return await apply_report_edit(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        dashboard_id=dashboard_id,
        dataset_id=dataset_id,
        question="Change the report",
        edit=ReportEditToApply(
            changes=changes, window=window, period=period, title=title
        ),
        initiating_request_id=initiating_request_id,
        submission_request_id=submission_request_id,
        source_ids=source_ids,
        expected_version=expected_version,
    )


def _add(title: str = "Refunds") -> ViewChange:
    return ViewChange(
        action="add",
        title=title,
        sql=SLOT_SQL,
        reading="Refunds fell.",
        chart={"type": "number", "y": ["cur"], "compare": "prev"},
        rows=[{"cur": 5, "prev": 9}],
    )


def _ids(dashboard) -> list[str]:  # noqa: ANN001
    return [str(item["i"]) for item in dashboard.layout]


def test_an_add_goes_to_the_end_and_no_other_item_moves() -> None:
    """A new view is placed below the lowest item; every existing item, a
    user-placed one included, keeps its geometry exactly."""
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, titles = await _built(
                workspace_id, user_id, dataset_id
            )
            dashboard = await get_dashboard(workspace_id, built.dashboard.id)
            assert dashboard is not None
            moved = [dict(item) for item in dashboard.layout]
            moved[0].update({"x": 3, "y": 1, "w": 5, "h": 7, "user_placed": True})
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:l AS jsonb)"
                        " WHERE id = :id"
                    ),
                    {"l": json.dumps(moved), "id": built.dashboard.id},
                )
                await session.commit()
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            bottom = max(
                int(cast("int", i["y"])) + int(cast("int", i["h"]))
                for i in before.layout
            )

            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Refunds"), _add("Chargebacks")],
            )

            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None
            assert after.layout[: len(before.layout)] == before.layout
            new_items = after.layout[len(before.layout) :]
            assert [i["i"] for i in new_items] == [str(p.id) for p in edited.pins]
            assert all(int(cast("int", i["y"])) >= bottom for i in new_items)
            assert all(i["user_placed"] is False for i in new_items)
            # Two KPIs added together sit side by side, in submitted order.
            assert [i["x"] for i in new_items] == [0, 6]
            pin = await get_pin(workspace_id, edited.pins[0].id)
            assert pin is not None
            assert pin.title == "Refunds" and pin.origin == "generated"
            assert pin.period_default == {
                "kind": "fixed",
                "start": "2026-08-01",
                "end": "2026-09-01",
            }
            assert pin.reading_label is not None
            assert pin.reading_label["period_start"] == "2026-08-01"
            assert pin.widget_spec["widget"] == "single_number"
            assert pin.last_result_rows == [{"cur": 5, "prev": 9}]
            assert after.version == before.version + 1
            assert titles  # the build is the starting point only
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_an_update_replaces_the_id_in_place_and_keeps_geometry() -> None:
    """The new Pin takes the old item's slot; the old Pin stays, off the layout."""
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            target = before.layout[0]
            old_id = str(target["i"])
            other_items = before.layout[1:]
            # A hand-chosen chart type on the item (widget_override) and a
            # hand-placed slot.
            layout = [dict(item) for item in before.layout]
            layout[0].update(
                {"widget_override": {"widget": "tabular"}, "user_placed": True}
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:l AS jsonb)"
                        " WHERE id = :id"
                    ),
                    {"l": json.dumps(layout), "id": built.dashboard.id},
                )
                await session.commit()

            reading_only = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[ViewChange(action="update", view_id=old_id, reading="New.")],
            )
            mid = await get_dashboard(workspace_id, built.dashboard.id)
            assert mid is not None
            slot = mid.layout[0]
            new_id = str(reading_only.pins[0].id)
            assert slot["i"] == new_id and new_id != old_id
            assert {k: slot[k] for k in ("x", "y", "w", "h")} == {
                k: target[k] for k in ("x", "y", "w", "h")
            }
            assert slot["user_placed"] is True
            assert slot["widget_override"] == {"widget": "tabular"}
            assert mid.layout[1:] == other_items
            new_pin = await get_pin(workspace_id, reading_only.pins[0].id)
            old_pin = await get_pin(workspace_id, uuid.UUID(old_id))
            assert new_pin is not None and old_pin is not None
            assert new_pin.prose == "New."
            # Nothing else changed, so SQL, widget, rows and label are copied.
            assert new_pin.sql == old_pin.sql
            assert new_pin.widget_spec == old_pin.widget_spec
            assert new_pin.last_result_rows == old_pin.last_result_rows
            assert new_pin.reading_label is not None
            assert new_pin.reading_label["written_at"] != (
                old_pin.reading_label or {}
            ).get("written_at")
            assert old_pin.soft_deleted_at is None and old_pin.prose != "New."

            with_chart = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    ViewChange(
                        action="update",
                        view_id=new_id,
                        chart={"type": "table"},
                        rows=[{"cur": 110, "prev": 100}],
                    )
                ],
            )
            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None
            assert after.layout[0]["i"] == str(with_chart.pins[0].id)
            assert "widget_override" not in after.layout[0]
            assert after.layout[0]["user_placed"] is True
            redrawn = await get_pin(workspace_id, with_chart.pins[0].id)
            assert redrawn is not None and redrawn.widget_spec["widget"] == "tabular"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_an_update_with_new_sql_and_reading_rewrites_them_and_the_label() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            number_id = str(before.layout[0]["i"])
            new_sql = SLOT_SQL + " /* weekly */"
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    ViewChange(
                        action="update",
                        view_id=number_id,
                        title="Signups, weekly",
                        sql=new_sql,
                        reading="Weekly now.",
                        rows=[{"cur": 7, "prev": 6}],
                    )
                ],
            )
            pin = await get_pin(workspace_id, edited.pins[0].id)
            assert pin is not None
            assert pin.title == "Signups, weekly"
            assert pin.sql == new_sql and pin.prose == "Weekly now."
            assert pin.last_result_rows == [{"cur": 7, "prev": 6}]
            # The chart suggestion is read back from the old widget: still a
            # single number with its comparison.
            assert pin.widget_spec["widget"] == "single_number"
            assert pin.widget_spec.get("comparison") is not None
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_title_renamed_by_hand_survives_updates() -> None:
    """A manual, not-undone retitle keeps the title across an update and across the
    next one (the lineage follows the replaced Pin); other views take the new title."""
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            number_id = str(before.layout[0]["i"])
            trend_id = str(before.layout[1]["i"])
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET title = 'My signups' WHERE id = :id"),
                    {"id": number_id},
                )
                await session.commit()
            await record_operation(
                workspace_id,
                built.dashboard.id,
                RetitleTileOp(
                    tile_id=number_id, previous_title="Signups", new_title="My signups"
                ),
                summary="Renamed",
                source="manual",
            )

            first = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    ViewChange(
                        action="update",
                        view_id=number_id,
                        title="Signups, AI title",
                        reading="r1",
                        rows=[{"cur": 1, "prev": 1}],
                    ),
                    ViewChange(
                        action="update",
                        view_id=trend_id,
                        title="Trend, AI title",
                        reading="r2",
                        rows=[{"d": "2026-08-01", "x": 1}],
                    ),
                ],
            )
            titles = {pin.title for pin in first.pins}
            assert titles == {"My signups", "Trend, AI title"}

            second = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    ViewChange(
                        action="update",
                        view_id=str(first.pins[0].id),
                        title="Another AI title",
                        reading="r3",
                        rows=[{"cur": 2, "prev": 1}],
                    )
                ],
            )
            assert second.pins[0].title == "My signups"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_remove_takes_the_item_off_the_layout_and_keeps_the_pin() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            gone = str(before.layout[1]["i"])
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[ViewChange(action="remove", view_id=gone)],
            )
            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None
            assert gone not in _ids(after)
            assert after.layout == [i for i in before.layout if str(i["i"]) != gone]
            pin = await get_pin(workspace_id, uuid.UUID(gone))
            assert pin is not None and pin.soft_deleted_at is None
            assert edited.pins == []
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_title_and_period_are_set_and_other_controls_are_untouched() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            controls = dict(built.dashboard.controls or {})
            controls["filters"] = [{"column": "squad", "kind": "multi_select"}]
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET controls = CAST(:c AS jsonb)"
                        " WHERE id = :id"
                    ),
                    {"c": json.dumps(controls), "id": built.dashboard.id},
                )
                await session.commit()
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None

            await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[],
                period=JULY,
                title="  July performance  ",
                window=JULY_WINDOW,
            )
            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None and after.controls is not None
            assert after.title == "July performance"
            assert after.controls["period"] == {
                "kind": "fixed",
                "start": "2026-07-01",
                "end": "2026-08-01",
            }
            assert after.controls["filters"] == [
                {"column": "squad", "kind": "multi_select"}
            ]
            assert after.layout == before.layout
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_one_edit_records_exactly_one_operation_with_its_summary() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            ids = _ids(before)
            items, _cursor = await list_operations(workspace_id, built.dashboard.id)
            count_before = len(items)

            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    _add(),
                    ViewChange(action="update", view_id=ids[0], reading="x"),
                    ViewChange(action="remove", view_id=ids[2]),
                ],
                period=JULY,
                title="July",
                window=JULY_WINDOW,
            )
            items, _cursor = await list_operations(workspace_id, built.dashboard.id)
            assert len(items) == count_before + 1
            operation = await get_operation(workspace_id, edited.operation.id)
            assert operation is not None
            assert operation.op_type == "report_edited" and operation.undoable
            assert operation.source == "ai"
            assert operation.summary == (
                "Edited the report: added 1 view, updated 1, removed 1; "
                "changed the report's period to Jul 2026; renamed the report to 'July'"
            )
            changes = cast("list[dict[str, Any]]", operation.payload["changes"])
            actions = [c["action"] for c in changes]
            assert actions == ["add", "update", "remove"]
            added, updated = edited.pins
            assert added.period_default == JULY.model_dump(mode="json")
            # Editing the Reading does not rerun the widget. Its rows keep
            # their original dates even though the new prose is for July.
            assert updated.period_default == built.pins[0].period_default
            assert (updated.reading_label or {})["period_start"] == "2026-07-01"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_undo_restores_layout_period_and_title() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[
                    _add(),
                    ViewChange(action="update", view_id=_ids(before)[0], reading="x"),
                    ViewChange(action="remove", view_id=_ids(before)[1]),
                ],
                period=JULY,
                title="July",
                window=JULY_WINDOW,
            )
            async with metadata_session() as session:
                await undo_operation(
                    session, edited.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None and restored.controls is not None
            assert restored.layout == before.layout
            assert restored.title == before.title
            assert (
                cast("dict[str, Any]", restored.controls["period"])["start"]
                == "2026-08-01"
            )
            undone = await get_operation(workspace_id, edited.operation.id)
            assert undone is not None and undone.status == "undone"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_batch_add_is_one_operation_replays_once_and_undo_preserves_layout() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    submission_id = uuid.uuid4()
    user_turn_id = uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            manual_layout = [dict(item) for item in before.layout]
            manual_layout[0].update(
                {"x": 3, "y": 1, "w": 5, "h": 7, "user_placed": True}
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:layout AS jsonb) "
                        "WHERE id = :dashboard_id"
                    ),
                    {
                        "layout": json.dumps(manual_layout),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None

            first = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Daily"), _add("Comparison")],
                initiating_request_id=user_turn_id,
                submission_request_id=submission_id,
                source_ids=("daily", "comparison"),
            )
            after_first = await get_dashboard(workspace_id, built.dashboard.id)
            assert after_first is not None
            assert len(after_first.layout) == len(before.layout) + 2
            assert first.operation.summary == "Added 2 views"
            assert first.operation.turn_id == user_turn_id
            assert (
                first.operation.payload["submission_request_id"]
                == str(submission_id)
            )
            assert first.operation.payload["source_ids"] == ["daily", "comparison"]

            replay = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Daily"), _add("Comparison")],
                initiating_request_id=user_turn_id,
                submission_request_id=submission_id,
                source_ids=("daily", "comparison"),
            )
            assert replay.operation.id == first.operation.id
            assert replay.pins == []
            after_replay = await get_dashboard(workspace_id, built.dashboard.id)
            assert after_replay is not None
            assert after_replay.layout == after_first.layout

            async with metadata_session() as session:
                await undo_operation(
                    session, first.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None
            assert restored.layout == before.layout
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_stale_report_batch_conflicts_without_rebasing() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Concurrent view")],
            )
            with pytest.raises(ReportBuildRefused, match="report changed"):
                await _edit(
                    workspace_id,
                    user_id,
                    dataset_id,
                    conversation.id,
                    built.dashboard.id,
                    changes=[_add("Stale answer view")],
                    expected_version=int(before.version),
                )
            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None
            assert len(after.layout) == len(before.layout) + 1
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_batch_undo_removes_only_added_views_and_preserves_later_report_edits() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Batch view")],
                source_ids=("answer:chart",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            layout = [dict(item) for item in current.layout]
            layout[0].update({"x": 4, "y": 2, "w": 6, "h": 8, "user_placed": True})
            layout.append(
                {"i": "later-manual-view", "x": 0, "y": 20, "w": 4, "h": 3}
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:layout AS jsonb), "
                        "title = 'Renamed later', controls = CAST(:controls AS jsonb) "
                        "WHERE id = :dashboard_id"
                    ),
                    {
                        "layout": json.dumps(layout),
                        "controls": json.dumps({"version": 1}),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()

            async with metadata_session() as session:
                await undo_operation(
                    session, edited.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None
            assert restored.title == "Renamed later"
            assert restored.controls == {"version": 1}
            assert restored.layout == [
                item
                for item in layout
                if item["i"] != str(edited.pins[0].id)
            ]
            assert next(
                item for item in restored.layout if item["i"] == layout[0]["i"]
            )["x"] == 4
            assert any(item["i"] == "later-manual-view" for item in restored.layout)
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_batch_undo_restores_period_title_only_when_batch_values_remain() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Batch view")],
                period=JULY,
                title="Batch report title",
                source_ids=("answer:chart",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            controls = dict(current.controls or {})
            controls["filters"] = [{"field": "region", "value": "west"}]
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET controls = CAST(:controls AS jsonb), "
                        "title = 'Renamed later' WHERE id = :dashboard_id"
                    ),
                    {
                        "controls": json.dumps(controls),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()

            async with metadata_session() as session:
                await undo_operation(
                    session, edited.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None
            assert restored.controls == {
                **controls,
                "period": PERIOD.model_dump(mode="json"),
            }
            assert restored.title == "Renamed later"
            assert all(item["i"] != str(edited.pins[0].id) for item in restored.layout)
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_batch_undo_preserves_a_period_changed_after_the_batch() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Batch view")],
                period=JULY,
                source_ids=("answer:chart",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            controls = dict(current.controls or {})
            controls["period"] = {
                "kind": "fixed",
                "start": "2026-09-01",
                "end": "2026-10-01",
            }
            controls["filters"] = [{"field": "region", "value": "west"}]
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET controls = CAST(:controls AS jsonb) "
                        "WHERE id = :dashboard_id"
                    ),
                    {
                        "controls": json.dumps(controls),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()

            async with metadata_session() as session:
                await undo_operation(
                    session, edited.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None
            assert restored.controls == controls
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_batch_undo_rejects_a_changed_batch_owned_view() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            edited = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Batch view")],
                source_ids=("answer:chart",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            layout = [dict(item) for item in current.layout]
            added = next(item for item in layout if item["i"] == str(edited.pins[0].id))
            old_x = added["x"]
            assert isinstance(old_x, int | str)
            added["x"] = int(old_x) + 1
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:layout AS jsonb) "
                        "WHERE id = :id"
                    ),
                    {"layout": json.dumps(layout), "id": built.dashboard.id},
                )
                await session.commit()
            async with metadata_session() as session:
                with pytest.raises(OperationStateConflictError, match="batch changed"):
                    await undo_operation(
                        session, edited.operation.id, workspace_id=workspace_id
                    )
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_undo_after_a_later_change_of_views_conflicts() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            first = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("First add")],
            )
            await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[_add("Second add")],
            )
            with pytest.raises(OperationStateConflictError):
                async with metadata_session() as session:
                    await undo_operation(
                        session, first.operation.id, workspace_id=workspace_id
                    )
            still = await get_operation(workspace_id, first.operation.id)
            assert still is not None and still.status == "applied"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_undo_conflicts_when_the_period_or_a_renamed_title_changed_since() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            renamed = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[],
                title="Renamed",
            )
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE dashboards SET title = 'By hand' WHERE id = :id"),
                    {"id": built.dashboard.id},
                )
                await session.commit()
            with pytest.raises(OperationStateConflictError):
                async with metadata_session() as session:
                    await undo_operation(
                        session, renamed.operation.id, workspace_id=workspace_id
                    )

            period_edit = await _edit(
                workspace_id,
                user_id,
                dataset_id,
                conversation.id,
                built.dashboard.id,
                changes=[],
                period=JULY,
                window=JULY_WINDOW,
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET controls = jsonb_set(controls,"
                        " '{period,start}', '\"2026-01-01\"') WHERE id = :id"
                    ),
                    {"id": built.dashboard.id},
                )
                await session.commit()
            with pytest.raises(OperationStateConflictError):
                async with metadata_session() as session:
                    await undo_operation(
                        session, period_edit.operation.id, workspace_id=workspace_id
                    )
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_view_that_left_the_layout_is_refused_and_nothing_changes() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        try:
            conversation, built, _titles = await _built(
                workspace_id, user_id, dataset_id
            )
            before = await get_dashboard(workspace_id, built.dashboard.id)
            assert before is not None
            missing = str(uuid.uuid4())
            with pytest.raises(ReportBuildRefused, match="removed from the report"):
                await _edit(
                    workspace_id,
                    user_id,
                    dataset_id,
                    conversation.id,
                    built.dashboard.id,
                    changes=[
                        _add(),
                        ViewChange(action="remove", view_id=missing),
                    ],
                    title="Never applied",
                )
            after = await get_dashboard(workspace_id, built.dashboard.id)
            assert after is not None
            assert after.layout == before.layout and after.title == before.title
            assert after.version == before.version
            items, _cursor = await list_operations(workspace_id, built.dashboard.id)
            assert all(item.op_type != "report_edited" for item in items)
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_chart_suggestion_is_read_back_from_a_stored_widget() -> None:
    """An update that redraws a view keeps how it was drawn."""
    assert chart_suggestion_from_spec(
        {
            "widget": "single_number",
            "value_key": "cur",
            "comparison": {"baseline_key": "prev"},
        }
    ) == {"type": "number", "y": ["cur"], "compare": "prev"}
    assert chart_suggestion_from_spec(
        {
            "widget": "single_number",
            "value_key": "cur",
            "comparison": {"baseline_key": "prev", "label": "July"},
        }
    ) == {"type": "number", "y": ["cur"], "compare": "prev", "compare_label": "July"}
    assert chart_suggestion_from_spec(
        {
            "widget": "single_number",
            "value_key": "cur",
            "comparison": {"baseline_key": "prev", "label": "vs previous"},
        }
    ) == {"type": "number", "y": ["cur"], "compare": "prev"}
    assert chart_suggestion_from_spec(
        {
            "widget": "time_trend",
            "x_key": "d",
            "series": [{"value_key": "a"}, {"value_key": "b"}],
        }
    ) == {"type": "line", "x": "d", "y": ["a", "b"]}
    assert chart_suggestion_from_spec(
        {"widget": "time_trend", "x_key": "d", "series": {"value_key": "a"}}
    ) == {"type": "line", "x": "d", "y": ["a"]}
    assert chart_suggestion_from_spec(
        {"widget": "ranked_breakdown", "label_key": "k", "value_key": "v"}
    ) == {"type": "bar", "x": "k", "y": ["v"]}
    assert chart_suggestion_from_spec(
        {
            "widget": "ranked_breakdown",
            "label_key": "k",
            "value_key": "v",
            "detail_key": "change",
            "comparison": {"name": "July", "baseline_key": "july"},
        }
    ) == {
        "type": "bar",
        "x": "k",
        "y": ["v"],
        "compare": "july",
        "compare_label": "July",
        "detail": "change",
    }
    assert chart_suggestion_from_spec(
        {
            "widget": "ranked_breakdown",
            "label_key": "k",
            "value_key": "v",
            "value_format": "points",
            "detail_key": "c",
            "detail_format": "percent",
        }
    ) == {
        "type": "bar",
        "x": "k",
        "y": ["v"],
        "detail": "c",
        "detail_format": "percent",
        "y_format": "points",
    }
    assert chart_suggestion_from_spec(
        {
            "widget": "ranked_breakdown",
            "label_key": "k",
            "value_key": "v",
            "detail_key": "c",
            "detail_format": "percent",
            "detail_signed": True,
        }
    ) == {
        "type": "bar",
        "x": "k",
        "y": ["v"],
        "detail": "c",
        "detail_format": "percent",
        "detail_sign": True,
    }
    assert "detail_sign" not in (
        chart_suggestion_from_spec(
            {
                "widget": "ranked_breakdown",
                "label_key": "k",
                "value_key": "v",
                "detail_key": "c",
                "detail_signed": False,
            }
        )
        or {}
    )
    assert chart_suggestion_from_spec(
        {"widget": "single_number", "value_key": "v", "format": "points"}
    ) == {"type": "number", "y": ["v"], "y_format": "points"}
    assert chart_suggestion_from_spec(
        {
            "widget": "time_trend",
            "x_key": "d",
            "y_format": "compact",
            "series": {"value_key": "a"},
        }
    ) == {"type": "line", "x": "d", "y": ["a"]}
    assert chart_suggestion_from_spec(
        {
            "widget": "ranked_breakdown",
            "label_key": "k",
            "items": [{"series": [{"value_key": "a"}, {"value_key": "b"}]}],
        }
    ) == {"type": "bar", "x": "k", "y": ["a", "b"]}
    assert chart_suggestion_from_spec({"widget": "pivot_table"}) == {"type": "table"}
    strip = chart_suggestion_from_spec(
        {
            "widget": "single_number",
            "value_key": "a",
            "cards": [
                {"value_key": "b"},
                {
                    "value_key": "c",
                    "comparison": {"baseline_key": "prior_c", "label": "July"},
                },
            ],
        }
    )
    assert strip == {
        "type": "number",
        "y": ["a", "b", "c"],
        "compare": ["", "", "prior_c"],
        "compare_label": "July",
    }
    assert chart_suggestion_from_spec(
        {
            "widget": "time_trend",
            "x_key": "d",
            "series": {"value_key": "a"},
            "note": "Signups per period",
        }
    ) == {"type": "line", "x": "d", "y": ["a"], "note": "Signups per period"}
    assert chart_suggestion_from_spec({"widget": "prose"}) is None
    assert chart_suggestion_from_spec(None) is None


def test_chart_suggestion_carries_the_names_a_stored_widget_shows() -> None:
    """A redraw keeps the model's names for its measures (AV-13)."""
    assert chart_suggestion_from_spec(
        {
            "widget": "single_number",
            "label": "Revenue",
            "value_key": "revenue",
            "cards": [{"label": "First-time deposits", "value_key": "ftd"}],
        }
    ) == {
        "type": "number",
        "y": ["revenue", "ftd"],
        "labels": ["Revenue", "First-time deposits"],
    }
    # A lone card is named by the view's title, not a measure name.
    assert "labels" not in (
        chart_suggestion_from_spec(
            {"widget": "single_number", "label": "Title", "value_key": "v"}
        )
        or {}
    )
    assert chart_suggestion_from_spec(
        {
            "widget": "time_trend",
            "x_key": "d",
            "series": [
                {"name": "Daily revenue", "value_key": "a"},
                {"name": "Sessions", "value_key": "b"},
            ],
        }
    ) == {
        "type": "line",
        "x": "d",
        "y": ["a", "b"],
        "labels": ["Daily revenue", "Sessions"],
    }
    assert chart_suggestion_from_spec(
        {
            "widget": "ranked_breakdown",
            "label_key": "k",
            "value_key": "v",
            "x_label": "Net revenue",
        }
    ) == {"type": "bar", "x": "k", "y": ["v"], "labels": ["Net revenue"]}
