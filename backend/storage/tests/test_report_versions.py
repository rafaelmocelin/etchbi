from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text, update

from backend.api.dashboard_hydration import hydrate_dashboard
from backend.kept_answers.keep import UNTITLED_REPORT_TITLE
from backend.models.schema import report_versions_table
from backend.reports.persist import LayoutHint, persist_pin_to_dashboard
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboard_operations import undo_operation
from backend.storage.dashboards import (
    DashboardDraft,
    StoredDashboard,
    create_dashboard,
    get_dashboard,
    update_dashboard,
)
from backend.storage.pins import (
    PinDraft,
    permanently_erase_pin,
    revise_pin_recipe,
    soft_delete_pin,
    update_pin,
)
from backend.storage.report_versions import (
    INTERRUPTED_REFRESH_ERROR,
    TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE,
    TITLE_NOT_ACCEPTED_MESSAGE,
    ReportPublishRefused,
    RestoreOutcome,
    StoredReportVersion,
    compute_draft_changes,
    evaluate_publish_readiness,
    get_report_version,
    list_report_versions,
    publish_report,
    refresh_published_report,
    restore_report_version,
)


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
                " VALUES (:id, 'Publish', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"publish-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Publisher', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :user_id, 'admin')"
            ),
            {"ws": workspace_id, "user_id": user_id},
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
                "INSERT INTO datasets "
                "(id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :ws, :connection_id, 'public', 'orders', 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "connection_id": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"), {"ws": workspace_id}
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"), {"ws": workspace_id}
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


def _pin_draft(dataset_id: uuid.UUID, user_id: uuid.UUID) -> PinDraft:
    return PinDraft(
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title="Orders",
        original_question="How many orders?",
        sql="SELECT 42 AS orders",
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Metric",
            "label": "Orders",
            "value": "42",
            "value_key": "orders",
        },
        prose="There were 42 orders.",
        widget_catalog_version="v1",
        skill_version="analytics-viz/v2",
        created_by=user_id,
    )


class _Rows:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows


class _RefreshPool:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sql: list[str] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> _Rows:
        del workspace_id, connection_id, purpose, dataset_id, conversation_id
        self.sql.append(sql)
        if self.fail:
            raise RuntimeError("warehouse unavailable")
        return _Rows([{"orders": 99}])


async def _accept_title(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    title: str,
    *,
    expected_version: int,
):
    """Accept `title` the way the editor PATCH endpoint does — the only path
    that may set `accepted_title`. Storage-layer tests call the storage
    helper directly rather than going through HTTP."""
    accepted = await update_dashboard(
        workspace_id,
        dashboard_id,
        title=title,
        expected_version=expected_version,
        accept_title=True,
    )
    assert accepted is not None and accepted != "version_conflict"
    return accepted


async def _draft_with_tile(
    workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID
):
    dashboard = await create_dashboard(
        workspace_id,
        DashboardDraft(
            dataset_id=dataset_id, title="Orders report", created_by=user_id
        ),
    )
    # This fixture's dashboards are meant to be publish-ready by default —
    # publishing requires editor title acceptance (REP-012 / UX 8.1), which
    # tests focused on other publish behavior should not have to think about.
    dashboard = await _accept_title(
        workspace_id, dashboard.id, dashboard.title, expected_version=dashboard.version
    )
    pin = await persist_pin_to_dashboard(
        workspace_id,
        dashboard.id,
        _pin_draft(dataset_id, user_id),
        result_rows=[{"orders": 42}],
        layout_hint=LayoutHint(x=0, y=0, w=6, h=6),
    )
    refreshed = await get_dashboard(workspace_id, dashboard.id)
    assert refreshed is not None
    return refreshed, pin


def test_publish_freezes_draft_and_exact_kept_answer_version() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        assert published.version == 1
        assert published.title == "Orders report"
        assert published.tile_snapshots[str(pin.id)]["kept_answer_version_id"] == str(
            pin.current_version_id
        )
        assert published.results[str(pin.id)].result_rows == [{"orders": 42}]
        assert published.results[str(pin.id)].refreshed_at == pin.created_at
        assert published.last_refreshed_at == pin.created_at

        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        assert current.published_version_id == published.id
        edited = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Draft title after publish",
                expected_version=current.version,
            )
        )
        assert edited is not None
        assert edited != "version_conflict"
        frozen = run_db(get_report_version(workspace_id, dashboard.id, version=1))
        assert frozen is not None
        assert frozen.title == "Orders report"
        assert frozen.layout == published.layout
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_rejects_a_result_from_an_older_recipe() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        revised = run_db(
            revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="correct metric",
                changed_by=user_id,
                sql="SELECT 7 AS orders",
            )
        )
        assert revised is not None
        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "result_not_current"
        else:
            raise AssertionError("expected publication to refuse stale result rows")
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_requires_explicit_outage_acknowledgement_for_cached_results() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))

        async def _mark_outage() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE pins SET last_refresh_error = 'warehouse unavailable', "
                        "last_refreshed_at = CURRENT_TIMESTAMP WHERE id = :pin_id"
                    ),
                    {"pin_id": pin.id},
                )
                await session.commit()

        run_db(_mark_outage())
        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "source_outage_ack_required"
        else:
            raise AssertionError("expected outage acknowledgement refusal")

        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
                acknowledge_source_outage=True,
            )
        )
        assert published.results[str(pin.id)].result_rows == [{"orders": 42}]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_publication_creates_a_new_draft_without_moving_publication() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        run_db(update_pin(workspace_id, pin.id, title="New shared pin title"))
        edited = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Different draft",
                expected_version=current.version,
            )
        )
        assert edited is not None
        assert edited != "version_conflict"
        assert not isinstance(edited, str)
        outcome = run_db(
            restore_report_version(
                workspace_id,
                dashboard.id,
                1,
                expected_dashboard_version=edited.version,
                restored_by=user_id,
            )
        )
        assert isinstance(outcome, RestoreOutcome)
        assert outcome.operation_id is not None
        restored = run_db(get_dashboard(workspace_id, dashboard.id))
        assert restored is not None
        assert restored.title == "Orders report"
        assert restored.layout[0]["pin_title_override"] == "Orders"
        hydrated = run_db(hydrate_dashboard(workspace_id, dataset_id, restored.layout))
        assert hydrated[0].pin_title == "Orders"
        assert restored.published_version_id == published.id
        assert len(run_db(list_report_versions(workspace_id, dashboard.id))) == 1
        # Restoring re-adopts the published title as accepted (REP-012 / UX
        # 8.1) — an explicit editor action, so it should not have to be
        # re-confirmed through a separate PATCH before it can republish.
        assert restored.accepted_title == "Orders report"
        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.title_accepted is True
        assert not any(b.code == "title_required" for b in readiness.blockers)
        republished = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=restored.version,
                published_by=user_id,
            )
        )
        assert republished.tile_snapshots[str(pin.id)]["pin_title"] == "Orders"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_concurrent_edit_and_publish_have_one_ordered_winner() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))

        async def race():
            return await asyncio.gather(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                ),
                update_dashboard(
                    workspace_id,
                    dashboard.id,
                    title="Racing edit",
                    expected_version=dashboard.version,
                ),
                return_exceptions=True,
            )

        publication, edit = run_db(race())
        versions = run_db(list_report_versions(workspace_id, dashboard.id))
        if versions:
            assert len(versions) == 1
            assert versions[0].title == "Orders report"
            assert edit == "version_conflict"
        else:
            assert isinstance(publication, ReportPublishRefused)
            assert publication.code == "version_conflict"
            assert edit is not None
            assert edit != "version_conflict"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_published_refresh_uses_frozen_recipe_and_swaps_cache() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        revised = run_db(
            revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="new draft meaning",
                changed_by=user_id,
                sql="SELECT 7 AS orders",
            )
        )
        assert revised is not None

        pool = _RefreshPool()
        refreshed = run_db(
            refresh_published_report(
                workspace_id,
                dashboard.id,
                pool=pool,
                requested_by=user_id,
            )
        )
        assert refreshed.status == "refreshed", refreshed.error
        assert pool.sql == ["SELECT 42 AS orders"]
        assert refreshed.report is not None
        result = refreshed.report.results[str(pin.id)]
        assert result.result_rows == [{"orders": 99}]
        assert result.widget_spec is not None
        assert result.widget_spec["value"] == "99"
        assert refreshed.report.id == published.id
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_failed_published_refresh_retains_last_good_cache() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        failed = run_db(
            refresh_published_report(
                workspace_id,
                dashboard.id,
                pool=_RefreshPool(fail=True),
                requested_by=user_id,
            )
        )
        assert failed.status == "failed"
        assert failed.error is not None
        assert "warehouse unavailable" in failed.error
        assert failed.report is not None
        assert failed.report.results[str(pin.id)].result_rows == [{"orders": 42}]
        assert failed.report.last_refresh_error == failed.error

        still_published = run_db(
            get_report_version(workspace_id, dashboard.id, version=published.version)
        )
        assert still_published is not None
        assert still_published.results[str(pin.id)].result_rows == [{"orders": 42}]
    finally:
        run_db(_cleanup(workspace_id, user_id))


class _StallingRefreshPool:
    """A refresh pool whose first query blocks until cancelled.

    Simulates the process-interruption case for
    `test_refresh_cancellation_clears_the_in_flight_marker`: the marker must
    be cleared even though the refresh never reaches its own completion txn.
    """

    def __init__(self, started: asyncio.Event) -> None:
        self.started = started

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> _Rows:
        del workspace_id, connection_id, sql, purpose, dataset_id, conversation_id
        self.started.set()
        await asyncio.sleep(30)
        raise AssertionError("unreachable — the task should have been cancelled")


async def _report_version_row(report_version_id: uuid.UUID) -> dict[str, object]:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT refresh_started_at, last_refresh_error FROM report_versions"
                " WHERE id = :id"
            ),
            {"id": report_version_id},
        )
        return dict(row.mappings().one())


def test_refresh_cancellation_clears_the_in_flight_marker() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )

        async def _run_and_cancel() -> None:
            started = asyncio.Event()
            pool = _StallingRefreshPool(started)
            task = asyncio.ensure_future(
                refresh_published_report(
                    workspace_id, dashboard.id, pool=pool, requested_by=user_id
                )
            )
            await started.wait()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("expected the refresh task to be cancelled")

        run_db(_run_and_cancel())

        row = run_db(_report_version_row(published.id))
        assert row["refresh_started_at"] is None
        assert row["last_refresh_error"] == INTERRUPTED_REFRESH_ERROR
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _mark_pin_outage(pin_id: uuid.UUID, *, last_refreshed_at: datetime) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE pins SET last_refresh_error = 'warehouse unavailable',"
                " last_refreshed_at = :last_refreshed_at WHERE id = :pin_id"
            ),
            {"pin_id": pin_id, "last_refreshed_at": last_refreshed_at},
        )
        await session.commit()


def test_publish_rejects_cached_result_too_old_even_when_acknowledged() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            _mark_pin_outage(
                pin.id,
                last_refreshed_at=datetime.now(UTC) - timedelta(days=8),
            )
        )
        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                    acknowledge_source_outage=True,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "cached_result_too_old"
        else:
            raise AssertionError("expected an over-age cached result to be refused")
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _mark_pin_archived(pin_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("UPDATE pins SET archived_at = CURRENT_TIMESTAMP WHERE id = :pin_id"),
            {"pin_id": pin_id},
        )
        await session.commit()


async def _mark_pin_soft_deleted(pin_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE pins SET soft_deleted_at = CURRENT_TIMESTAMP WHERE id = :pin_id"
            ),
            {"pin_id": pin_id},
        )
        await session.commit()


def _assert_publish_refused_invalid_artifact(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID, version: int, user_id: uuid.UUID
) -> None:
    try:
        run_db(
            publish_report(
                workspace_id,
                dashboard_id,
                expected_dashboard_version=version,
                published_by=user_id,
            )
        )
    except ReportPublishRefused as exc:
        assert exc.code == "invalid_artifact"
    else:
        raise AssertionError("expected publication to be refused")


def test_publish_rejects_an_archived_pin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(_mark_pin_archived(pin.id))
        _assert_publish_refused_invalid_artifact(
            workspace_id, dashboard.id, dashboard.version, user_id
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_rejects_a_soft_deleted_pin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(_mark_pin_soft_deleted(pin.id))
        _assert_publish_refused_invalid_artifact(
            workspace_id, dashboard.id, dashboard.version, user_id
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _seed_pending_section(dashboard_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE dashboards SET pending_sections ="
                ' \'[{"section_placement": "top", "title": "Refunds"}]\'::jsonb'
                " WHERE id = :id"
            ),
            {"id": dashboard_id},
        )
        await session.commit()


def test_publish_succeeds_after_gaps_acknowledged_and_records_the_keys() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(_seed_pending_section(dashboard.id))
        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "unacknowledged_gaps"
        else:
            raise AssertionError("expected an unacknowledged gap to be refused")

        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
                acknowledged_gap_keys=frozenset({"top"}),
            )
        )
        assert [gap["section_placement"] for gap in published.acknowledged_gaps] == [
            "top"
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_during_a_refresh_supersedes_it_without_writing_new_version() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        first_published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )

        async def _race() -> tuple[StoredReportVersion, StoredDashboard]:
            started = asyncio.Event()
            pool = _StallingRefreshPool(started)
            refresh_task = asyncio.ensure_future(
                refresh_published_report(
                    workspace_id, dashboard.id, pool=pool, requested_by=user_id
                )
            )
            await started.wait()
            edited = await update_dashboard(
                workspace_id,
                dashboard.id,
                title="Second edition",
                expected_version=dashboard.version + 1,
                accept_title=True,
            )
            assert edited is not None and edited != "version_conflict"
            second_published = await publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=edited.version,
                published_by=user_id,
            )
            refresh_task.cancel()
            try:
                await refresh_task
            except asyncio.CancelledError:
                pass
            return second_published, edited

        second_published, _edited = run_db(_race())
        assert second_published.id != first_published.id

        row = run_db(_report_version_row(second_published.id))
        # The (cancelled) in-flight refresh targeted the FIRST publication;
        # the second publication's own marker/result must be untouched by it.
        assert row["refresh_started_at"] is None
        assert row["last_refresh_error"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_readiness_lists_every_blocker() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="   ",
                expected_version=dashboard.version,
            )
        )
        run_db(_mark_pin_archived(pin.id))

        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.can_publish is False
        codes = {blocker.code for blocker in readiness.blockers}
        assert codes == {"title_required", "invalid_artifact"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_readiness_matches_publication_when_draft_unchanged() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.has_unpublished_changes is False
        assert readiness.draft_changes == ()
        assert readiness.recipe_changes == ()

        changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        assert changes.has_unpublished_changes is False

        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        round_tripped = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                layout=[
                    {**item, "item_type": "pin", "widget_override": None}
                    for item in current.layout
                ],
                expected_version=current.version,
            )
        )
        assert round_tripped is not None and round_tripped != "version_conflict"
        round_trip_changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        assert round_trip_changes.has_unpublished_changes is False
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_readiness_flags_and_clears_a_manual_pin_title_change() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        assert published.tile_snapshots[str(pin.id)]["pin_title"] == "Orders"

        renamed = run_db(
            update_pin(workspace_id, pin.id, title="Renamed orders view")
        )
        assert renamed is not None and renamed.title == "Renamed orders view"

        changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        frozen = run_db(get_report_version(workspace_id, dashboard.id))
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert readiness is not None and current is not None and frozen is not None
        assert current.title == "Orders report"
        assert current.accepted_title == current.title
        assert changes.has_unpublished_changes is True
        assert readiness.has_unpublished_changes is True
        assert "layout" in readiness.draft_changes
        assert changes.recipe_changes == ()
        assert readiness.recipe_changes == ()
        assert frozen.tile_snapshots[str(pin.id)]["pin_title"] == "Orders"

        restored = run_db(update_pin(workspace_id, pin.id, title="Orders"))
        assert restored is not None and restored.title == "Orders"
        restored_changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        restored_readiness = run_db(
            evaluate_publish_readiness(workspace_id, dashboard.id)
        )
        assert restored_readiness is not None
        assert restored_changes.has_unpublished_changes is False
        assert restored_changes.draft_changes == ()
        assert restored_readiness.has_unpublished_changes is False
        assert restored_readiness.draft_changes == ()
        assert restored_readiness.recipe_changes == ()
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_readiness_uses_effective_title_override_for_pin_renames() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        initial_layout = [
            {**item, "pin_title_override": "Report-specific orders"}
            for item in dashboard.layout
        ]
        overridden = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                layout=initial_layout,
                expected_version=dashboard.version,
            )
        )
        assert overridden is not None and overridden != "version_conflict"
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=overridden.version,
                published_by=user_id,
            )
        )
        assert published.tile_snapshots[str(pin.id)]["pin_title"] == (
            "Report-specific orders"
        )

        renamed_pin = run_db(
            update_pin(workspace_id, pin.id, title="Shared Pin title changed")
        )
        assert renamed_pin is not None
        changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        assert changes.has_unpublished_changes is False
        assert changes.draft_changes == ()
        assert changes.recipe_changes == ()

        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        changed_layout = [
            {**item, "pin_title_override": "Changed report-specific title"}
            for item in current.layout
        ]
        layout_edited = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                layout=changed_layout,
                expected_version=current.version,
            )
        )
        assert layout_edited is not None and layout_edited != "version_conflict"
        edited_changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        edited_readiness = run_db(
            evaluate_publish_readiness(workspace_id, dashboard.id)
        )
        frozen = run_db(get_report_version(workspace_id, dashboard.id))
        assert edited_readiness is not None and frozen is not None
        assert edited_changes.has_unpublished_changes is True
        assert edited_readiness.draft_changes == ("layout",)
        assert edited_changes.recipe_changes == ()
        assert edited_readiness.recipe_changes == ()
        assert frozen.tile_snapshots[str(pin.id)]["pin_title"] == (
            "Report-specific orders"
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_legacy_report_without_snapshot_tile_title_does_not_gain_title_delta() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        snapshots = {
            tile_id: dict(snapshot)
            for tile_id, snapshot in published.tile_snapshots.items()
        }
        snapshots[str(pin.id)].pop("pin_title", None)

        async def _make_legacy_snapshot() -> None:
            async with metadata_session() as session:
                await session.execute(
                    update(report_versions_table)
                    .where(report_versions_table.c.id == published.id)
                    .values(tile_snapshots=snapshots)
                )
                await session.commit()

        run_db(_make_legacy_snapshot())
        renamed = run_db(
            update_pin(workspace_id, pin.id, title="Renamed orders view")
        )
        assert renamed is not None

        changes = run_db(compute_draft_changes(workspace_id, dashboard.id))
        assert changes.has_unpublished_changes is False
        assert changes.draft_changes == ()
        assert changes.recipe_changes == ()
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_publish_readiness_flags_a_revised_recipe() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        revised = run_db(
            revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="new definition",
                changed_by=user_id,
                sql="SELECT 7 AS orders",
            )
        )
        assert revised is not None

        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.has_unpublished_changes is True
        assert [
            (change.tile_id, change.reason) for change in readiness.recipe_changes
        ] == [(str(pin.id), "recipe_revised")]

        # A viewer must still see the frozen (pre-revision) version.
        published_version = run_db(get_report_version(workspace_id, dashboard.id))
        assert published_version is not None
        assert published_version.results[str(pin.id)].result_rows == [{"orders": 42}]
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── REP-012 / UX 8.1: publication requires an editor-accepted title ─────────


def test_untitled_report_blocks_publishing_until_accepted() -> None:
    """Keep's default "Untitled report" title (`UNTITLED_REPORT_TITLE`) must
    never publish silently — the exact live-browser defect (REP-012)."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title=UNTITLED_REPORT_TITLE,
                    created_by=user_id,
                ),
            )
        )
        run_db(
            persist_pin_to_dashboard(
                workspace_id,
                dashboard.id,
                _pin_draft(dataset_id, user_id),
                result_rows=[{"orders": 42}],
                layout_hint=LayoutHint(x=0, y=0, w=6, h=6),
            )
        )
        refreshed = run_db(get_dashboard(workspace_id, dashboard.id))
        assert refreshed is not None
        dashboard = refreshed

        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.can_publish is False
        assert readiness.title_accepted is False
        blocker = next(b for b in readiness.blockers if b.code == "title_required")
        assert blocker.message == TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE

        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=dashboard.version,
                    published_by=user_id,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "title_required"
        else:
            raise AssertionError(
                "expected the unaccepted placeholder title to be refused"
            )

        # The editor PATCH's storage call accepts a real title — the
        # blocker clears and the report can publish.
        accepted = run_db(
            _accept_title(
                workspace_id,
                dashboard.id,
                "Q1 orders",
                expected_version=dashboard.version,
            )
        )
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=accepted.version,
                published_by=user_id,
            )
        )
        assert published.title == "Q1 orders"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_resubmitting_the_same_title_accepts_it() -> None:
    """ "Sending the unchanged current title is how an editor accepts a
    suggested title" (UX 8.1) — no rename, just acceptance."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Agent-suggested title",
                    created_by=user_id,
                ),
            )
        )
        run_db(
            persist_pin_to_dashboard(
                workspace_id,
                dashboard.id,
                _pin_draft(dataset_id, user_id),
                result_rows=[{"orders": 42}],
                layout_hint=LayoutHint(x=0, y=0, w=6, h=6),
            )
        )
        refreshed = run_db(get_dashboard(workspace_id, dashboard.id))
        assert refreshed is not None
        dashboard = refreshed

        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.title_accepted is False
        blocker = next(b for b in readiness.blockers if b.code == "title_required")
        assert blocker.message == TITLE_NOT_ACCEPTED_MESSAGE

        accepted = run_db(
            _accept_title(
                workspace_id,
                dashboard.id,
                "Agent-suggested title",
                expected_version=dashboard.version,
            )
        )
        assert accepted.title == "Agent-suggested title"
        assert accepted.accepted_title == "Agent-suggested title"

        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=accepted.version,
                published_by=user_id,
            )
        )
        assert published.title == "Agent-suggested title"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_placeholder_title_cannot_be_accepted_into_publishability() -> None:
    """Passing `accept_title=True` for a placeholder title still blocks —
    acceptance never overrides the empty/placeholder check."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        accepted = run_db(
            _accept_title(
                workspace_id,
                dashboard.id,
                UNTITLED_REPORT_TITLE,
                expected_version=dashboard.version,
            )
        )
        assert accepted.accepted_title == UNTITLED_REPORT_TITLE

        readiness = run_db(evaluate_publish_readiness(workspace_id, accepted.id))
        assert readiness is not None
        assert readiness.can_publish is False
        blocker = next(b for b in readiness.blockers if b.code == "title_required")
        assert blocker.message == TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_non_editor_retitle_after_acceptance_reinstates_the_blocker() -> None:
    """An agent/authoring retitle (or any writer other than the editor PATCH)
    changes `title` without touching `accepted_title` — the mismatch must
    bring the blocker back even though the new title is real text."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.title_accepted is True
        assert not any(b.code == "title_required" for b in readiness.blockers)

        # Simulates the authoring agent's `retitle` tool / canvas_edit's
        # conversational retitle — a plain `update_dashboard` title write
        # with no `accept_title`.
        retitled = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Claude's new suggestion",
                expected_version=dashboard.version,
            )
        )
        assert retitled is not None and retitled != "version_conflict"
        assert not isinstance(retitled, str)

        readiness = run_db(evaluate_publish_readiness(workspace_id, dashboard.id))
        assert readiness is not None
        assert readiness.can_publish is False
        blocker = next(b for b in readiness.blockers if b.code == "title_required")
        assert blocker.message == TITLE_NOT_ACCEPTED_MESSAGE

        try:
            run_db(
                publish_report(
                    workspace_id,
                    dashboard.id,
                    expected_dashboard_version=retitled.version,
                    published_by=user_id,
                )
            )
        except ReportPublishRefused as exc:
            assert exc.code == "title_required"
        else:
            raise AssertionError("expected the un-accepted retitle to be refused")
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_then_undo_returns_the_exact_prior_draft() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        edited = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="A different draft title",
                expected_version=current.version,
            )
        )
        assert edited is not None and edited != "version_conflict"
        assert not isinstance(edited, str)

        outcome = run_db(
            restore_report_version(
                workspace_id,
                dashboard.id,
                1,
                expected_dashboard_version=edited.version,
                restored_by=user_id,
            )
        )
        assert isinstance(outcome, RestoreOutcome)
        assert outcome.operation_id is not None

        async def _undo() -> None:
            async with metadata_session() as session:
                assert outcome.operation_id is not None
                await undo_operation(
                    session, outcome.operation_id, workspace_id=workspace_id
                )

        run_db(_undo())

        after_undo = run_db(get_dashboard(workspace_id, dashboard.id))
        assert after_undo is not None
        assert after_undo.title == "A different draft title"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_never_mutates_report_versions_rows() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        edited = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Draft after publish",
                expected_version=current.version,
            )
        )
        assert edited is not None and edited != "version_conflict"
        assert not isinstance(edited, str)

        run_db(
            restore_report_version(
                workspace_id,
                dashboard.id,
                1,
                expected_dashboard_version=edited.version,
                restored_by=user_id,
            )
        )

        still_frozen = run_db(get_report_version(workspace_id, dashboard.id, version=1))
        assert still_frozen is not None
        assert still_frozen.title == published.title
        assert still_frozen.published_at == published.published_at
        assert len(run_db(list_report_versions(workspace_id, dashboard.id))) == 1
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_undo_after_publish_changes_only_the_draft() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, _pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))

        from backend.storage.dashboard_operations import (
            RetitleDashboardOp,
            record_operation,
        )

        pre_publish_op = run_db(
            record_operation(
                workspace_id,
                dashboard.id,
                RetitleDashboardOp(
                    previous_title="Orders report", new_title="Orders report"
                ),
                summary="Renamed the dashboard.",
                source="manual",
            )
        )

        published = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )

        async def _undo() -> None:
            async with metadata_session() as session:
                await undo_operation(
                    session, pre_publish_op.id, workspace_id=workspace_id
                )

        run_db(_undo())

        draft = run_db(get_dashboard(workspace_id, dashboard.id))
        assert draft is not None
        assert draft.title == "Orders report"

        still_published = run_db(
            get_report_version(workspace_id, dashboard.id, version=published.version)
        )
        assert still_published is not None
        assert still_published.title == "Orders report"
        assert draft.published_version_id == published.id
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_drops_a_permanently_erased_tile_instead_of_a_dangling_id() -> None:
    """UX 10.2: permanent erasure tombstones a report version's tile rather
    than rewriting its layout, so history stays truthful about what the
    version once contained (`storage.pins.permanently_erase_pin`). Restoring
    that OLD version must not put the now-erased pin id back into the
    mutable draft — the tombstoned tile is dropped instead.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        dashboard, pin = run_db(_draft_with_tile(workspace_id, user_id, dataset_id))
        run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=dashboard.version,
                published_by=user_id,
            )
        )
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None

        # Move the CURRENT publication away from v1 before erasing, so the
        # erasure only tombstones history — isolating the restore behavior
        # this test targets from the separate "revoke the current
        # publication" behavior covered at the API layer.
        emptied = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                layout=[],
                expected_version=current.version,
            )
        )
        assert emptied is not None and emptied != "version_conflict"
        assert not isinstance(emptied, str)
        republished = run_db(
            publish_report(
                workspace_id,
                dashboard.id,
                expected_dashboard_version=emptied.version,
                published_by=user_id,
            )
        )
        assert republished.version == 2

        assert run_db(soft_delete_pin(workspace_id, pin.id)) is True
        assert run_db(permanently_erase_pin(workspace_id, pin.id)) == "erased"

        v1 = run_db(get_report_version(workspace_id, dashboard.id, version=1))
        assert v1 is not None
        # History stays truthful: the layout slot is untouched...
        assert v1.layout[0]["i"] == str(pin.id)
        # ...but the snapshot is a bare tombstone, nothing identifying left.
        assert v1.tile_snapshots[str(pin.id)] == {"item_type": "erased"}
        assert str(pin.id) not in v1.results

        after_erase = run_db(get_dashboard(workspace_id, dashboard.id))
        assert after_erase is not None
        # v2 never referenced the erased pin, so the current publication is
        # untouched by the erasure.
        assert after_erase.published_version_id == republished.id

        outcome = run_db(
            restore_report_version(
                workspace_id,
                dashboard.id,
                1,
                expected_dashboard_version=after_erase.version,
                restored_by=user_id,
            )
        )
        assert isinstance(outcome, RestoreOutcome)

        restored = run_db(get_dashboard(workspace_id, dashboard.id))
        assert restored is not None
        # v1's only tile was the now-erased pin — dropped, not revived with
        # a dangling id.
        assert restored.layout == []
    finally:
        run_db(_cleanup(workspace_id, user_id))
