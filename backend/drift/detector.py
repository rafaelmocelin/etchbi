"""Drift detector — runs profiler, classifies schema drift, persists results."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, cast

from backend.drift.classifier import (
    DriftReport,
    classify_drift,
    pending_changes,
    public_drift_from_summary,
)
from backend.semantic.profiler import (
    ColumnProfile,
    ProfilingResult,
    profile,
    profile_snapshot,
)
from backend.shared.errors import CustomerDBQueryError
from backend.storage.datasets import get as get_dataset
from backend.storage.datasets import save_drift_scan

if TYPE_CHECKING:
    from backend.query.pool import CustomerPool


def _profiling_result_from_dict(d: dict[str, object]) -> ProfilingResult:
    raw_columns = cast(list[dict[str, object]], d.get("columns") or [])
    raw_rows = cast(list[dict[str, object]], d.get("sample_rows") or [])
    return ProfilingResult(
        row_count=int(cast(int, d.get("row_count") or 0)),
        column_count=int(cast(int, d.get("column_count") or 0)),
        columns=[
            ColumnProfile(
                name=str(c["name"]),
                data_type=str(c["data_type"]),
                nullable_fraction=float(cast(float, c.get("nullable_fraction") or 0.0)),
                n_distinct=float(cast(float, c.get("n_distinct") or 0.0)),
                top_values=cast(list[str], c.get("top_values") or []),
                min_value=(
                    str(c["min_value"]) if c.get("min_value") is not None else None
                ),
                max_value=(
                    str(c["max_value"]) if c.get("max_value") is not None else None
                ),
            )
            for c in raw_columns
        ],
        sample_rows=raw_rows,
        profiled_at=str(d.get("profiled_at") or ""),
    )


async def detect_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    pool: CustomerPool,
) -> DriftReport:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise CustomerDBQueryError("Dataset not found.")

    # Never advance the profile ahead of its warning, even on cancellation.
    current = await profile(workspace_id, dataset_id, pool=pool, persist=False)
    baseline = _profiling_result_from_dict(dataset.profiling)
    observed = classify_drift(baseline, current)
    prior = public_drift_from_summary(
        dataset.drift_summary, current_column_names=[c.name for c in baseline.columns]
    )
    report = pending_changes(prior, observed)
    await save_drift_scan(
        dataset, profile_snapshot(current), report, removed=observed.destructive
    )
    return report
