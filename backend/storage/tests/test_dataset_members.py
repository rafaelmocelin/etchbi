from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.shared.db import get_engine, metadata_session


def run_dataset_members_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Dataset members', 'dataset-members', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_user(user_id: uuid.UUID, *, email: str, display_name: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": user_id,
                "email": email,
                "display_name": display_name,
            },
        )
        await session.commit()


async def _seed_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "role": role,
            },
        )
        await session.commit()


async def _seed_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id,
                    workspace_id,
                    name,
                    host,
                    port,
                    database_name,
                    username,
                    password_ciphertext,
                    password_nonce,
                    password_key_version
                ) VALUES (
                    :id,
                    :workspace_id,
                    'Warehouse',
                    'warehouse.internal',
                    5432,
                    'analytics',
                    'readonly',
                    :password_ciphertext,
                    :password_nonce,
                    'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "password_ciphertext": b"ciphertext",
                "password_nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str,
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
                    kind
                ) VALUES (
                    :dataset_id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    :table_name,
                    'table'
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
        await session.commit()


def test_set_grant_round_trips_and_enforces_chat_implies_view() -> None:
    from backend.storage.dataset_members import get_grant, set_grant

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        user_id = uuid.uuid4()
        granted_by = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id, email=f"{user_id}@example.com", display_name="Member")
        await _seed_user(
            granted_by,
            email=f"{granted_by}@example.com",
            display_name="Admin",
        )
        await _seed_workspace_member(workspace_id, granted_by, role="admin")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            table_name="orders",
        )

        try:
            # A user account alone must never acquire a dormant grant.
            with pytest.raises(IntegrityError):
                await set_grant(
                    workspace_id,
                    dataset_id,
                    user_id,
                    can_view=False,
                    can_chat=True,
                    granted_by=granted_by,
                )
            await _seed_workspace_member(workspace_id, user_id, role="member")
            assert await get_grant(workspace_id, dataset_id, user_id) is None
            created = await set_grant(
                workspace_id,
                dataset_id,
                user_id,
                can_view=False,
                can_chat=True,
                granted_by=granted_by,
            )

            loaded = await get_grant(workspace_id, dataset_id, user_id)

            assert created.can_view is True
            assert created.can_chat is True
            assert created.granted_by == granted_by
            assert loaded == created
        finally:
            await _cleanup(workspace_id, [user_id, granted_by])

    run_dataset_members_test(scenario)


def test_revoke_grant_reports_existing_and_missing_rows() -> None:
    from backend.storage.dataset_members import revoke_grant, set_grant

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        user_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id, email=f"{user_id}@example.com", display_name="Member")
        await _seed_workspace_member(workspace_id, user_id, role="member")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            table_name="orders",
        )

        try:
            await set_grant(
                workspace_id,
                dataset_id,
                user_id,
                can_view=True,
                can_chat=False,
                granted_by=None,
            )

            assert await revoke_grant(workspace_id, dataset_id, user_id) is True
            assert await revoke_grant(workspace_id, dataset_id, user_id) is False
        finally:
            await _cleanup(workspace_id, [user_id])

    run_dataset_members_test(scenario)


def test_accessible_dataset_ids_and_viewable_datasets_follow_grants() -> None:
    from backend.storage.dataset_members import (
        accessible_dataset_ids,
        chat_accessible_dataset_ids,
        set_grant,
    )
    from backend.storage.datasets import list_viewable_for_user

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        user_id = uuid.uuid4()
        first_dataset_id = uuid.uuid4()
        second_dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id, email=f"{user_id}@example.com", display_name="Member")
        await _seed_workspace_member(workspace_id, user_id, role="member")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            first_dataset_id,
            table_name="orders",
        )
        await _seed_dataset(
            workspace_id,
            connection_id,
            second_dataset_id,
            table_name="customers",
        )

        try:
            await set_grant(
                workspace_id,
                first_dataset_id,
                user_id,
                can_view=True,
                can_chat=False,
                granted_by=None,
            )

            result_ids = await accessible_dataset_ids(workspace_id, user_id)
            assert result_ids == {first_dataset_id}
            assert await chat_accessible_dataset_ids(workspace_id, user_id) == set()
            assert [
                dataset.table_name
                for dataset in await list_viewable_for_user(
                    workspace_id,
                    user_id,
                    is_admin=False,
                )
            ] == ["orders"]
            assert sorted(
                dataset.table_name
                for dataset in await list_viewable_for_user(
                    workspace_id,
                    user_id,
                    is_admin=True,
                )
            ) == ["customers", "orders"]
        finally:
            await _cleanup(workspace_id, [user_id])

    run_dataset_members_test(scenario)


def test_list_member_access_for_dataset_returns_non_admin_members() -> None:
    from backend.storage.dataset_members import (
        list_member_access_for_dataset,
        set_grant,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        member_id = uuid.uuid4()
        viewer_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(admin_id, email="admin@example.com", display_name="Admin")
        await _seed_user(member_id, email="member@example.com", display_name="Member")
        await _seed_user(viewer_id, email="viewer@example.com", display_name="Viewer")
        await _seed_workspace_member(workspace_id, admin_id, role="admin")
        await _seed_workspace_member(workspace_id, member_id, role="member")
        await _seed_workspace_member(workspace_id, viewer_id, role="viewer")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            table_name="orders",
        )

        try:
            await set_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=True,
                granted_by=admin_id,
            )

            rows = await list_member_access_for_dataset(workspace_id, dataset_id)

            assert [row.display_name for row in rows] == ["Member", "Viewer"]
            assert rows[0].role.value == "member"
            assert rows[0].can_view is True
            assert rows[0].can_chat is True
            assert rows[0].granted_by == admin_id
            assert rows[0].granted_at is not None
            assert rows[1].role.value == "viewer"
            assert rows[1].can_view is False
            assert rows[1].can_chat is False
            assert rows[1].granted_at is None
        finally:
            await _cleanup(workspace_id, [admin_id, member_id, viewer_id])

    run_dataset_members_test(scenario)
