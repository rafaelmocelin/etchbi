"""build_report: one transaction for pins, layout, Period control and the operation."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import date
from typing import Any, cast

import pytest
from sqlalchemy import text

from backend.query.period_slots import FixedPeriod, PeriodWindow, PresetPeriod
from backend.reports.build import (
    BuiltReport,
    ViewToPublish,
    build_report,
    layout_order,
)
from backend.shared.date_presets import DatePreset
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import ReportBuildRefused
from backend.storage.conversations import create_conversation
from backend.storage.dashboard_operations import get_operation, undo_operation
from backend.storage.dashboards import get_dashboard
from backend.storage.pins import get_pin


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Build', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"build-{workspace_id.hex[:10]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Build User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')"
            ),
            {"ws": workspace_id, "u": user_id},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                " :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions, configurator_state
                ) VALUES (
                    :id, :ws, :conn, 'public', 'orders', 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb, 'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        for table in (
            "dashboard_operations",
            "dashboards",
            "pins",
            "conversations",
            "datasets",
            "connections",
            "workspace_members",
        ):
            await session.execute(
                text(f"DELETE FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
                {"ws": workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


SLOT_SQL = (
    "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}) AS cur,"
    " SUM(x) FILTER (WHERE d >= {{previous_start}} AND d < {{previous_end}}) AS prev"
    ' FROM "public"."orders"'
)
PERIOD = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
WINDOW = PeriodWindow(
    date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
)


def number_view(title: str = "Signups, August vs July") -> ViewToPublish:
    return ViewToPublish(
        title=title,
        sql=SLOT_SQL,
        reading="Signups rose 10% from July.",
        chart={"type": "number", "y": ["cur"], "compare": "prev"},
        rows=[{"cur": 110, "prev": 100}],
    )


def table_view(title: str = "By squad") -> ViewToPublish:
    return ViewToPublish(
        title=title,
        sql='SELECT squad, COUNT(*) AS n FROM "public"."orders" GROUP BY 1',
        reading="North Hub leads.",
        chart={"type": "table"},
        rows=[{"squad": "North Hub", "n": 3}, {"squad": "South", "n": 2}],
    )


def trend_view(title: str = "Trend") -> ViewToPublish:
    return ViewToPublish(
        title=title,
        sql='SELECT d, SUM(x) AS x FROM "public"."orders" GROUP BY 1',
        reading="Steady.",
        chart={"type": "line", "x": "d", "y": ["x"]},
        rows=[{"d": "2026-08-01", "x": 1}, {"d": "2026-08-02", "x": 2}],
    )


def test_layout_order_is_numbers_then_charts_then_tables_in_submitted_order() -> None:
    families = [
        "tabular",
        "time_trend",
        "single_number",
        "single_number",
        "ranked_breakdown",
    ]
    assert layout_order(families) == [2, 3, 1, 4, 0]


def test_build_writes_pins_layout_period_and_one_operation() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="August report",
                period=PERIOD,
                window=WINDOW,
                views=[table_view(), number_view(), trend_view()],
            )
            dashboard = await get_dashboard(workspace_id, built.dashboard.id)
            assert dashboard is not None
            assert dashboard.authoring_conversation_id == conversation.id
            assert dashboard.controls is not None
            assert dashboard.controls["period"] == {
                "kind": "fixed",
                "start": "2026-08-01",
                "end": "2026-09-01",
            }
            by_id = {str(pin.id): pin for pin in built.pins}
            ordered = [by_id[str(item["i"])].title for item in dashboard.layout]
            assert ordered == ["Signups, August vs July", "Trend", "By squad"]
            assert all(item["user_placed"] is False for item in dashboard.layout)

            number_pin = await get_pin(workspace_id, built.pins[1].id)
            assert number_pin is not None
            assert number_pin.sql == SLOT_SQL
            assert number_pin.prose == "Signups rose 10% from July."
            assert number_pin.period_default == {
                "kind": "fixed",
                "start": "2026-08-01",
                "end": "2026-09-01",
            }
            assert number_pin.reading_label is not None
            assert number_pin.reading_label["period_start"] == "2026-08-01"
            assert number_pin.reading_label["previous_end"] == "2026-08-01"
            assert number_pin.reading_label["filters"] == []
            assert number_pin.widget_spec["widget"] == "single_number"
            assert number_pin.last_result_rows == [{"cur": 110, "prev": 100}]
            assert number_pin.last_refreshed_at is not None
            assert number_pin.conversation_id == conversation.id

            operation = await get_operation(workspace_id, built.operation.id)
            assert operation is not None
            assert operation.op_type == "report_built"
            assert operation.undoable
            assert operation.summary == "Built the report with 3 views"
            assert built.replaced_view_count == 0
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_preset_period_is_stored_as_a_preset() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="last month",
                period=PresetPeriod(preset=DatePreset.LAST_MONTH),
                window=WINDOW,
                views=[number_view()],
            )
            assert built.dashboard.controls is not None
            assert built.dashboard.controls["period"] == {
                "kind": "preset",
                "preset": "last_month",
            }
            assert built.pins[0].period_default == {
                "kind": "preset",
                "preset": "last_month",
            }
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_source_batch_preserves_order_and_same_request_replays_one_operation() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    request_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            first = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="Add the answer views",
                period=PERIOD,
                window=WINDOW,
                views=[table_view(), number_view(), trend_view()],
                initiating_request_id=request_id,
                source_ids=("comparison", "primary", "trend"),
            )
            first_layout = list(first.dashboard.layout or [])
            titles_by_id = {str(pin.id): pin.title for pin in first.pins}
            assert [titles_by_id[str(item["i"])] for item in first_layout] == [
                "By squad",
                "Signups, August vs July",
                "Trend",
            ]
            assert first.operation.summary == "Added 3 views"
            assert first.operation.turn_id == request_id
            assert first.operation.payload["source_ids"] == [
                "comparison",
                "primary",
                "trend",
            ]

            replay = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="Add the answer views",
                period=PERIOD,
                window=WINDOW,
                views=[table_view(), number_view(), trend_view()],
                initiating_request_id=request_id,
                source_ids=("comparison", "primary", "trend"),
            )
            assert replay.operation.id == first.operation.id
            assert replay.pins == []
            current = await get_dashboard(workspace_id, first.dashboard.id)
            assert current is not None and current.layout == first_layout
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_concurrent_distinct_first_source_batches_do_not_replace_each_other() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)

            async def add_batch(source_id: str, view: ViewToPublish) -> BuiltReport:
                return await build_report(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    dataset_id=dataset_id,
                    question=f"Add {source_id}",
                    period=PERIOD,
                    window=WINDOW,
                    views=[view],
                    initiating_request_id=uuid.uuid4(),
                    source_ids=(source_id,),
                )

            results = await asyncio.gather(
                add_batch("answer:number", number_view("Revenue")),
                add_batch("answer:trend", trend_view("Revenue trend")),
                return_exceptions=True,
            )
            # gather(return_exceptions=True) hands back BaseException, not Exception.
            built = [
                result for result in results if not isinstance(result, BaseException)
            ]
            conflicts = [
                result for result in results if isinstance(result, BaseException)
            ]
            assert len(built) == 1
            assert len(conflicts) == 1
            assert isinstance(conflicts[0], ReportBuildRefused)
            dashboard = await get_dashboard(workspace_id, built[0].dashboard.id)
            assert dashboard is not None
            assert len(dashboard.layout or []) == 1
            assert dashboard.layout[0]["i"] == str(built[0].pins[0].id)
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_second_build_replaces_the_views_and_undo_restores_the_first() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            first = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="first",
                period=PERIOD,
                window=WINDOW,
                views=[number_view("One"), table_view("Two")],
            )
            first_layout = (
                await get_dashboard(workspace_id, first.dashboard.id)
            ).layout  # type: ignore[union-attr]
            first_ids = {str(pin.id) for pin in first.pins}

            september = FixedPeriod(start=date(2026, 9, 1), end=date(2026, 10, 1))
            second = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="second",
                period=september,
                window=PeriodWindow(
                    date(2026, 9, 1),
                    date(2026, 10, 1),
                    date(2026, 8, 1),
                    date(2026, 9, 1),
                ),
                views=[trend_view("Replacement")],
            )
            assert second.dashboard.id == first.dashboard.id
            assert second.replaced_view_count == 2
            assert second.operation.summary == "Replaced the report with 1 view"
            current = await get_dashboard(workspace_id, first.dashboard.id)
            assert current is not None
            assert [str(item["i"]) for item in current.layout] == [
                str(second.pins[0].id)
            ]
            assert current.controls is not None
            assert (
                cast("dict[str, Any]", current.controls["period"])["start"]
                == "2026-09-01"
            )
            # The earlier views are off the canvas, not deleted.
            for pin_id in first_ids:
                kept = await get_pin(workspace_id, uuid.UUID(pin_id))
                assert kept is not None and kept.soft_deleted_at is None

            async with metadata_session() as session:
                await undo_operation(
                    session, second.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, first.dashboard.id)
            assert restored is not None
            assert restored.layout == first_layout
            assert restored.controls is not None
            assert (
                cast("dict[str, Any]", restored.controls["period"])["start"]
                == "2026-08-01"
            )
            undone = await get_operation(workspace_id, second.operation.id)
            assert undone is not None and undone.status == "undone"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_source_built_undo_preserves_later_state_and_removes_owned_views() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="Add this answer",
                period=PERIOD,
                window=WINDOW,
                views=[number_view("Revenue")],
                source_ids=("answer:number",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            owned = dict(current.layout[0])
            unrelated = {"i": "later-manual-view", "x": 6, "y": 9, "w": 4, "h": 3}
            controls = {"version": 1, "filters": [{"field": "region", "value": "west"}]}
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:layout AS jsonb), "
                        "controls = CAST(:controls AS jsonb), title = 'Renamed later' "
                        "WHERE id = :dashboard_id"
                    ),
                    {
                        "layout": json.dumps([owned, unrelated]),
                        "controls": json.dumps(controls),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()

            async with metadata_session() as session:
                await undo_operation(
                    session, built.operation.id, workspace_id=workspace_id
                )
            undone = await get_dashboard(workspace_id, built.dashboard.id)
            assert undone is not None
            assert undone.layout == [unrelated]
            assert undone.controls == controls
            assert undone.title == "Renamed later"
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_source_built_undo_rejects_a_changed_owned_view() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="Add this answer",
                period=PERIOD,
                window=WINDOW,
                views=[number_view("Revenue")],
                source_ids=("answer:number",),
            )
            current = await get_dashboard(workspace_id, built.dashboard.id)
            assert current is not None
            changed = dict(current.layout[0])
            old_x = changed["x"]
            assert isinstance(old_x, int | str)
            changed["x"] = int(old_x) + 1
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET layout = CAST(:layout AS jsonb) "
                        "WHERE id = :dashboard_id"
                    ),
                    {
                        "layout": json.dumps([changed]),
                        "dashboard_id": built.dashboard.id,
                    },
                )
                await session.commit()

            from backend.shared.errors import OperationStateConflictError

            with pytest.raises(OperationStateConflictError, match="changed"):
                async with metadata_session() as session:
                    await undo_operation(
                        session, built.operation.id, workspace_id=workspace_id
                    )
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_undoing_the_first_build_leaves_an_empty_report_with_no_period() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="first",
                period=PERIOD,
                window=WINDOW,
                views=[number_view()],
            )
            async with metadata_session() as session:
                await undo_operation(
                    session, built.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None
            assert restored.layout == []
            assert not restored.controls or "period" not in restored.controls
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_filters_added_since_the_build_survive_its_undo() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            built = await build_report(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                question="first",
                period=PERIOD,
                window=WINDOW,
                views=[number_view()],
            )
            controls = dict(built.dashboard.controls or {})
            controls["filters"] = [{"column": "squad", "kind": "multi_select"}]
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET controls = CAST(:c AS jsonb)"
                        " WHERE id = :id"
                    ),
                    {"c": __import__("json").dumps(controls), "id": built.dashboard.id},
                )
                await session.commit()
            async with metadata_session() as session:
                await undo_operation(
                    session, built.operation.id, workspace_id=workspace_id
                )
            restored = await get_dashboard(workspace_id, built.dashboard.id)
            assert restored is not None and restored.controls is not None
            assert restored.controls["filters"] == [
                {"column": "squad", "kind": "multi_select"}
            ]
            assert "period" not in restored.controls
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_report_needs_views() -> None:
    with pytest.raises(ReportBuildRefused):
        asyncio.run(
            build_report(
                uuid.uuid4(),
                user_id=None,
                conversation_id=uuid.uuid4(),
                dataset_id=uuid.uuid4(),
                question="x",
                period=PERIOD,
                window=WINDOW,
                views=[],
            )
        )
