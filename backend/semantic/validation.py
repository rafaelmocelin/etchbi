"""Readiness and named-metric validation for semantic knowledge.

This module is deliberately storage- and connection-agnostic.  Callers bind a
``MetricFormulaEvidenceProbe`` to an authorized, read-only dataset connection;
the core validates scalar expressions before the probe is invoked and only
retains bounded result evidence. Named metrics are optional: an empty list
does not block readiness.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.query.dialect import Dialect
from backend.semantic.schema import MetricAggregation, SemanticLayerV1, SemanticMetric

FindingSeverity = Literal["error", "warning"]
ReadinessStatus = Literal["ready", "blocked"]
MetricValidationStatus = Literal["passed", "failed", "inconclusive"]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SemanticValidationFinding(_FrozenModel):
    code: str
    severity: FindingSeverity
    path: str
    message: str
    next_action: str


class MetricFormulaProbeRequest(_FrozenModel):
    """Safe, credential-free input handed to a dataset-bound evidence probe."""

    metric_name: str
    expression_sql: str
    numerator_sql: str | None = None
    denominator_sql: str | None = None
    numerator_aggregation: MetricAggregation = "sum"
    denominator_aggregation: MetricAggregation = "sum"
    validation_scope: str


EvidenceScalar = Decimal | None


class MetricFormulaEvidence(_FrozenModel):
    """Bounded evidence returned by an independently implemented probe.

    ``reference_value`` is the deterministic result computed by the probe's
    reference path (for example from numerator and denominator aggregates),
    separately from evaluating ``expression_sql``.  Raw rows are intentionally
    excluded from this boundary.
    """

    formula_value: EvidenceScalar
    reference_value: EvidenceScalar
    evaluated_row_count: int = Field(ge=0)
    scope_summary: dict[str, str | int | float | bool | None] = Field(
        default_factory=dict
    )

    @field_validator("formula_value", "reference_value")
    @classmethod
    def _require_finite_values(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and not value.is_finite():
            raise ValueError("metric validation values must be finite")
        return value


class MetricFormulaEvidenceProbe(Protocol):
    async def observe(
        self, request: MetricFormulaProbeRequest
    ) -> MetricFormulaEvidence: ...


class MetricFormulaSafetyValidator(Protocol):
    def validate(self, expression_sql: str) -> None: ...


class ScalarExpressionSafetyValidator:
    """Default safety gate shared with saved semantic metric expressions."""

    def __init__(self, dialect: Dialect = Dialect.POSTGRESQL) -> None:
        self._dialect = dialect

    def validate(self, expression_sql: str) -> None:
        self._dialect.check_scalar(expression_sql)


class MetricValidationPolicy(_FrozenModel):
    absolute_tolerance: Decimal = Field(default=Decimal("0"), ge=0)
    relative_tolerance: Decimal = Field(default=Decimal("0"), ge=0)


class MetricFormulaValidation(_FrozenModel):
    metric_name: str
    status: MetricValidationStatus
    sql_safe: bool
    result_matches: bool | None
    formula_value: Decimal | None = None
    reference_value: Decimal | None = None
    evaluated_row_count: int | None = None
    evidence_fingerprint: str | None = None
    findings: tuple[SemanticValidationFinding, ...]


class SemanticReadinessPolicy(_FrozenModel):
    required_table_facts: tuple[
        Literal[
            "purpose",
            "grain",
            "canonical_timestamp",
            "timezone",
            "population_notes",
        ],
        ...,
    ] = (
        "purpose",
        "grain",
        "canonical_timestamp",
        "timezone",
        "population_notes",
    )
    accepted_confidence: tuple[Literal["high", "medium"], ...] = (
        "high",
        "medium",
    )
    require_current_facts: bool = True
    # Only applies when the layer defines metrics. An empty list is valid:
    # many tables have no reusable named conversion to check.
    require_representative_metric_validation: bool = True


class SemanticReadinessReport(_FrozenModel):
    semantic_layer_version: int
    status: ReadinessStatus
    findings: tuple[SemanticValidationFinding, ...]
    representative_metric: MetricFormulaValidation | None = None

    @property
    def ready(self) -> bool:
        return self.status == "ready"


async def validate_representative_metric(
    layer: SemanticLayerV1,
    *,
    metric_name: str,
    validation_scope: str,
    evidence_probe: MetricFormulaEvidenceProbe,
    policy: MetricValidationPolicy | None = None,
    safety_validator: MetricFormulaSafetyValidator | None = None,
) -> MetricFormulaValidation:
    """Safely compare one metric formula with deterministic result evidence."""

    metric = _find_metric(layer, metric_name)
    if metric is None:
        finding = _finding(
            "representative_metric_missing",
            "metrics",
            f"Representative metric {metric_name!r} does not exist.",
            "Choose a defined metric and run representative validation again.",
        )
        return _metric_failure(metric_name, sql_safe=False, finding=finding)

    validator = safety_validator or ScalarExpressionSafetyValidator()
    numerator, denominator = metric.numerator, metric.denominator
    try:
        validator.validate(metric.expression_sql)
        for component in (numerator, denominator):
            if component is not None:
                validator.validate(component.expression_sql)
    except Exception:
        finding = _finding(
            "unsafe_metric_formula",
            f"metrics.{metric.name}.expression_sql",
            "The representative metric formula did not pass SQL safety validation.",
            "Replace the formula with a safe scalar expression before retrying.",
        )
        return _metric_failure(metric.name, sql_safe=False, finding=finding)

    request = MetricFormulaProbeRequest(
        metric_name=metric.name,
        expression_sql=metric.expression_sql,
        numerator_sql=numerator.expression_sql if numerator else None,
        denominator_sql=denominator.expression_sql if denominator else None,
        numerator_aggregation=numerator.aggregation if numerator else "sum",
        denominator_aggregation=denominator.aggregation if denominator else "sum",
        validation_scope=validation_scope,
    )
    try:
        evidence = await evidence_probe.observe(request)
    except Exception:
        finding = _finding(
            "metric_evidence_unavailable",
            f"metrics.{metric.name}",
            "Representative metric evidence could not be collected.",
            "Check the formula and read access to the Dataset, then try again.",
        )
        return MetricFormulaValidation(
            metric_name=metric.name,
            status="inconclusive",
            sql_safe=True,
            result_matches=None,
            findings=(finding,),
        )

    fingerprint = _evidence_fingerprint(request, evidence)
    if evidence.evaluated_row_count == 0 or (
        evidence.formula_value is None and evidence.reference_value is None
    ):
        finding = _finding(
            "metric_evidence_empty",
            f"metrics.{metric.name}",
            "The validation scope produced no representative metric value.",
            "Choose a populated representative scope and run validation again.",
        )
        return MetricFormulaValidation(
            metric_name=metric.name,
            status="inconclusive",
            sql_safe=True,
            result_matches=None,
            formula_value=evidence.formula_value,
            reference_value=evidence.reference_value,
            evaluated_row_count=evidence.evaluated_row_count,
            evidence_fingerprint=fingerprint,
            findings=(finding,),
        )

    matches = _values_match(
        evidence.formula_value,
        evidence.reference_value,
        policy or MetricValidationPolicy(),
    )
    if not matches:
        finding = _finding(
            "metric_result_mismatch",
            f"metrics.{metric.name}",
            "The metric formula result does not match deterministic evidence.",
            "Correct the formula or resolve the evidence discrepancy before approval.",
        )
        return MetricFormulaValidation(
            metric_name=metric.name,
            status="failed",
            sql_safe=True,
            result_matches=False,
            formula_value=evidence.formula_value,
            reference_value=evidence.reference_value,
            evaluated_row_count=evidence.evaluated_row_count,
            evidence_fingerprint=fingerprint,
            findings=(finding,),
        )

    return MetricFormulaValidation(
        metric_name=metric.name,
        status="passed",
        sql_safe=True,
        result_matches=True,
        formula_value=evidence.formula_value,
        reference_value=evidence.reference_value,
        evaluated_row_count=evidence.evaluated_row_count,
        evidence_fingerprint=fingerprint,
        findings=(),
    )


def validate_semantic_readiness(
    layer: SemanticLayerV1,
    *,
    representative_metric: MetricFormulaValidation | None = None,
    policy: SemanticReadinessPolicy | None = None,
) -> SemanticReadinessReport:
    """Validate readiness-critical facts without reading storage or data."""

    resolved_policy = policy or SemanticReadinessPolicy()
    findings: list[SemanticValidationFinding] = []
    for field_name in resolved_policy.required_table_facts:
        value = getattr(layer.table, field_name)
        if not isinstance(value, str) or not value.strip():
            findings.append(
                _finding(
                    "critical_fact_missing",
                    f"table.{field_name}",
                    f"Readiness-critical table fact {field_name!r} is missing.",
                    f"Confirm and approve the dataset {field_name.replace('_', ' ')}.",
                )
            )

    metadata = layer.table.metadata
    if metadata is None:
        findings.append(
            _finding(
                "critical_fact_metadata_missing",
                "table.metadata",
                "Table-level critical facts have no provenance metadata.",
                "Record confidence, freshness, provenance, and approval.",
            )
        )
    else:
        findings.extend(
            _fact_metadata_findings(
                path="table.metadata",
                approved=metadata.approved,
                confidence=metadata.confidence,
                freshness=metadata.freshness,
                provenance_count=len(metadata.provenance),
                uncertainties=tuple(
                    (item.status, item.blocks_readiness)
                    for item in metadata.uncertainties
                ),
                policy=resolved_policy,
            )
        )

    findings.extend(
        _uncertainty_findings(
            "table.unresolved_uncertainties",
            tuple(
                (item.status, item.blocks_readiness)
                for item in layer.table.unresolved_uncertainties
            ),
        )
    )
    findings.extend(_canonical_timestamp_findings(layer, resolved_policy))

    if layer.metrics:
        for index, metric in enumerate(layer.metrics):
            findings.extend(_metric_readiness_findings(metric, index, resolved_policy))

        if resolved_policy.require_representative_metric_validation:
            if representative_metric is None:
                findings.append(
                    _finding(
                        "representative_metric_not_validated",
                        "metrics",
                        "Named metric validation has not been completed.",
                        "Run a safe metric validation against real data.",
                    )
                )
            elif representative_metric.status != "passed":
                findings.append(
                    _finding(
                        "representative_metric_not_approved",
                        f"metrics.{representative_metric.metric_name}",
                        "Named metric validation did not pass.",
                        "Resolve the validation findings and run the check again.",
                    )
                )

    ordered = tuple(
        sorted(findings, key=lambda item: (item.path, item.code, item.message))
    )
    return SemanticReadinessReport(
        semantic_layer_version=layer.version,
        status=(
            "blocked" if any(item.severity == "error" for item in ordered) else "ready"
        ),
        findings=ordered,
        representative_metric=representative_metric,
    )


def _canonical_timestamp_findings(
    layer: SemanticLayerV1, policy: SemanticReadinessPolicy
) -> list[SemanticValidationFinding]:
    timestamp_name = layer.table.canonical_timestamp
    if not timestamp_name:
        return []
    matching = [
        column
        for column in layer.columns
        if column.name.casefold() == timestamp_name.casefold()
    ]
    if not matching:
        return [
            _finding(
                "canonical_timestamp_column_missing",
                "table.canonical_timestamp",
                "The canonical timestamp does not match a semantic column.",
                "Select an existing timestamp column or add its semantic definition.",
            )
        ]
    column = matching[0]
    return _fact_metadata_findings(
        path=f"columns.{column.name}",
        approved=column.approved,
        confidence=column.confidence or "unknown",
        freshness=column.freshness or "unknown",
        provenance_count=len(column.provenance),
        uncertainties=tuple(
            (item.status, item.blocks_readiness) for item in column.uncertainties
        ),
        policy=policy,
    )


def _metric_readiness_findings(
    metric: SemanticMetric, index: int, policy: SemanticReadinessPolicy
) -> list[SemanticValidationFinding]:
    return _fact_metadata_findings(
        path=f"metrics.{index}.{metric.name}",
        approved=metric.approved,
        confidence=metric.confidence,
        freshness=metric.freshness,
        provenance_count=len(metric.provenance),
        uncertainties=tuple(
            (item.status, item.blocks_readiness) for item in metric.uncertainties
        ),
        policy=policy,
    )


def _fact_metadata_findings(
    *,
    path: str,
    approved: bool,
    confidence: str,
    freshness: str,
    provenance_count: int,
    uncertainties: tuple[tuple[str, bool], ...],
    policy: SemanticReadinessPolicy,
) -> list[SemanticValidationFinding]:
    findings: list[SemanticValidationFinding] = []
    if not approved:
        findings.append(
            _finding(
                "critical_fact_unapproved",
                path,
                "A readiness-critical semantic fact is not approved.",
                "Review and explicitly approve the fact.",
            )
        )
    if confidence not in policy.accepted_confidence:
        findings.append(
            _finding(
                "critical_fact_low_confidence",
                path,
                "A readiness-critical semantic fact lacks sufficient confidence.",
                "Collect evidence or administrator clarification to raise confidence.",
            )
        )
    if policy.require_current_facts and freshness != "current":
        findings.append(
            _finding(
                "critical_fact_not_current",
                path,
                "A readiness-critical semantic fact is stale or has unknown freshness.",
                "Refresh its evidence and record the new observation time.",
            )
        )
    if provenance_count == 0:
        findings.append(
            _finding(
                "critical_fact_provenance_missing",
                path,
                "A readiness-critical semantic fact has no evidence source.",
                "Record schema, profiler, administrator, or derivation provenance.",
            )
        )
    findings.extend(_uncertainty_findings(path, uncertainties))
    return findings


def _uncertainty_findings(
    path: str, uncertainties: tuple[tuple[str, bool], ...]
) -> list[SemanticValidationFinding]:
    findings: list[SemanticValidationFinding] = []
    for status, blocks_readiness in uncertainties:
        if status != "unresolved":
            continue
        findings.append(
            _finding(
                (
                    "blocking_semantic_uncertainty"
                    if blocks_readiness
                    else "semantic_uncertainty_open"
                ),
                path,
                "A semantic uncertainty remains unresolved.",
                "Obtain administrator clarification and record the resolution.",
                severity="error" if blocks_readiness else "warning",
            )
        )
    return findings


def _find_metric(layer: SemanticLayerV1, metric_name: str) -> SemanticMetric | None:
    normalized = metric_name.casefold()
    return next(
        (metric for metric in layer.metrics if metric.name.casefold() == normalized),
        None,
    )


def _values_match(
    formula_value: Decimal | None,
    reference_value: Decimal | None,
    policy: MetricValidationPolicy,
) -> bool:
    if formula_value is None or reference_value is None:
        return formula_value is reference_value
    delta = abs(formula_value - reference_value)
    allowed = max(
        policy.absolute_tolerance,
        abs(reference_value) * policy.relative_tolerance,
    )
    return delta <= allowed


def _evidence_fingerprint(
    request: MetricFormulaProbeRequest, evidence: MetricFormulaEvidence
) -> str:
    payload = {
        **request.model_dump(mode="json"),
        "evidence": evidence.model_dump(mode="json"),
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _metric_failure(
    metric_name: str,
    *,
    sql_safe: bool,
    finding: SemanticValidationFinding,
) -> MetricFormulaValidation:
    return MetricFormulaValidation(
        metric_name=metric_name,
        status="failed",
        sql_safe=sql_safe,
        result_matches=None,
        findings=(finding,),
    )


def _finding(
    code: str,
    path: str,
    message: str,
    next_action: str,
    *,
    severity: FindingSeverity = "error",
) -> SemanticValidationFinding:
    return SemanticValidationFinding(
        code=code,
        severity=severity,
        path=path,
        message=message,
        next_action=next_action,
    )


__all__ = [
    "MetricFormulaEvidence",
    "MetricFormulaEvidenceProbe",
    "MetricFormulaProbeRequest",
    "MetricFormulaSafetyValidator",
    "MetricFormulaValidation",
    "MetricValidationPolicy",
    "ScalarExpressionSafetyValidator",
    "SemanticReadinessPolicy",
    "SemanticReadinessReport",
    "SemanticValidationFinding",
    "validate_representative_metric",
    "validate_semantic_readiness",
]
