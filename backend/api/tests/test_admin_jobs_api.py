from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
import sqlalchemy as sa
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.app import create_app
from backend.api.routes import admin
from backend.models.schema import AuditLogEntry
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


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


async def _seed_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Admin Jobs', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"workspace-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Admin Jobs User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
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


async def _seed_dashboard_subject(
    workspace_id: uuid.UUID,
    *,
    title: str,
    soft_deleted_at: datetime | None = None,
    dataset_soft_deleted_at: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Create the minimum real entity chain needed by a dashboard job subject."""
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    dashboard_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :workspace_id, 'Warehouse', 'db', 5432, 'etchbi',"
                " 'reader', :ciphertext, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ciphertext",
                "nonce": b"nonce",
            },
        )
        await session.execute(
            text(
                "INSERT INTO datasets "
                "(id, workspace_id, connection_id, schema_name, table_name, kind,"
                " soft_deleted_at)"
                " VALUES (:id, :workspace_id, :connection_id, 'public',"
                " :table_name, 'table', :soft_deleted_at)"
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": f"orders_{dataset_id.hex[:8]}",
                "soft_deleted_at": dataset_soft_deleted_at,
            },
        )
        await session.execute(
            text(
                "INSERT INTO dashboards "
                "(id, workspace_id, dataset_id, title, soft_deleted_at)"
                " VALUES (:id, :workspace_id, :dataset_id, :title, :soft_deleted_at)"
            ),
            {
                "id": dashboard_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "title": title,
                "soft_deleted_at": soft_deleted_at,
            },
        )
        await session.commit()
    return dataset_id, dashboard_id


async def _insert_job(
    *,
    job_id: uuid.UUID,
    kind: str,
    workspace_id: uuid.UUID,
    state: str,
    attempts: int,
    max_attempts: int = 3,
    created_at: datetime,
    claimed_at: datetime | None = None,
    updated_at: datetime | None = None,
    last_error: str | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO jobs (
                    id,
                    kind,
                    payload,
                    state,
                    attempts,
                    max_attempts,
                    run_after,
                    claimed_at,
                    claimed_by,
                    last_error,
                    created_at,
                    updated_at
                ) VALUES (
                    :id,
                    :kind,
                    CAST(:payload AS jsonb),
                    :state,
                    :attempts,
                    :max_attempts,
                    :run_after,
                    :claimed_at,
                    :claimed_by,
                    :last_error,
                    :created_at,
                    :updated_at
                )
                """
            ),
            {
                "id": job_id,
                "kind": kind,
                "payload": json.dumps(
                    payload
                    if payload is not None
                    else {"workspace_id": str(workspace_id)}
                ),
                "state": state,
                "attempts": attempts,
                "max_attempts": max_attempts,
                "run_after": created_at,
                "claimed_at": claimed_at,
                "claimed_by": "worker-1" if claimed_at else None,
                "last_error": last_error,
                "created_at": created_at,
                "updated_at": updated_at or created_at,
            },
        )
        await session.commit()


async def _read_job(job_id: uuid.UUID) -> dict[str, object] | None:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                """
                SELECT
                    id,
                    state,
                    attempts,
                    manual_retries,
                    claimed_at,
                    claimed_by,
                    last_error,
                    error_code,
                    error_fingerprint
                FROM jobs
                WHERE id = :job_id
                """
            ),
            {"job_id": job_id},
        )
        result = row.mappings().one_or_none()
        return dict(result) if result is not None else None


async def _job_audit(workspace_id: uuid.UUID) -> dict[str, tuple[object, ...]]:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(AuditLogEntry).where(
                AuditLogEntry.__table__.c.workspace_id == workspace_id,
                AuditLogEntry.__table__.c.target_type == "job",
            )
        )
        return {
            row.target_id: (row.actor_user_id, row.event_type, row.payload)
            for row in result.scalars()
        }


async def _truncate_jobs() -> None:
    """Start from an empty queue.

    Scheduler sweeps carry no workspace_id and are visible to every admin, so
    leftovers from another workspace (or a seeded dev database) now surface in
    this workspace's list. Tests that assert on exact counts have to begin from
    a clean table rather than assuming isolation by workspace.
    """
    async with metadata_session() as session:
        await session.execute(text("TRUNCATE TABLE jobs RESTART IDENTITY"))
        await session.commit()


async def _cleanup(workspace_ids: list[uuid.UUID], user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
        await session.execute(text("TRUNCATE TABLE jobs RESTART IDENTITY"))
        await session.execute(
            text(
                "DELETE FROM workspace_members WHERE workspace_id = ANY(:workspace_ids)"
            ),
            {"workspace_ids": workspace_ids},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = ANY(:workspace_ids)"),
            {"workspace_ids": workspace_ids},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = ANY(:user_ids)"),
            {"user_ids": user_ids},
        )
        await session.commit()


def test_list_jobs_returns_last_200_jobs_for_the_workspace_in_descending_order() -> (
    None
):
    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    base_time = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_truncate_jobs())
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_workspace_member(other_workspace_id, other_user_id, role="admin"))

    try:
        for index in range(205):
            run_db(
                _insert_job(
                    job_id=uuid.uuid4(),
                    kind="profile_dataset",
                    workspace_id=workspace_id,
                    state="pending",
                    attempts=index,
                    created_at=base_time + timedelta(minutes=index),
                )
            )

        failed_job_id = uuid.uuid4()
        run_db(
            _insert_job(
                job_id=failed_job_id,
                kind="pin_refresh",
                workspace_id=workspace_id,
                state="failed",
                attempts=2,
                created_at=base_time + timedelta(minutes=500),
                updated_at=base_time + timedelta(minutes=503),
                last_error="statement timeout while refreshing the pin cache",
            )
        )
        run_db(
            _insert_job(
                job_id=uuid.uuid4(),
                kind="schema_drift_detection",
                workspace_id=workspace_id,
                state="claimed",
                attempts=1,
                created_at=base_time + timedelta(minutes=501),
                claimed_at=base_time + timedelta(minutes=502),
                updated_at=base_time + timedelta(minutes=502),
            )
        )
        foreign_job_id = uuid.uuid4()
        run_db(
            _insert_job(
                job_id=foreign_job_id,
                kind="profile_dataset",
                workspace_id=other_workspace_id,
                state="done",
                attempts=1,
                created_at=base_time + timedelta(minutes=999),
                updated_at=base_time + timedelta(minutes=1000),
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert len(body) == 200
        assert body[0]["status"] == "in_progress"
        assert body[0]["job_type"] == "schema_drift_detection"
        assert body[0]["started_at"] == "2026-05-18T20:22:00Z"
        assert body[0]["completed_at"] is None

        failed = body[1]
        # The fingerprint is a hash of the normalised error, so assert on its
        # shape rather than pinning the digest into the test.
        fingerprint = failed.pop("error_fingerprint")
        assert isinstance(fingerprint, str) and len(fingerprint) == 16
        assert failed == {
            "id": str(failed_job_id),
            "job_type": "pin_refresh",
            "status": "failed",
            "created_at": "2026-05-18T20:20:00Z",
            "started_at": None,
            "completed_at": "2026-05-18T20:23:00Z",
            "run_after": "2026-05-18T20:20:00Z",
            "attempt": 2,
            "max_attempts": 3,
            "manual_retries": 0,
            "error": "statement timeout while refreshing the pin cache",
            # No dotted exception-class prefix on this message, so there is no
            # code to extract — but it still fingerprints and can form an
            # incident with other jobs that failed the same way.
            "error_code": None,
            "subject": None,
            "is_sweep": False,
        }
        assert body[-1]["created_at"] == "2026-05-18T12:07:00Z"
        assert all(job["id"] != str(foreign_job_id) for job in body)
    finally:
        run_db(_cleanup([workspace_id, other_workspace_id], [user_id, other_user_id]))


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_list_jobs_rejects_non_admin_members(role: str) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role=role))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: view_operations",
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_job_mutations_still_require_workspace_management() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    job_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))

    try:
        client = TestClient(create_app())
        responses = [
            client.post(
                f"/api/workspaces/{workspace_id}/admin/jobs/{job_id}/retry",
                headers=_auth(user_id, workspace_id),
            ),
            client.post(
                f"/api/workspaces/{workspace_id}/admin/jobs/retry",
                headers=_auth(user_id, workspace_id),
                json={"job_ids": [str(job_id)]},
            ),
            client.post(
                f"/api/workspaces/{workspace_id}/admin/jobs/{job_id}/cancel",
                headers=_auth(user_id, workspace_id),
            ),
        ]

        for response in responses:
            assert response.status_code == 403
            assert response.json() == {
                "code": "PermissionDenied",
                "detail": "Missing capability: manage_workspace",
            }
        assert not run_db(_job_audit(workspace_id))
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_retry_job_reenqueues_a_failed_job() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    job_id = uuid.uuid4()
    failed_at = datetime(2026, 5, 18, 16, 30, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=job_id,
            kind="pin_refresh",
            workspace_id=workspace_id,
            state="failed",
            attempts=3,
            created_at=failed_at - timedelta(minutes=2),
            updated_at=failed_at,
            last_error="worker crashed",
        )
    )

    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{job_id}/retry",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        # A manual retry resets the attempt budget instead of consuming it.
        # The old behaviour returned the job at attempt 4 of 3, so it died on
        # its first error and the button could not actually retry anything.
        assert response.json()["status"] == "pending"
        assert response.json()["attempt"] == 0
        assert response.json()["manual_retries"] == 1
        assert response.json()["error"] is None
        assert response.json()["error_code"] is None
        assert response.json()["error_fingerprint"] is None
        assert response.json()["started_at"] is None
        assert response.json()["completed_at"] is None

        persisted = run_db(_read_job(job_id))
        assert persisted is not None
        assert persisted["state"] == "pending"
        assert persisted["attempts"] == 0
        assert persisted["manual_retries"] == 1
        assert persisted["claimed_at"] is None
        assert persisted["claimed_by"] is None
        assert persisted["last_error"] is None
        assert run_db(_job_audit(workspace_id)) == {
            str(job_id): (
                user_id,
                "job.retry_requested",
                {"kind": "other", "bulk": False, "manual_retries": 1},
            )
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_retry_job_returns_404_for_unknown_jobs_and_409_for_non_failed_jobs() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    pending_job_id = uuid.uuid4()
    missing_job_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=pending_job_id,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=0,
            created_at=datetime(2026, 5, 18, 10, 0, tzinfo=UTC),
        )
    )

    try:
        client = TestClient(create_app())

        missing_response = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{missing_job_id}/retry",
            headers=_auth(user_id, workspace_id),
        )
        conflict_response = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{pending_job_id}/retry",
            headers=_auth(user_id, workspace_id),
        )

        assert missing_response.status_code == 404
        assert missing_response.json() == {"detail": "Job not found"}

        assert conflict_response.status_code == 409
        assert conflict_response.json() == {"detail": "Only failed jobs can be retried"}
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


WAREHOUSE_ERROR = (
    "asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed "
    "in the middle of operation\n  host=warehouse.internal port=5432"
)


async def _insert_heartbeat(worker_id: str, last_seen_at: datetime) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO worker_heartbeats"
                " (worker_id, last_seen_at, claimed_job_id, updated_at)"
                " VALUES (:worker_id, :last_seen_at, NULL, :last_seen_at)"
                " ON CONFLICT (worker_id) DO UPDATE"
                " SET last_seen_at = EXCLUDED.last_seen_at"
            ),
            {"worker_id": worker_id, "last_seen_at": last_seen_at},
        )
        await session.commit()


async def _clear_heartbeats() -> None:
    async with metadata_session() as session:
        await session.execute(text("DELETE FROM worker_heartbeats"))
        await session.commit()


def test_pending_with_attempts_reads_as_retrying_not_queued() -> None:
    """The single highest-value distinction on the page: a job that crashed
    and is backing off is not the same as one that has never run, even though
    the queue stores both as `pending`."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    never_ran = uuid.uuid4()
    backing_off = uuid.uuid4()
    base = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=never_ran,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=0,
            created_at=base,
        )
    )
    run_db(
        _insert_job(
            job_id=backing_off,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=2,
            created_at=base + timedelta(minutes=1),
            last_error=WAREHOUSE_ERROR,
        )
    )

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        by_id = {row["id"]: row for row in response.json()}
        assert by_id[str(never_ran)]["status"] == "pending"
        assert by_id[str(backing_off)]["status"] == "retrying"
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_list_jobs_resolves_subjects_and_degrades_for_deleted_targets() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    deleted_pin_job = uuid.uuid4()
    base = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=deleted_pin_job,
            kind="refresh_pin",
            workspace_id=workspace_id,
            state="failed",
            attempts=3,
            created_at=base,
            last_error=WAREHOUSE_ERROR,
            payload={
                "workspace_id": str(workspace_id),
                "pin_id": str(uuid.uuid4()),
            },
        )
    )

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        row = next(r for r in response.json() if r["id"] == str(deleted_pin_job))
        # The pin is gone, so the row survives with a degraded label and no id
        # to link to, rather than vanishing or rendering a dead link.
        assert row["subject"] == {
            "type": "pin",
            "id": None,
            "label": "Deleted pin",
            # No parent to link to either — the UI must not offer a dead
            # Dataset-scoped destination for a target that is gone.
            "dataset_id": None,
        }
        assert row["error_code"] == "ConnectionDoesNotExistError"
        assert row["error_fingerprint"] is not None
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


@pytest.mark.parametrize(
    "kind", ["schedule_pin_refreshes", "schedule_report_refreshes"]
)
def test_list_jobs_includes_workspaceless_scheduler_sweeps(kind: str) -> None:
    """Sweep payloads carry no workspace_id, so the strict scope clause hid the
    queue's own bookkeeping from the page whose job is to show queue health."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    sweep_id = uuid.uuid4()
    base = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=sweep_id,
            kind=kind,
            workspace_id=workspace_id,
            state="done",
            attempts=1,
            created_at=base,
            payload={"day": "2026-05-18"},
        )
    )

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        sweep = next(r for r in response.json() if r["id"] == str(sweep_id))
        assert sweep["is_sweep"] is True
        assert sweep["subject"] is None
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_bulk_retry_by_fingerprint_retries_the_whole_incident() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    first = uuid.uuid4()
    second = uuid.uuid4()
    already_done = uuid.uuid4()
    base = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    for index, job_id in enumerate((first, second, already_done)):
        run_db(
            _insert_job(
                job_id=job_id,
                kind="refresh_pin",
                workspace_id=workspace_id,
                state="done" if job_id == already_done else "failed",
                attempts=3,
                created_at=base + timedelta(minutes=index),
                last_error=WAREHOUSE_ERROR,
            )
        )

    try:
        client = TestClient(create_app())
        listed = client.get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        ).json()
        fingerprint = next(
            row["error_fingerprint"] for row in listed if row["id"] == str(first)
        )

        response = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/retry",
            headers=_auth(user_id, workspace_id),
            json={"error_fingerprint": fingerprint},
        )

        assert response.status_code == 200
        body = response.json()
        assert {row["id"] for row in body["retried"]} == {str(first), str(second)}
        assert all(row["attempt"] == 0 for row in body["retried"])
        # The completed job shares the fingerprint but isn't retryable, so it
        # comes back explained rather than failing the whole call.
        assert [skip["job_id"] for skip in body["skipped"]] == [str(already_done)]
        assert run_db(_job_audit(workspace_id)) == {
            str(job_id): (
                user_id,
                "job.retry_requested",
                {"kind": "refresh_pin", "bulk": True, "manual_retries": 1},
            )
            for job_id in (first, second)
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_bulk_retry_requires_exactly_one_selector() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        both = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/retry",
            headers=_auth(user_id, workspace_id),
            json={"job_ids": [str(uuid.uuid4())], "error_fingerprint": "abc"},
        )
        neither = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/retry",
            headers=_auth(user_id, workspace_id),
            json={},
        )

        assert both.status_code == 422
        assert neither.status_code == 422
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_cancel_job_stops_queued_work_and_refuses_running_work() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    queued = uuid.uuid4()
    claimed = uuid.uuid4()
    base = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=queued,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=0,
            created_at=base,
        )
    )
    run_db(
        _insert_job(
            job_id=claimed,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="claimed",
            attempts=1,
            created_at=base,
            claimed_at=base,
        )
    )

    try:
        client = TestClient(create_app())
        cancelled = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{queued}/cancel",
            headers=_auth(user_id, workspace_id),
        )
        refused = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{claimed}/cancel",
            headers=_auth(user_id, workspace_id),
        )

        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        # A claimed job is already executing inside a worker this endpoint
        # cannot interrupt; pretending otherwise would be worse than refusing.
        assert refused.status_code == 409
        assert run_db(_job_audit(workspace_id)) == {
            str(queued): (
                user_id,
                "job.cancelled",
                {"kind": "profile_dataset", "bulk": False, "manual_retries": 0},
            )
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_a_cancelled_job_can_be_retried_back_into_the_queue() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    job_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _insert_job(
            job_id=job_id,
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=0,
            created_at=datetime(2026, 5, 18, 12, 0, tzinfo=UTC),
        )
    )

    try:
        client = TestClient(create_app())
        client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{job_id}/cancel",
            headers=_auth(user_id, workspace_id),
        )
        retried = client.post(
            f"/api/workspaces/{workspace_id}/admin/jobs/{job_id}/retry",
            headers=_auth(user_id, workspace_id),
        )

        assert retried.status_code == 200
        assert retried.json()["status"] == "pending"
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_queue_snapshot_reports_depth_and_worker_liveness() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    base = datetime.now(UTC) - timedelta(minutes=5)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_clear_heartbeats())
    run_db(
        _insert_job(
            job_id=uuid.uuid4(),
            kind="profile_dataset",
            workspace_id=workspace_id,
            state="pending",
            attempts=0,
            created_at=base,
        )
    )
    run_db(_insert_heartbeat("worker-live", datetime.now(UTC)))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/queue",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["depth"] >= 1
        assert body["worker_online"] is True
        assert body["oldest_pending_age_s"] is not None

        run_db(_clear_heartbeats())
        run_db(
            _insert_heartbeat("worker-stale", datetime.now(UTC) - timedelta(minutes=11))
        )
        stale = client.get(
            f"/api/workspaces/{workspace_id}/admin/queue",
            headers=_auth(user_id, workspace_id),
        ).json()

        # "No jobs are running" and "nothing is running jobs" look identical in
        # a table and mean opposite things — this is the flag that separates them.
        assert stale["worker_online"] is False
    finally:
        run_db(_clear_heartbeats())
        run_db(_cleanup([workspace_id], [user_id]))


def test_queue_snapshot_rejects_non_admin_members() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/queue",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: view_operations",
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_job_subject_carries_the_parent_dataset_for_navigable_targets() -> None:
    """UX-007 Slice B — Pins and Dashboards are only reachable through their
    Dataset, so the subject has to name it. Round 13 removed the Jobs "Open"
    links precisely because this was missing and the hrefs could not form a
    canonical Dataset-scoped route.

    Exercised at the resolver seam rather than through the API so it does not
    need a real connection → dataset → pin chain; the batched lookup that
    populates these records is covered by the API tests above.
    """
    from backend.api.routes.admin import _job_subject, _SubjectInfo

    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()
    dashboard_id = uuid.uuid4()

    pin_row = {"kind": "refresh_pin", "payload": {"pin_id": str(pin_id)}}
    pin_subject = _job_subject(
        cast(Any, pin_row),
        {("pin", pin_id): _SubjectInfo("Revenue by site", dataset_id)},
    )
    assert pin_subject is not None
    assert pin_subject.dataset_id == dataset_id
    assert pin_subject.id == pin_id

    dashboard_row = {
        "kind": "build_dashboard_tile",
        "payload": {"dashboard_id": str(dashboard_id), "planned_tile_index": 2},
    }
    dashboard_subject = _job_subject(
        cast(Any, dashboard_row),
        {("dashboard", dashboard_id): _SubjectInfo("Daily conversion", dataset_id)},
    )
    assert dashboard_subject is not None
    assert dashboard_subject.dataset_id == dataset_id
    # The tile suffix still decorates the label.
    assert dashboard_subject.label == "Daily conversion · tile 2"


@pytest.mark.parametrize("kind", ["build_dashboard_tile", "refresh_published_report"])
def test_job_subject_lookup_is_workspace_scoped_and_excludes_soft_deleted_targets(
    kind: str,
) -> None:
    """A subject link must never disclose another Workspace or point at a
    dashboard that normal dashboard routes deliberately treat as missing.
    """
    workspace_id = uuid.uuid4()
    foreign_workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    foreign_user_id = uuid.uuid4()
    created_at = datetime(2026, 8, 11, 18, 0, tzinfo=UTC)

    run_db(_truncate_jobs())
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(
        _seed_workspace_member(
            foreign_workspace_id,
            foreign_user_id,
            role="admin",
        )
    )
    active_dataset_id, active_dashboard_id = run_db(
        _seed_dashboard_subject(workspace_id, title="Visible dashboard")
    )
    _, deleted_dashboard_id = run_db(
        _seed_dashboard_subject(
            workspace_id,
            title="Deleted dashboard title must not leak",
            soft_deleted_at=created_at,
        )
    )
    _, deleted_parent_dashboard_id = run_db(
        _seed_dashboard_subject(
            workspace_id,
            title="Orphaned dashboard title must not leak",
            dataset_soft_deleted_at=created_at,
        )
    )
    _, foreign_dashboard_id = run_db(
        _seed_dashboard_subject(
            foreign_workspace_id,
            title="Foreign dashboard title must not leak",
        )
    )

    jobs = {
        "active": (uuid.uuid4(), active_dashboard_id),
        "deleted": (uuid.uuid4(), deleted_dashboard_id),
        "deleted_parent": (uuid.uuid4(), deleted_parent_dashboard_id),
        "foreign": (uuid.uuid4(), foreign_dashboard_id),
    }
    try:
        for offset, (job_id, dashboard_id) in enumerate(jobs.values()):
            run_db(
                _insert_job(
                    job_id=job_id,
                    kind=kind,
                    workspace_id=workspace_id,
                    state="done",
                    attempts=1,
                    created_at=created_at + timedelta(minutes=offset),
                    payload={
                        "workspace_id": str(workspace_id),
                        "dashboard_id": str(dashboard_id),
                    },
                )
            )

        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/admin/jobs",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        records = {record["id"]: record for record in response.json()}
        active = records[str(jobs["active"][0])]["subject"]
        assert active == {
            "type": "dashboard",
            "id": str(active_dashboard_id),
            "label": "Visible dashboard",
            "dataset_id": str(active_dataset_id),
        }
        for key in ("deleted", "deleted_parent", "foreign"):
            assert records[str(jobs[key][0])]["subject"] == {
                "type": "dashboard",
                "id": None,
                "label": "Deleted dashboard",
                "dataset_id": None,
            }
    finally:
        run_db(
            _cleanup(
                [workspace_id, foreign_workspace_id],
                [user_id, foreign_user_id],
            )
        )


def test_simultaneous_bulk_retry_keeps_one_request_and_skips_foreign_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, user, foreign, other = (uuid.uuid4() for _ in range(4))
    local_job, foreign_job = uuid.uuid4(), uuid.uuid4()
    run_db(_seed_workspace_member(workspace, user, role="admin"))
    run_db(_seed_workspace_member(foreign, other, role="admin"))

    async def race() -> None:
        for ws, job_id in [(workspace, local_job), (foreign, foreign_job)]:
            await _insert_job(
                job_id=job_id,
                kind="refresh_published_report",
                workspace_id=ws,
                state="failed",
                attempts=1,
                created_at=datetime.now(UTC),
                payload={"workspace_id": str(ws), "private_field": "must stay private"},
                last_error="private driver details",
            )
        both_read = asyncio.Barrier(2)
        execute = AsyncSession.execute

        async def overlap(
            session: AsyncSession, statement: Any, *args: Any, **kwargs: Any
        ) -> Any:
            result = await execute(session, statement, *args, **kwargs)
            if isinstance(statement, sa.Select) and statement.get_final_froms() == [
                admin.jobs_table
            ]:
                await asyncio.wait_for(both_read.wait(), timeout=5)
            return result

        http = Request({"type": "http", "state": {"user_id": user}})
        request = admin.BulkRetryRequest(job_ids=[local_job, foreign_job])
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "execute", overlap)
            results = await asyncio.gather(
                *(admin.retry_jobs(workspace, request, http) for _ in range(2))
            )
        assert [row.id for result in results for row in result.retried] == [local_job]
        assert sorted(len(result.skipped) for result in results) == [1, 2]
        for result in results:
            assert foreign_job in {row.job_id for row in result.skipped}
        local = await _read_job(local_job)
        other_job = await _read_job(foreign_job)
        assert local and local["manual_retries"] == 1
        assert other_job and other_job["state"] == "failed"
        assert await _job_audit(workspace) == {
            str(local_job): (
                user,
                "job.retry_requested",
                {"kind": "refresh_published_report", "bulk": True, "manual_retries": 1},
            )
        }
        assert not await _job_audit(foreign)

    try:
        run_db(race())
    finally:
        run_db(_cleanup([workspace, foreign], [user, other]))


def test_retry_rolls_back_when_operator_event_cannot_commit() -> None:
    workspace, user, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed_workspace_member(workspace, user, role="admin"))
    run_db(
        _insert_job(
            job_id=job_id,
            workspace_id=workspace,
            kind="refresh_pin",
            state="failed",
            attempts=1,
            created_at=datetime.now(UTC),
        )
    )

    def unavailable(*args: object) -> None:
        raise RuntimeError("audit unavailable")

    sa.event.listen(AuditLogEntry, "before_insert", unavailable)
    try:
        response = TestClient(create_app(), raise_server_exceptions=False).post(
            f"/api/workspaces/{workspace}/admin/jobs/{job_id}/retry",
            headers=_auth(user, workspace),
        )
        assert response.status_code == 500
        row = run_db(_read_job(job_id))
        assert row and row["state"] == "failed" and row["manual_retries"] == 0
        assert not run_db(_job_audit(workspace))
    finally:
        sa.event.remove(AuditLogEntry, "before_insert", unavailable)
        run_db(_cleanup([workspace], [user]))
