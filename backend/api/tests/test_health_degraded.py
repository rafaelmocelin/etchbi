from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.health import AuthoringPoolStatus
from backend.api.routes import dashboards
from backend.query.pool import CustomerPool
from backend.shared.db import get_engine, metadata_session


def run_db[T](awaitable: Awaitable[T]) -> T:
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
                " VALUES (:id, 'Health', 'health', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _insert_llm_call(
    workspace_id: uuid.UUID,
    *,
    started_at: datetime,
    error_code: str | None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO llm_calls (
                    id,
                    workspace_id,
                    purpose,
                    model_id,
                    pricing_version,
                    system_prompt_hash,
                    cost_category,
                    started_at,
                    completed_at,
                    error_code
                ) VALUES (
                    :id,
                    :workspace_id,
                    'health_probe',
                    'anthropic.claude-sonnet-4-6',
                    'test',
                    'hash',
                    'chat',
                    :started_at,
                    :completed_at,
                    :error_code
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "started_at": started_at,
                "completed_at": started_at,
                "error_code": error_code,
            },
        )
        await session.commit()


async def _insert_query_execution(
    workspace_id: uuid.UUID,
    *,
    started_at: datetime,
    error_code: str | None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO query_executions (
                    id,
                    workspace_id,
                    sql_text,
                    sql_purpose,
                    started_at,
                    completed_at,
                    error_code
                ) VALUES (
                    :id,
                    :workspace_id,
                    'SELECT 1',
                    'health_probe',
                    :started_at,
                    :completed_at,
                    :error_code
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "started_at": started_at,
                "completed_at": started_at,
                "error_code": error_code,
            },
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM llm_calls WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM query_executions WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


_EMPTY_AUTHORING_POOL = {
    "degraded": False,
    "availability": "unknown",
    "reason": None,
    "pools": [],
}


@pytest.fixture(autouse=True)
def _isolate_authoring_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    # Other API tests can leave idle connections in the process-wide pool.
    pool = CustomerPool()
    monkeypatch.setattr(dashboards, "build_customer_pool", lambda: pool)


def test_health_degraded_defaults_to_healthy_when_window_is_empty(monkeypatch) -> None:
    from backend.api import health as health_module

    async def load_recent_failure_stats() -> tuple[int, int]:
        return (0, 0)

    monkeypatch.setattr(
        health_module,
        "_load_recent_failure_stats",
        load_recent_failure_stats,
    )

    client = TestClient(create_app())
    response = client.get("/health/degraded")

    assert response.status_code == 200
    assert response.json() == {
        "degraded": False,
        "reason": None,
        "failure_rate": {
            "degraded": False,
            "reason": None,
            "attempt_count": 0,
            "failure_count": 0,
        },
        "authoring_pool": _EMPTY_AUTHORING_POOL,
    }


def test_health_degraded_requires_more_than_five_attempts(monkeypatch) -> None:
    from backend.api import health as health_module

    async def load_recent_failure_stats() -> tuple[int, int]:
        return (5, 3)

    monkeypatch.setattr(
        health_module,
        "_load_recent_failure_stats",
        load_recent_failure_stats,
    )

    client = TestClient(create_app())
    response = client.get("/health/degraded")

    assert response.status_code == 200
    assert response.json() == {
        "degraded": False,
        "reason": None,
        "failure_rate": {
            "degraded": False,
            "reason": None,
            "attempt_count": 5,
            "failure_count": 3,
        },
        "authoring_pool": _EMPTY_AUTHORING_POOL,
    }


def test_health_degraded_flips_once_recent_failure_rate_exceeds_threshold(
    monkeypatch,
) -> None:
    from backend.api import health as health_module

    async def load_recent_failure_stats() -> tuple[int, int]:
        return (6, 2)

    monkeypatch.setattr(
        health_module,
        "_load_recent_failure_stats",
        load_recent_failure_stats,
    )

    client = TestClient(create_app())
    response = client.get("/health/degraded")

    assert response.status_code == 200
    assert response.json() == {
        "degraded": True,
        "reason": "Failure rate is 33% across 6 recent attempts.",
        "failure_rate": {
            "degraded": True,
            "reason": "Failure rate is 33% across 6 recent attempts.",
            "attempt_count": 6,
            "failure_count": 2,
        },
        "authoring_pool": _EMPTY_AUTHORING_POOL,
    }


def test_health_degraded_reports_authoring_pool_exhaustion(monkeypatch) -> None:
    import uuid as uuid_mod

    from backend.api import health as health_module

    connection_id = uuid_mod.uuid4()

    async def load_recent_failure_stats() -> tuple[int, int]:
        return (0, 0)

    monkeypatch.setattr(
        health_module,
        "_load_recent_failure_stats",
        load_recent_failure_stats,
    )
    monkeypatch.setattr(
        health_module,
        "_load_authoring_pool_status",
        lambda: AuthoringPoolStatus(
            degraded=True,
            availability="exhausted",
            reason="Authoring pool capacity is exhausted for at least one connection.",
            # Pydantic coerces these dicts into AuthoringPoolConnectionStatus at
            # runtime; mypy can't see that through the model constructor.
            pools=[
                {  # type: ignore[list-item]
                    "manager": "dashboard_build",
                    "connection_id": connection_id,
                    "open_connections": 10,
                    "idle_connections": 0,
                    "in_use_connections": 10,
                    "min_connections": 2,
                    "max_connections": 10,
                    "availability": "exhausted",
                }
            ],
        ),
    )

    client = TestClient(create_app())
    response = client.get("/health/degraded")

    assert response.status_code == 200
    assert response.json() == {
        "degraded": False,
        "reason": None,
        "failure_rate": {
            "degraded": False,
            "reason": None,
            "attempt_count": 0,
            "failure_count": 0,
        },
        "authoring_pool": {
            "degraded": True,
            "availability": "exhausted",
            "reason": (
                "Authoring pool capacity is exhausted for at least one connection."
            ),
            "pools": [
                {
                    "manager": "dashboard_build",
                    "connection_id": str(connection_id),
                    "open_connections": 10,
                    "idle_connections": 0,
                    "in_use_connections": 10,
                    "min_connections": 2,
                    "max_connections": 10,
                    "availability": "exhausted",
                }
            ],
        },
    }
