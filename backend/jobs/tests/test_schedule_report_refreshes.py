"""Tests for the schedule_report_refreshes job handler.

Only a published report on a `daily` refresh_schedule whose last_refreshed_at
predates the current UTC day and is not currently mid-refresh should get a
`refresh_published_report` job enqueued — and a `refresh_started_at` marker
old enough to be abandoned (REPORT_REFRESH_ABANDONED_AFTER_SECONDS) must not
count as "currently mid-refresh" (see storage/tests/test_report_versions.py
for the corresponding refresh_published_report cancellation tests).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from backend.jobs.handlers.refresh_published_report import (
    handle_refresh_published_report,
)
from backend.jobs.handlers.schedule_report_refreshes import (
    handle_schedule_report_refreshes,
)
from backend.shared.db import get_engine, metadata_session
from backend.storage.report_versions import REPORT_REFRESH_ABANDONED_AFTER_SECONDS


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Sched', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"sched-{workspace_id.hex[:8]}"},
        )
        await session.commit()


async def _seed_connection_and_dataset(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'W', 'db', 5432, 'etchbi', 'r',"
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


async def _seed_published_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    report_version_id: uuid.UUID,
    *,
    refresh_schedule: str = "daily",
    last_refreshed_at: datetime | None,
    refresh_started_at: datetime | None = None,
    published: bool = True,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO dashboards "
                "(id, workspace_id, dataset_id, title, refresh_schedule)"
                " VALUES (:id, :ws, :dataset_id, 'Report', :schedule)"
            ),
            {
                "id": dashboard_id,
                "ws": workspace_id,
                "dataset_id": dataset_id,
                "schedule": refresh_schedule,
            },
        )
        await session.execute(
            text(
                "INSERT INTO report_versions "
                "(id, workspace_id, dashboard_id, version, source_dashboard_version,"
                " title, layout, last_refreshed_at, refresh_started_at)"
                " VALUES (:id, :ws, :dashboard_id, 1, 1, 'Report', '[]'::jsonb,"
                " :last_refreshed_at, :refresh_started_at)"
            ),
            {
                "id": report_version_id,
                "ws": workspace_id,
                "dashboard_id": dashboard_id,
                "last_refreshed_at": last_refreshed_at,
                "refresh_started_at": refresh_started_at,
            },
        )
        if published:
            await session.execute(
                text(
                    "UPDATE dashboards SET published_version_id = :report_version_id"
                    " WHERE id = :id"
                ),
                {"report_version_id": report_version_id, "id": dashboard_id},
            )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM jobs WHERE payload->>'workspace_id' = :workspace_id"),
            {"workspace_id": str(workspace_id)},
        )
        await session.execute(
            text(
                "UPDATE dashboards SET published_version_id = NULL"
                " WHERE workspace_id = :ws"
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM report_versions WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.commit()


async def _queued_dashboard_ids(workspace_id: uuid.UUID) -> set[str]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT payload->>'dashboard_id' AS dashboard_id FROM jobs"
                " WHERE kind = 'refresh_published_report'"
                " AND payload->>'workspace_id' = :workspace_id"
            ),
            {"workspace_id": str(workspace_id)},
        )
        return {row.dashboard_id for row in rows}


def test_schedule_enqueues_only_daily_stale_published_and_not_in_progress() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_connection_and_dataset(workspace_id, connection_id, dataset_id))

    now = datetime.now(UTC)
    fresh = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stale = fresh - timedelta(microseconds=1)

    due_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            due_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=stale,
        )
    )

    unpublished_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            unpublished_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=stale,
            published=False,
        )
    )

    off_schedule_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            off_schedule_id,
            uuid.uuid4(),
            refresh_schedule="off",
            last_refreshed_at=stale,
        )
    )

    fresh_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            fresh_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=fresh,
        )
    )

    in_progress_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            in_progress_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=stale,
            refresh_started_at=now,
        )
    )

    # An abandoned marker (older than the lease-mirroring bound) must not
    # block scheduling — this is the fix for the bug where an interrupted
    # refresh's marker, once stuck, blocked that report forever.
    abandoned_id = uuid.uuid4()
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            abandoned_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=stale,
            refresh_started_at=now
            - timedelta(seconds=REPORT_REFRESH_ABANDONED_AFTER_SECONDS + 60),
        )
    )

    try:
        run_db(handle_schedule_report_refreshes({"day": now.date().isoformat()}))
        queued = run_db(_queued_dashboard_ids(workspace_id))
        assert queued == {str(due_id), str(abandoned_id)}
    finally:
        run_db(_cleanup(workspace_id))


def test_schedule_is_idempotent_per_day() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_connection_and_dataset(workspace_id, connection_id, dataset_id))

    dashboard_id = uuid.uuid4()
    stale = datetime.now(UTC) - timedelta(days=2)
    run_db(
        _seed_published_dashboard(
            workspace_id,
            dataset_id,
            dashboard_id,
            uuid.uuid4(),
            refresh_schedule="daily",
            last_refreshed_at=stale,
        )
    )

    try:
        today = datetime.now(UTC).date().isoformat()
        run_db(handle_schedule_report_refreshes({"day": today}))
        run_db(handle_schedule_report_refreshes({"day": today}))

        async def _count() -> int:
            async with metadata_session() as session:
                result = await session.execute(
                    text(
                        "SELECT COUNT(*) FROM jobs"
                        " WHERE kind = 'refresh_published_report'"
                        " AND payload->>'workspace_id' = :workspace_id"
                    ),
                    {"workspace_id": str(workspace_id)},
                )
                return result.scalar_one()

        assert run_db(_count()) == 1
    finally:
        run_db(_cleanup(workspace_id))


def test_yesterdays_refresh_is_due_today_but_archived_reports_are_skipped() -> None:
    workspace_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(3))
    dashboard, archived = uuid.uuid4(), uuid.uuid4()
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    async def exercise() -> None:
        await _seed_workspace(workspace_id)
        await _seed_connection_and_dataset(workspace_id, connection_id, dataset_id)
        for report in (dashboard, archived):
            await _seed_published_dashboard(
                workspace_id, dataset_id, report, uuid.uuid4(), last_refreshed_at=None
            )
        async with metadata_session() as session:
            await session.execute(
                text("UPDATE dashboards SET archived_at = now() WHERE id = :id"),
                {"id": archived},
            )
            await session.commit()
        yesterday = today - timedelta(days=1)
        await handle_schedule_report_refreshes({"day": yesterday.date().isoformat()})
        assert await _queued_dashboard_ids(workspace_id) == {str(dashboard)}
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE report_versions SET last_refreshed_at = :at "
                    "WHERE dashboard_id = :id"
                ),
                {"id": dashboard, "at": yesterday + timedelta(minutes=1)},
            )
            await session.commit()
        await handle_schedule_report_refreshes({"day": today.date().isoformat()})
        async with metadata_session() as session:
            rows = await session.execute(
                text(
                    "SELECT payload FROM jobs "
                    "WHERE kind = 'refresh_published_report' "
                    "AND payload->>'workspace_id' = :ws "
                    "ORDER BY payload->>'scheduled_day'"
                ),
                {"ws": str(workspace_id)},
            )
            jobs = list(rows.scalars())
        assert [job["scheduled_day"] for job in jobs] == [
            yesterday.date().isoformat(),
            today.date().isoformat(),
        ]
        # Replaying either job must not cause a second successful execution.
        for job in (jobs[1], jobs[0], jobs[1]):
            await handle_refresh_published_report(job)
        async with metadata_session() as session:
            count = await session.scalar(
                text(
                    "SELECT count(*) FROM dashboard_audit "
                    "WHERE dashboard_id = :id "
                    "AND event = 'dashboard.published_refreshed' "
                    "AND payload->>'status' = 'refreshed'"
                ),
                {"id": dashboard},
            )
            assert count == 1

    try:
        run_db(exercise())
    finally:
        run_db(_cleanup(workspace_id))


def test_daily_job_rechecks_publication_and_schedule_before_starting() -> None:
    workspace_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(3))
    dashboard, version = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    stale = now - timedelta(days=2)

    async def exercise() -> None:
        await _seed_workspace(workspace_id)
        await _seed_connection_and_dataset(workspace_id, connection_id, dataset_id)
        await _seed_published_dashboard(
            workspace_id, dataset_id, dashboard, version, last_refreshed_at=stale
        )
        await handle_schedule_report_refreshes({"day": now.date().isoformat()})
        async with metadata_session() as session:
            payload = (
                await session.execute(
                    text(
                        "SELECT payload FROM jobs "
                        "WHERE kind = 'refresh_published_report' "
                        "AND payload->>'dashboard_id' = :id"
                    ),
                    {"id": str(dashboard)},
                )
            ).scalar_one()
        assert payload["report_version_id"] == str(version)
        for schedule, archived, published, refreshed, started in (
            ("off", None, version, stale, None),
            ("daily", now, version, stale, None),
            ("daily", None, uuid.uuid4(), stale, None),
            ("daily", None, version, now, None),
            ("daily", None, version, stale, now),
        ):
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE dashboards SET refresh_schedule = :schedule, "
                        "archived_at = :archived WHERE id = :id"
                    ),
                    {"id": dashboard, "schedule": schedule, "archived": archived},
                )
                await session.execute(
                    text(
                        "UPDATE report_versions SET last_refreshed_at = :at, "
                        "refresh_started_at = :started WHERE id = :id"
                    ),
                    {"id": version, "at": refreshed, "started": started},
                )
                await session.commit()
            await handle_refresh_published_report(
                {**payload, "report_version_id": str(published)}
            )
            async with metadata_session() as session:
                state = (
                    await session.execute(
                        text(
                            "SELECT last_refreshed_at, refresh_started_at "
                            "FROM report_versions WHERE id = :id"
                        ),
                        {"id": version},
                    )
                ).one()
                assert tuple(state) == (refreshed, started)

    try:
        run_db(exercise())
    finally:
        run_db(_cleanup(workspace_id))
