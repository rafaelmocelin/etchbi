from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import SampleDatasetRestriction
from backend.storage.dashboards import DashboardDraft, create_dashboard
from backend.storage.datasets import get as get_dataset
from backend.storage.pins import PinDraft, create_pin
from backend.storage.sample_dataset import (
    provision_sample_dataset,
    sample_connection_id,
    sample_dataset_id,
)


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
                " VALUES (:id, 'Sample Mode', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"sample-{workspace_id.hex[:8]}"},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.commit()


def test_provision_sample_dataset_is_idempotent_and_ready_to_chat() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            first = await provision_sample_dataset(workspace_id)
            second = await provision_sample_dataset(workspace_id)
            assert first == second == sample_dataset_id(workspace_id)

            dataset = await get_dataset(workspace_id, first)
            assert dataset is not None
            assert dataset.is_sample is True
            assert dataset.admin_only is False
            assert dataset.connection_id == sample_connection_id(workspace_id)
            assert dataset.schema_name == "public"
            assert dataset.table_name == "orders"
            assert dataset.configurator_state == "ready"
            assert dataset.quality_score == 8
            assert dataset.starter_questions
            assert len(dataset.starter_questions) >= 5
            table = dataset.semantic_layer.get("table")
            assert isinstance(table, dict)
            assert table.get("canonical_timestamp") == "ordered_at"
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_sample_dataset_rejects_pins_and_dashboards() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            dataset_id = await provision_sample_dataset(workspace_id)

            try:
                await create_pin(
                    workspace_id,
                    PinDraft(
                        dataset_id=dataset_id,
                        conversation_id=None,
                        turn_id=None,
                        title="Should fail",
                        original_question="How many orders?",
                        sql="SELECT COUNT(*) FROM orders",
                        widget_spec={"widget": "single_number", "version": 1},
                        prose=None,
                        widget_catalog_version="v1",
                        skill_version="analytics-viz/v2",
                        time_reference_mode="as_written",
                        created_by=None,
                    ),
                )
                raise AssertionError("create_pin should have been rejected")
            except SampleDatasetRestriction:
                pass

            try:
                await create_dashboard(
                    workspace_id,
                    DashboardDraft(
                        dataset_id=dataset_id,
                        title="Should fail",
                        created_by=None,
                    ),
                )
                raise AssertionError("create_dashboard should have been rejected")
            except SampleDatasetRestriction:
                pass
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())
