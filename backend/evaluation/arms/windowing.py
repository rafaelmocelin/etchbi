"""Re-running a view with the dataset table cut to the scenario's window.

`views_within_period` asks whether a view reads only rows inside the selected
period (and the previous one). The answer is behavioural, not textual: execute
the view as written, execute it again with every reference to the dataset table
replaced by a date-filtered subquery, and compare the rows. A view that reads
outside the window returns different rows once the outside is cut away.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.evaluation.arms.references import SupportsQueryExecutor, _json_safe_rows
from backend.evaluation.arms.schema import (
    ArmScenario,
    DatasetTable,
    WindowedResult,
)
from backend.query.dialect import Dialect
from backend.query.period_slots import FixedPeriod, resolve_window
from backend.query.predicate_injector import Predicate


def scenario_window(scenario: ArmScenario) -> tuple[date, date]:
    """`[start, end)` covering the period and its previous period.

    Every report view compares the selected period with the previous one, and
    the instructions give a chat answer the same comparison by default, so
    reading the previous period is inside the window. A scenario that declares
    `previous` uses it; otherwise it is the equal-length previous period the
    Period control computes (`period_slots.resolve_window`).
    """
    if scenario.period is None:
        raise ValueError(f"scenario {scenario.scenario_id} declares no period")
    previous_start = (
        scenario.previous.start
        if scenario.previous is not None
        else resolve_window(
            FixedPeriod(start=scenario.period.start, end=scenario.period.end),
            scenario.period.end,
        ).previous_start
    )
    return min(scenario.period.start, previous_start), scenario.period.end


def restrict_to_window(
    sql: str,
    *,
    table: DatasetTable,
    date_column: str,
    start: date,
    end: date,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> tuple[str, int]:
    """`sql` with each reference to the dataset table cut to `[start, end)`.

    Returns the rewritten SQL and how many references were replaced. Each
    reference becomes `(SELECT * FROM <table> WHERE col >= start AND col < end)`
    under the reference's own alias (or the table name when it had none).
    """
    return dialect.adapter.restrict_reads(
        sql,
        [
            Predicate(date_column, ">=", start.isoformat()),
            Predicate(date_column, "<", end.isoformat()),
        ],
        table_name=table.table_name,
        schema_name=table.schema_name,
    )


def _normalize_value(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return str(value)
        if number == number.to_integral_value():
            return str(int(number))
        return f"{float(number):.12g}"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def rows_equivalent(
    left: Sequence[dict[str, Any]], right: Sequence[dict[str, Any]]
) -> bool:
    """Same multiset of rows, comparing numbers by value rather than type."""
    if len(left) != len(right):
        return False

    def keyed(rows: Sequence[dict[str, Any]]) -> Counter[tuple[Any, ...]]:
        return Counter(
            tuple((name, repr(_normalize_value(row[name]))) for name in sorted(row))
            for row in rows
        )

    return keyed(left) == keyed(right)


async def run_windowed(
    scenario: ArmScenario,
    designated_sql: Sequence[str],
    pool: SupportsQueryExecutor,
) -> list[WindowedResult]:
    """Re-run each designated view with the dataset table cut to the window."""
    start, end = scenario_window(scenario)
    dialect = Dialect.of(scenario.dataset)
    ws_id = uuid.UUID(scenario.dataset.workspace_id)
    conn_id = uuid.UUID(scenario.dataset.connection_id)
    results: list[WindowedResult] = []
    for sql in designated_sql:
        if not sql:
            continue
        try:
            windowed_sql, replaced = restrict_to_window(
                sql,
                table=scenario.table,
                date_column=scenario.date_column,
                start=start,
                end=end,
                dialect=dialect,
            )
            res = await pool.execute(
                ws_id,
                conn_id,
                windowed_sql,
                purpose="evaluation_window",
                dataset_id=uuid.UUID(scenario.dataset.dataset_id),
            )
            rows = _json_safe_rows(res.rows)
            results.append(
                WindowedResult(
                    sql=sql,
                    windowed_sql=windowed_sql,
                    references_replaced=replaced,
                    rows=rows,
                    row_count=len(rows),
                )
            )
        except Exception as exc:
            results.append(WindowedResult(sql=sql, error=str(exc)))
    return results
