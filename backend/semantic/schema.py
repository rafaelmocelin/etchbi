from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    ValidationInfo,
    field_validator,
    model_validator,
)

from backend.query.dialect import Dialect
from backend.semantic.migrations import migrate_to_latest
from backend.shared.errors import ParameterInjectionError


class SemanticLayerModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class SemanticFilter(SemanticLayerModel):
    sql: str
    rationale: str


class SemanticProvenance(SemanticLayerModel):
    source: Literal[
        "schema",
        "profiler",
        "administrator",
        "validated_derivation",
    ]
    source_id: str | None = None
    observed_at: datetime | None = None
    evidence_summary: str | None = None


class SemanticUncertainty(SemanticLayerModel):
    question: str
    status: Literal["unresolved", "resolved"] = "unresolved"
    blocks_readiness: bool = False

    @model_validator(mode="before")
    @classmethod
    def _accept_plain_question(cls, value: object) -> object:
        """Accept a bare string as the uncertainty's question.

        An uncertainty is written as free text far more naturally than as an
        object, and a model that writes `["Status ordering unconfirmed"]` is
        recording exactly what this field is for. Rejecting it aborted the whole
        Configurator finalize and stranded the Dataset with no semantic layer.
        """
        if isinstance(value, str):
            return {"question": value}
        return value


class SemanticFactMetadata(SemanticLayerModel):
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"
    provenance: list[SemanticProvenance] = []
    freshness: Literal["current", "stale", "unknown"] = "unknown"
    approved: bool = True
    uncertainties: list[SemanticUncertainty] = []


class SemanticTable(SemanticLayerModel):
    name: str | None = None
    purpose: str | None = None
    grain: str | None = None
    business_context: str | None = None
    canonical_timestamp: str | None = None
    timezone: str | None = None
    reporting_calendar_notes: str | None = None
    default_filters: list[SemanticFilter] | None = None
    population_notes: str | None = None
    metadata: SemanticFactMetadata | None = None
    unresolved_uncertainties: list[SemanticUncertainty] = []
    row_count_approx: int | None = None
    row_count_is_estimate: bool | None = None


class SemanticColumn(SemanticLayerModel):
    name: str
    type: str | None = None
    role: str | None = None
    description: str | None = None
    business_context: str | None = None
    unit: str | None = None
    currency: str | None = None
    synonyms: list[str] | None = None
    nullable_meaning: str | None = None
    enum_values: dict[str, str] | None = None
    confidence: str | None = None
    stats_source: str | None = None
    provenance: list[SemanticProvenance] = []
    freshness: Literal["current", "stale", "unknown"] | None = None
    approved: bool = True
    uncertainties: list[SemanticUncertainty] = []

    @field_validator("enum_values", mode="before")
    @classmethod
    def _accept_enum_value_lists(cls, value: object) -> object:
        """Accept observed-value arrays as a value→value map.

        Models often write ``["Nordics", "DACH"]`` for a low-cardinality
        column. Rejecting that as ``dict_type`` aborted Configurator
        finalize and sent the agent back into another clarification
        turn instead of shipping a ready Dataset.
        """
        if isinstance(value, list):
            mapped: dict[str, str] = {}
            for item in value:
                if isinstance(item, str) and item.strip():
                    mapped[item] = item
            return mapped
        return value


def _check_expression(value: str, info: ValidationInfo) -> str:
    # Only the trusted Dataset lookup can supply an engine. A field in the
    # submitted JSON cannot change the parser.
    dialect = info.context if isinstance(info.context, Dialect) else Dialect.POSTGRESQL
    stripped = value.strip()
    if not stripped:
        raise ValueError("must not be blank")
    try:
        dialect.check_scalar(stripped)
    except ParameterInjectionError as exc:
        raise ValueError(f"must be a safe scalar SQL expression: {exc}") from exc
    return stripped


MetricAggregation = Literal["sum", "count", "count_distinct", "min", "max"]


class SemanticMetricComponent(SemanticLayerModel):
    expression_sql: str
    aggregation: MetricAggregation

    _validate_sql = field_validator("expression_sql")(_check_expression)


class SemanticMetric(SemanticLayerModel):
    name: str
    expression_sql: str
    format: Literal["integer", "percent", "ratio"]
    aggregation_behavior: Literal[
        "additive",
        "semi_additive",
        "non_additive",
        "ratio",
    ] = "additive"
    numerator: SemanticMetricComponent | None = None
    denominator: SemanticMetricComponent | None = None
    additive_dimensions: list[str] = []
    non_additive_dimensions: list[str] = []
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"
    provenance: list[SemanticProvenance] = []
    freshness: Literal["current", "stale", "unknown"] = "unknown"
    approved: bool = True
    uncertainties: list[SemanticUncertainty] = []

    @field_validator("name")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if stripped == "":
            raise ValueError("must not be blank")
        return stripped

    _validate_sql = field_validator("expression_sql")(_check_expression)

    @model_validator(mode="after")
    def _validate_aggregation_contract(self) -> SemanticMetric:
        has_ratio_parts = self.numerator is not None or self.denominator is not None
        if self.aggregation_behavior == "ratio":
            if self.numerator is None or self.denominator is None:
                raise ValueError("ratio metrics require both numerator and denominator")
        elif has_ratio_parts:
            raise ValueError(
                "numerator and denominator are only valid for ratio metrics"
            )
        return self


class SemanticLayerV1(SemanticLayerModel):
    version: Literal[1] = 1
    table: SemanticTable = SemanticTable()
    columns: list[SemanticColumn] = []
    metrics: list[SemanticMetric] = []
    glossary: dict[str, str] = {}
    notes_for_insight_agent: str | None = None
    stats_freshness: Literal["full", "sample_only", "partial"] | None = None

    @model_validator(mode="after")
    def _require_unique_metric_names(self) -> SemanticLayerV1:
        names = [metric.name.lower() for metric in self.metrics]
        if len(names) != len(set(names)):
            raise ValueError("metric names must be unique")
        return self


def normalize_semantic_layer(
    layer: dict[str, object], *, dialect: Dialect = Dialect.POSTGRESQL
) -> dict[str, object]:
    migrated = migrate_to_latest(layer)
    validated = SemanticLayerV1.model_validate(migrated, context=dialect)
    return validated.model_dump(exclude_unset=True)


class SemanticLayerSummary(BaseModel):
    """Honest yes/no + a count — for surfaces that render a dataset's
    semantic-layer state without needing the whole layer (connection detail's
    dataset rows, primarily).
    """

    has_semantic_layer: bool
    described_column_count: int


def summarize_semantic_layer(
    semantic_layer: dict[str, object] | None,
) -> SemanticLayerSummary:
    """Pure, defensive summary of a dataset's stored ``semantic_layer`` JSON.

    Reads the raw stored dict directly rather than routing through
    ``normalize_semantic_layer``/``SemanticLayerV1`` — a dataset's stored
    layer should already validate, but this is meant for surfaces (like the
    connection detail page) whose whole point is to keep rendering when
    something upstream is broken, so it never raises on a malformed or
    legacy shape. Any field that isn't the expected type is treated as
    absent rather than an error.

    ``described_column_count`` counts columns carrying a non-blank
    ``description``. ``has_semantic_layer`` is true when at least one column
    is described, or the table itself carries a non-blank ``purpose`` or
    ``business_context`` — i.e. a "non-empty columns/description payload",
    not merely a stored ``{}`` or ``{"version": 1}``.
    """
    if not isinstance(semantic_layer, dict) or not semantic_layer:
        return SemanticLayerSummary(has_semantic_layer=False, described_column_count=0)

    described_column_count = 0
    columns = semantic_layer.get("columns")
    if isinstance(columns, list):
        for column in columns:
            if isinstance(column, dict) and _is_non_blank_str(
                column.get("description")
            ):
                described_column_count += 1

    table = semantic_layer.get("table")
    table_described = isinstance(table, dict) and (
        _is_non_blank_str(table.get("purpose"))
        or _is_non_blank_str(table.get("business_context"))
    )

    return SemanticLayerSummary(
        has_semantic_layer=described_column_count > 0 or table_described,
        described_column_count=described_column_count,
    )


def _is_non_blank_str(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ""


def resolve_dataset_date_column(semantic_layer: dict[str, object]) -> str | None:
    """Resolve the Dataset-level date column from the semantic layer.

    Mirrors the dashboard tile-data resolution order, minus the pin-result
    fallback (which is tile-specific and may name an aliased expression that
    does not exist on the relation): ``table.canonical_timestamp`` → legacy
    ``default_time_dimension`` → legacy ``time_dimensions`` → first column
    with a timestamp role/type.
    """
    table = semantic_layer.get("table")
    if isinstance(table, dict):
        canonical_timestamp = table.get("canonical_timestamp")
        if isinstance(canonical_timestamp, str):
            return canonical_timestamp

    legacy_default_time_dimension = semantic_layer.get("default_time_dimension")
    if isinstance(legacy_default_time_dimension, str):
        return legacy_default_time_dimension

    legacy_time_dimensions = semantic_layer.get("time_dimensions")
    if isinstance(legacy_time_dimensions, list):
        for value in legacy_time_dimensions:
            if isinstance(value, str):
                return value

    columns = semantic_layer.get("columns")
    if isinstance(columns, list):
        for column in columns:
            if not isinstance(column, dict):
                continue
            name = column.get("name")
            if not isinstance(name, str):
                continue
            role = column.get("role")
            data_type = column.get("type")
            if role == "timestamp" or (
                isinstance(data_type, str)
                and ("date" in data_type.lower() or "time" in data_type.lower())
            ):
                return name

    return None
