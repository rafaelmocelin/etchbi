from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from sqlalchemy import text

from backend.permissions.dashboard_access import resolve_dashboard_view_access
from backend.permissions.dataset_access import DatasetAccess, resolve_dataset_access
from backend.semantic.fixtures.ops_datasets import OPERATIONS_DATASET_FIXTURES
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import get_dashboard
from backend.storage.datasets import list_viewable_for_user
from backend.storage.operations_dataset import (
    DEFAULT_DATASET_IDS,
    DEFAULT_OPS_DASHBOARD_ID,
    provision_operations_dataset,
)


def run_ops_smoke_test[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_settings.cache_clear()
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()
            get_settings.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Ops Smoke', 'ops-smoke', 'internal')"
                " ON CONFLICT (id) DO NOTHING"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_member(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Smoke Member', 'x')"
                " ON CONFLICT (id) DO NOTHING"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'member')"
                " ON CONFLICT DO NOTHING"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.commit()


# ---------------------------------------------------------------------------
# Cycle 1 (tracer bullet) — admin sees all ops datasets
# ---------------------------------------------------------------------------


def test_ops_leg_admin_sees_all_ops_datasets(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await provision_operations_dataset()
            datasets = await list_viewable_for_user(
                workspace_id,
                uuid.uuid4(),  # any user_id — is_admin bypasses user filter
                is_admin=True,
            )
            ops_datasets = [d for d in datasets if d.admin_only]
            assert len(ops_datasets) == len(OPERATIONS_DATASET_FIXTURES), (
                f"expected {len(OPERATIONS_DATASET_FIXTURES)} ops datasets, "
                f"got {len(ops_datasets)}"
            )
            assert all(d.schema_name == "etchbi_ops" for d in ops_datasets)
        finally:
            await _cleanup(workspace_id)

    run_ops_smoke_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 2 — member cannot see admin-only ops datasets
# ---------------------------------------------------------------------------


def test_ops_leg_member_cannot_see_admin_only_datasets(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await provision_operations_dataset()
            await _seed_member(workspace_id, member_id)
            datasets = await list_viewable_for_user(
                workspace_id,
                member_id,
                is_admin=False,
            )
            ops_datasets = [d for d in datasets if d.admin_only]
            assert ops_datasets == [], (
                f"member should see 0 admin-only ops datasets, got {len(ops_datasets)}"
            )
        finally:
            await _cleanup(workspace_id)

    run_ops_smoke_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 3 — member is denied direct dataset access for ops datasets
# ---------------------------------------------------------------------------


def test_ops_leg_member_denied_direct_dataset_access(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await provision_operations_dataset()
            await _seed_member(workspace_id, member_id)

            anchor_dataset_id = DEFAULT_DATASET_IDS["v_cost_daily"]
            can_view = await resolve_dataset_access(
                workspace_id,
                member_id,
                anchor_dataset_id,
                DatasetAccess.VIEW,
            )
            assert can_view is False, (
                "member should be denied VIEW access to admin-only ops dataset"
            )
        finally:
            await _cleanup(workspace_id)

    run_ops_smoke_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 4 — admin is granted view access to the ops dashboard
# ---------------------------------------------------------------------------


def test_ops_leg_admin_granted_dashboard_view_access(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await provision_operations_dataset()
            # seed admin in workspace_members
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "INSERT INTO users (id, email, display_name, hashed_password)"
                        " VALUES (:id, :email, 'Admin', 'x')"
                        " ON CONFLICT (id) DO NOTHING"
                    ),
                    {"id": admin_id, "email": f"{admin_id}@example.com"},
                )
                await session.execute(
                    text(
                        "INSERT INTO workspace_members (workspace_id, user_id, role)"
                        " VALUES (:workspace_id, :user_id, 'admin')"
                        " ON CONFLICT DO NOTHING"
                    ),
                    {"workspace_id": workspace_id, "user_id": admin_id},
                )
                await session.commit()

            dashboard = await get_dashboard(workspace_id, DEFAULT_OPS_DASHBOARD_ID)
            assert dashboard is not None

            can_view = await resolve_dashboard_view_access(
                workspace_id,
                admin_id,
                dashboard,
            )
            assert can_view is True, (
                "admin should be granted view access to the seeded ops dashboard"
            )
            assert len(dashboard.layout) == 8, (
                f"ops dashboard should have 8 tiles, got {len(dashboard.layout)}"
            )
        finally:
            await _cleanup(workspace_id)

    run_ops_smoke_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 5 — member is denied direct view access to the ops dashboard
# ---------------------------------------------------------------------------


def test_ops_leg_member_denied_direct_dashboard_access(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await provision_operations_dataset()
            await _seed_member(workspace_id, member_id)

            dashboard = await get_dashboard(workspace_id, DEFAULT_OPS_DASHBOARD_ID)
            assert dashboard is not None

            can_view = await resolve_dashboard_view_access(
                workspace_id,
                member_id,
                dashboard,
            )
            assert can_view is False, (
                "member should be denied view access to the admin-only ops dashboard"
            )
        finally:
            await _cleanup(workspace_id)

    run_ops_smoke_test(scenario())
