from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

import backend.storage.audit_log as audit_log_module
from backend.shared.db import get_engine, metadata_session
from backend.storage.audit_log import list_for_workspace, record


def run_audit_log_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed_workspace_and_user(
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Audit', 'audit', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Audit User', 'x')"
            ),
            {"id": actor_user_id, "email": f"{actor_user_id}@example.com"},
        )
        await session.commit()


async def _cleanup_workspace_and_user(
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :actor_user_id"),
            {"actor_user_id": actor_user_id},
        )
        await session.commit()


async def _insert_entry(
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    *,
    event_type: str,
    target_type: str,
    target_id: str,
    created_at: datetime,
    payload: dict[str, object] | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO audit_log_entries "
                "(id, workspace_id, actor_user_id, event_type, target_type, "
                "target_id, payload, created_at) "
                "VALUES (:id, :workspace_id, :actor_user_id, :event_type, "
                ":target_type, :target_id, CAST(:payload AS jsonb), :created_at)"
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "actor_user_id": actor_user_id,
                "event_type": event_type,
                "target_type": target_type,
                "target_id": target_id,
                "payload": json.dumps(payload or {}),
                "created_at": created_at,
            },
        )
        await session.commit()


def test_record_and_list_for_workspace() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        actor_user_id = uuid.uuid4()

        await _seed_workspace_and_user(workspace_id, actor_user_id)
        try:
            created = await record(
                workspace_id=workspace_id,
                actor_user_id=actor_user_id,
                event_type="dashboard.updated",
                target_type="dashboard",
                target_id="dash_123",
                payload={"tile_count": 4},
            )

            entries = await list_for_workspace(workspace_id)

            assert len(entries) == 1
            assert entries[0].id == created.id
            assert entries[0].workspace_id == workspace_id
            assert entries[0].actor_user_id == actor_user_id
            assert entries[0].event_type == "dashboard.updated"
            assert entries[0].target_type == "dashboard"
            assert entries[0].target_id == "dash_123"
            assert entries[0].payload == {"tile_count": 4}
        finally:
            await _cleanup_workspace_and_user(workspace_id, actor_user_id)

    run_audit_log_test(scenario)


def test_audit_log_module_exposes_no_update_or_delete_api() -> None:
    exported_names = dir(audit_log_module)

    assert not any(name.startswith("update_") for name in exported_names)
    assert not any(name.startswith("delete_") for name in exported_names)


def test_list_for_workspace_applies_retention_and_cursor_ordering() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        actor_user_id = uuid.uuid4()

        await _seed_workspace_and_user(workspace_id, actor_user_id)
        try:
            now = datetime(2026, 6, 2, 12, 0, tzinfo=UTC)
            first_created_at = now - timedelta(days=2)
            second_created_at = now - timedelta(days=10)
            expired_created_at = now - timedelta(days=366)

            await _insert_entry(
                workspace_id,
                actor_user_id,
                event_type="connection.updated",
                target_type="connection",
                target_id="conn-1",
                created_at=first_created_at,
                payload={"name": "Primary"},
            )
            await _insert_entry(
                workspace_id,
                actor_user_id,
                event_type="connection.deleted",
                target_type="connection",
                target_id="conn-2",
                created_at=second_created_at,
                payload={"name": "Warehouse"},
            )
            await _insert_entry(
                workspace_id,
                actor_user_id,
                event_type="connection.created",
                target_type="connection",
                target_id="conn-expired",
                created_at=expired_created_at,
                payload={"name": "Legacy"},
            )

            first_page = await list_for_workspace(
                workspace_id,
                limit=1,
                now=now,
            )

            assert [entry.target_id for entry in first_page] == ["conn-1"]

            second_page = await list_for_workspace(
                workspace_id,
                limit=5,
                before_id=first_page[0].id,
                now=now,
            )

            assert [entry.target_id for entry in second_page] == ["conn-2"]
        finally:
            await _cleanup_workspace_and_user(workspace_id, actor_user_id)

    run_audit_log_test(scenario)


def test_company_audit_includes_existing_report_governance_only() -> None:
    from backend.models.schema import dashboard_audit_table
    from backend.storage.dashboards import DashboardDraft, create_dashboard
    from backend.storage.tests.test_dashboard_audit import (
        _cleanup,
        _cleanup_with_user,
        _create_workspace_and_dataset,
        _seed_user,
    )

    async def scenario() -> None:
        ws, dataset = await _create_workspace_and_dataset()
        other, other_dataset = await _create_workspace_and_dataset()
        actor = uuid.uuid4()
        await _seed_user(actor)
        now = datetime(2026, 12, 1, tzinfo=UTC)
        report_time = now - timedelta(hours=2)
        try:
            report = await create_dashboard(
                ws, DashboardDraft(dataset, "Weekly", actor)
            )
            foreign = await create_dashboard(
                other, DashboardDraft(other_dataset, "Private", None)
            )
            await _insert_entry(
                ws,
                actor,
                event_type="dataset.access_granted",
                target_type="dataset",
                target_id=str(dataset),
                created_at=report_time,
                payload={"can_view": True},
            )
            viewer = str(uuid.uuid4())
            link = str(uuid.uuid4())
            allowed: dict[str, dict[str, object]] = {
                "dashboard.share_link_created": {
                    "link_id": link,
                    "has_saved_view": True,
                },
                "dashboard.share_link_revoked": {"link_id": link},
                "dashboard.viewer_granted": {"user_id": viewer},
                "dashboard.viewer_revoked": {"user_id": viewer},
                "dashboard.visibility_changed": {
                    "from_visibility": "private",
                    "to_visibility": "dataset",
                },
                "dashboard.published": {"report_version": 1},
                "dashboard.published_refreshed": {
                    "status": "failed",
                    "report_version": 1,
                },
                "dashboard.version_restored": {"report_version": 1},
                "dashboard.publication_revoked": {},
                "dashboard.exported": {
                    "format": "csv",
                    "source": "published",
                    "report_version": 1,
                },
            }
            details = {
                "sql": "private",
                "error": "private",
                "controls": {"filters": ["private"]},
                "share_token": "private",
                "saved_view": "private",
                "title": "private",
            }
            foreign_id = uuid.uuid4()
            rows = [
                dict(
                    id=uuid.uuid4(),
                    workspace_id=ws,
                    dashboard_id=report.id,
                    created_by=actor,
                    event=event,
                    payload=payload | details,
                    created_at=report_time,
                )
                for event, payload in allowed.items()
            ]
            rows += [
                dict(
                    rows[0],
                    id=foreign_id,
                    workspace_id=other,
                    dashboard_id=foreign.id,
                    created_by=None,
                ),
                dict(rows[0], id=uuid.uuid4(), created_at=now - timedelta(days=366)),
                dict(rows[0], id=uuid.uuid4(), event="tile_regenerated"),
            ]
            async with metadata_session() as db, db.begin():
                await db.execute(dashboard_audit_table.insert(), rows)
            listing = await list_for_workspace(ws, now=now, limit=None)
            assert len(listing) == len(allowed) + 1
            assert [item.id for item in listing] == sorted(
                (item.id for item in listing), reverse=True
            )
            observed: list[uuid.UUID] = []
            for expected in listing:
                page = await list_for_workspace(
                    ws, now=now, before_id=observed[-1] if observed else None, limit=1
                )
                assert page[0].id == expected.id
                observed.append(expected.id)
                assert expected.workspace_id == ws and expected.actor_user_id == actor
                if expected.event_type in allowed:
                    assert (
                        expected.target_type == "report"
                        and expected.target_id == str(report.id)
                    )
                    assert expected.payload == allowed[expected.event_type]
                else:
                    assert expected.payload == {"can_view": True}
            assert await list_for_workspace(ws, now=now, before_id=observed[-1]) == []
            assert await list_for_workspace(ws, now=now, before_id=foreign_id) == []
        finally:
            await _cleanup(other)
            await _cleanup_with_user(ws, actor)

    run_audit_log_test(scenario)
