"""Authorized read-only evidence probe for Configurator metric validation."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal

from backend.query.dialect import Dialect
from backend.query.pool import SupportsQueryExecutor as SupportsMetricQueryExecutor
from backend.semantic.schema import MetricAggregation
from backend.semantic.validation import (
    MetricFormulaEvidence,
    MetricFormulaProbeRequest,
)


class CustomerMetricEvidenceProbe:
    """Compare a metric formula with an independently computed aggregate."""

    def __init__(
        self,
        *,
        executor: SupportsMetricQueryExecutor,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        dataset_id: uuid.UUID,
        relation: str,
        dialect: Dialect = Dialect.POSTGRESQL,
    ) -> None:
        self._executor = executor
        self._workspace_id = workspace_id
        self._connection_id = connection_id
        self._dataset_id = dataset_id
        self._relation = relation
        self._dialect = dialect

    async def observe(
        self, request: MetricFormulaProbeRequest
    ) -> MetricFormulaEvidence:
        numeric = self._dialect.adapter.numeric_cast
        bigint = self._dialect.adapter.count_cast
        if request.numerator_sql is not None and request.denominator_sql is not None:
            numerator = _aggregate_sql(
                request.numerator_aggregation, request.numerator_sql
            )
            denominator = _aggregate_sql(
                request.denominator_aggregation, request.denominator_sql
            )
            # validate_representative_metric checks each scalar with the
            # Dataset dialect. The Configurator passes a quoted relation and
            # the pool checks the full read. SQL parameters cannot hold expressions.
            reference_sql = (
                # nosemgrep: tainted-sql-string
                f"SELECT {numerator}{numeric} / NULLIF({denominator}, 0) "
                f"FROM {self._relation}"
            )
        else:
            reference_sql = _independent_reference_sql(
                request.expression_sql, self._relation, numeric
            )
        sql = (
            "SELECT "
            f"(SELECT ({request.expression_sql}) FROM {self._relation}) "
            "AS formula_value, "
            f"({reference_sql}) AS reference_value, "
            f"(SELECT COUNT(*){bigint} FROM {self._relation}) "
            "AS evaluated_row_count"
        )
        result = await self._executor.execute(
            self._workspace_id,
            self._connection_id,
            sql,
            purpose="validate_representative_metric",
            dataset_id=self._dataset_id,
        )
        if not result.rows:
            return MetricFormulaEvidence(
                formula_value=None,
                reference_value=None,
                evaluated_row_count=0,
                scope_summary={"scope": request.validation_scope},
            )

        row = result.rows[0]
        return MetricFormulaEvidence(
            formula_value=_decimal_or_none(row.get("formula_value")),
            reference_value=_decimal_or_none(row.get("reference_value")),
            evaluated_row_count=_int_or_zero(row.get("evaluated_row_count")),
            scope_summary={"scope": request.validation_scope},
        )


def _decimal_or_none(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _int_or_zero(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, (str, float, Decimal)):
        return int(value)
    return 0


def _aggregate_sql(aggregation: MetricAggregation, expression: str) -> str:
    if aggregation == "count_distinct":
        return f"COUNT(DISTINCT {expression})"
    return f"{aggregation.upper()}({expression})"


def _independent_reference_sql(expression_sql: str, relation: str, numeric: str) -> str:
    aggregate = re.fullmatch(
        r"(SUM|AVG|COUNT|MIN|MAX)\s*\(\s*(DISTINCT\b)?(.+)\)",
        expression_sql.strip(),
        flags=re.IGNORECASE | re.DOTALL,
    )
    if aggregate is None:
        raise ValueError(
            "Representative non-ratio metrics require COUNT, SUM, AVG, MIN, MAX, or "
            "approved numerator/denominator components."
        )
    function = aggregate.group(1).upper()
    distinct = "DISTINCT " if aggregate.group(2) else ""
    inner = aggregate.group(3).strip()
    if function == "COUNT" and inner == "*":
        return f"SELECT COUNT(1) FROM {relation}"
    # COUNT(reference_value) still skips NULL after the inner SELECT DISTINCT.
    reference = f"{function}(reference_value)"
    if function == "AVG":
        reference = f"SUM(reference_value){numeric} / NULLIF(COUNT(reference_value), 0)"
    return (
        f"SELECT {reference} FROM "
        f"(SELECT {distinct}({inner}) AS reference_value "
        f"FROM {relation}) AS evidence_rows"
    )


__all__ = ["CustomerMetricEvidenceProbe", "SupportsMetricQueryExecutor"]
