from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime, timedelta, timezone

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


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Purge Tests', 'purge-tests', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    async with metadata_session() as session:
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
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind,
                    semantic_layer,
                    profiling,
                    starter_questions,
                    configurator_state
                ) VALUES (
                    :id,
                    :ws,
                    :conn,
                    'public',
                    'orders',
                    'table',
                    '{}'::jsonb,
                    '{}'::jsonb,
                    '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :ws
                )
                """
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :ws"),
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
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.commit()


async def _conversation_ids(workspace_id: uuid.UUID) -> list[uuid.UUID]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT id FROM conversations"
                " WHERE workspace_id = :ws ORDER BY created_at DESC, id DESC"
            ),
            {"ws": workspace_id},
        )
        return [row[0] for row in rows]


async def _turn_count(conversation_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT COUNT(*) FROM conversation_turns"
                " WHERE conversation_id = :conversation_id"
            ),
            {"conversation_id": conversation_id},
        )
        return int(row.scalar_one())


async def _clear_jobs_table() -> None:
    async with metadata_session() as session:
        await session.execute(text("TRUNCATE TABLE jobs RESTART IDENTITY"))
        await session.commit()


async def _jobs() -> list[dict[str, object]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT id, kind, payload, state FROM jobs"
                " ORDER BY created_at ASC, id ASC"
            )
        )
        return [dict(row) for row in rows.mappings()]


def test_handle_purge_soft_deletes_removes_conversations_older_than_thirty_days(
    monkeypatch,
) -> None:
    from backend.storage.conversations import (
        UserTurnDraft,
        append_user_turn,
        create_conversation,
        soft_delete,
    )

    fixed_now = datetime(2026, 5, 12, tzinfo=UTC)
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed_workspace(workspace_id))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))

    try:
        active_conversation = run_db(create_conversation(workspace_id, dataset_id))
        recent_conversation = run_db(create_conversation(workspace_id, dataset_id))
        expired_conversation = run_db(create_conversation(workspace_id, dataset_id))

        run_db(
            append_user_turn(
                workspace_id,
                recent_conversation.id,
                UserTurnDraft(content="keep me"),
            )
        )
        run_db(
            append_user_turn(
                workspace_id,
                expired_conversation.id,
                UserTurnDraft(content="delete me"),
            )
        )
        run_db(
            soft_delete(
                workspace_id,
                recent_conversation.id,
                dataset_id=dataset_id,
                deleted_at=fixed_now - timedelta(days=29),
            )
        )
        run_db(
            soft_delete(
                workspace_id,
                expired_conversation.id,
                dataset_id=dataset_id,
                deleted_at=fixed_now - timedelta(days=31),
            )
        )

        from backend.jobs.handlers import purge_soft_deletes

        monkeypatch.setattr(purge_soft_deletes, "utc_now", lambda: fixed_now)

        run_db(purge_soft_deletes.handle_purge_soft_deletes({"day": "2026-05-12"}))

        assert run_db(_conversation_ids(workspace_id)) == [
            recent_conversation.id,
            active_conversation.id,
        ]
        assert run_db(_turn_count(expired_conversation.id)) == 0
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_worker_enqueues_daily_purge_once_per_utc_day(monkeypatch) -> None:
    from backend.jobs import worker

    fixed_now = datetime(2026, 5, 12, 8, 0, tzinfo=UTC)
    run_db(_clear_jobs_table())

    try:
        monkeypatch.setattr(worker, "utc_now", lambda: fixed_now)

        run_db(worker.run_worker(once=True, worker_id="worker-1"))
        run_db(worker.run_worker(once=True, worker_id="worker-2"))

        jobs = run_db(_jobs())
        purge_jobs = [j for j in jobs if j["kind"] == "purge_soft_deletes"]
        assert len(purge_jobs) == 1
        assert purge_jobs[0]["payload"] == {"day": "2026-05-12"}
        assert purge_jobs[0]["state"] == "done"
    finally:
        run_db(_clear_jobs_table())


def test_worker_enqueues_daily_pin_refresh_schedule_once_per_utc_day(
    monkeypatch,
) -> None:
    from backend.jobs import worker

    fixed_now = datetime(2026, 5, 12, 8, 0, tzinfo=UTC)
    run_db(_clear_jobs_table())

    try:
        monkeypatch.setattr(worker, "utc_now", lambda: fixed_now)

        run_db(worker.run_worker(once=True, worker_id="worker-1"))
        run_db(worker.run_worker(once=True, worker_id="worker-2"))

        jobs = run_db(_jobs())
        pin_jobs = [j for j in jobs if j["kind"] == "schedule_pin_refreshes"]
        assert len(pin_jobs) == 1
        assert pin_jobs[0]["payload"] == {"day": "2026-05-12"}
    finally:
        run_db(_clear_jobs_table())


def test_purge_soft_deletes_also_removes_expired_pins(monkeypatch) -> None:
    from backend.jobs.handlers import purge_soft_deletes
    from backend.storage.pins import PinDraft, create_pin, soft_delete_pin

    fixed_now = datetime(2026, 5, 12, tzinfo=UTC)
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed_workspace(workspace_id))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))

    try:
        draft = PinDraft(
            dataset_id=dataset_id,
            conversation_id=None,
            turn_id=None,
            title="Test pin",
            original_question="q",
            sql="SELECT 1",
            widget_spec={"type": "single_number"},
            prose=None,
            widget_catalog_version="v1",
            skill_version="v1",
            time_reference_mode="as_written",
            created_by=None,
        )
        active_pin = run_db(create_pin(workspace_id, draft))
        recent_pin = run_db(create_pin(workspace_id, draft))
        expired_pin = run_db(create_pin(workspace_id, draft))

        # Soft-delete recent (< 30 days) and expired (> 30 days)
        run_db(
            soft_delete_pin(
                workspace_id,
                recent_pin.id,
                deleted_at=fixed_now - timedelta(days=29),
            )
        )
        run_db(
            soft_delete_pin(
                workspace_id,
                expired_pin.id,
                deleted_at=fixed_now - timedelta(days=31),
            )
        )

        monkeypatch.setattr(purge_soft_deletes, "utc_now", lambda: fixed_now)
        run_db(purge_soft_deletes.handle_purge_soft_deletes({}))

        # Active and recently-deleted pins should still exist
        from backend.storage.pins import get_pin

        assert run_db(get_pin(workspace_id, active_pin.id)) is not None
        assert (
            run_db(get_pin(workspace_id, recent_pin.id, include_deleted=True))
            is not None
        )
        # Expired pin should be gone
        assert (
            run_db(get_pin(workspace_id, expired_pin.id, include_deleted=True)) is None
        )
    finally:
        # cleanup all pins, then workspace fixtures
        async def _cleanup_pins_and_ws() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("DELETE FROM pins WHERE workspace_id = :ws"),
                    {"ws": workspace_id},
                )
                await session.commit()

        run_db(_cleanup_pins_and_ws())
        run_db(_cleanup_workspace(workspace_id))


def test_enqueue_daily_purge_job_dedupes_by_utc_day_for_offset_datetimes() -> None:
    from backend.jobs import worker

    run_db(_clear_jobs_table())

    try:
        queued = run_db(
            worker.enqueue_daily_purge_job(
                now=datetime(
                    2026,
                    5,
                    13,
                    0,
                    30,
                    tzinfo=timezone(timedelta(hours=14)),
                )
            )
        )

        jobs = run_db(_jobs())
        assert queued is True
        assert len(jobs) == 1
        assert jobs[0]["id"] == worker.daily_purge_job_id(date(2026, 5, 12))
        assert jobs[0]["payload"] == {"day": "2026-05-12"}
    finally:
        run_db(_clear_jobs_table())
