from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

import sqlalchemy as sa
from pydantic import ValidationError

from backend.drift.classifier import DriftReport
from backend.models.schema import (
    Dataset,
    conversation_turns_table,
    conversations_table,
    dashboards_table,
    dataset_members_table,
    datasets_table,
)
from backend.query.dialect import Dialect
from backend.semantic.schema import (
    normalize_semantic_layer,
    resolve_dataset_date_column,
)
from backend.shared.db import metadata_session
from backend.shared.errors import SnapshotConflict
from backend.storage.connections import database_exists as connection_exists
from backend.storage.kept_answer_groups import saved_items
from backend.storage.report_visibility import conversation_visible, report_visible


@dataclass(frozen=True, slots=True)
class DatasetDraft:
    connection_id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str


@dataclass(frozen=True, slots=True)
class StoredDataset:
    id: uuid.UUID
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str
    admin_only: bool
    is_sample: bool
    profiling: dict[str, object]
    semantic_layer: dict[str, object]
    quality_score: int | None
    starter_questions: list[str] | None
    schema_version: str
    configurator_state: str
    drift_detected_at: datetime | None
    drift_summary: dict[str, object] | None
    latest_data_date: datetime | None
    latest_data_date_computed_at: datetime | None
    soft_deleted_at: datetime | None
    created_at: datetime
    engine: str = "postgresql"
    file_source: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class DatasetUsageStats:
    """How much a Dataset is actually used, for the Datasets list.

    ``last_opened_at`` is the most recent activity on any of the Dataset's
    live conversations; ``None`` means it has never been opened.
    """

    dashboard_count: int
    pin_count: int
    last_opened_at: datetime | None


EMPTY_USAGE_STATS = DatasetUsageStats(
    dashboard_count=0,
    pin_count=0,
    last_opened_at=None,
)


class SemanticLayerConflictError(Exception):
    pass


async def create(workspace_id: uuid.UUID, draft: DatasetDraft) -> StoredDataset:
    if not await connection_exists(workspace_id, draft.connection_id):
        raise ValueError("Connection not found for workspace.")

    model = Dataset(
        workspace_id=workspace_id,
        connection_id=draft.connection_id,
        schema_name=draft.schema_name,
        table_name=draft.table_name,
        kind=draft.kind,
    )

    async with metadata_session() as session:
        session.add(model)
        await session.commit()
        await session.refresh(model)

    return _to_stored_dataset(model)


async def get(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> StoredDataset | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dataset).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    return _to_stored_dataset(model)


async def get_by_connection_table(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
) -> StoredDataset | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dataset).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.connection_id == connection_id,
                datasets_table.c.schema_name == schema_name,
                datasets_table.c.table_name == table_name,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    return _to_stored_dataset(model)


@dataclass(frozen=True)
class ExistingDatasetRef:
    """A live Dataset on a Connection, keyed later by (schema, table)."""

    id: uuid.UUID
    configurator_state: str


async def map_existing_datasets_for_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[tuple[str, str], ExistingDatasetRef]:
    """Live (not soft-deleted) Datasets on this Connection, keyed by
    ``(schema_name, table_name)``.

    One query for every relation on the Connection at once — powers the
    "already configured" / "continue configuration" split on the New Dataset
    table picker (list-tables, preview-relation) without a query per row.
    Deliberately distinct from ``get_by_connection_table``: that lookup exists
    to find the row blocking a unique-constraint violation on create (any row,
    soft-deleted or not, since the DB constraint isn't scoped to
    ``soft_deleted_at``), while this one answers "is this table already a
    usable Dataset" and so must ignore soft-deleted rows.
    """
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                datasets_table.c.schema_name,
                datasets_table.c.table_name,
                datasets_table.c.id,
                datasets_table.c.configurator_state,
            ).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.connection_id == connection_id,
                datasets_table.c.soft_deleted_at.is_(None),
            )
        )
        return {
            (row.schema_name, row.table_name): ExistingDatasetRef(
                id=row.id,
                configurator_state=row.configurator_state,
            )
            for row in rows
        }


async def list_for_workspace(workspace_id: uuid.UUID) -> list[StoredDataset]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(Dataset)
            .where(datasets_table.c.workspace_id == workspace_id)
            .order_by(
                datasets_table.c.created_at.desc(),
                datasets_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_dataset(model) for model in models]


async def list_viewable_for_user(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    is_admin: bool,
) -> list[StoredDataset]:
    if is_admin:
        return await list_for_workspace(workspace_id)

    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(Dataset)
            .join(
                dataset_members_table,
                sa.and_(
                    dataset_members_table.c.dataset_id == datasets_table.c.id,
                    dataset_members_table.c.workspace_id
                    == datasets_table.c.workspace_id,
                ),
            )
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.admin_only.is_(False),
                dataset_members_table.c.user_id == user_id,
                dataset_members_table.c.can_view.is_(True),
            )
            .order_by(
                datasets_table.c.created_at.desc(),
                datasets_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_dataset(model) for model in models]


async def list_usage_stats(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, DatasetUsageStats]:
    """Batch per-Dataset usage stats for the whole id list.

    Exactly three grouped aggregates run regardless of how many ids are
    passed — never one query per Dataset. Every requested id gets an entry
    (zeros / ``None`` when there is nothing), so callers never need a
    fallback default. Only live, visible Reports, library entries and chats
    count. The Dataset list has already been scoped to this member.

    ``last_opened_at`` is ``max(coalesce(latest turn created_at,
    conversation created_at))`` across the Dataset's live conversations: a
    conversation that was opened but never answered still counts as activity.
    """
    unique_ids = list(dict.fromkeys(dataset_ids))
    if not unique_ids:
        return {}

    dashboard_counts: dict[uuid.UUID, int] = {}
    pin_counts: dict[uuid.UUID, int] = {}
    last_opened: dict[uuid.UUID, datetime] = {}

    async with metadata_session() as session:
        dashboard_rows = await session.execute(
            sa.select(
                dashboards_table.c.dataset_id,
                sa.func.count().label("dashboard_count"),
            )
            .where(
                dashboards_table.c.dataset_id.in_(unique_ids),
                dashboards_table.c.soft_deleted_at.is_(None),
                dashboards_table.c.archived_at.is_(None),
                report_visible(workspace_id, user_id),
            )
            .group_by(dashboards_table.c.dataset_id)
        )
        for dashboard_row in dashboard_rows:
            dashboard_counts[dashboard_row.dataset_id] = int(
                dashboard_row.dashboard_count
            )

        saved = saved_items(workspace_id, unique_ids)
        pin_rows = await session.execute(
            sa.select(
                saved.c.dataset_id,
                sa.func.count().label("pin_count"),
            ).group_by(saved.c.dataset_id)
        )
        for pin_row in pin_rows:
            pin_counts[pin_row.dataset_id] = int(pin_row.pin_count)

        activity_rows = await session.execute(
            sa.select(
                conversations_table.c.dataset_id,
                sa.func.max(
                    sa.func.coalesce(
                        conversation_turns_table.c.created_at,
                        conversations_table.c.created_at,
                    )
                ).label("last_opened_at"),
            )
            .select_from(
                conversations_table.outerjoin(
                    conversation_turns_table,
                    conversation_turns_table.c.conversation_id
                    == conversations_table.c.id,
                )
            )
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.dataset_id.in_(unique_ids),
                conversations_table.c.soft_deleted_at.is_(None),
                conversations_table.c.archived_at.is_(None),
                conversation_visible(workspace_id, user_id),
            )
            .group_by(conversations_table.c.dataset_id)
        )
        for activity_row in activity_rows:
            if activity_row.last_opened_at is not None:
                last_opened[activity_row.dataset_id] = activity_row.last_opened_at

    return {
        dataset_id: DatasetUsageStats(
            dashboard_count=dashboard_counts.get(dataset_id, 0),
            pin_count=pin_counts.get(dataset_id, 0),
            last_opened_at=last_opened.get(dataset_id),
        )
        for dataset_id in unique_ids
    }


async def update_semantic_layer(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    patch: dict[str, object],
    *,
    if_match: str,
) -> StoredDataset | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dataset)
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
            .with_for_update()
        )
        model = row.scalar_one_or_none()

        if model is None:
            return None

        current_layer = normalize_semantic_layer(
            model.semantic_layer, dialect=Dialect.of(model)
        )
        if if_match != build_semantic_layer_etag(
            schema_version=model.schema_version,
            semantic_layer=current_layer,
        ):
            raise SemanticLayerConflictError

        merged = _merge_json(current_layer, patch)
        if not isinstance(merged, dict):
            raise ValidationError.from_exception_data(
                "SemanticLayerV1",
                [
                    {
                        "type": "dict_type",
                        "loc": (),
                        "input": merged,
                    }
                ],
            )

        if _requires_semantic_revalidation(current_layer, patch):
            merged["semantic_validation"] = {
                "semantic_layer_version": int(merged.get("version", 1)),
                "status": "blocked",
                "findings": [
                    {
                        "code": "semantic_edit_requires_revalidation",
                        "severity": "error",
                        "path": "semantic_layer",
                        "message": (
                            "Readiness-critical semantic knowledge changed after "
                            "its last validation."
                        ),
                        "next_action": (
                            "Run Dataset configuration to validate the edited "
                            "knowledge against current data."
                        ),
                    }
                ],
                "representative_metric": None,
            }
            model.configurator_state = "clarifying"

        model.semantic_layer = normalize_semantic_layer(
            merged, dialect=Dialect.of(model)
        )
        if resolve_dataset_date_column(current_layer) != resolve_dataset_date_column(
            model.semantic_layer
        ):
            model.latest_data_date = None
            model.latest_data_date_computed_at = None
        await session.commit()
        await session.refresh(model)

    return _to_stored_dataset(model)


async def update_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    drift_detected_at: datetime | None,
    drift_summary: dict[str, object] | None,
    checked_at: datetime | None = None,
) -> StoredDataset | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(datasets_table)
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
                datasets_table.c.drift_detected_at == checked_at
                if checked_at is not None
                else sa.true(),
            )
            .values(
                drift_detected_at=drift_detected_at,
                drift_summary=drift_summary,
            )
            .returning(datasets_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None
    return await get(workspace_id, dataset_id)


async def set_latest_data_date(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    latest_data_date: datetime | None,
    *,
    expected: StoredDataset | None = None,
) -> StoredDataset | None:
    """Save a completed date probe unless its source or date column changed."""
    async with metadata_session() as session:
        model = await session.scalar(
            sa.select(Dataset)
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
                datasets_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        if model is None:
            return None
        if expected is not None and (
            model.id != expected.id
            or model.connection_id != expected.connection_id
            or model.schema_version != expected.schema_version
            or model.latest_data_date_computed_at
            != expected.latest_data_date_computed_at
            or resolve_dataset_date_column(model.semantic_layer)
            != resolve_dataset_date_column(expected.semantic_layer)
        ):
            return None
        model.latest_data_date = latest_data_date
        model.latest_data_date_computed_at = datetime.now(UTC)
        # Snapshot the locked row before flush expires the engine and file
        # source subqueries. Never trigger implicit I/O after the commit.
        updated = _to_stored_dataset(model)
        await session.commit()
        return updated


async def list_all_active_datasets() -> list[StoredDataset]:
    """All non-deleted datasets across all workspaces. Used by scheduler jobs."""
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(Dataset)
            .where(datasets_table.c.soft_deleted_at.is_(None))
            .order_by(datasets_table.c.id.asc())
        )
        models = rows.scalars().all()
    return [_to_stored_dataset(m) for m in models]


async def save_drift_scan(
    expected: StoredDataset,
    profiling: dict[str, object],
    report: DriftReport,
    *,
    removed: list[str],
) -> None:
    """Commit profile, warning and readiness together after the remote reads."""
    async with metadata_session() as session, session.begin():
        model = await session.scalar(
            sa.select(Dataset)
            .where(
                datasets_table.c.workspace_id == expected.workspace_id,
                datasets_table.c.id == expected.id,
                datasets_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        if (
            model is None
            or model.profiling != expected.profiling
            or model.drift_detected_at != expected.drift_detected_at
            or model.drift_summary != expected.drift_summary
            or model.schema_version != expected.schema_version
            or model.configurator_state != expected.configurator_state
        ):
            raise SnapshotConflict(
                "The Dataset changed during the scan. Check the schema again."
            )
        model.profiling = profiling
        model.drift_detected_at = datetime.now(UTC)
        model.drift_summary = {
            "additive": report.additive,
            "modifying": report.modifying,
            "destructive": report.destructive,
        }
        if removed:
            _mark_removed(model, removed)


def _mark_removed(model: Dataset, destructive_columns: list[str]) -> None:
    layer: dict[str, object] = dict(model.semantic_layer)
    raw_cols = cast(list[dict[str, object]], layer.get("columns") or [])
    columns: list[dict[str, object]] = [dict(c) for c in raw_cols]
    destructive_set = set(destructive_columns)
    for col in columns:
        if col.get("name") in destructive_set:
            col["drift_status"] = "destructive"
            col["freshness"] = "stale"
    layer["columns"] = columns
    raw_version = layer.get("version", 1)
    layer["semantic_validation"] = {
        "semantic_layer_version": (raw_version if isinstance(raw_version, int) else 1),
        "status": "blocked",
        "findings": [
            {
                "code": "destructive_schema_drift",
                "severity": "error",
                "path": "columns",
                "message": (
                    "Destructive schema drift invalidated readiness-critical "
                    "semantic evidence."
                ),
                "next_action": (
                    "Review the drifted columns and rerun Dataset configuration."
                ),
            }
        ],
        "representative_metric": None,
    }
    model.configurator_state = "clarifying"
    model.semantic_layer = layer


async def clear_column_drift_status(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    column_name: str,
    *,
    checked_at: datetime | None = None,
) -> StoredDataset | None:
    """Remove drift_status from a single column in semantic_layer (dismiss)."""
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(Dataset)
            .where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
            .with_for_update()
        )
        model = result.scalar_one_or_none()
        if model is None or (
            checked_at is not None and model.drift_detected_at != checked_at
        ):
            return None

        layer: dict[str, object] = dict(model.semantic_layer)
        raw_cols2 = cast(list[dict[str, object]], layer.get("columns") or [])
        columns: list[dict[str, object]] = [dict(c) for c in raw_cols2]
        for col in columns:
            if col.get("name") == column_name:
                col.pop("drift_status", None)
        layer["columns"] = columns
        summary = dict(model.drift_summary) if model.drift_summary else {}
        changed_summary = False
        for key in ("additive", "modifying", "destructive"):
            raw = summary.get(key) or []
            if isinstance(raw, list) and column_name in raw:
                summary[key] = [item for item in raw if item != column_name]
                changed_summary = True
        if changed_summary:
            remaining = any(
                isinstance(summary.get(key), list) and summary[key]
                for key in ("additive", "modifying", "destructive")
            )
            model.drift_summary = summary if remaining else None
            if not remaining:
                model.drift_detected_at = None
        model.semantic_layer = layer
        await session.commit()
        await session.refresh(model)

    return _to_stored_dataset(model)


def build_semantic_layer_etag(
    *,
    schema_version: str,
    semantic_layer: dict[str, object],
) -> str:
    canonical = json.dumps(
        semantic_layer,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f'"{schema_version}:{digest}"'


def _to_stored_dataset(model: Dataset) -> StoredDataset:
    return StoredDataset(
        id=model.id,
        workspace_id=model.workspace_id,
        connection_id=model.connection_id,
        schema_name=model.schema_name,
        table_name=model.table_name,
        kind=model.kind,
        admin_only=model.admin_only,
        is_sample=model.is_sample,
        profiling=model.profiling,
        semantic_layer=normalize_semantic_layer(
            model.semantic_layer, dialect=Dialect.of(model)
        ),
        quality_score=model.quality_score,
        starter_questions=model.starter_questions,
        schema_version=model.schema_version,
        configurator_state=model.configurator_state,
        drift_detected_at=model.drift_detected_at,
        drift_summary=(
            dict(model.drift_summary) if model.drift_summary is not None else None
        ),
        latest_data_date=model.latest_data_date,
        latest_data_date_computed_at=model.latest_data_date_computed_at,
        soft_deleted_at=model.soft_deleted_at,
        created_at=model.created_at,
        engine=model.engine,
        file_source=model.file_source,
    )


def _merge_json(target: object, patch: object) -> object:
    if not isinstance(patch, dict):
        return deepcopy(patch)

    base: dict[str, object]
    if isinstance(target, dict):
        base = deepcopy(target)
    else:
        base = {}

    for key, value in patch.items():
        if value is None:
            base.pop(key, None)
            continue
        base[key] = _merge_json(base.get(key), value)

    return base


def _requires_semantic_revalidation(
    current_layer: dict[str, object],
    patch: dict[str, object],
) -> bool:
    if current_layer.get("knowledge_contract_version") != 1 and (
        "semantic_validation" not in current_layer
    ):
        return False
    critical_top_level = {
        "table",
        "columns",
        "metrics",
        "glossary",
        "notes_for_insight_agent",
    }
    return bool(critical_top_level.intersection(patch))
