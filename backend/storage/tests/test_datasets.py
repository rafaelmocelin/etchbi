from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run_datasets_test(body) -> None:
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
                " VALUES (:id, 'Datasets', 'datasets', 'internal')"
            ),
            {"id": workspace_id},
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


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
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


async def _insert_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    semantic_layer: str,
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
                    kind,
                    semantic_layer
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table',
                    CAST(:semantic_layer AS jsonb)
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "semantic_layer": semantic_layer,
            },
        )
        await session.commit()


DELETED_AT = datetime(2026, 5, 1, tzinfo=UTC)


async def _insert_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    soft_deleted: bool = False,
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
                    visibility,
                    soft_deleted_at
                ) VALUES (
                    :id,
                    :workspace_id,
                    :dataset_id,
                    'Revenue',
                    'dataset',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        await session.commit()


async def _insert_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO pins (
                    id,
                    workspace_id,
                    dataset_id,
                    title,
                    original_question,
                    sql,
                    widget_catalog_version,
                    skill_version,
                    time_reference_mode,
                    soft_deleted_at
                ) VALUES (
                    :id,
                    :workspace_id,
                    :dataset_id,
                    'Revenue last 30d',
                    'What was revenue last 30d?',
                    'SELECT 1',
                    'v1',
                    'analytics-viz/v3',
                    'rolling',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        await session.commit()


async def _insert_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    created_at: datetime,
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversations (
                    id,
                    workspace_id,
                    dataset_id,
                    created_at,
                    soft_deleted_at
                ) VALUES (
                    :id,
                    :workspace_id,
                    :dataset_id,
                    :created_at,
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "created_at": created_at,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        await session.commit()


async def _insert_turn(
    conversation_id: uuid.UUID,
    *,
    sequence: int,
    created_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversation_turns (
                    id,
                    conversation_id,
                    sequence,
                    role,
                    content,
                    state,
                    created_at
                ) VALUES (
                    :id,
                    :conversation_id,
                    :sequence,
                    'user',
                    'How are orders trending?',
                    'complete',
                    :created_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "conversation_id": conversation_id,
                "sequence": sequence,
                "created_at": created_at,
            },
        )
        await session.commit()


def test_list_usage_stats_returns_an_entry_for_every_requested_id() -> None:
    from backend.storage.datasets import list_usage_stats

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        unknown_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _insert_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer="{}",
        )
        try:
            assert await list_usage_stats(workspace_id, uuid.uuid4(), []) == {}

            stats = await list_usage_stats(
                workspace_id, uuid.uuid4(), [dataset_id, unknown_id, dataset_id]
            )

            assert set(stats) == {dataset_id, unknown_id}
            for entry in stats.values():
                assert entry.dashboard_count == 0
                assert entry.pin_count == 0
                assert entry.last_opened_at is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_list_usage_stats_counts_live_dashboards_pins_and_latest_activity() -> None:
    from backend.api.tests.test_datasets_api import (
        _cleanup_workspace_member,
        _seed_workspace_member,
    )
    from backend.storage.datasets import list_usage_stats

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        used_id = uuid.uuid4()
        bare_id = uuid.uuid4()
        older_conversation_id = uuid.uuid4()
        newer_conversation_id = uuid.uuid4()
        user_id = uuid.uuid4()
        await _seed_workspace_member(workspace_id, user_id, role="admin")
        await _seed_connection(workspace_id, connection_id)
        await _insert_dataset(workspace_id, connection_id, used_id, semantic_layer="{}")
        async with metadata_session() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO datasets (
                        id, workspace_id, connection_id,
                        schema_name, table_name, kind
                    ) VALUES (
                        :id, :workspace_id, :connection_id,
                        'sales', 'customers', 'table'
                    )
                    """
                ),
                {
                    "id": bare_id,
                    "workspace_id": workspace_id,
                    "connection_id": connection_id,
                },
            )
            await session.commit()

        await _insert_dashboard(workspace_id, used_id)
        await _insert_dashboard(workspace_id, used_id)
        await _insert_pin(workspace_id, used_id)
        await _insert_pin(workspace_id, used_id)
        await _insert_pin(workspace_id, used_id)
        # A conversation with turns reports its latest turn; a turn-less
        # conversation still counts, via its own created_at.
        await _insert_conversation(
            workspace_id,
            used_id,
            older_conversation_id,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        await _insert_turn(
            older_conversation_id,
            sequence=1,
            created_at=datetime(2026, 1, 2, tzinfo=UTC),
        )
        await _insert_turn(
            older_conversation_id,
            sequence=2,
            created_at=datetime(2026, 3, 9, 17, 45, tzinfo=UTC),
        )
        await _insert_conversation(
            workspace_id,
            used_id,
            newer_conversation_id,
            created_at=datetime(2026, 2, 1, tzinfo=UTC),
        )
        try:
            stats = await list_usage_stats(workspace_id, user_id, [used_id, bare_id])

            assert stats[used_id].dashboard_count == 2
            assert stats[used_id].pin_count == 3
            assert stats[used_id].last_opened_at == datetime(
                2026, 3, 9, 17, 45, tzinfo=UTC
            )
            assert stats[bare_id].dashboard_count == 0
            assert stats[bare_id].pin_count == 0
            assert stats[bare_id].last_opened_at is None
        finally:
            await _cleanup_workspace_member(workspace_id, user_id)

    run_datasets_test(scenario)


def test_list_usage_stats_uses_conversation_created_at_without_turns() -> None:
    from backend.storage.datasets import list_usage_stats

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _insert_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer="{}",
        )
        await _insert_conversation(
            workspace_id,
            dataset_id,
            conversation_id,
            created_at=datetime(2026, 4, 7, 8, 15, tzinfo=UTC),
        )
        try:
            stats = await list_usage_stats(workspace_id, uuid.uuid4(), [dataset_id])

            assert stats[dataset_id].last_opened_at == datetime(
                2026, 4, 7, 8, 15, tzinfo=UTC
            )
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_list_usage_stats_ignores_soft_deleted_usage() -> None:
    from backend.storage.datasets import list_usage_stats

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _insert_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer="{}",
        )
        await _insert_dashboard(workspace_id, dataset_id, soft_deleted=True)
        await _insert_pin(workspace_id, dataset_id, soft_deleted=True)
        await _insert_conversation(
            workspace_id,
            dataset_id,
            conversation_id,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            soft_deleted=True,
        )
        await _insert_turn(
            conversation_id,
            sequence=1,
            created_at=datetime(2026, 1, 2, tzinfo=UTC),
        )
        try:
            stats = await list_usage_stats(workspace_id, uuid.uuid4(), [dataset_id])

            assert stats[dataset_id].dashboard_count == 0
            assert stats[dataset_id].pin_count == 0
            assert stats[dataset_id].last_opened_at is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_create_and_get_round_trip_defaults() -> None:
    from backend.storage.datasets import DatasetDraft, create, get

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        try:
            created = await create(
                workspace_id,
                DatasetDraft(
                    connection_id=connection_id,
                    schema_name="sales",
                    table_name="orders",
                    kind="table",
                ),
            )

            loaded = await get(workspace_id, created.id)

            assert loaded is not None
            assert loaded.id == created.id
            assert loaded.workspace_id == workspace_id
            assert loaded.connection_id == connection_id
            assert loaded.schema_name == "sales"
            assert loaded.table_name == "orders"
            assert loaded.kind == "table"
            assert loaded.profiling == {}
            assert loaded.semantic_layer == {
                "version": 1,
                "table": {},
                "columns": [],
                "glossary": {},
            }
            assert loaded.quality_score is None
            assert loaded.starter_questions is None
            assert loaded.schema_version == "v1"
            assert loaded.configurator_state == "pending"
            assert loaded.soft_deleted_at is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_get_migrates_legacy_semantic_layer_shape_on_read() -> None:
    from backend.storage.datasets import get

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _insert_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"table_purpose":"Sales orders","default_time_dimension":"ordered_at"}'
            ),
        )
        try:
            loaded = await get(workspace_id, dataset_id)

            assert loaded is not None
            assert loaded.semantic_layer == {
                "version": 1,
                "table": {"purpose": "Sales orders"},
                "columns": [],
                "glossary": {},
                "default_time_dimension": "ordered_at",
            }
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_create_rejects_connection_from_another_workspace() -> None:
    import pytest

    from backend.storage.datasets import DatasetDraft, create

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        other_workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_workspace_id)
        await _seed_connection(other_workspace_id, connection_id)
        try:
            with pytest.raises(ValueError, match="Connection not found for workspace"):
                await create(
                    workspace_id,
                    DatasetDraft(
                        connection_id=connection_id,
                        schema_name="sales",
                        table_name="orders",
                        kind="table",
                    ),
                )
        finally:
            await _cleanup_workspace(workspace_id)
            await _cleanup_workspace(other_workspace_id)

    run_datasets_test(scenario)


def test_update_drift_persists_drift_fields_on_dataset() -> None:
    from datetime import UTC, datetime

    from backend.storage.datasets import DatasetDraft, create, get, update_drift

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)

        try:
            dataset = await create(
                workspace_id,
                DatasetDraft(
                    connection_id=connection_id,
                    schema_name="sales",
                    table_name="orders",
                    kind="table",
                ),
            )
            assert dataset.drift_detected_at is None
            assert dataset.drift_summary is None

            detected_at = datetime(2026, 5, 18, 12, 0, 0, tzinfo=UTC)
            summary: dict[str, object] = {
                "added_columns": ["new_col"],
                "removed_columns": [],
            }
            updated = await update_drift(
                workspace_id,
                dataset.id,
                drift_detected_at=detected_at,
                drift_summary=summary,
            )

            assert updated is not None
            assert updated.drift_detected_at == detected_at
            assert updated.drift_summary == summary

            reloaded = await get(workspace_id, dataset.id)
            assert reloaded is not None
            assert reloaded.drift_detected_at == detected_at
            assert reloaded.drift_summary == summary

            # Clearing drift by passing None clears both fields
            cleared = await update_drift(
                workspace_id,
                dataset.id,
                drift_detected_at=None,
                drift_summary=None,
            )
            assert cleared is not None
            assert cleared.drift_detected_at is None
            assert cleared.drift_summary is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_set_latest_data_date_round_trips_and_clears() -> None:
    from datetime import UTC, datetime

    from backend.storage.datasets import (
        DatasetDraft,
        create,
        get,
        set_latest_data_date,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)

        try:
            dataset = await create(
                workspace_id,
                DatasetDraft(
                    connection_id=connection_id,
                    schema_name="sales",
                    table_name="orders",
                    kind="table",
                ),
            )
            # NULL until first computed — read paths must tolerate this. The
            # computed_at stamp is also NULL until the first probe runs.
            assert dataset.latest_data_date is None
            assert dataset.latest_data_date_computed_at is None

            anchor = datetime(2026, 5, 15, 9, 30, 0, tzinfo=UTC)
            updated = await set_latest_data_date(workspace_id, dataset.id, anchor)
            assert updated is not None
            assert updated.latest_data_date == anchor
            assert updated.latest_data_date_computed_at is not None

            reloaded = await get(workspace_id, dataset.id)
            assert reloaded is not None
            assert reloaded.latest_data_date == anchor

            # An empty-table probe stores a NULL anchor but still stamps
            # computed_at, so the lazy path can tell "probed → empty" apart
            # from "never probed".
            cleared = await set_latest_data_date(workspace_id, dataset.id, None)
            assert cleared is not None
            assert cleared.latest_data_date is None
            assert cleared.latest_data_date_computed_at is not None

            # Unknown dataset returns None instead of raising.
            missing = await set_latest_data_date(workspace_id, uuid.uuid4(), anchor)
            assert missing is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_semantic_edit_invalidates_provenance_readiness() -> None:
    from backend.storage.datasets import (
        DatasetDraft,
        build_semantic_layer_etag,
        create,
        get,
        update_semantic_layer,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        try:
            dataset = await create(
                workspace_id,
                DatasetDraft(
                    connection_id=connection_id,
                    schema_name="sales",
                    table_name="orders",
                    kind="table",
                ),
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE datasets SET semantic_layer = CAST(:layer AS jsonb), "
                        "configurator_state = 'ready' WHERE id = :id"
                    ),
                    {
                        "id": dataset.id,
                        "layer": (
                            '{"version":1,"knowledge_contract_version":1,'
                            '"table":{"purpose":"Orders"},'
                            '"semantic_validation":{"semantic_layer_version":1,'
                            '"status":"ready","findings":[]}}'
                        ),
                    },
                )
                await session.commit()
            current = await get(workspace_id, dataset.id)
            assert current is not None
            etag = build_semantic_layer_etag(
                schema_version=current.schema_version,
                semantic_layer=current.semantic_layer,
            )

            updated = await update_semantic_layer(
                workspace_id,
                dataset.id,
                {"table": {"purpose": "Completed orders"}},
                if_match=etag,
            )

            assert updated is not None
            assert updated.configurator_state == "clarifying"
            validation = updated.semantic_layer["semantic_validation"]
            assert isinstance(validation, dict)
            assert validation["status"] == "blocked"
            assert validation["findings"][0]["code"] == (
                "semantic_edit_requires_revalidation"
            )
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)


def test_destructive_drift_stales_facts_and_invalidates_readiness() -> None:
    from backend.storage.datasets import (
        DatasetDraft,
        create,
        get,
        save_drift_scan,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        try:
            dataset = await create(
                workspace_id,
                DatasetDraft(
                    connection_id=connection_id,
                    schema_name="sales",
                    table_name="orders",
                    kind="table",
                ),
            )
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE datasets SET semantic_layer = CAST(:layer AS jsonb), "
                        "configurator_state = 'ready' WHERE id = :id"
                    ),
                    {
                        "id": dataset.id,
                        "layer": (
                            '{"version":1,"knowledge_contract_version":1,'
                            '"columns":[{"name":"revenue","freshness":"current"}],'
                            '"semantic_validation":{"semantic_layer_version":1,'
                            '"status":"ready","findings":[]}}'
                        ),
                    },
                )
                await session.commit()

            from backend.drift.classifier import DriftReport

            reviewed = await get(workspace_id, dataset.id)
            assert reviewed
            await save_drift_scan(
                reviewed, {}, DriftReport([], [], ["revenue"]), removed=["revenue"]
            )
            updated = await get(workspace_id, dataset.id)

            assert updated is not None
            assert updated.configurator_state == "clarifying"
            columns = cast(list[dict[str, object]], updated.semantic_layer["columns"])
            column = columns[0]
            assert column["freshness"] == "stale"
            assert column["drift_status"] == "destructive"
            validation = cast(
                dict[str, object], updated.semantic_layer["semantic_validation"]
            )
            assert validation["status"] == "blocked"
            findings = cast(list[dict[str, object]], validation["findings"])
            assert findings[0]["code"] == "destructive_schema_drift"
        finally:
            await _cleanup_workspace(workspace_id)

    run_datasets_test(scenario)
