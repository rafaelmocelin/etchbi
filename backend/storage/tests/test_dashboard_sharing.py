from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run_dashboard_sharing_test(body) -> None:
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
                " VALUES (:id, 'Dashboard sharing', 'dashboard-sharing', 'internal')"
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
        await session.commit()


async def _seed_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dashboards (
                    id,
                    workspace_id,
                    dataset_id,
                    title,
                    visibility
                ) VALUES (
                    :dashboard_id,
                    :workspace_id,
                    :dataset_id,
                    'Revenue',
                    'dataset'
                )
                """
            ),
            {
                "dashboard_id": dashboard_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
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


def test_set_and_get_viewer_grant_round_trip() -> None:
    from backend.storage.dashboard_sharing import get_viewer_grant, set_viewer_grant

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
        user_id = uuid.uuid4()
        granted_by = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id, email="viewer@example.com", display_name="Viewer")
        await _seed_user(granted_by, email="admin@example.com", display_name="Admin")
        await _seed_workspace_member(workspace_id, user_id, role="viewer")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dashboard(workspace_id, dataset_id, dashboard_id)

        try:
            created = await set_viewer_grant(
                workspace_id,
                dashboard_id,
                user_id,
                granted_by=granted_by,
            )

            loaded = await get_viewer_grant(workspace_id, dashboard_id, user_id)

            assert created.granted_by == granted_by
            assert loaded == created
        finally:
            await _cleanup(workspace_id, [user_id, granted_by])

    run_dashboard_sharing_test(scenario)


def test_revoke_viewer_grant_reports_existing_and_missing_rows() -> None:
    from backend.storage.dashboard_sharing import revoke_viewer_grant, set_viewer_grant

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
        user_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id, email="viewer@example.com", display_name="Viewer")
        await _seed_workspace_member(workspace_id, user_id, role="viewer")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dashboard(workspace_id, dataset_id, dashboard_id)

        try:
            await set_viewer_grant(
                workspace_id,
                dashboard_id,
                user_id,
                granted_by=None,
            )

            assert (
                await revoke_viewer_grant(workspace_id, dashboard_id, user_id)
                is True
            )
            assert (
                await revoke_viewer_grant(workspace_id, dashboard_id, user_id)
                is False
            )
        finally:
            await _cleanup(workspace_id, [user_id])

    run_dashboard_sharing_test(scenario)


def test_list_viewer_grants_returns_non_admin_members_with_grant_state() -> None:
    from backend.storage.dashboard_sharing import list_viewer_grants, set_viewer_grant

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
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
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dashboard(workspace_id, dataset_id, dashboard_id)

        try:
            await set_viewer_grant(
                workspace_id,
                dashboard_id,
                viewer_id,
                granted_by=admin_id,
            )

            members = await list_viewer_grants(workspace_id, dashboard_id)

            assert [member.email for member in members] == [
                "member@example.com",
                "viewer@example.com",
            ]
            assert [member.has_viewer_grant for member in members] == [False, True]
        finally:
            await _cleanup(workspace_id, [admin_id, member_id, viewer_id])

    run_dashboard_sharing_test(scenario)


def test_create_list_resolve_and_revoke_share_link() -> None:
    from backend.storage.dashboard_sharing import (
        create_share_link,
        list_share_links,
        resolve_share_token,
        revoke_share_link,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(admin_id, email="admin@example.com", display_name="Admin")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dashboard(workspace_id, dataset_id, dashboard_id)

        try:
            saved_view = {
                "version": 1,
                "filters": [
                    {
                        "column": "site_tag",
                        "kind": "multi_select",
                        "values": ["OUSC"],
                    }
                ],
                "parameters": [
                    {
                        "param_name": "position_metric",
                        "option_label": "Most recent",
                    }
                ],
            }
            created = await create_share_link(
                workspace_id,
                dashboard_id,
                created_by=admin_id,
                saved_view=saved_view,
            )

            listed = await list_share_links(workspace_id, dashboard_id)
            resolved = await resolve_share_token(
                workspace_id,
                dashboard_id,
                created.share_token,
            )

            assert len(listed) == 1
            assert listed[0].id == created.id
            assert listed[0].saved_view == saved_view
            assert resolved is not None
            assert resolved.id == created.id
            assert resolved.saved_view == saved_view

            revoked = await revoke_share_link(workspace_id, dashboard_id, created.id)
            assert revoked is not None
            assert (
                await resolve_share_token(
                    workspace_id,
                    dashboard_id,
                    created.share_token,
                )
                is None
            )
        finally:
            await _cleanup(workspace_id, [admin_id])

    run_dashboard_sharing_test(scenario)


def test_resolve_share_token_globally_needs_no_workspace_or_dashboard_input() -> None:
    """The global resolver's whole point: hash alone finds the owning context.

    No workspace_id/dashboard_id is passed in — unlike ``resolve_share_token``
    above, which requires (and filters on) both. This is what makes
    resolution independent of whatever Workspace a browser happens to have
    ambient (ux-003 / ADR 0011's public-share-identity contract).
    """
    from backend.storage.dashboard_sharing import (
        create_share_link,
        resolve_share_token_globally,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(admin_id, email="admin@example.com", display_name="Admin")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dashboard(workspace_id, dataset_id, dashboard_id)

        try:
            saved_view = {"version": 1, "filters": []}
            created = await create_share_link(
                workspace_id,
                dashboard_id,
                created_by=admin_id,
                saved_view=saved_view,
            )

            context = await resolve_share_token_globally(created.share_token)

            assert context is not None
            assert context.workspace_id == workspace_id
            assert context.workspace_name == "Dashboard sharing"
            assert context.dashboard_id == dashboard_id
            assert context.dataset_id == dataset_id
            assert context.saved_view == saved_view
            # Sanitized: no membership, credentials, token hash, or raw
            # Dataset schema beyond what the share contract needs.
            assert not hasattr(context, "token_hash")
            assert not hasattr(context, "created_by")
        finally:
            await _cleanup(workspace_id, [admin_id])

    run_dashboard_sharing_test(scenario)


def test_resolve_share_token_globally_denies_unknown_revoked_expired_and_deleted() -> (
    None
):
    from datetime import UTC, datetime, timedelta

    from backend.storage.dashboard_sharing import (
        create_share_link,
        resolve_share_token_globally,
        revoke_share_link,
    )
    from backend.storage.dashboards import soft_delete_dashboard

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(admin_id, email="admin@example.com", display_name="Admin")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        revoked_dashboard_id = uuid.uuid4()
        expired_dashboard_id = uuid.uuid4()
        deleted_dashboard_id = uuid.uuid4()
        await _seed_dashboard(workspace_id, dataset_id, revoked_dashboard_id)
        await _seed_dashboard(workspace_id, dataset_id, expired_dashboard_id)
        await _seed_dashboard(workspace_id, dataset_id, deleted_dashboard_id)

        try:
            # Unknown token: never issued.
            assert await resolve_share_token_globally("not-a-real-token") is None

            revoked = await create_share_link(
                workspace_id,
                revoked_dashboard_id,
                created_by=admin_id,
            )
            await revoke_share_link(workspace_id, revoked_dashboard_id, revoked.id)
            assert await resolve_share_token_globally(revoked.share_token) is None

            expired = await create_share_link(
                workspace_id,
                expired_dashboard_id,
                created_by=admin_id,
                expires_at=datetime.now(UTC) - timedelta(hours=1),
            )
            assert await resolve_share_token_globally(expired.share_token) is None

            deleted = await create_share_link(
                workspace_id,
                deleted_dashboard_id,
                created_by=admin_id,
            )
            await soft_delete_dashboard(workspace_id, deleted_dashboard_id)
            assert await resolve_share_token_globally(deleted.share_token) is None
        finally:
            await _cleanup(workspace_id, [admin_id])

    run_dashboard_sharing_test(scenario)
