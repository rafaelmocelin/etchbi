"""Integration tests for detect_drift — uses real DB, mocked profiler."""
from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from unittest.mock import AsyncMock, patch

from sqlalchemy import text

from backend.semantic.profiler import ColumnProfile, ProfilingResult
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


# ── DB seed/teardown ──────────────────────────────────────────────────────────

async def _seed(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    profiling: dict[str, object],
    semantic_layer: dict[str, object],
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Drift', 'drift', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id, workspace_id, name, host, port,
                    database_name, username,
                    password_ciphertext, password_nonce, password_key_version
                ) VALUES (
                    :id, :workspace_id, 'Warehouse', 'localhost', 5432,
                    'analytics', 'readonly', :ciphertext, :nonce, 'v1'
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
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name,
                    kind, profiling, semantic_layer, configurator_state
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'public', 'orders',
                    'table', CAST(:profiling AS jsonb),
                    CAST(:semantic_layer AS jsonb), 'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "profiling": json.dumps(profiling),
                "semantic_layer": json.dumps(semantic_layer),
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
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


def _col_dict(
    name: str, *, data_type: str = "integer", nullable_fraction: float = 0.0
) -> dict[str, object]:
    return {
        "name": name,
        "data_type": data_type,
        "nullable_fraction": nullable_fraction,
        "n_distinct": 10.0,
        "top_values": [],
        "min_value": None,
        "max_value": None,
    }


def _profiling_result(*col_dicts: dict[str, object]) -> ProfilingResult:
    return ProfilingResult(
        row_count=1000,
        column_count=len(col_dicts),
        columns=[ColumnProfile(**c) for c in col_dicts],  # type: ignore[arg-type]
        sample_rows=[],
        profiled_at="2026-05-18T12:00:00Z",
    )


# ── Behavior 7: detector persists drift_summary ───────────────────────────────

def test_detect_drift_persists_drift_summary() -> None:
    from backend.drift.detector import detect_drift
    from backend.storage.datasets import get as get_dataset

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    # Old profiling: id + amount
    old_profiling = {
        "row_count": 1000,
        "column_count": 2,
        "columns": [_col_dict("id"), _col_dict("amount")],
        "sample_rows": [],
        "profiled_at": "2026-05-17T00:00:00Z",
    }
    semantic_layer: dict[str, object] = {
        "version": 1,
        "columns": [
            {"name": "id", "description": "Primary key"},
            {"name": "amount", "description": "Order amount"},
        ],
    }
    run(_seed(
        workspace_id, dataset_id, connection_id,
        profiling=old_profiling, semantic_layer=semantic_layer,
    ))

    # New profiling: id + amount (type change) + email (new)
    new_profiling = _profiling_result(
        _col_dict("id"),
        _col_dict("amount", data_type="numeric"),
        _col_dict("email", data_type="text"),
    )

    stub_pool = object()  # pool not used since profiler is mocked

    try:
        with patch(
            "backend.drift.detector.profile",
            new=AsyncMock(return_value=new_profiling),
        ):
            run(detect_drift(workspace_id, dataset_id, pool=stub_pool))  # type: ignore[arg-type]

        stored = run(get_dataset(workspace_id, dataset_id))
        assert stored is not None
        assert stored.drift_detected_at is not None
        assert stored.drift_summary is not None
        assert stored.drift_summary["additive"] == ["email"]
        assert stored.drift_summary["modifying"] == ["amount"]
        assert stored.drift_summary["destructive"] == []
    finally:
        run(_cleanup(workspace_id))


# ── Behavior 8: destructive drift sets drift_status, never touches description ─

def test_detect_drift_marks_destructive_columns_without_touching_description() -> None:
    from backend.drift.detector import detect_drift
    from backend.storage.datasets import get as get_dataset

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    # Old profiling: id + legacy_col + amount
    old_profiling = {
        "row_count": 500,
        "column_count": 3,
        "columns": [
            _col_dict("id"),
            _col_dict("legacy_col"),
            _col_dict("amount"),
        ],
        "sample_rows": [],
        "profiled_at": "2026-05-17T00:00:00Z",
    }
    semantic_layer: dict[str, object] = {
        "version": 1,
        "columns": [
            {"name": "id", "description": "Primary key"},
            {"name": "legacy_col", "description": "Old column — keep this"},
            {"name": "amount", "description": "Order amount"},
        ],
    }
    run(_seed(
        workspace_id, dataset_id, connection_id,
        profiling=old_profiling, semantic_layer=semantic_layer,
    ))

    # New profiling: legacy_col is gone
    new_profiling = _profiling_result(
        _col_dict("id"),
        _col_dict("amount"),
    )

    stub_pool = object()

    try:
        with patch(
            "backend.drift.detector.profile",
            new=AsyncMock(return_value=new_profiling),
        ):
            run(detect_drift(workspace_id, dataset_id, pool=stub_pool))  # type: ignore[arg-type]

        stored = run(get_dataset(workspace_id, dataset_id))
        assert stored is not None

        from typing import cast as _cast
        raw_cols = _cast(
            list[dict[str, object]],
            stored.semantic_layer.get("columns", []),
        )
        columns = {c["name"]: c for c in raw_cols}

        # legacy_col has drift_status set
        assert columns["legacy_col"]["drift_status"] == "destructive"
        # description is untouched
        assert columns["legacy_col"]["description"] == "Old column — keep this"
        # non-destructive columns are clean
        assert "drift_status" not in columns["id"]
        assert "drift_status" not in columns["amount"]
    finally:
        run(_cleanup(workspace_id))


def test_rescan_keeps_unreviewed_changes_and_replaces_only_newer_changes() -> None:
    from typing import Any

    import pytest

    from backend.drift.detector import detect_drift
    from backend.shared.errors import SnapshotConflict
    from backend.storage.datasets import (
        clear_column_drift_status,
        get,
        save_drift_scan,
        update_drift,
    )

    workspace, dataset, connection = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    baseline: dict[str, object] = {"columns": [_col_dict("id"), _col_dict("clicks")]}
    run(
        _seed(
            workspace,
            dataset,
            connection,
            profiling=baseline,
            semantic_layer={"columns": [{"name": "clicks"}]},
        )
    )
    pool: Any = object()

    def scan(*names: str):
        result = _profiling_result(*(_col_dict(name) for name in names))
        with patch(
            "backend.query.adapters.postgresql.PostgreSQL.profile",
            new=AsyncMock(return_value=result),
        ):
            return run(detect_drift(workspace, dataset, pool=pool))

    try:
        first = scan("id", "held", "extra")
        assert first.destructive == ["clicks"]
        stored = run(get(workspace, dataset))
        assert stored and stored.profiling["column_count"] == 3
        assert stored.configurator_state == "clarifying"
        assert scan("id", "held", "extra") == first
        racing = run(get(workspace, dataset))
        assert racing
        run(clear_column_drift_status(workspace, dataset, "extra"))
        with pytest.raises(SnapshotConflict):
            run(save_drift_scan(racing, {}, first, removed=["id"]))
        still_current = run(get(workspace, dataset))
        assert still_current and still_current.profiling == racing.profiling
        assert still_current.semantic_layer == racing.semantic_layer
        pending = scan("id", "held", "extra", "more")
        assert set(pending.additive) == {"held", "more"}
        assert pending.destructive == ["clicks"]
        restored = scan("id", "clicks", "extra", "more")
        assert set(restored.additive) == {"clicks", "more"}
        assert restored.destructive == ["held"]
        run(
            update_drift(workspace, dataset, drift_detected_at=None, drift_summary=None)
        )
        assert not scan("id", "clicks", "extra", "more").additive
        stored = run(get(workspace, dataset))
        assert stored and stored.configurator_state == "clarifying"
    finally:
        run(_cleanup(workspace))
