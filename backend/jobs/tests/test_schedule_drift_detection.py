"""Tests for schedule_drift_detection job handler — behaviors 9 and 10."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID, slug: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {"id": workspace_id, "name": slug, "slug": slug},
        )
        await session.commit()


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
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
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str = "orders",
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name,
                    kind, configurator_state, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'public', :table_name,
                    'table', 'ready', :soft_deleted_at
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
                "soft_deleted_at": datetime.now(UTC) if soft_deleted else None,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "DELETE FROM jobs"
                " WHERE kind IN ('detect_drift', 'schedule_drift_detection')"
                " AND payload->>'workspace_id' = :workspace_id"
            ),
            {"workspace_id": str(workspace_id)},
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


async def _count_detect_jobs(dataset_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        result = await session.execute(
            text(
                "SELECT COUNT(*) FROM jobs"
                " WHERE kind = 'detect_drift'"
                " AND payload->>'dataset_id' = :dataset_id"
            ),
            {"dataset_id": str(dataset_id)},
        )
        return result.scalar_one()


# ── Behavior 9: enqueues one job per non-deleted dataset ─────────────────────

def test_schedule_enqueues_one_job_per_active_dataset_and_skips_soft_deleted() -> None:
    from backend.jobs.handlers.schedule_drift_detection import (
        handle_schedule_drift_detection,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    active_dataset_id = uuid.uuid4()
    deleted_dataset_id = uuid.uuid4()

    slug = f"drift-schedule-{workspace_id.hex[:8]}"
    run_db(_seed_workspace(workspace_id, slug))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id, connection_id, active_dataset_id, table_name="orders"
        )
    )
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            deleted_dataset_id,
            table_name="customers",
            soft_deleted=True,
        )
    )

    try:
        run_db(handle_schedule_drift_detection({"day": date.today().isoformat()}))

        assert run_db(_count_detect_jobs(active_dataset_id)) == 1
        assert run_db(_count_detect_jobs(deleted_dataset_id)) == 0
    finally:
        run_db(_cleanup(workspace_id))


# ── Behavior 10: idempotent on same-day double call ───────────────────────────

def test_schedule_is_idempotent_on_same_day_double_call() -> None:
    from backend.jobs.handlers.schedule_drift_detection import (
        handle_schedule_drift_detection,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    slug = f"drift-idem-{workspace_id.hex[:8]}"
    run_db(_seed_workspace(workspace_id, slug))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))

    try:
        today = date.today().isoformat()
        run_db(handle_schedule_drift_detection({"day": today}))
        run_db(handle_schedule_drift_detection({"day": today}))  # second call same day

        assert run_db(_count_detect_jobs(dataset_id)) == 1
    finally:
        run_db(_cleanup(workspace_id))
