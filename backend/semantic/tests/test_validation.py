from __future__ import annotations

from decimal import Decimal

import pytest

from backend.semantic.schema import SemanticLayerV1, SemanticUncertainty
from backend.semantic.validation import (
    MetricFormulaEvidence,
    MetricFormulaProbeRequest,
    MetricFormulaValidation,
    MetricValidationPolicy,
    SemanticReadinessPolicy,
    validate_representative_metric,
    validate_semantic_readiness,
)


class StubEvidenceProbe:
    def __init__(self, evidence: MetricFormulaEvidence) -> None:
        self.evidence = evidence
        self.requests: list[MetricFormulaProbeRequest] = []

    async def observe(
        self, request: MetricFormulaProbeRequest
    ) -> MetricFormulaEvidence:
        self.requests.append(request)
        return self.evidence


class FailingEvidenceProbe:
    async def observe(
        self, request: MetricFormulaProbeRequest
    ) -> MetricFormulaEvidence:
        raise RuntimeError("connection string with secret")


class RejectingSafetyValidator:
    def validate(self, expression_sql: str) -> None:
        raise ValueError("unsafe")


def _ready_layer() -> SemanticLayerV1:
    return SemanticLayerV1.model_validate(
        {
            "version": 1,
            "table": {
                "purpose": "Daily acquisition performance",
                "grain": "One row per site and reporting day",
                "canonical_timestamp": "reporting_day",
                "timezone": "UTC",
                "population_notes": "Production acquisition traffic only",
                "metadata": {
                    "confidence": "high",
                    "freshness": "current",
                    "approved": True,
                    "provenance": [
                        {
                            "source": "administrator",
                            "source_id": "clarification-12",
                        }
                    ],
                },
            },
            "columns": [
                {
                    "name": "reporting_day",
                    "type": "date",
                    "confidence": "high",
                    "freshness": "current",
                    "approved": True,
                    "provenance": [
                        {
                            "source": "schema",
                            "source_id": "public.daily_acquisition.reporting_day",
                        }
                    ],
                }
            ],
            "metrics": [
                {
                    "name": "conversion_rate",
                    "expression_sql": (
                        "SUM(conversions)::numeric / NULLIF(SUM(clicks), 0)"
                    ),
                    "format": "percent",
                    "aggregation_behavior": "ratio",
                    "numerator": {
                        "expression_sql": "conversions",
                        "aggregation": "sum",
                    },
                    "denominator": {
                        "expression_sql": "clicks",
                        "aggregation": "sum",
                    },
                    "confidence": "high",
                    "freshness": "current",
                    "approved": True,
                    "provenance": [
                        {
                            "source": "validated_derivation",
                            "source_id": "metric-check-42",
                        }
                    ],
                }
            ],
        }
    )


def _passed_validation() -> MetricFormulaValidation:
    return MetricFormulaValidation(
        metric_name="conversion_rate",
        status="passed",
        sql_safe=True,
        result_matches=True,
        formula_value=Decimal("0.25"),
        reference_value=Decimal("0.25"),
        evaluated_row_count=200,
        evidence_fingerprint="a" * 64,
        findings=(),
    )


@pytest.mark.asyncio
async def test_validates_ratio_formula_against_independent_evidence() -> None:
    layer = _ready_layer()
    probe = StubEvidenceProbe(
        MetricFormulaEvidence(
            formula_value=Decimal("0.25"),
            reference_value=Decimal("0.25"),
            evaluated_row_count=200,
            scope_summary={"period": "last_complete_month"},
        )
    )

    result = await validate_representative_metric(
        layer,
        metric_name="CONVERSION_RATE",
        validation_scope="last-complete-month",
        evidence_probe=probe,
    )

    assert result.status == "passed"
    assert result.sql_safe is True
    assert result.result_matches is True
    assert len(result.evidence_fingerprint or "") == 64
    assert probe.requests == [
        MetricFormulaProbeRequest(
            metric_name="conversion_rate",
            expression_sql=("SUM(conversions)::numeric / NULLIF(SUM(clicks), 0)"),
            numerator_sql="conversions",
            denominator_sql="clicks",
            validation_scope="last-complete-month",
        )
    ]

    metric = layer.metrics[0]
    assert metric.numerator and metric.denominator
    metric.numerator.aggregation = "count_distinct"
    metric.denominator.aggregation = "count"
    changed = await validate_representative_metric(
        layer,
        metric_name=metric.name,
        validation_scope="last-complete-month",
        evidence_probe=probe,
    )

    assert probe.requests[-1].numerator_aggregation == "count_distinct"
    assert probe.requests[-1].denominator_aggregation == "count"
    assert changed.status == "passed"
    assert result.evidence_fingerprint != changed.evidence_fingerprint


@pytest.mark.asyncio
async def test_evidence_fingerprint_is_deterministic_and_scope_sensitive() -> None:
    evidence = MetricFormulaEvidence(
        formula_value=Decimal("0.25"),
        reference_value=Decimal("0.25"),
        evaluated_row_count=200,
        scope_summary={"month": "2026-06", "complete": True},
    )
    layer = _ready_layer()

    first = await validate_representative_metric(
        layer,
        metric_name="conversion_rate",
        validation_scope="month:2026-06",
        evidence_probe=StubEvidenceProbe(evidence),
    )
    repeated = await validate_representative_metric(
        layer,
        metric_name="conversion_rate",
        validation_scope="month:2026-06",
        evidence_probe=StubEvidenceProbe(evidence),
    )
    other_scope = await validate_representative_metric(
        layer,
        metric_name="conversion_rate",
        validation_scope="month:2026-05",
        evidence_probe=StubEvidenceProbe(evidence),
    )

    assert first.evidence_fingerprint == repeated.evidence_fingerprint
    assert first.evidence_fingerprint != other_scope.evidence_fingerprint


@pytest.mark.asyncio
async def test_rejects_unsafe_formula_before_evidence_probe() -> None:
    probe = StubEvidenceProbe(
        MetricFormulaEvidence(
            formula_value=Decimal("1"),
            reference_value=Decimal("1"),
            evaluated_row_count=1,
        )
    )

    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="conversion_rate",
        validation_scope="representative",
        evidence_probe=probe,
        safety_validator=RejectingSafetyValidator(),
    )

    assert result.status == "failed"
    assert result.sql_safe is False
    assert result.findings[0].code == "unsafe_metric_formula"
    assert probe.requests == []


@pytest.mark.asyncio
async def test_default_safety_gate_rechecks_legacy_unvalidated_metric() -> None:
    layer = _ready_layer()
    unsafe_metric = layer.metrics[0].model_copy(
        update={"expression_sql": "(SELECT count(*) FROM private.users)"}
    )
    legacy_layer = layer.model_copy(update={"metrics": [unsafe_metric]})
    probe = StubEvidenceProbe(
        MetricFormulaEvidence(
            formula_value=Decimal("1"),
            reference_value=Decimal("1"),
            evaluated_row_count=1,
        )
    )

    result = await validate_representative_metric(
        legacy_layer,
        metric_name="conversion_rate",
        validation_scope="representative",
        evidence_probe=probe,
    )

    assert result.status == "failed"
    assert result.sql_safe is False
    assert probe.requests == []


@pytest.mark.asyncio
async def test_fails_when_formula_and_reference_results_disagree() -> None:
    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="conversion_rate",
        validation_scope="representative",
        evidence_probe=StubEvidenceProbe(
            MetricFormulaEvidence(
                formula_value=Decimal("0.20"),
                reference_value=Decimal("0.25"),
                evaluated_row_count=200,
            )
        ),
    )

    assert result.status == "failed"
    assert result.result_matches is False
    assert result.findings[0].code == "metric_result_mismatch"
    assert "0.20" not in result.findings[0].message


@pytest.mark.asyncio
async def test_tolerance_can_accept_expected_numeric_rounding() -> None:
    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="conversion_rate",
        validation_scope="representative",
        evidence_probe=StubEvidenceProbe(
            MetricFormulaEvidence(
                formula_value=Decimal("0.3333"),
                reference_value=Decimal("0.333333"),
                evaluated_row_count=3,
            )
        ),
        policy=MetricValidationPolicy(absolute_tolerance=Decimal("0.0001")),
    )

    assert result.status == "passed"


@pytest.mark.asyncio
async def test_empty_evidence_is_inconclusive_and_blocks_approval() -> None:
    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="conversion_rate",
        validation_scope="empty-month",
        evidence_probe=StubEvidenceProbe(
            MetricFormulaEvidence(
                formula_value=None,
                reference_value=None,
                evaluated_row_count=0,
            )
        ),
    )

    assert result.status == "inconclusive"
    assert result.result_matches is None
    assert result.findings[0].code == "metric_evidence_empty"


@pytest.mark.asyncio
async def test_probe_failure_is_sanitized_and_inconclusive() -> None:
    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="conversion_rate",
        validation_scope="representative",
        evidence_probe=FailingEvidenceProbe(),
    )

    assert result.status == "inconclusive"
    assert result.findings[0].code == "metric_evidence_unavailable"
    assert "secret" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_missing_representative_metric_never_invokes_probe() -> None:
    probe = StubEvidenceProbe(
        MetricFormulaEvidence(
            formula_value=Decimal("1"),
            reference_value=Decimal("1"),
            evaluated_row_count=1,
        )
    )

    result = await validate_representative_metric(
        _ready_layer(),
        metric_name="revenue",
        validation_scope="representative",
        evidence_probe=probe,
    )

    assert result.status == "failed"
    assert result.findings[0].code == "representative_metric_missing"
    assert probe.requests == []


def test_complete_approved_knowledge_with_passed_metric_is_ready() -> None:
    report = validate_semantic_readiness(
        _ready_layer(), representative_metric=_passed_validation()
    )

    assert report.status == "ready"
    assert report.ready is True
    assert report.semantic_layer_version == 1
    assert report.findings == ()


def test_missing_critical_fact_and_metadata_expose_next_actions() -> None:
    layer = SemanticLayerV1.model_validate(
        {
            "table": {"purpose": "Orders"},
            "columns": [],
            "metrics": [],
        }
    )

    report = validate_semantic_readiness(layer)

    assert report.status == "blocked"
    codes = {finding.code for finding in report.findings}
    assert "critical_fact_missing" in codes
    assert "critical_fact_metadata_missing" in codes
    assert "representative_metric_missing" not in codes
    assert all(finding.next_action for finding in report.findings)


def test_unapproved_stale_low_confidence_fact_without_provenance_blocks() -> None:
    layer = _ready_layer()
    metric = layer.metrics[0].model_copy(
        update={
            "approved": False,
            "confidence": "low",
            "freshness": "stale",
            "provenance": [],
        }
    )

    report = validate_semantic_readiness(
        layer.model_copy(update={"metrics": [metric]}),
        representative_metric=_passed_validation(),
    )

    metric_codes = {
        finding.code
        for finding in report.findings
        if finding.path.startswith("metrics.")
    }
    assert metric_codes == {
        "critical_fact_unapproved",
        "critical_fact_low_confidence",
        "critical_fact_not_current",
        "critical_fact_provenance_missing",
    }
    assert report.status == "blocked"


def test_blocking_and_nonblocking_uncertainties_have_distinct_severity() -> None:
    layer = _ready_layer()
    table = layer.table.model_copy(
        update={
            "unresolved_uncertainties": [
                SemanticUncertainty(
                    question="Do internal sites count?",
                    status="unresolved",
                    blocks_readiness=False,
                ),
                SemanticUncertainty(
                    question="Which timezone owns the reporting day?",
                    status="unresolved",
                    blocks_readiness=True,
                ),
            ]
        }
    )
    validated_layer = SemanticLayerV1.model_validate(
        layer.model_copy(update={"table": table}).model_dump()
    )

    report = validate_semantic_readiness(
        validated_layer, representative_metric=_passed_validation()
    )

    severities = {finding.code: finding.severity for finding in report.findings}
    assert severities["semantic_uncertainty_open"] == "warning"
    assert severities["blocking_semantic_uncertainty"] == "error"
    assert report.status == "blocked"


def test_nonblocking_uncertainty_remains_inspectable_without_blocking() -> None:
    layer = _ready_layer()
    metric = layer.metrics[0].model_copy(
        update={
            "uncertainties": [
                SemanticUncertainty(
                    question="Should this metric get another alias?",
                    status="unresolved",
                    blocks_readiness=False,
                )
            ]
        }
    )
    validated_layer = SemanticLayerV1.model_validate(
        layer.model_copy(update={"metrics": [metric]}).model_dump()
    )

    report = validate_semantic_readiness(
        validated_layer, representative_metric=_passed_validation()
    )

    assert report.status == "ready"
    assert report.findings[0].code == "semantic_uncertainty_open"
    assert report.findings[0].severity == "warning"


def test_canonical_timestamp_must_resolve_to_approved_provenance_column() -> None:
    layer = _ready_layer().model_copy(update={"columns": []})

    report = validate_semantic_readiness(
        layer, representative_metric=_passed_validation()
    )

    assert report.status == "blocked"
    assert any(
        finding.code == "canonical_timestamp_column_missing"
        for finding in report.findings
    )


def test_failed_or_absent_metric_validation_blocks_readiness() -> None:
    absent = validate_semantic_readiness(_ready_layer())
    failed_validation = _passed_validation().model_copy(
        update={"status": "failed", "result_matches": False}
    )
    failed = validate_semantic_readiness(
        _ready_layer(), representative_metric=failed_validation
    )

    assert absent.status == "blocked"
    assert any(
        item.code == "representative_metric_not_validated" for item in absent.findings
    )
    assert failed.status == "blocked"
    assert any(
        item.code == "representative_metric_not_approved" for item in failed.findings
    )


def test_complete_knowledge_without_metrics_is_ready() -> None:
    report = validate_semantic_readiness(
        _ready_layer().model_copy(update={"metrics": []})
    )

    assert report.status == "ready"
    assert report.ready is True
    assert report.findings == ()


def test_policy_can_skip_live_metric_probe_when_metrics_exist() -> None:
    report = validate_semantic_readiness(
        _ready_layer(),
        policy=SemanticReadinessPolicy(require_representative_metric_validation=False),
    )

    assert report.status == "ready"
    assert report.findings == ()
