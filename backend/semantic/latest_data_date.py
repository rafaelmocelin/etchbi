"""Dataset data anchor — ``latest_data_date = MAX(canonical_timestamp)``.

Relative date presets (see ``backend/shared/date_presets.py``) resolve
against this anchor instead of the wall clock, so "Month to date" means
"month to the latest day the data actually covers". The anchor is cached on
the Dataset row when setup finishes, refreshed daily, and filled on first
use for older Datasets or after a failed read. A computation timestamp
distinguishes a successful read of an empty table from a missing probe.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime

from backend.observability.purposes import REFRESH_LATEST_DATA_DATE
from backend.query.dialect import Dialect
from backend.query.pool import SupportsQueryExecutor
from backend.semantic.schema import resolve_dataset_date_column
from backend.shared.errors import CustomerDBQueryError, EtchBIError
from backend.storage.datasets import StoredDataset, set_latest_data_date
from backend.storage.datasets import get as get_dataset

logger = logging.getLogger(__name__)

__all__ = [
    "ensure_latest_data_date",
    "latest_data_date_iso",
    "read_latest_data_date",
    "refresh_latest_data_date",
    "resolve_dataset_date_column",
]


def latest_data_date_sql(
    schema_name: str,
    table_name: str,
    date_column: str,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    relation = dialect.relation(schema_name, table_name)
    column = dialect.identifier(date_column)
    # LIMIT 1 keeps CustomerPool from wrapping the aggregate in a subquery.
    return f"SELECT MAX({column}) AS latest_data_date FROM {relation} LIMIT 1"


async def read_latest_data_date(
    dataset: StoredDataset,
    *,
    pool: SupportsQueryExecutor,
    semantic_layer: dict[str, object] | None = None,
) -> datetime | None:
    """Read MAX using either a finalized draft or the current Dataset definition."""
    layer = dataset.semantic_layer if semantic_layer is None else semantic_layer
    date_column = resolve_dataset_date_column(layer)
    if date_column is None:
        return None

    result = await pool.execute(
        dataset.workspace_id,
        dataset.connection_id,
        latest_data_date_sql(
            dataset.schema_name,
            dataset.table_name,
            date_column,
            dialect=Dialect.of(dataset),
        ),
        purpose=REFRESH_LATEST_DATA_DATE,
        dataset_id=dataset.id,
    )
    return _normalize_anchor(
        result.rows[0].get("latest_data_date") if result.rows else None
    )


async def _refresh(
    dataset: StoredDataset, pool: SupportsQueryExecutor
) -> StoredDataset | None:
    anchor = await read_latest_data_date(dataset, pool=pool)
    return await set_latest_data_date(
        dataset.workspace_id, dataset.id, anchor, expected=dataset
    )


async def refresh_latest_data_date(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    pool: SupportsQueryExecutor,
) -> datetime | None:
    """Daily refresh. An empty table records a completed probe with no date."""
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None or dataset.soft_deleted_at is not None:
        raise CustomerDBQueryError("Dataset not found.")
    updated = await _refresh(dataset, pool)
    return updated.latest_data_date if updated else None


async def ensure_latest_data_date(
    dataset: StoredDataset, *, pool: SupportsQueryExecutor
) -> StoredDataset:
    """Fill an unprobed date on first use. An unavailable source can retry later."""
    if (
        dataset.latest_data_date is not None
        or dataset.latest_data_date_computed_at is not None
        or resolve_dataset_date_column(dataset.semantic_layer) is None
    ):
        return dataset
    try:
        updated = await _refresh(dataset, pool)
    except EtchBIError as exc:
        logger.warning(
            "Could not read the latest date for Dataset %s (%s)",
            dataset.id,
            type(exc).__name__,
        )
        return dataset
    if updated is None:
        return dataset
    # Preserve the semantic version and access context of this request.
    return replace(
        dataset,
        latest_data_date=updated.latest_data_date,
        latest_data_date_computed_at=updated.latest_data_date_computed_at,
    )


def _normalize_anchor(value: object) -> datetime | None:
    """Coerce the MAX() result into an aware UTC datetime (or None)."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    return None


def latest_data_date_iso(value: object) -> str | None:
    """Return the UTC calendar date used in model/runtime dataset context."""
    anchor = _normalize_anchor(value)
    return anchor.date().isoformat() if anchor is not None else None
