from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from backend.query.dialect import Dialect
from backend.semantic.migrations import SemanticLayerMigrationError
from backend.semantic.schema import normalize_semantic_layer

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
# Descriptions in the compact "Other columns" and "Other metrics" index.
_INDEX_DESCRIPTION_LIMIT = 160
_SENSITIVE_PROFILE_KEYS = frozenset(
    {
        "password",
        "password_ciphertext",
        "credentials",
        "connection_string",
        "sample_rows",
        "rows",
    }
)


@dataclass(frozen=True, slots=True)
class AuthorizedDatasetKnowledge:
    workspace_id: str
    dataset_id: str
    relation_ref: str
    semantic_layer: dict[str, object]
    semantic_version: str
    profiling: dict[str, object]
    authorized_workspace_id: str
    authorized_dataset_id: str
    latest_data_date: str | None = None
    latest_data_date_computed_at: str | None = None
    dialect: Dialect = Dialect.POSTGRESQL
    connection_id: uuid.UUID | None = None

    def assert_scope(self) -> None:
        if self.workspace_id != self.authorized_workspace_id:
            raise PermissionError(
                "Dataset knowledge is outside the authorized workspace"
            )
        if self.dataset_id != self.authorized_dataset_id:
            raise PermissionError("Dataset knowledge is outside the authorized Dataset")


class DatasetKnowledgeError(ValueError):
    """Stored Dataset knowledge is not a valid semantic layer."""


@dataclass(frozen=True, slots=True)
class DatasetKnowledgeCapsule:
    content: str
    selected_fact_ids: tuple[str, ...]
    omitted_fact_ids: tuple[str, ...]


def compile_dataset_knowledge(
    question: str,
    source: AuthorizedDatasetKnowledge,
    *,
    allow_incomplete: bool = False,
) -> DatasetKnowledgeCapsule:
    """Select mandatory and question-relevant semantic facts deterministically.

    Every approved metric and column is in the capsule: question-relevant ones in
    full JSON under "Relevant ...", the rest as one compact line each under
    "Other ...". Index entries carry the fact ids `metric_index.<name>` and
    `column_index.<name>`. Unapproved facts stay out and are reported as omitted.

    Configurator drafts may be incomplete. Ordinary analysis fails closed when
    a Dataset claims to be ready but the stored layer is not valid
    SemanticLayerV1. Grandfathered layers without that stamp still compile.
    """

    source.assert_scope()
    raw = dict(source.semantic_layer) if isinstance(source.semantic_layer, dict) else {}
    try:
        layer: dict[str, object] = (
            normalize_semantic_layer(raw, dialect=source.dialect) if raw else {}
        )
    except (
        ValidationError,
        ValueError,
        TypeError,
        SemanticLayerMigrationError,
    ) as exc:
        validation = raw.get("semantic_validation")
        claimed_ready = (
            isinstance(validation, dict) and validation.get("status") == "ready"
        )
        if claimed_ready and not allow_incomplete:
            raise DatasetKnowledgeError(
                "Stored Dataset knowledge is not a valid semantic layer"
            ) from exc
        layer = raw
    question_tokens = _tokens(question)
    table = _mapping(layer.get("table"))
    columns = [_mapping(item) for item in _list(layer.get("columns"))]
    metrics = [_mapping(item) for item in _list(layer.get("metrics"))]

    sections = [
        "# Dataset knowledge",
        f"Dataset: {source.dataset_id}",
        f"Semantic version: {source.semantic_version}",
        "",
        "## Mandatory relation and safety",
        f"Query exactly: {source.relation_ref}",
        "Use one read-only SELECT and preserve the Dataset population and grain.",
    ]
    selected = ["relation", "safety"]
    omitted: list[str] = []

    mandatory_table_fields = (
        "purpose",
        "grain",
        "canonical_timestamp",
        "date_range",
        "timezone",
        "reporting_calendar_notes",
        "default_filters",
        "population_notes",
        "metadata",
        "unresolved_uncertainties",
    )
    table_facts = {key: table[key] for key in mandatory_table_fields if key in table}
    table_metadata = _mapping(table.get("metadata"))
    table_approved = _approved(table_metadata) if table_metadata else True
    if table_facts and table_approved:
        sections.extend(("", "## Mandatory table semantics", _stable_json(table_facts)))
        selected.extend(f"table.{key}" for key in table_facts)
    elif table_facts:
        omitted.extend(f"table.{key}" for key in table_facts)

    canonical_timestamp = table.get("canonical_timestamp")
    date_range = _mapping(table.get("date_range"))
    semantic_max_date = date_range.get("max")
    latest_data_date = source.latest_data_date or (
        str(semantic_max_date) if semantic_max_date is not None else None
    )
    if isinstance(canonical_timestamp, str) and latest_data_date:
        freshness_lines = [
            "## Data availability",
            f"Latest data date for {canonical_timestamp}: {latest_data_date}",
        ]
        if source.latest_data_date_computed_at:
            freshness_lines.append(
                "Anchor computed at: " + source.latest_data_date_computed_at
            )
        freshness_lines.append(
            "Anchor relative periods to this date, not the wall-clock current "
            "date. A separate MAX-date query is redundant while this "
            "authoritative freshness fact is present."
        )
        sections.extend(("", *freshness_lines))
        selected.append(
            "dataset.latest_data_date"
            if source.latest_data_date
            else "table.date_range.max"
        )

    selected_metrics: list[dict[str, Any]] = []
    other_metrics: list[dict[str, Any]] = []
    for metric in metrics:
        fact_id = f"metric.{metric.get('name', '')}"
        if not _approved(metric):
            omitted.append(fact_id)
            continue
        if _relevant(metric, question_tokens):
            selected_metrics.append(metric)
            selected.append(fact_id)
        elif _name(metric) is None:
            omitted.append(fact_id)
        else:
            other_metrics.append(metric)
    if selected_metrics:
        sections.extend(("", "## Relevant metrics", _stable_json(selected_metrics)))
    if other_metrics:
        lines = []
        for metric in other_metrics:
            lines.append(_metric_line(metric))
            selected.append(f"metric_index.{_name(metric)}")
        sections.extend(("", "## Other metrics", *lines))

    selected_columns: list[dict[str, Any]] = []
    other_columns: list[dict[str, Any]] = []
    metric_tokens = set()
    for metric in selected_metrics:
        metric_tokens.update(_tokens(_stable_json(metric)))
    relevant_tokens = question_tokens | metric_tokens
    for column in columns:
        fact_id = f"column.{column.get('name', '')}"
        if not _approved(column):
            omitted.append(fact_id)
            continue
        if _relevant(column, relevant_tokens):
            selected_columns.append(column)
            selected.append(fact_id)
        elif _name(column) is None:
            omitted.append(fact_id)
        else:
            other_columns.append(column)
    if selected_columns:
        sections.extend(("", "## Relevant columns", _stable_json(selected_columns)))
    if other_columns:
        lines = []
        for column in other_columns:
            lines.append(_column_line(column))
            selected.append(f"column_index.{_name(column)}")
        sections.extend(("", "## Other columns", *lines))

    profile = _select_profile(source.profiling, relevant_tokens)
    if profile:
        sections.extend(("", "## Relevant profile evidence", _stable_json(profile)))
        selected.append("profiling.relevant")
    elif source.profiling:
        omitted.append("profiling.irrelevant")

    notes = layer.get("notes_for_insight_agent")
    if isinstance(notes, str) and notes.strip():
        sections.extend(("", "## Approved notes", notes.strip()))
        selected.append("notes_for_insight_agent")

    return DatasetKnowledgeCapsule(
        content="\n".join(sections),
        selected_fact_ids=tuple(selected),
        omitted_fact_ids=tuple(sorted(set(omitted))),
    )


def _approved(value: dict[str, Any]) -> bool:
    return value.get("approved", True) is not False


def _relevant(value: dict[str, Any], tokens: set[str]) -> bool:
    if not tokens:
        return False
    value_tokens = _tokens(_stable_json(value))
    return bool(tokens & value_tokens)


def _name(value: dict[str, Any]) -> str | None:
    name = value.get("name")
    return name if isinstance(name, str) and name.strip() else None


def _column_line(column: dict[str, Any]) -> str:
    """One compact index line: `- name (type, synonyms: a, b): description`."""
    line = f"- {_name(column)}"
    details: list[str] = []
    data_type = _text(column.get("type"))
    if data_type:
        details.append(data_type)
    synonyms = [
        text for text in (_text(item) for item in _list(column.get("synonyms"))) if text
    ]
    if synonyms:
        details.append("synonyms: " + ", ".join(synonyms))
    if details:
        line += f" ({', '.join(details)})"
    description = _text(column.get("description"))
    if description:
        line += ": " + _truncate(description)
    return line


def _metric_line(metric: dict[str, Any]) -> str:
    """One compact index line: `- name: description [formula: expression]`."""
    line = f"- {_name(metric)}"
    description = _text(metric.get("description"))
    if description:
        line += ": " + _truncate(description)
    formula = _text(metric.get("expression_sql"))
    if formula:
        line += f" [formula: {formula}]"
    return line


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    collapsed = " ".join(value.split())
    return collapsed or None


def _truncate(text: str) -> str:
    if len(text) <= _INDEX_DESCRIPTION_LIMIT:
        return text
    return text[: _INDEX_DESCRIPTION_LIMIT - 3].rstrip() + "..."


def _select_profile(value: dict[str, object], tokens: set[str]) -> dict[str, object]:
    selected: dict[str, object] = {}
    for key in sorted(value):
        if key.lower() in _SENSITIVE_PROFILE_KEYS:
            continue
        item = value[key]
        if key.lower() in tokens:
            selected[key] = item
            continue
        if isinstance(item, dict):
            nested = {
                nested_key: nested_value
                for nested_key, nested_value in sorted(item.items())
                if nested_key.lower() in tokens
                and nested_key.lower() not in _SENSITIVE_PROFILE_KEYS
            }
            if nested:
                selected[key] = nested
    return selected


def _tokens(value: str) -> set[str]:
    return set(_TOKEN_RE.findall(value.lower()))


def _mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _stable_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
