"""A slot report through refresh, publish and published refresh (no model call)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import date
from typing import Any, cast

from backend.pin_refresh.engine import execute_pin_recipe, refresh_pin
from backend.query.period_slots import FixedPeriod, PeriodWindow
from backend.reports.build import ViewToPublish, build_report
from backend.shared.db import get_engine
from backend.storage.conversations import create_conversation
from backend.storage.dashboards import get_dashboard, update_dashboard
from backend.storage.pins import get_pin
from backend.storage.report_versions import (
    publish_report,
    refresh_published_report,
)
from backend.storage.tests.test_report_versions import _cleanup, _seed

SLOT_SQL = (
    "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}) AS cur,"
    " SUM(x) FILTER (WHERE d >= {{previous_start}} AND d < {{previous_end}}) AS prev"
    ' FROM "public"."orders"'
)
SLOTLESS_SQL = 'SELECT squad, COUNT(*) AS n FROM "public"."orders" GROUP BY 1'
AUGUST = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
WINDOW = PeriodWindow(
    date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
)


class _Rows:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows


class _Pool:
    """Answers a slot view and a slotless view; records every SQL it is sent."""

    def __init__(self) -> None:
        self.sql: list[str] = []

    async def execute(self, workspace_id, connection_id, sql, **kwargs):  # noqa: ANN001, ANN003
        self.sql.append(sql)
        if "squad" in sql:
            return _Rows([{"squad": "North Hub", "n": 5}])
        return _Rows([{"cur": 120, "prev": 100}])


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _built_report(
    workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID
):
    conversation = await create_conversation(workspace_id, dataset_id)
    built = await build_report(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        dataset_id=dataset_id,
        question="August report",
        period=AUGUST,
        window=WINDOW,
        views=[
            ViewToPublish(
                title="Signups, August vs July",
                sql=SLOT_SQL,
                reading="Up 20%.",
                chart={"type": "number", "y": ["cur"], "compare": "prev"},
                rows=[{"cur": 110, "prev": 100}],
            ),
            ViewToPublish(
                title="All-time squads",
                sql=SLOTLESS_SQL,
                reading="North Hub leads.",
                chart={"type": "table"},
                rows=[{"squad": "North Hub", "n": 3}],
            ),
        ],
    )
    return built


def test_refresh_fills_slots_and_a_slotless_view_runs_as_written() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        built = run_db(_built_report(workspace_id, user_id, dataset_id))
        slot_pin, slotless_pin = built.pins
        pool = _Pool()

        result = run_db(refresh_pin(workspace_id, slot_pin.id, pool=pool))
        assert result.status == "refreshed"
        assert result.pin is not None
        assert result.pin.last_result_rows == [{"cur": 120, "prev": 100}]
        assert "{{" not in pool.sql[0]
        assert "DATE '2026-08-01'" in pool.sql[0] and "DATE '2026-07-01'" in pool.sql[0]

        result = run_db(refresh_pin(workspace_id, slotless_pin.id, pool=pool))
        assert result.status == "refreshed"
        assert pool.sql[1] == SLOTLESS_SQL

        # A given window overrides the default without touching the saved view.
        march = PeriodWindow(
            date(2026, 3, 1), date(2026, 4, 1), date(2026, 2, 1), date(2026, 3, 1)
        )
        stored = run_db(get_pin(workspace_id, slot_pin.id))
        assert stored is not None
        execution = run_db(
            execute_pin_recipe(workspace_id, stored, pool=pool, window=march)
        )
        assert execution.window == march
        assert "DATE '2026-03-01'" in pool.sql[-1]
        assert stored.sql == SLOT_SQL
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_slot_report_publishes_and_its_publication_refreshes_for_its_period() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        built = run_db(_built_report(workspace_id, user_id, dataset_id))
        slot_pin, slotless_pin = built.pins
        dashboard = built.dashboard
        accepted = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="August report",
                expected_version=dashboard.version,
                accept_title=True,
            )
        )
        assert accepted is not None and accepted != "version_conflict"

        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=accepted.version,
                published_by=user_id,
            )
        )
        # The publication freezes the period, the label and whether it applies.
        assert published.controls is not None
        assert (
            cast("dict[str, Any]", published.controls["period"])["start"]
            == "2026-08-01"
        )
        slot_snapshot = published.tile_snapshots[str(slot_pin.id)]
        assert slot_snapshot["period_applies"] is True
        assert slot_snapshot["period_compares"] is True
        slotless_snapshot = published.tile_snapshots[str(slotless_pin.id)]
        assert slotless_snapshot["period_compares"] is False
        period_default = cast("dict[str, Any]", slot_snapshot["period_default"])
        assert period_default["kind"] == "fixed"
        assert (
            cast("dict[str, Any]", slot_snapshot["reading_label"])["period_start"]
            == "2026-08-01"
        )
        assert published.tile_snapshots[str(slotless_pin.id)]["period_applies"] is False
        assert published.results[str(slot_pin.id)].result_rows == [
            {"cur": 110, "prev": 100}
        ]

        pool = _Pool()
        refreshed = run_db(
            refresh_published_report(
                workspace_id, dashboard.id, pool=pool, requested_by=user_id
            )
        )
        assert refreshed.status == "refreshed", refreshed.error
        assert all("{{" not in sql for sql in pool.sql)
        assert any("DATE '2026-08-01'" in sql for sql in pool.sql)
        assert SLOTLESS_SQL in pool.sql
        assert refreshed.report is not None
        assert refreshed.report.results[str(slot_pin.id)].result_rows == [
            {"cur": 120, "prev": 100}
        ]
        assert (run_db(get_dashboard(workspace_id, dashboard.id))) is not None
    finally:
        run_db(_cleanup(workspace_id, user_id))
