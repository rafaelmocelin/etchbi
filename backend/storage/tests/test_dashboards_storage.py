from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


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


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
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


async def _full_seed(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    await _seed_workspace(workspace_id)
    await _seed_connection(workspace_id, connection_id)
    await _seed_dataset(workspace_id, connection_id, dataset_id)


# ---------------------------------------------------------------------------
# Test #1: create + get round-trip
# ---------------------------------------------------------------------------


def test_report_replaces_a_deleted_authoring_conversation() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        ensure_authoring_conversation,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run(_full_seed(workspace_id, connection_id, dataset_id))
    try:
        report = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Revenue", created_by=None),
            )
        )
        old_id = run(ensure_authoring_conversation(workspace_id, report.id))
        assert old_id is not None

        async def delete_conversation() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE conversations SET soft_deleted_at = now() "
                        "WHERE id = :id"
                    ),
                    {"id": old_id},
                )
                await session.commit()

        run(delete_conversation())
        replacement = run(ensure_authoring_conversation(workspace_id, report.id))
        assert replacement is not None and replacement != old_id
        assert (
            run(ensure_authoring_conversation(workspace_id, report.id)) == replacement
        )
    finally:
        run(_cleanup(workspace_id))


def test_report_reopens_its_archived_authoring_conversation() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        ensure_authoring_conversation,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run(_full_seed(workspace_id, connection_id, dataset_id))
    try:
        report = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Revenue", created_by=None),
            )
        )
        conversation_id = run(ensure_authoring_conversation(workspace_id, report.id))
        assert conversation_id is not None

        async def archive_and_check() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE conversations SET archived_at = now() WHERE id = :id"),
                    {"id": conversation_id},
                )
                await session.commit()

        run(archive_and_check())
        assert (
            run(ensure_authoring_conversation(workspace_id, report.id))
            == conversation_id
        )

        async def is_reopened() -> bool:
            async with metadata_session() as session:
                return (
                    await session.scalar(
                        text(
                            "SELECT archived_at IS NULL FROM conversations "
                            "WHERE id = :id"
                        ),
                        {"id": conversation_id},
                    )
                    is True
                )

        assert run(is_reopened())
    finally:
        run(_cleanup(workspace_id))


def test_archived_report_has_no_active_conversation_canvas() -> None:
    from backend.kept_answers.keep import dashboard_for_conversation
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        ensure_authoring_conversation,
        set_dashboard_archived,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run(_full_seed(workspace_id, connection_id, dataset_id))
    try:
        report = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Revenue", created_by=None),
            )
        )
        conversation_id = run(ensure_authoring_conversation(workspace_id, report.id))
        assert conversation_id is not None
        assert (
            run(dashboard_for_conversation(workspace_id, conversation_id)) is not None
        )
        run(set_dashboard_archived(workspace_id, report.id, archived=True))
        assert run(dashboard_for_conversation(workspace_id, conversation_id)) is None
    finally:
        run(_cleanup(workspace_id))


def test_archived_report_is_hidden_from_active_list_and_can_be_reopened() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        list_dashboards_for_dataset,
        set_dashboard_archived,
        soft_delete_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run(_full_seed(workspace_id, connection_id, dataset_id))
    try:
        report = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Revenue", created_by=None),
            )
        )
        archived = run(set_dashboard_archived(workspace_id, report.id, archived=True))
        assert archived is not None and archived.archived_at is not None
        assert run(list_dashboards_for_dataset(workspace_id, dataset_id)) == []
        assert [
            item.id
            for item in run(
                list_dashboards_for_dataset(
                    workspace_id, dataset_id, include_archived=True
                )
            )
        ] == [report.id]

        reopened = run(set_dashboard_archived(workspace_id, report.id, archived=False))
        assert reopened is not None and reopened.archived_at is None
        assert [
            item.id
            for item in run(list_dashboards_for_dataset(workspace_id, dataset_id))
        ] == [report.id]

        run(soft_delete_dashboard(workspace_id, report.id))
        assert run(list_dashboards_for_dataset(workspace_id, dataset_id)) == []
        assert [
            item.id
            for item in run(
                list_dashboards_for_dataset(
                    workspace_id, dataset_id, include_deleted=True
                )
            )
        ] == [report.id]
    finally:
        run(_cleanup(workspace_id))


def test_create_and_get_dashboard() -> None:
    from backend.models.schema import DashboardVisibility
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        get_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        draft = DashboardDraft(
            dataset_id=dataset_id,
            title="Q1 Overview",
            created_by=None,
        )
        stored = run(create_dashboard(workspace_id, draft))

        assert stored.workspace_id == workspace_id
        assert stored.dataset_id == dataset_id
        assert stored.title == "Q1 Overview"
        assert stored.visibility is DashboardVisibility.DATASET
        assert stored.layout == []
        assert stored.version == 1
        assert stored.soft_deleted_at is None
        assert stored.created_at is not None

        fetched = run(get_dashboard(workspace_id, stored.id))
        assert fetched is not None
        assert fetched.id == stored.id
        assert fetched.title == "Q1 Overview"
        assert fetched.visibility is DashboardVisibility.DATASET
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #2: cross-workspace read returns None
# ---------------------------------------------------------------------------


def test_get_dashboard_cross_workspace_returns_none() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        get_dashboard,
    )

    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        draft = DashboardDraft(
            dataset_id=dataset_id,
            title="Cross check",
            created_by=None,
        )
        stored = run(create_dashboard(workspace_id, draft))

        result = run(get_dashboard(other_workspace_id, stored.id))
        assert result is None
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #3: list excludes soft-deleted
# ---------------------------------------------------------------------------


def test_list_dashboards_excludes_soft_deleted() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        list_dashboards_for_dataset,
        soft_delete_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        d_a = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="A", created_by=None),
            )
        )
        run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="B", created_by=None),
            )
        )

        run(soft_delete_dashboard(workspace_id, d_a.id))

        items = run(list_dashboards_for_dataset(workspace_id, dataset_id))
        titles = [d.title for d in items]
        assert "B" in titles
        assert "A" not in titles
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #4: update_dashboard bumps version
# ---------------------------------------------------------------------------


def test_update_dashboard_bumps_version() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        update_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Old", created_by=None),
            )
        )
        assert stored.version == 1

        result = run(
            update_dashboard(
                workspace_id,
                stored.id,
                title="New",
                expected_version=1,
            )
        )
        assert result != "version_conflict"
        assert result is not None
        assert result.title == "New"
        assert result.version == 2
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #5: stale expected_version returns "version_conflict"
# ---------------------------------------------------------------------------


def test_update_dashboard_stale_version_returns_conflict() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        update_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Dashboard",
                    created_by=None,
                ),
            )
        )

        result = run(
            update_dashboard(
                workspace_id,
                stored.id,
                title="New",
                expected_version=99,
            )
        )
        assert result == "version_conflict"
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #6: soft-delete + restore in-window
# ---------------------------------------------------------------------------


def test_soft_delete_and_restore_within_window() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        get_dashboard,
        restore_dashboard,
        soft_delete_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Restore me",
                    created_by=None,
                ),
            )
        )

        deleted = run(soft_delete_dashboard(workspace_id, stored.id))
        assert deleted is True

        invisible = run(get_dashboard(workspace_id, stored.id))
        assert invisible is None

        result = run(restore_dashboard(workspace_id, stored.id))
        assert result == "restored"

        visible = run(get_dashboard(workspace_id, stored.id))
        assert visible is not None
        assert visible.id == stored.id
    finally:
        run(_cleanup(workspace_id))


# ---------------------------------------------------------------------------
# Test #7: restore after 30 days returns "expired"
# ---------------------------------------------------------------------------


def test_restore_after_30_days_returns_expired() -> None:
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        restore_dashboard,
        soft_delete_dashboard,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Expired",
                    created_by=None,
                ),
            )
        )

        expired_at = datetime.now(UTC) - timedelta(days=31)
        run(soft_delete_dashboard(workspace_id, stored.id, deleted_at=expired_at))

        result = run(restore_dashboard(workspace_id, stored.id))
        assert result == "expired"
    finally:
        run(_cleanup(workspace_id))


def test_authoring_conversation_id_defaults_none_and_round_trips() -> None:
    from backend.storage.conversations import create_conversation
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        get_dashboard,
        set_authoring_conversation,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Authoring",
                    created_by=None,
                ),
            )
        )
        assert stored.authoring_conversation_id is None

        conversation = run(create_conversation(workspace_id, dataset_id))
        run(
            set_authoring_conversation(
                workspace_id,
                stored.id,
                conversation.id,
            )
        )

        fetched = run(get_dashboard(workspace_id, stored.id))
        assert fetched is not None
        assert fetched.authoring_conversation_id == conversation.id
    finally:
        run(_cleanup(workspace_id))


def test_set_visibility_updates_dashboard_and_bumps_version() -> None:
    from backend.models.schema import DashboardVisibility
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        set_visibility,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run(_full_seed(workspace_id, connection_id, dataset_id))

    try:
        stored = run(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Visibility",
                    created_by=None,
                ),
            )
        )

        updated = run(
            set_visibility(
                workspace_id,
                stored.id,
                DashboardVisibility.WORKSPACE,
            )
        )

        assert updated is not None
        assert updated.visibility is DashboardVisibility.WORKSPACE
        assert updated.version == stored.version + 1
    finally:
        run(_cleanup(workspace_id))
