from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from sqlalchemy import text

from backend.semantic.fixtures.ops_datasets import OPERATIONS_DATASET_FIXTURES
from backend.semantic.schema import normalize_semantic_layer
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session


def run_operations_dataset_test[T](awaitable: Awaitable[T]) -> T:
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


async def _seed_bootstrap_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO workspaces (id, name, slug, tagging)
                VALUES (:id, 'Bootstrap Workspace', 'bootstrap', 'external')
                ON CONFLICT (id) DO UPDATE SET tagging = EXCLUDED.tagging
                """
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _load_workspace_tagging(workspace_id: uuid.UUID) -> str | None:
    async with metadata_session() as session:
        result = await session.execute(
            text("SELECT tagging FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        return result.scalar_one_or_none()


async def _count_ops_rows(workspace_id: uuid.UUID) -> dict[str, int]:
    async with metadata_session() as session:
        connection_count = await session.execute(
            text(
                """
                SELECT count(*)
                FROM connections
                WHERE workspace_id = :workspace_id
                  AND name = 'EtchBI Operations'
                """
            ),
            {"workspace_id": workspace_id},
        )
        dataset_count = await session.execute(
            text(
                """
                SELECT count(*)
                FROM datasets
                WHERE workspace_id = :workspace_id
                  AND schema_name = 'etchbi_ops'
                """
            ),
            {"workspace_id": workspace_id},
        )
        grant_count = await session.execute(
            text(
                """
                SELECT count(*)
                FROM dataset_members
                WHERE workspace_id = :workspace_id
                """
            ),
            {"workspace_id": workspace_id},
        )
        return {
            "connections": int(connection_count.scalar_one()),
            "datasets": int(dataset_count.scalar_one()),
            "grants": int(grant_count.scalar_one()),
        }


async def _count_ops_pins_and_dashboards(workspace_id: uuid.UUID) -> dict[str, int]:
    async with metadata_session() as session:
        pin_count = await session.execute(
            text(
                """
                SELECT count(*)
                FROM pins
                WHERE workspace_id = :workspace_id
                """
            ),
            {"workspace_id": workspace_id},
        )
        dashboard_count = await session.execute(
            text(
                """
                SELECT count(*)
                FROM dashboards
                WHERE workspace_id = :workspace_id
                  AND soft_deleted_at IS NULL
                """
            ),
            {"workspace_id": workspace_id},
        )
        return {
            "pins": int(pin_count.scalar_one()),
            "dashboards": int(dashboard_count.scalar_one()),
        }


async def _cleanup_bootstrap_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


def test_provision_ops_dataset_is_idempotent_and_seeds_admin_only_view_datasets(
    monkeypatch,
) -> None:
    from backend.storage.connections import get as get_connection
    from backend.storage.connections import list_for_workspace as list_connections
    from backend.storage.datasets import list_for_workspace as list_datasets
    from backend.storage.operations_dataset import provision_operations_dataset

    bootstrap_workspace_id = uuid.uuid4()
    ops_password = "ops-reader-secret"
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", ops_password)

    async def scenario() -> None:
        await _seed_bootstrap_workspace(bootstrap_workspace_id)
        try:
            await provision_operations_dataset()
            first_counts = await _count_ops_rows(bootstrap_workspace_id)

            connections = await list_connections(bootstrap_workspace_id)
            datasets = await list_datasets(bootstrap_workspace_id)

            assert await _load_workspace_tagging(bootstrap_workspace_id) == "internal"
            assert first_counts == {
                "connections": 1,
                "datasets": len(OPERATIONS_DATASET_FIXTURES),
                "grants": 0,
            }
            assert len(connections) == 1
            assert len(datasets) == len(OPERATIONS_DATASET_FIXTURES)

            connection = await get_connection(
                bootstrap_workspace_id,
                connections[0].id,
            )

            assert connection is not None
            assert connection.name == "EtchBI Operations"
            assert connection.username == "etchbi_ops_reader"
            assert connection.password == ops_password
            assert {dataset.table_name for dataset in datasets} == set(
                OPERATIONS_DATASET_FIXTURES
            )
            for dataset in datasets:
                assert dataset.schema_name == "etchbi_ops"
                assert dataset.kind == "view"
                assert dataset.configurator_state == "ready"
                assert dataset.admin_only is True
                assert dataset.quality_score is not None
                assert dataset.starter_questions is not None
                assert len(dataset.starter_questions) >= 5
                assert (
                    normalize_semantic_layer(dataset.semantic_layer)
                    == dataset.semantic_layer
                )

            await provision_operations_dataset()

            second_counts = await _count_ops_rows(bootstrap_workspace_id)
            assert second_counts == first_counts
        finally:
            await _cleanup_bootstrap_workspace(bootstrap_workspace_id)

    run_operations_dataset_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 1 — pins + dashboard seeding (tracer bullet)
# ---------------------------------------------------------------------------


def test_provision_ops_dashboard_seeds_8_pins_and_1_dashboard_idempotently(
    monkeypatch,
) -> None:
    from backend.storage.operations_dataset import (
        OPS_DASHBOARD_PIN_COUNT,
        provision_operations_dataset,
    )

    bootstrap_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_bootstrap_workspace(bootstrap_workspace_id)
        try:
            await provision_operations_dataset()
            first = await _count_ops_pins_and_dashboards(bootstrap_workspace_id)

            assert first["pins"] == OPS_DASHBOARD_PIN_COUNT
            assert first["dashboards"] == 1

            # second call must be idempotent
            await provision_operations_dataset()
            second = await _count_ops_pins_and_dashboards(bootstrap_workspace_id)

            assert second == first
        finally:
            await _cleanup_bootstrap_workspace(bootstrap_workspace_id)

    run_operations_dataset_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 3 — all 8 pins exist with the expected story-79 widget types
# ---------------------------------------------------------------------------


def test_ops_pins_have_expected_widget_types(monkeypatch) -> None:
    from backend.storage.operations_dataset import (
        _OPS_PIN_SEEDS,
        provision_operations_dataset,
    )
    from backend.storage.pins import get_pin

    bootstrap_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    # story-79 spec: 1 time_trend, 2 ranked_breakdown, 5 single_number
    expected_widget_types = [
        "time_trend",       # cost over time
        "ranked_breakdown", # thumbs-down by dataset
        "ranked_breakdown", # cache-hit by role
        "single_number",    # avg queries / turn
        "single_number",    # avg TTFT
        "single_number",    # avg TTFA
        "single_number",    # drift count
        "single_number",    # completion rate
    ]

    async def scenario() -> None:
        await _seed_bootstrap_workspace(bootstrap_workspace_id)
        try:
            await provision_operations_dataset()

            for seed, expected_widget in zip(
                _OPS_PIN_SEEDS, expected_widget_types, strict=True
            ):
                pin = await get_pin(bootstrap_workspace_id, seed.pin_id)
                assert pin is not None, f"Pin {seed.title!r} not found"
                assert pin.widget_spec.get("widget") == expected_widget, (
                    f"Pin {seed.title!r}: expected widget={expected_widget!r},"
                    f" got {pin.widget_spec.get('widget')!r}"
                )
        finally:
            await _cleanup_bootstrap_workspace(bootstrap_workspace_id)

    run_operations_dataset_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 4 — hydrate_dashboard surfaces all 8 tiles as available
# ---------------------------------------------------------------------------


def test_ops_dashboard_hydrates_all_8_tiles_as_available(monkeypatch) -> None:
    from backend.api.dashboard_hydration import hydrate_dashboard
    from backend.storage.dashboards import get_dashboard
    from backend.storage.operations_dataset import (
        DEFAULT_DATASET_IDS,
        DEFAULT_OPS_DASHBOARD_ID,
        OPS_DASHBOARD_PIN_COUNT,
        provision_operations_dataset,
    )

    bootstrap_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_bootstrap_workspace(bootstrap_workspace_id)
        try:
            await provision_operations_dataset()

            dashboard = await get_dashboard(
                bootstrap_workspace_id, DEFAULT_OPS_DASHBOARD_ID
            )
            assert dashboard is not None

            tiles = await hydrate_dashboard(
                bootstrap_workspace_id,
                DEFAULT_DATASET_IDS["v_cost_daily"],
                dashboard.layout,
            )

            assert len(tiles) == OPS_DASHBOARD_PIN_COUNT
            unavailable = [t for t in tiles if t.pin_unavailable]
            assert unavailable == [], (
                f"Expected all tiles available; got unavailable: "
                f"{[t.i for t in unavailable]}"
            )
        finally:
            await _cleanup_bootstrap_workspace(bootstrap_workspace_id)

    run_operations_dataset_test(scenario())


# ---------------------------------------------------------------------------
# Cycle 2 — dashboard title, visibility, anchor dataset
# ---------------------------------------------------------------------------


def test_ops_dashboard_has_correct_title_visibility_and_anchor_dataset(
    monkeypatch,
) -> None:
    from backend.storage.dashboards import get_dashboard
    from backend.storage.operations_dataset import (
        DEFAULT_DATASET_IDS,
        DEFAULT_OPS_DASHBOARD_ID,
        OPS_DASHBOARD_TITLE,
        provision_operations_dataset,
    )

    bootstrap_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    monkeypatch.setenv("ETCHBI_OPS_READER_PASSWORD", "secret")

    async def scenario() -> None:
        await _seed_bootstrap_workspace(bootstrap_workspace_id)
        try:
            await provision_operations_dataset()

            dashboard = await get_dashboard(
                bootstrap_workspace_id, DEFAULT_OPS_DASHBOARD_ID
            )
            assert dashboard is not None
            assert dashboard.title == OPS_DASHBOARD_TITLE
            assert dashboard.visibility == "workspace"
            assert dashboard.dataset_id == DEFAULT_DATASET_IDS["v_cost_daily"]
        finally:
            await _cleanup_bootstrap_workspace(bootstrap_workspace_id)

    run_operations_dataset_test(scenario())
