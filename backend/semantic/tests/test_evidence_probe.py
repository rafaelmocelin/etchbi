from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from backend.query.dialect import Dialect
from backend.query.pool import QueryResult
from backend.semantic.evidence_probe import CustomerMetricEvidenceProbe
from backend.semantic.validation import MetricAggregation, MetricFormulaProbeRequest


class RecordingExecutor:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, str]] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult:
        self.calls.append((sql, purpose))
        return QueryResult(rows=self.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize(
    ("numerator", "denominator", "left", "right"),
    [
        ("sum", "sum", "SUM(conversions)", "SUM(clicks)"),
        ("count_distinct", "count", "COUNT(DISTINCT conversions)", "COUNT(clicks)"),
        ("min", "max", "MIN(conversions)", "MAX(clicks)"),
        ("sum", "count_distinct", "SUM(conversions)", "COUNT(DISTINCT clicks)"),
    ],
)
async def test_observes_formula_and_independent_ratio_aggregates(
    dialect: Dialect,
    numerator: MetricAggregation,
    denominator: MetricAggregation,
    left: str,
    right: str,
) -> None:
    executor = RecordingExecutor(
        [
            {
                "formula_value": Decimal("0.25"),
                "reference_value": Decimal("0.25"),
                "evaluated_row_count": 40,
            }
        ]
    )
    relation = dialect.relation("sales", "daily_conversion")
    probe = CustomerMetricEvidenceProbe(
        executor=executor,
        workspace_id=uuid.uuid4(),
        connection_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        relation=relation,
        dialect=dialect,
    )

    numeric = dialect.adapter.numeric_cast
    if dialect is Dialect.POSTGRESQL:
        assert numeric == "::numeric"
    formula = f"SUM(conversions){numeric} / NULLIF(SUM(clicks), 0)"
    evidence = await probe.observe(
        MetricFormulaProbeRequest(
            metric_name="conversion_rate",
            expression_sql=formula,
            numerator_sql="conversions",
            denominator_sql="clicks",
            numerator_aggregation=numerator,
            denominator_aggregation=denominator,
            validation_scope="full-dataset",
        )
    )

    assert evidence.formula_value == Decimal("0.25")
    assert evidence.reference_value == Decimal("0.25")
    assert evidence.evaluated_row_count == 40
    sql, purpose = executor.calls[0]
    assert purpose == "validate_representative_metric"
    dialect.check(sql)
    reference = f"{left}{numeric} / NULLIF({right}, 0)"
    assert f"(SELECT ({formula}) FROM {relation}) AS formula_value" in sql
    assert f"(SELECT {reference} FROM {relation}) AS reference_value" in sql
    if dialect is Dialect.STARROCKS:
        assert "::" not in sql


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize(
    ("formula", "reference"),
    [
        ("COUNT(*)", "SELECT COUNT(1) FROM"),
        (
            "COUNT(distinct_visitors)",
            "SELECT COUNT(reference_value) FROM (SELECT (distinct_visitors)",
        ),
        (
            "count( distinct lower(customer) )",
            "SELECT COUNT(reference_value) FROM (SELECT DISTINCT (lower(customer))",
        ),
        ("MIN(amount)", "SELECT MIN(reference_value) FROM (SELECT (amount)"),
        ("MAX(amount)", "SELECT MAX(reference_value) FROM (SELECT (amount)"),
        ("SUM(amount)", "SELECT SUM(reference_value) FROM (SELECT (amount)"),
        ("AVG(amount)", "NULLIF(COUNT(reference_value), 0) FROM (SELECT (amount)"),
    ],
)
async def test_observes_standalone_aggregate(
    dialect: Dialect, formula: str, reference: str
) -> None:
    executor = RecordingExecutor(
        [{"formula_value": 12, "reference_value": 12, "evaluated_row_count": 12}]
    )
    probe = CustomerMetricEvidenceProbe(
        executor=executor,
        workspace_id=uuid.uuid4(),
        connection_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        relation=dialect.relation("public", "orders"),
        dialect=dialect,
    )

    evidence = await probe.observe(
        MetricFormulaProbeRequest(
            metric_name="orders",
            expression_sql=formula,
            validation_scope="full-dataset",
        )
    )

    assert evidence.formula_value == Decimal("12")
    assert evidence.reference_value == Decimal("12")
    sql, _purpose = executor.calls[0]
    dialect.check(sql)
    assert f"(SELECT ({formula}) FROM" in sql
    assert reference in sql
