"""MP-6a: model check rows are workspace-scoped and finish once."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from backend.reports.tests.test_build_report import run_db
from backend.shared.db import metadata_session
from backend.storage import model_checks

FINGERPRINT = "a" * 64


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Model checks', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"mc-{workspace_id.hex[:10]}"},
        )
        await session.commit()


async def _cleanup(*workspace_ids: uuid.UUID) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
            )
        await session.commit()


def test_create_then_get_returns_the_fingerprint_and_a_running_row() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            created = await model_checks.create(
                workspace_id,
                config_fingerprint=FINGERPRINT,
                model_id="openai/gpt-6.1-sol",
                created_by=None,
            )
            fetched = await model_checks.get(workspace_id, created.id)

            assert fetched is not None
            assert fetched.state == "running"
            assert fetched.config_fingerprint == FINGERPRINT
            assert fetched.model_id == "openai/gpt-6.1-sol"
            assert fetched.created_by is None
            assert fetched.started_at is not None
            assert fetched.finished_at is None
            assert fetched.result is None
            assert fetched.total_cost is None
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_finish_stores_the_state_result_cost_and_finish_time() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            created = await model_checks.create(
                workspace_id,
                config_fingerprint=FINGERPRINT,
                model_id="openai/gpt-6.1-sol",
                created_by=None,
            )
            assert await model_checks.finish(
                workspace_id,
                created.id,
                state="failed",
                result={"verdict": "failed at x: wrong numbers"},
                total_cost=Decimal("0.123456"),
            )
            fetched = await model_checks.get(workspace_id, created.id)

            assert fetched is not None
            assert fetched.state == "failed"
            assert fetched.result == {"verdict": "failed at x: wrong numbers"}
            assert fetched.total_cost == Decimal("0.123456")
            assert fetched.finished_at is not None
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_progress_is_only_written_while_the_row_is_running() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            created = await model_checks.create(
                workspace_id,
                config_fingerprint=FINGERPRINT,
                model_id="openai/gpt-6.1-sol",
                created_by=None,
            )
            assert await model_checks.update_progress(
                workspace_id, created.id, result={"cases": [1]}
            )
            assert await model_checks.finish(
                workspace_id,
                created.id,
                state="passed",
                result={"verdict": "passed"},
                total_cost=None,
            )
            # A finished row is never rewritten.
            assert not await model_checks.update_progress(
                workspace_id, created.id, result={"cases": [1, 2]}
            )
            assert not await model_checks.finish(
                workspace_id,
                created.id,
                state="error",
                result={"verdict": "error"},
                total_cost=None,
            )
            fetched = await model_checks.get(workspace_id, created.id)
            assert fetched is not None
            assert fetched.state == "passed"
            assert fetched.result == {"verdict": "passed"}
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_another_workspace_cannot_read_or_change_a_check() -> None:
    owner, other = uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(owner)
        await _seed_workspace(other)
        try:
            created = await model_checks.create(
                owner,
                config_fingerprint=FINGERPRINT,
                model_id="openai/gpt-6.1-sol",
                created_by=None,
            )

            assert await model_checks.get(other, created.id) is None
            assert await model_checks.list_latest(other) == []
            assert not await model_checks.update_progress(
                other, created.id, result={"cases": []}
            )
            assert not await model_checks.finish(
                other,
                created.id,
                state="passed",
                result={"verdict": "passed"},
                total_cost=None,
            )

            still_running = await model_checks.get(owner, created.id)
            assert still_running is not None
            assert still_running.state == "running"
            assert [row.id for row in await model_checks.list_latest(owner)] == [
                created.id
            ]
        finally:
            await _cleanup(owner, other)

    run_db(scenario())


def test_list_latest_is_newest_first_and_limited() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            ids = []
            for _ in range(3):
                created = await model_checks.create(
                    workspace_id,
                    config_fingerprint=FINGERPRINT,
                    model_id="openai/gpt-6.1-sol",
                    created_by=None,
                )
                ids.append(created.id)
            latest = await model_checks.list_latest(workspace_id, limit=2)

            assert [row.id for row in latest] == list(reversed(ids))[:2]
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_an_unknown_terminal_state_is_rejected() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            created = await model_checks.create(
                workspace_id,
                config_fingerprint=FINGERPRINT,
                model_id="openai/gpt-6.1-sol",
                created_by=None,
            )
            with pytest.raises(ValueError):
                await model_checks.finish(
                    workspace_id,
                    created.id,
                    state="running",
                    result={},
                    total_cost=None,
                )
            with pytest.raises(ValueError):
                await model_checks.create(
                    workspace_id,
                    config_fingerprint=FINGERPRINT,
                    model_id="openai/gpt-6.1-sol",
                    created_by=None,
                    state="done",
                )
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())
