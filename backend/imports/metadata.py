"""Dataset facts derived from one selected table, without a model call."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, Literal

from backend.semantic.latest_data_date import resolve_dataset_date_column
from backend.semantic.schema import normalize_semantic_layer

from .files import ImportTable
from .loader import PARSER_VERSION, Snapshot

type ImportMode = Literal["ready", "configure"]


def column_types(table: ImportTable) -> list[dict[str, str]]:
    return [{"name": c.name, "data_type": c.data_type} for c in table.columns]


def align_replacement_types(
    source: Mapping[str, object], snapshot: Snapshot
) -> Snapshot:
    """Keep the installed type when every value already fits it unchanged.

    A blank column has no observable type. Whole numbers are valid in numeric
    columns, but the reverse might round values. Never coerce text or headers.
    """
    stored = source.get("columns")
    table = snapshot.table
    if not isinstance(stored, list) or len(stored) != len(table.columns):
        return snapshot
    columns = list(table.columns)
    for index, (column, old) in enumerate(zip(columns, stored, strict=True)):
        if not isinstance(old, dict) or old.get("name") != column.name:
            return snapshot
        target = old.get("data_type")
        if not isinstance(target, str) or column.data_type == target:
            continue
        if (column.data_type == "bigint" and target == "numeric") or all(
            row[index] is None for row in table.rows
        ):
            columns[index] = replace(column, data_type=target)
    if columns == table.columns:
        return snapshot
    return replace(snapshot, table=replace(table, columns=columns))


def compatible_replacement(source: Mapping[str, object], snapshot: Snapshot) -> bool:
    """Check the stored SQL schema and the labels that produced it, in order."""
    if source.get("columns") != column_types(snapshot.table):
        return False
    if "header_digest" in source:
        return source["header_digest"] == snapshot.table.header_digest
    # Version 1 recorded only normalized names. Re-uploading the identical file
    # and selection lets storage save the missing digest before changing rows.
    return (
        source.get("parser_version") == 1
        and snapshot.v1_digest is not None
        and source.get("digest") == snapshot.v1_digest
    )


def provenance(name: str, snapshot: Snapshot, now: datetime) -> dict[str, object]:
    table = snapshot.table
    return {
        "version": 1,
        "parser_version": PARSER_VERSION,
        "revision": uuid.uuid4().hex,
        "name": name,
        "format": snapshot.format,
        "row_count": len(table.rows),
        "imported_at": now.isoformat(),
        "as_of": snapshot.report.as_of if snapshot.report else None,
        "digest": snapshot.digest,
        "selection_label": table.options[table.selection] if table.options else None,
        "columns": column_types(table),
        "header_digest": table.header_digest,
    }


def semantic_layer(name: str, snapshot: Snapshot) -> dict[str, object]:
    report = snapshot.report
    definitions = report.definitions if report else {}
    columns = snapshot.table.columns
    dates = [c.name for c in columns if c.data_type in ("date", "timestamp")]
    return normalize_semantic_layer(
        {
            "version": 1,
            "table": {
                "name": name,
                "grain": report.grain if report else None,
                "canonical_timestamp": dates[0] if len(dates) == 1 else None,
                "purpose": "Imported snapshot. Data changes only on replacement.",
            },
            "columns": [
                {
                    "name": c.name,
                    "type": c.data_type,
                    "description": definitions.get(c.source_name or c.name)
                    if report
                    else c.source_name,
                }
                for c in columns
            ],
            "glossary": definitions,
        }
    )


def profile(table: ImportTable, now: datetime) -> dict[str, object]:
    """Keep counts and bounds. Avoid copying document bodies into metadata."""
    count = len(table.rows)
    columns = []
    for index, col in enumerate(table.columns):
        values: list[Any] = [row[index] for row in table.rows if row[index] is not None]
        has_bounds = bool(values) and col.data_type != "text"
        columns.append(
            {
                "name": col.name,
                "data_type": col.data_type,
                "nullable_fraction": (count - len(values)) / count,
                "n_distinct": len(set(values)),
                "top_values": [],
                "min_value": str(min(values)) if has_bounds else None,
                "max_value": str(max(values)) if has_bounds else None,
            }
        )
    return {
        "row_count": count,
        "column_count": len(columns),
        "columns": columns,
        "sample_rows": [],
        "profiled_at": now.isoformat(),
    }


def latest_date(table: ImportTable, layer: dict[str, object]) -> datetime | None:
    column = resolve_dataset_date_column(layer)
    for index, col in enumerate(table.columns):
        if col.name == column and col.data_type in {"date", "timestamp"}:
            values = [
                value for row in table.rows if isinstance(value := row[index], date)
            ]
            if values:
                last = max(values)
                if isinstance(last, datetime):
                    return last.replace(tzinfo=UTC)
                return datetime.combine(last, datetime.min.time(), tzinfo=UTC)
    return None
