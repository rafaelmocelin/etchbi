"""Deterministic table profiler — row count, column metadata, stats, sample rows."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import sqlalchemy as sa

from backend.models.schema import datasets_table
from backend.observability.purposes import PROFILE_TABLE
from backend.query.adapters.profile import ColumnProfile, ProfilingResult
from backend.query.dialect import Dialect
from backend.shared.db import metadata_session
from backend.shared.errors import CustomerDBQueryError
from backend.shared.jsonable import json_safe_rows
from backend.storage.datasets import get as get_dataset

if TYPE_CHECKING:
    from backend.query.pool import CustomerPool

__all__ = ["ColumnProfile", "ProfilingResult", "profile"]


async def profile(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    pool: CustomerPool,
    persist: bool = True,
) -> ProfilingResult:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise CustomerDBQueryError("Dataset not found.")

    schema = dataset.schema_name
    table = dataset.table_name
    connection_id = dataset.connection_id

    async def read(sql: str) -> list[dict[str, object]]:
        query = await pool.execute(
            workspace_id,
            connection_id,
            sql,
            purpose=PROFILE_TABLE,
            dataset_id=dataset_id,
        )
        return query.rows

    result = await Dialect.of(dataset).adapter.profile(schema, table, read)
    if persist:
        await _persist(workspace_id, dataset_id, result)
    return result


def profile_snapshot(result: ProfilingResult) -> dict[str, object]:
    return {
        "row_count": result.row_count,
        "column_count": result.column_count,
        "columns": [
            {
                "name": c.name,
                "data_type": c.data_type,
                "nullable_fraction": c.nullable_fraction,
                "n_distinct": c.n_distinct,
                "top_values": c.top_values,
                "min_value": c.min_value,
                "max_value": c.max_value,
            }
            for c in result.columns
        ],
        "sample_rows": json_safe_rows(result.sample_rows),
        "profiled_at": result.profiled_at,
    }


async def _persist(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    result: ProfilingResult,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(datasets_table)
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
            .values(profiling=profile_snapshot(result))
        )
        await session.commit()
