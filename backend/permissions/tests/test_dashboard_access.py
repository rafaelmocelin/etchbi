from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import text

from backend.models.schema import DashboardVisibility
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import StoredDashboard


def run_dashboard_access_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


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


async def _seed_scenario(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    role: str | None,
    can_view_dataset: bool,
    has_viewer_grant: bool,
    created_by: uuid.UUID | None,
    visibility: DashboardVisibility,
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES ("
                ":id, 'Dashboard permissions', 'dashboard-permissions', 'internal'"
                ")"
            ),
            {"id": workspace_id},
        )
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
                    'orders',
                    'table'
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Dash User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        if created_by is not None and created_by != user_id:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'Creator', 'x')"
                ),
                {"id": created_by, "email": f"{created_by}@example.com"},
            )
        if role is not None:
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
        if can_view_dataset:
            await session.execute(
                text(
                    """
                    INSERT INTO dataset_members (
                        dataset_id,
                        user_id,
                        workspace_id,
                        can_view,
                        can_chat
                    ) VALUES (
                        :dataset_id,
                        :user_id,
                        :workspace_id,
                        true,
                        :can_chat
                    )
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "can_chat": role == "member",
                },
            )
        await session.execute(
            text(
                """
                INSERT INTO dashboards (
                    id,
                    workspace_id,
                    dataset_id,
                    title,
                    visibility,
                    created_by
                ) VALUES (
                    :dashboard_id,
                    :workspace_id,
                    :dataset_id,
                    'Revenue',
                    :visibility,
                    :created_by
                )
                """
            ),
            {
                "dashboard_id": dashboard_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "visibility": visibility.value,
                "created_by": created_by,
            },
        )
        if has_viewer_grant:
            await session.execute(
                text(
                    """
                    INSERT INTO dashboard_members (
                        dashboard_id,
                        user_id,
                        workspace_id
                    ) VALUES (
                        :dashboard_id,
                        :user_id,
                        :workspace_id
                    )
                    """
                ),
                {
                    "dashboard_id": dashboard_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                },
            )
        await session.commit()


async def _cleanup(
    workspace_id: uuid.UUID,
    user_ids: list[uuid.UUID],
) -> None:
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


def _stored_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    visibility: DashboardVisibility,
    created_by: uuid.UUID | None,
) -> StoredDashboard:
    from datetime import datetime

    return StoredDashboard(
        id=dashboard_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        title="Revenue",
        visibility=visibility,
        layout=[],
        version=1,
        soft_deleted_at=None,
        created_at=datetime.now(),
        created_by=created_by,
    )


@pytest.mark.parametrize(
    (
        "role",
        "visibility",
        "can_view_dataset",
        "has_viewer_grant",
        "is_creator",
        "expected_view",
        "expected_manage",
    ),
    [
        (None, DashboardVisibility.WORKSPACE, False, False, False, False, False),
        ("viewer", DashboardVisibility.WORKSPACE, False, False, False, True, False),
        ("member", DashboardVisibility.WORKSPACE, False, False, False, True, True),
        ("viewer", DashboardVisibility.DATASET, False, False, False, False, False),
        ("viewer", DashboardVisibility.DATASET, True, False, False, True, False),
        ("viewer", DashboardVisibility.DATASET, False, True, False, False, False),
        ("member", DashboardVisibility.DATASET, True, False, False, True, True),
        ("member", DashboardVisibility.PRIVATE, False, False, False, False, False),
        ("member", DashboardVisibility.PRIVATE, False, False, True, False, False),
        ("member", DashboardVisibility.PRIVATE, True, False, True, True, True),
        ("viewer", DashboardVisibility.PRIVATE, False, True, False, False, False),
        ("viewer", DashboardVisibility.PRIVATE, True, True, False, True, False),
        ("viewer", DashboardVisibility.PRIVATE, False, False, True, False, False),
        ("viewer", DashboardVisibility.PRIVATE, True, False, True, True, False),
        ("admin", DashboardVisibility.PRIVATE, False, False, False, True, True),
    ],
)
def test_dashboard_access_matrix_matches_role_visibility_and_creator(
    role: str | None,
    visibility: DashboardVisibility,
    can_view_dataset: bool,
    has_viewer_grant: bool,
    is_creator: bool,
    expected_view: bool,
    expected_manage: bool,
) -> None:
    from backend.permissions.dashboard_access import (
        resolve_dashboard_share_manage,
        resolve_dashboard_view_access,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
        created_by = user_id if is_creator else uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            dashboard_id,
            role=role,
            can_view_dataset=can_view_dataset,
            has_viewer_grant=has_viewer_grant,
            created_by=created_by,
            visibility=visibility,
        )

        try:
            dashboard = _stored_dashboard(
                workspace_id,
                dataset_id,
                dashboard_id,
                visibility=visibility,
                created_by=created_by,
            )
            assert (
                await resolve_dashboard_view_access(
                    workspace_id,
                    user_id,
                    dashboard,
                )
                is expected_view
            )
            assert (
                await resolve_dashboard_share_manage(
                    workspace_id,
                    user_id,
                    dashboard,
                )
                is expected_manage
            )
        finally:
            cleanup_ids = [user_id]
            if created_by is not None and created_by != user_id:
                cleanup_ids.append(created_by)
            await _cleanup(workspace_id, cleanup_ids)

    run_dashboard_access_test(scenario)


def test_share_token_grants_view_only_to_a_member_of_the_workspace() -> None:
    """ADR 0011 (amended 2026-10-01): a share link opens only for a signed-in
    member. The token decides which report and that it is live; membership is the
    gate in front of it, and it does not need Dataset access or a viewer grant."""
    from backend.permissions.dashboard_access import resolve_dashboard_view_access
    from backend.storage.dashboard_sharing import create_share_link

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        owner_id = uuid.uuid4()
        outsider_id = uuid.uuid4()
        member_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()

        await _seed_scenario(
            workspace_id,
            owner_id,
            dataset_id,
            dashboard_id,
            role="admin",
            can_view_dataset=False,
            has_viewer_grant=False,
            created_by=owner_id,
            visibility=DashboardVisibility.PRIVATE,
        )
        await _seed_user(
            outsider_id,
            email=f"{outsider_id}@example.com",
            display_name="Outsider",
        )
        await _seed_user(
            member_id,
            email=f"{member_id}@example.com",
            display_name="Member",
        )
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:ws, :user, 'viewer')"
                ),
                {"ws": workspace_id, "user": member_id},
            )
            await session.commit()

        try:
            created = await create_share_link(
                workspace_id,
                dashboard_id,
                created_by=owner_id,
            )
            dashboard = _stored_dashboard(
                workspace_id,
                dataset_id,
                dashboard_id,
                visibility=DashboardVisibility.PRIVATE,
                created_by=owner_id,
            )

            async def opens(user_id: uuid.UUID | None, token: str) -> bool:
                return await resolve_dashboard_view_access(
                    workspace_id,
                    user_id,
                    dashboard,
                    share_token=token,
                )

            assert await opens(member_id, created.share_token) is False
            dashboard = replace(dashboard, published_version_id=uuid.uuid4())
            assert await opens(member_id, created.share_token) is True
            assert await opens(outsider_id, created.share_token) is False
            assert await opens(None, created.share_token) is False
            assert await opens(member_id, "not-the-token") is False
        finally:
            await _cleanup(workspace_id, [owner_id, outsider_id, member_id])

    run_dashboard_access_test(scenario)
