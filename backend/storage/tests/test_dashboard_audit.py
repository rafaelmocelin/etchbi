from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Sequence
from typing import Any

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboard_audit import record_event
from backend.storage.dashboards import DashboardDraft, create_dashboard


def run[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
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
                " VALUES (:id, 'Dashboards', 'dashboards', 'internal')"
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


async def _create_workspace_and_dataset() -> tuple[uuid.UUID, uuid.UUID]:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    await _seed_workspace(workspace_id)
    await _seed_connection(workspace_id, connection_id)
    await _seed_dataset(workspace_id, connection_id, dataset_id)
    return workspace_id, dataset_id


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_audit WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :workspace_id"),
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


async def _seed_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Audit User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.commit()


async def _cleanup_with_user(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_audit WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :workspace_id"),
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
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.commit()


def test_record_event_inserts_row() -> None:
    ws_id, ds_id = asyncio.run(_create_workspace_and_dataset())
    dashboard = asyncio.run(
        create_dashboard(
            ws_id,
            DashboardDraft(
                dataset_id=ds_id,
                title="Test audit dashboard",
                created_by=None,
            ),
        )
    )
    pin_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    conversation_id = uuid.uuid4()

    try:
        asyncio.run(
            record_event(
                ws_id,
                dashboard.id,
                "tile_regenerated",
                pin_id=pin_id,
                conversation_id=conversation_id,
                turn_id=turn_id,
                payload={"new_pin_id": str(uuid.uuid4()), "old_pin_id": str(pin_id)},
            )
        )

        async def _fetch() -> Sequence[Any]:
            from backend.models.schema import dashboard_audit_table

            async with metadata_session() as session:
                result = await session.execute(
                    dashboard_audit_table.select().where(
                        dashboard_audit_table.c.workspace_id == ws_id,
                        dashboard_audit_table.c.dashboard_id == dashboard.id,
                    )
                )
                return result.fetchall()

        rows = asyncio.run(_fetch())
        assert len(rows) == 1
        row = rows[0]
        assert row.event == "tile_regenerated"
        assert row.payload["pin_id"] == str(pin_id)
        assert row.payload["conversation_id"] == str(conversation_id)
        assert row.payload["turn_id"] == str(turn_id)
        assert "new_pin_id" in row.payload
        assert "old_pin_id" in row.payload
        assert row.created_by is None
    finally:
        asyncio.run(_cleanup(ws_id))


def test_record_event_minimal_fields() -> None:
    ws_id, ds_id = asyncio.run(_create_workspace_and_dataset())
    dashboard = asyncio.run(
        create_dashboard(
            ws_id,
            DashboardDraft(
                dataset_id=ds_id,
                title="Minimal audit",
                created_by=None,
            ),
        )
    )

    try:
        asyncio.run(
            record_event(
                ws_id,
                dashboard.id,
                "plan_completed",
            )
        )

        async def _fetch() -> Sequence[Any]:
            from backend.models.schema import dashboard_audit_table

            async with metadata_session() as session:
                result = await session.execute(
                    dashboard_audit_table.select().where(
                        dashboard_audit_table.c.workspace_id == ws_id,
                        dashboard_audit_table.c.dashboard_id == dashboard.id,
                    )
                )
                return result.fetchall()

        rows = asyncio.run(_fetch())
        assert len(rows) == 1
        row = rows[0]
        assert row.event == "plan_completed"
        assert row.payload == {}
    finally:
        asyncio.run(_cleanup(ws_id))


def test_record_event_with_created_by() -> None:
    ws_id, ds_id = asyncio.run(_create_workspace_and_dataset())
    dashboard = asyncio.run(
        create_dashboard(
            ws_id,
            DashboardDraft(
                dataset_id=ds_id,
                title="With user",
                created_by=None,
            ),
        )
    )
    user_id = uuid.uuid4()
    asyncio.run(_seed_user(user_id))

    try:
        asyncio.run(
            record_event(
                ws_id,
                dashboard.id,
                "tile_added",
                payload={"pin_id": str(uuid.uuid4())},
                created_by=user_id,
            )
        )

        async def _fetch() -> Sequence[Any]:
            from backend.models.schema import dashboard_audit_table

            async with metadata_session() as session:
                result = await session.execute(
                    dashboard_audit_table.select().where(
                        dashboard_audit_table.c.workspace_id == ws_id,
                        dashboard_audit_table.c.dashboard_id == dashboard.id,
                    )
                )
                return result.fetchall()

        rows = asyncio.run(_fetch())
        assert len(rows) == 1
        row = rows[0]
        assert row.event == "tile_added"
        assert row.created_by == user_id
    finally:
        asyncio.run(_cleanup_with_user(ws_id, user_id))