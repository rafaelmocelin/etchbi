from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session
from backend.storage.pins import PinDraft


def run(awaitable: Awaitable[object]) -> object:
    async def runner() -> object:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Pin Refresh', 'pin-refresh', 'internal')"
            ),
            {"id": workspace_id},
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
    *,
    latest_data_date: datetime | None = None,
    semantic_layer: str = "{}",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind,
                    semantic_layer,
                    profiling,
                    starter_questions,
                    configurator_state,
                    latest_data_date
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table',
                    CAST(:semantic_layer AS jsonb),
                    '{}'::jsonb,
                    '[]'::jsonb,
                    'ready',
                    :latest_data_date
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "latest_data_date": latest_data_date,
                "semantic_layer": semantic_layer,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM jobs WHERE payload->>'workspace_id' = :workspace_id"),
            {"workspace_id": str(workspace_id)},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


def _draft(
    dataset_id: uuid.UUID,
    *,
    widget_spec: dict[str, object],
    sql: str,
    statements: list[dict[str, object]] | None = None,
) -> PinDraft:
    return PinDraft(
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title="Pinned result",
        original_question="Refresh this pin",
        sql=sql,
        widget_spec=widget_spec,
        prose="Frozen prose",
        widget_catalog_version="v1",
        skill_version="analytics-viz/v1",
        time_reference_mode="rolling",
        created_by=None,
        statements=statements,
    )


@dataclass(frozen=True, slots=True)
class PoolCall:
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    sql: str
    purpose: str
    dataset_id: uuid.UUID | None
    conversation_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class StubQueryResult:
    rows: list[dict[str, object]]


class StubPool:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows
        self.calls: list[PoolCall] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> StubQueryResult:
        self.calls.append(
            PoolCall(
                workspace_id=workspace_id,
                connection_id=connection_id,
                sql=sql,
                purpose=purpose,
                dataset_id=dataset_id,
                conversation_id=conversation_id,
            )
        )
        return StubQueryResult(rows=self._rows)


class StubPoolBySql:
    """A pool that answers each statement of a recipe with its own rows."""

    def __init__(self, rows_by_sql: dict[str, list[dict[str, object]]]) -> None:
        self._rows_by_sql = rows_by_sql
        self.calls: list[PoolCall] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> StubQueryResult:
        self.calls.append(
            PoolCall(
                workspace_id=workspace_id,
                connection_id=connection_id,
                sql=sql,
                purpose=purpose,
                dataset_id=dataset_id,
                conversation_id=conversation_id,
            )
        )
        return StubQueryResult(rows=self._rows_by_sql[sql])


type WidgetAssertion = Callable[[dict[str, object]], bool]


def test_refresh_pin_successfully_reexecutes_sql_and_persists_all_widget_types() -> (
    None
):
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin, update_pin

    cases: list[tuple[dict[str, object], list[dict[str, object]], WidgetAssertion]] = [
        (
            {
                "widget": "single_number",
                "version": 1,
                "eyebrow": "Metric",
                "label": "Net revenue",
                "value": "$0",
                "value_key": "revenue",
            },
            [{"revenue": 2410000}],
            lambda spec: spec["value"] == "$2,410,000",
        ),
        (
            {
                "widget": "time_trend",
                "version": 1,
                "eyebrow": "Trend",
                "title": "Weekly revenue",
                "x_label": "Week",
                "y_label": "Revenue",
                "x_key": "week",
                "series": {
                    "name": "Revenue",
                    "value_key": "revenue",
                    "points": [
                        {"x": "2026-W01", "y": 1},
                        {"x": "2026-W02", "y": 2},
                    ],
                },
            },
            [{"week": "2026-W03", "revenue": 10}, {"week": "2026-W04", "revenue": 20}],
            lambda spec: (
                spec["series"]
                == {
                    "name": "Revenue",
                    "value_key": "revenue",
                    "points": [
                        {"x": "2026-W03", "y": 10},
                        {"x": "2026-W04", "y": 20},
                    ],
                }
            ),
        ),
        (
            {
                "widget": "ranked_breakdown",
                "version": 1,
                "eyebrow": "Breakdown",
                "title": "Revenue by region",
                "x_label": "Revenue",
                "label_key": "region",
                "value_key": "revenue",
                "items": [{"label": "Old", "value": 0}],
            },
            [{"region": "North America", "revenue": 1040000}],
            lambda spec: (
                spec["items"] == [{"label": "North America", "value": 1040000}]
            ),
        ),
        (
            {
                "widget": "tabular",
                "version": 1,
                "eyebrow": "Table",
                "title": "Top customers",
                "columns": [
                    {"key": "customer", "label": "Customer", "type": "string"},
                    {"key": "revenue", "label": "Revenue", "type": "number"},
                ],
                "rows": [{"customer": "Acme", "revenue": 1}],
            },
            [{"customer": "Northwind", "revenue": 184210}],
            lambda spec: spec["rows"] == [{"customer": "Northwind", "revenue": 184210}],
        ),
        (
            {
                "widget": "prose",
                "version": 1,
                "markdown": "Revenue increased week over week.",
            },
            [{"ignored": "value"}],
            lambda spec: spec["markdown"] == "Revenue increased week over week.",
        ),
    ]

    async def scenario() -> None:
        for widget_spec, rows, assertion in cases:
            workspace_id = uuid.uuid4()
            connection_id = uuid.uuid4()
            dataset_id = uuid.uuid4()
            await _seed_workspace(workspace_id)
            await _seed_connection(workspace_id, connection_id)
            await _seed_dataset(workspace_id, connection_id, dataset_id)

            try:
                pin = await create_pin(
                    workspace_id,
                    _draft(
                        dataset_id,
                        widget_spec=widget_spec,
                        sql="SELECT 1",
                    ),
                )
                await update_pin(
                    workspace_id,
                    pin.id,
                    last_refresh_error="old error",
                    consecutive_failures=2,
                    refresh_paused=True,
                )
                pool = StubPool(rows)

                result = await refresh_pin(workspace_id, pin.id, pool=pool)
                refreshed_pin = await get_pin(
                    workspace_id,
                    pin.id,
                    include_deleted=True,
                )

                assert result.status == "refreshed"
                assert result.error is None
                assert refreshed_pin is not None
                assert refreshed_pin.last_refreshed_at is not None
                assert refreshed_pin.last_refresh_started_at is None
                assert refreshed_pin.last_result_rows == rows
                assert refreshed_pin.last_refresh_error is None
                assert refreshed_pin.consecutive_failures == 0
                # A successful refresh clears the *failure* state but must not
                # resume a Pin someone paused on purpose. "Refresh now" on a
                # paused Pin is a one-off look, not consent to restart the
                # schedule — the owner is the only one who un-pauses it.
                assert refreshed_pin.refresh_paused is True
                assert assertion(refreshed_pin.widget_spec)
                assert pool.calls == [
                    PoolCall(
                        workspace_id=workspace_id,
                        connection_id=connection_id,
                        sql="SELECT 1",
                        purpose="pin_refresh",
                        dataset_id=dataset_id,
                        conversation_id=None,
                    )
                ]
            finally:
                await _cleanup(workspace_id)

    run(scenario())


def test_refresh_pin_persists_json_safe_result_rows() -> None:
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "$0",
                        "value_key": "revenue",
                    },
                    sql="SELECT 1",
                ),
            )
            pool = StubPool([{"revenue": Decimal("551.50")}])

            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed_pin = await get_pin(workspace_id, pin.id, include_deleted=True)

            assert result.status == "refreshed"
            assert refreshed_pin is not None
            assert refreshed_pin.widget_spec["value"] == "$551.50"
            assert refreshed_pin.last_result_rows == [{"revenue": "551.50"}]
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_pin_rejects_oversized_cache_and_retains_last_good_rows() -> None:
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "$1",
                        "value_key": "revenue",
                    },
                    sql="SELECT 1",
                ),
            )
            last_good: list[dict[str, object]] = [{"revenue": 1}]
            await update_pin(
                workspace_id,
                pin.id,
                last_result_rows=last_good,
                last_refreshed_at=datetime.now(UTC),
            )

            result = await refresh_pin(
                workspace_id,
                pin.id,
                pool=StubPool([{"revenue": "x" * 1_000_001}]),
            )
            refreshed = await get_pin(workspace_id, pin.id, include_deleted=True)

            assert result.status == "failed"
            assert result.error is not None
            assert "retained-cache limit" in result.error
            assert refreshed is not None
            assert refreshed.last_result_rows == last_good
            assert refreshed.consecutive_failures == 1
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_recipe_revision_while_refresh_runs_discards_old_recipe_rows() -> None:
    from backend.pin_refresh.engine import REFRESH_SUPERSEDED_ERROR, refresh_pin
    from backend.storage.pins import (
        create_pin,
        get_pin,
        revise_pin_recipe,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        class PausedPool(StubPool):
            def __init__(self) -> None:
                super().__init__([{"revenue": 999}])
                self.executed = asyncio.Event()
                self.release = asyncio.Event()

            async def execute(self, *args: object, **kwargs: object) -> StubQueryResult:
                result = await super().execute(*args, **kwargs)  # type: ignore[arg-type]
                self.executed.set()
                await self.release.wait()
                return result

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Revenue",
                        "value": "$1",
                        "value_key": "revenue",
                    },
                    sql="SELECT old_revenue AS revenue FROM orders",
                ),
            )
            pool = PausedPool()
            refreshing = asyncio.create_task(
                refresh_pin(workspace_id, pin.id, pool=pool)
            )
            await pool.executed.wait()

            revised = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="use net revenue",
                changed_by=None,
                sql="SELECT net_revenue AS revenue FROM orders",
            )
            assert revised is not None
            pool.release.set()
            result = await refreshing
            current = await get_pin(workspace_id, pin.id, include_deleted=True)

            assert result.status == "failed"
            assert result.error == REFRESH_SUPERSEDED_ERROR
            assert current is not None
            assert current.current_version_id != pin.current_version_id
            assert current.sql == "SELECT net_revenue AS revenue FROM orders"
            assert current.last_result_rows is None
            assert current.last_result_version_id is None
            assert current.consecutive_failures == 0
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_pin_records_safety_rejection_without_raising() -> None:
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "$0",
                        "value_key": "revenue",
                    },
                    sql="DELETE FROM orders",
                ),
            )
            pool = StubPool([{"revenue": 100}])

            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            failed_pin = await get_pin(workspace_id, pin.id, include_deleted=True)

            assert result.status == "failed"
            assert result.error == "Pin SQL failed refresh safety validation."
            assert failed_pin is not None
            assert failed_pin.last_refresh_started_at is None
            assert (
                failed_pin.last_refresh_error
                == "Pin SQL failed refresh safety validation."
            )
            assert failed_pin.consecutive_failures == 1
            assert failed_pin.refresh_paused is False
            assert pool.calls == []
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_pin_reexecutes_every_statement_and_rebuilds_the_pill() -> None:
    """The comparison Pin refreshing — what used to be impossible.

    "87, down 7% from April" is two queries, so the frozen single statement
    returned one column while the widget wanted two, and the tile failed its
    shape check on every refresh, forever. With both statements in the recipe it
    re-runs deterministically, no model call, and the pill comes back with the
    new numbers.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        primary_sql = "SELECT count(*) AS ftds FROM t WHERE m = 5"
        comparison_sql = "SELECT count(*) AS ftds FROM t WHERE m = 4"

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "ftds",
                        "value": "87",
                        "value_key": "ftds",
                        "comparison": {
                            "direction": "down",
                            "delta": "7%",
                            "label": "vs April",
                            # Same column name in both statements — the recipe
                            # says which result, the key says which column.
                            "baseline_key": "ftds",
                        },
                    },
                    sql=primary_sql,
                    statements=[
                        {"name": "primary", "sql": primary_sql},
                        {"name": "comparison", "sql": comparison_sql},
                    ],
                ),
            )
            pool = StubPoolBySql(
                {
                    primary_sql: [{"ftds": 120}],
                    comparison_sql: [{"ftds": 100}],
                }
            )

            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert refreshed is not None
            assert refreshed.widget_spec["value"] == "120"
            comparison = refreshed.widget_spec["comparison"]
            assert isinstance(comparison, dict)
            assert comparison["delta"] == "20%"
            assert comparison["direction"] == "up"
            assert comparison["label"] == "vs April"

            # Both statements ran, primary first.
            assert [call.sql for call in pool.calls] == [primary_sql, comparison_sql]
            # Only the tile's own result is stored; the baseline exists to
            # rebuild one pill, not to be persisted twice.
            assert refreshed.last_result_rows == [{"ftds": 120}]
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_pin_rejects_an_unsafe_comparison_statement() -> None:
    """Every statement in the recipe faces the harness, not just the first."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        primary_sql = "SELECT count(*) AS ftds FROM t"

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "ftds",
                        "value": "87",
                        "value_key": "ftds",
                    },
                    sql=primary_sql,
                    statements=[
                        {"name": "primary", "sql": primary_sql},
                        {"name": "comparison", "sql": "DELETE FROM t"},
                    ],
                ),
            )
            pool = StubPoolBySql({primary_sql: [{"ftds": 87}]})

            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "failed"
            assert result.error == "Pin SQL failed refresh safety validation."
            assert pool.calls == []
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_an_empty_result_is_a_successful_refresh_not_a_failure() -> None:
    """A window that no longer contains data is a correct answer.

    Twelve pins on the dev dataset were showing "Last refresh failed. Expected
    at least 4 columns for time-trend rows" when their SQL was perfectly valid
    and simply returned nothing: the agent wrote
    ``date >= CURRENT_DATE - INTERVAL '30 days'`` and the data had aged past it.
    Counting that as a failure sent readers hunting a widget defect that never
    existed, and walked those pins toward the give-up threshold.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "$120",
                        "value_key": "revenue",
                    },
                    sql="SELECT 1",
                ),
            )
            await update_pin(workspace_id, pin.id, consecutive_failures=3)

            result = await refresh_pin(workspace_id, pin.id, pool=StubPool([]))
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert result.error is None
            assert refreshed is not None
            assert refreshed.last_refresh_error is None
            # The failure streak is cleared: nothing failed.
            assert refreshed.consecutive_failures == 0
            assert refreshed.last_refreshed_at is not None
            # An empty list, not null — that is what tells the surface to say
            # "no rows in this window" rather than render stale numbers.
            assert refreshed.last_result_rows == []
            # The picture it was pinned with is left alone; there is nothing to
            # re-project it from.
            assert refreshed.widget_spec["value"] == "$120"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_scheduler_gives_up_after_seventh_failure_without_pausing_the_pin() -> None:
    """The give-up threshold must not be written into ``refresh_paused``.

    That column records one thing: a person paused this Pin. The engine used to
    also set it on the seventh consecutive failure and clear it on any success,
    so a single manual retry silently resumed a Pin its owner had deliberately
    stopped. The scheduler's threshold is derived in ``get_pins_due_for_refresh``
    instead — so the observable behaviour ("it stops being re-run") holds while
    the human's own choice stays untouched.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import (
        create_pin,
        get_pin,
        get_pins_due_for_refresh,
        update_pin,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "$0",
                        "value_key": "as_of",
                    },
                    sql="SELECT 1",
                ),
            )
            await update_pin(workspace_id, pin.id, consecutive_failures=6)
            # A genuinely broken result — the value column is a date, so the
            # widget cannot be rebuilt. Empty rows are deliberately *not* used
            # here any more: an empty result is a successful refresh.
            pool = StubPool([{"as_of": date(2026, 5, 12)}])

            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            failed_pin = await get_pin(workspace_id, pin.id, include_deleted=True)

            assert result.status == "failed"
            assert failed_pin is not None
            assert failed_pin.last_refresh_started_at is None
            assert failed_pin.consecutive_failures == 7
            # Nobody paused this Pin, so the flag a person owns stays false...
            assert failed_pin.refresh_paused is False
            # ...while the scheduler still stops re-running it.
            due = await get_pins_due_for_refresh(
                refresh_before=datetime.now(UTC),
                limit=None,
            )
            assert pin.id not in {due_pin.id for due_pin in due}
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_handle_schedule_pin_refreshes_enqueues_more_than_default_batch_limit() -> None:
    from backend.jobs.handlers.schedule_pin_refreshes import (
        handle_schedule_pin_refreshes,
    )
    from backend.storage.pins import create_pin

    async def count_jobs(workspace_id: uuid.UUID) -> int:
        async with metadata_session() as session:
            count = await session.scalar(
                text(
                    "SELECT count(*) FROM jobs"
                    " WHERE kind = 'refresh_pin'"
                    " AND payload->>'workspace_id' = :workspace_id"
                ),
                {"workspace_id": str(workspace_id)},
            )
            return int(count or 0)

    async def clear_jobs() -> None:
        async with metadata_session() as session:
            await session.execute(text("TRUNCATE TABLE jobs RESTART IDENTITY"))
            await session.commit()

    async def scenario() -> None:
        day = date(2026, 5, 18)
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await clear_jobs()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            for _ in range(55):
                await create_pin(
                    workspace_id,
                    _draft(
                        dataset_id,
                        widget_spec={
                            "widget": "prose",
                            "version": 1,
                            "markdown": "Frozen prose",
                        },
                        sql="SELECT 1",
                    ),
                )

            await handle_schedule_pin_refreshes({"day": day.isoformat()})

            assert await count_jobs(workspace_id) == 55
        finally:
            await clear_jobs()
            await _cleanup(workspace_id)

    run(scenario())


def test_handle_schedule_pin_refreshes_enqueues_each_due_pin_once_per_day() -> None:
    from backend.jobs.handlers.schedule_pin_refreshes import (
        handle_schedule_pin_refreshes,
        pin_refresh_job_id,
    )
    from backend.storage.pins import create_pin, update_pin

    async def load_jobs(workspace_id: uuid.UUID) -> list[dict[str, object]]:
        # Scoped to this scenario's workspace: the scheduler correctly sweeps
        # every workspace, so an unscoped read also returns jobs for whatever
        # else lives in the database and the test only passes on an empty one.
        async with metadata_session() as session:
            rows = await session.execute(
                text(
                    "SELECT id, kind, payload FROM jobs "
                    "WHERE payload->>'workspace_id' = :workspace_id "
                    "ORDER BY created_at ASC, id ASC"
                ),
                {"workspace_id": str(workspace_id)},
            )
            return [dict(row) for row in rows.mappings()]

    async def clear_jobs() -> None:
        async with metadata_session() as session:
            await session.execute(text("TRUNCATE TABLE jobs RESTART IDENTITY"))
            await session.commit()

    async def scenario() -> None:
        day = date(2026, 5, 18)
        refresh_before = datetime(2026, 5, 18, tzinfo=UTC)
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await clear_jobs()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            due_never = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "prose",
                        "version": 1,
                        "markdown": "Frozen prose",
                    },
                    sql="SELECT 1",
                ),
            )
            due_old = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "prose",
                        "version": 1,
                        "markdown": "Frozen prose",
                    },
                    sql="SELECT 1",
                ),
            )
            recent = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "prose",
                        "version": 1,
                        "markdown": "Frozen prose",
                    },
                    sql="SELECT 1",
                ),
            )
            await update_pin(
                workspace_id,
                due_old.id,
                last_refreshed_at=refresh_before - timedelta(days=1),
            )
            await update_pin(
                workspace_id,
                recent.id,
                last_refreshed_at=refresh_before + timedelta(hours=1),
            )

            await handle_schedule_pin_refreshes({"day": day.isoformat()})
            await handle_schedule_pin_refreshes({"day": day.isoformat()})
            jobs = await load_jobs(workspace_id)

            assert jobs == [
                {
                    "id": pin_refresh_job_id(due_never.id, day),
                    "kind": "refresh_pin",
                    "payload": {
                        "workspace_id": str(workspace_id),
                        "pin_id": str(due_never.id),
                    },
                },
                {
                    "id": pin_refresh_job_id(due_old.id, day),
                    "kind": "refresh_pin",
                    "payload": {
                        "workspace_id": str(workspace_id),
                        "pin_id": str(due_old.id),
                    },
                },
            ]
        finally:
            await clear_jobs()
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_anchors_relative_sql_to_latest_data_date() -> None:
    """Rolling windows ask the data what today is, not the clock.

    Twelve pins wrote `CURRENT_DATE - INTERVAL '30 days'` against a warehouse
    that ended 2026-06-10. By August the window sat entirely past the data,
    the query returned nothing, and the tile reported a column mismatch.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    sql = (
        "SELECT date, SUM(ftds) AS ftds FROM t "
        "WHERE date >= CURRENT_DATE - INTERVAL '30 days' GROUP BY date"
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            latest_data_date=datetime(2026, 6, 10, tzinfo=UTC),
        )
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "FTDs",
                        "value": "87",
                        "value_key": "ftds",
                    },
                    sql=sql,
                ),
            )
            pool = StubPool([{"ftds": 87}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            assert len(pool.calls) == 1
            executed = pool.calls[0].sql
            assert "2026-06-10" in executed
            assert "CURRENT_DATE" not in executed.upper()
        finally:
            await _cleanup(workspace_id)

    run(scenario())


_DATE_SEMANTIC_LAYER = (
    '{"version":1,"table":{"canonical_timestamp":"date"},'
    '"columns":[{"name":"date","type":"date"}]}'
)


def test_a_recorded_preset_never_rewrites_the_window_the_model_wrote() -> None:
    """A Kept Answer re-runs its fixed SQL (ADR 0024).

    EtchBI no longer strips or re-derives a window the model wrote, even when an
    old Pin recorded the preset it was built under: the refresh replays the
    literal exactly.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            latest_data_date=datetime(2026, 8, 10, tzinfo=UTC),
            semantic_layer=_DATE_SEMANTIC_LAYER,
        )
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "FTDs",
                        "value": "101",
                        "value_key": "ftds",
                    },
                    sql=(
                        "SELECT SUM(ftds) AS ftds FROM orders "
                        "WHERE date >= '2026-05-13' AND date < '2026-06-12'"
                    ),
                ),
            )
            pool = StubPool([{"ftds": 118}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            executed = pool.calls[0].sql
            assert "2026-05-13" in executed
            assert "2026-06-12" in executed
            assert result.pin is not None
            assert result.pin.last_result_rows == [{"ftds": 118}]
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_refresh_leaves_a_fixed_window_exactly_as_written() -> None:
    """No recorded preset means the window was deliberate, not rolling.

    A literal carries no intent on its own, so rewriting one without a recorded
    preset would silently redefine a fixed report.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            latest_data_date=datetime(2026, 8, 10, tzinfo=UTC),
            semantic_layer=_DATE_SEMANTIC_LAYER,
        )
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "FTDs",
                        "value": "101",
                        "value_key": "ftds",
                    },
                    sql=(
                        "SELECT SUM(ftds) AS ftds FROM orders "
                        "WHERE date >= '2026-05-13' AND date < '2026-06-12'"
                    ),
                ),
            )
            pool = StubPool([{"ftds": 101}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            assert "2026-05-13" in pool.calls[0].sql
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_refresh_keeps_a_bounded_window_caption_when_the_predicate_is_unproven() -> (
    None
):
    """Wrapper slice 7: a bounded-window caption is not deleted just because the
    stored SQL has no recognisable date predicate.

    The caption may be stale relative to the numbers, but that is unproven —
    only an all-time claim contradicted by a visible filter is dropped.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Daily",
                        "title": "Daily clicks",
                        "subtitle": "Last 30 days",
                        "x_label": "Date",
                        "y_label": "Clicks",
                        "x_key": "day",
                        "series": {
                            "name": "Clicks",
                            "value_key": "clicks",
                            "points": [{"x": "2026-06-10", "y": 4}],
                        },
                    },
                    sql="SELECT day, SUM(clicks) AS clicks FROM t GROUP BY day",
                ),
            )
            pool = StubPool([{"day": "2026-01-02", "clicks": 128303}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            assert result.pin is not None
            assert result.pin.widget_spec["subtitle"] == "Last 30 days"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_refresh_drops_an_all_time_caption_when_the_sql_filters_a_window() -> None:
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Daily",
                        "title": "Daily clicks",
                        "subtitle": "All time",
                        "x_label": "Date",
                        "y_label": "Clicks",
                        "x_key": "day",
                        "series": {
                            "name": "Clicks",
                            "value_key": "clicks",
                            "points": [{"x": "2026-06-10", "y": 4}],
                        },
                    },
                    sql=(
                        "SELECT day, SUM(clicks) AS clicks FROM t "
                        "WHERE day >= CURRENT_DATE - INTERVAL '30 days' GROUP BY day"
                    ),
                ),
            )
            pool = StubPool([{"day": "2026-06-10", "clicks": 4}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            assert result.pin is not None
            assert "subtitle" not in result.pin.widget_spec
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_refresh_keeps_a_caption_the_sql_does_window_to() -> None:
    """The other half: a tile whose own SQL carries the window is telling the
    truth, and stripping its caption would delete real information."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            latest_data_date=datetime(2026, 6, 10, tzinfo=UTC),
        )
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Daily",
                        "title": "Daily clicks",
                        "subtitle": "Last 30 days",
                        "x_label": "Date",
                        "y_label": "Clicks",
                        "x_key": "day",
                        "series": {
                            "name": "Clicks",
                            "value_key": "clicks",
                            "points": [{"x": "2026-06-10", "y": 4}],
                        },
                    },
                    sql=(
                        "SELECT day, SUM(clicks) AS clicks FROM t "
                        "WHERE day >= CURRENT_DATE - INTERVAL '30 days' GROUP BY day"
                    ),
                ),
            )
            pool = StubPool([{"day": "2026-06-10", "clicks": 4}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)

            assert result.status == "refreshed"
            assert result.pin is not None
            assert result.pin.widget_spec["subtitle"] == "Last 30 days"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_row_addressed_kpi_refreshes_its_own_row_not_the_first_one() -> None:
    """The shape real Bedrock produces: both months in one result, April first.

    Reading row 0 is how a tile pinned as May silently starts answering April.
    The spec names the row, so refresh follows May wherever it sits.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "First-time depositors",
                        "value": "87",
                        "value_key": "total_ftds",
                        "row_key": "month",
                        "row_value": "May 2026",
                        "comparison": {
                            "direction": "down",
                            "delta": "\u20137 (\u20137.4%)",
                            "label": "vs April",
                            "baseline_key": "total_ftds",
                            "baseline_row_value": "Apr 2026",
                        },
                    },
                    sql="SELECT month, total_ftds FROM t",
                ),
            )
            pool = StubPool(
                [
                    {"month": "Apr 2026", "total_ftds": "94"},
                    {"month": "May 2026", "total_ftds": "120"},
                ]
            )
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert refreshed is not None
            assert refreshed.widget_spec["value"] == "120"
            comparison = refreshed.widget_spec["comparison"]
            assert isinstance(comparison, dict)
            # Both halves of the pill move with the data.
            assert comparison["delta"] == "+26 (+27.7%)"
            assert comparison["direction"] == "up"
            assert refreshed.comparison_unavailable_reason is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_comparison_degrades_with_a_reason_when_its_row_disappears() -> None:
    """April drops out of the window: keep the number, explain the missing pill."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.pin_refresh.pin_recipe import DEGRADED_NO_BASELINE
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "First-time depositors",
                        "value": "87",
                        "value_key": "total_ftds",
                        "row_key": "month",
                        "row_value": "May 2026",
                        "comparison": {
                            "direction": "down",
                            "delta": "\u20137 (\u20137.4%)",
                            "label": "vs April",
                            "baseline_key": "total_ftds",
                            "baseline_row_value": "Apr 2026",
                        },
                    },
                    sql="SELECT month, total_ftds FROM t",
                ),
            )
            pool = StubPool([{"month": "May 2026", "total_ftds": "120"}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert refreshed is not None
            assert refreshed.widget_spec["value"] == "120"
            assert "comparison" not in refreshed.widget_spec
            assert refreshed.comparison_unavailable_reason == DEGRADED_NO_BASELINE
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_returning_baseline_clears_the_unavailability_note() -> None:
    """The note explains an absence, so it must not outlive one."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "First-time depositors",
                        "value": "87",
                        "value_key": "total_ftds",
                        "row_key": "month",
                        "row_value": "May 2026",
                        "comparison": {
                            "direction": "down",
                            "delta": "\u20137",
                            "label": "vs April",
                            "baseline_key": "total_ftds",
                            "baseline_row_value": "Apr 2026",
                        },
                    },
                    sql="SELECT month, total_ftds FROM t",
                ),
            )
            await update_pin(
                workspace_id,
                pin.id,
                comparison_unavailable_reason="stale note from an earlier refresh",
            )
            pool = StubPool(
                [
                    {"month": "Apr 2026", "total_ftds": "94"},
                    {"month": "May 2026", "total_ftds": "87"},
                ]
            )
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert refreshed is not None
            assert refreshed.comparison_unavailable_reason is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_an_unbound_legacy_pin_fails_visibly_instead_of_reading_row_zero() -> None:
    """A pin the backfill could not prove is a refusal, not a quiet guess.

    Migration 0038 stamped keys onto every legacy pin whose own stored rows
    proved them. What is left is the set nothing could prove, and the only
    honest thing a refresh can do with one is stop and say so: reading row 0
    would answer April under a tile pinned as May, and answer it confidently.
    The last good picture stays on screen rather than blanking.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Acquisition",
                        "label": "First-time depositors",
                        "value": "87",
                    },
                    sql="SELECT month, total_ftds FROM t",
                ),
            )
            # The trap: April now coincidentally holds 87, so any value-matching
            # recovery would bind the wrong month and call it a success.
            pool = StubPool(
                [
                    {"month": "Apr 2026", "total_ftds": "87"},
                    {"month": "May 2026", "total_ftds": "94"},
                ]
            )
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "failed"
            assert refreshed is not None
            assert refreshed.last_refresh_error is not None
            # Names the slot that is missing, so the fix is obvious.
            assert "value_key" in refreshed.last_refresh_error
            # Never blanked: the reader still sees the number it was pinned with.
            assert refreshed.widget_spec["value"] == "87"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_renamed_result_column_fails_as_drift_rather_than_being_re_aimed() -> None:
    """`region` -> `region_text` is drift, and drift is the detector's business.

    Re-aiming a widget at a column that merely sits in the same position is the
    guess this whole design removes; the alias *looking* related is not proof.
    """
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "tabular",
                        "version": 1,
                        "eyebrow": "Table",
                        "title": "By region",
                        "columns": [
                            {"key": "region", "label": "Region", "type": "string"},
                            {"key": "clicks", "label": "Clicks", "type": "number"},
                        ],
                        "rows": [{"region": "apac", "clicks": 10}],
                    },
                    sql="SELECT region_text, total_clicks FROM t",
                ),
            )
            pool = StubPool(
                [
                    {"region_text": "United States", "total_clicks": 57322},
                    {"region_text": "apac", "total_clicks": 12},
                ]
            )
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "failed"
            assert refreshed is not None
            assert refreshed.last_refresh_error is not None
            assert "region" in refreshed.last_refresh_error
            assert refreshed.widget_spec["rows"] == [{"region": "apac", "clicks": 10}]
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_date_valued_kpi_still_refreshes() -> None:
    """`MAX(date)` is a real answer agents present in chat, so it is pinnable."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Coverage",
                        "label": "Most recent data date",
                        "value": "2026-06-10",
                        "value_key": "latest_date",
                    },
                    sql="SELECT MAX(date) AS latest_date FROM t",
                ),
            )
            pool = StubPool([{"latest_date": date(2026, 7, 31)}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            refreshed = await get_pin(workspace_id, pin.id)

            assert result.status == "refreshed"
            assert refreshed is not None
            assert refreshed.widget_spec["value"] == "2026-07-31"
            assert result.error is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_refresh_never_invokes_a_model() -> None:
    """Refresh is a frozen recipe against newest data. Bedrock is not a step."""
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            pin = await create_pin(
                workspace_id,
                _draft(
                    dataset_id,
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Net revenue",
                        "value": "1",
                        "value_key": "revenue",
                    },
                    sql="SELECT 1 AS revenue",
                ),
            )
            pool = StubPool([{"revenue": 2}])
            result = await refresh_pin(workspace_id, pin.id, pool=pool)
            assert result.status == "refreshed"
            assert [call.purpose for call in pool.calls] == ["pin_refresh"]
        finally:
            await _cleanup(workspace_id)

    run(scenario())
