"""
MP-6a: the built-in table reproduces every daily_kpis scenario reference.

The generated rows are loaded into a temporary schema of the test database. Each
reference's SQL runs there with the table name swapped, and the existing comparison
(`verify_references`, tolerance from `match_result`) must find every stored reference
row.
"""

from __future__ import annotations

import asyncio
import json
import math
import uuid
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy.engine import make_url

from backend.evaluation.arms.references import (
    load_scenarios_from_dir,
    verify_references,
)
from backend.evaluation.model_check.data import (
    COLUMNS,
    TABLE,
    create_table_sql,
    generate_rows,
    quoted_relation,
)
from backend.evaluation.model_check.fixture import rewrite_table_references
from backend.evaluation.model_check.scenarios import LADDER_CASES
from backend.evaluation.model_check.setup import metadata_connect_kwargs
from backend.query.pool import QueryResult
from backend.shared.config import get_settings

SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "scenarios" / "daily_kpis"


class _SchemaPool:
    """
    `verify_references`' executor: runs each SQL against one schema, counting
    executions.
    """

    def __init__(self, conn: asyncpg.Connection, schema: str) -> None:
        self._conn = conn
        self._schema = schema
        self.executed = 0

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        **_: Any,
    ) -> QueryResult:
        swapped, count = rewrite_table_references(sql, schema=self._schema)
        assert count >= 1, f"reference does not name the daily_kpis table: {sql[:80]}"
        self.executed += 1
        rows = await self._conn.fetch(swapped)
        return QueryResult(rows=[dict(row) for row in rows])


async def _reproduce(
    schema: str,
) -> tuple[dict[str, list[str]], dict[str, int], float]:
    url = make_url(get_settings().database_url)
    conn = await asyncpg.connect(**metadata_connect_kwargs(url))
    try:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.execute(f'CREATE SCHEMA "{schema}"')
        await conn.execute(create_table_sql(schema))
        await conn.copy_records_to_table(
            TABLE,
            schema_name=schema,
            records=generate_rows(),
            columns=COLUMNS,
        )
        pool = _SchemaPool(conn, schema)
        mismatches: dict[str, list[str]] = {}
        executed: dict[str, int] = {}
        scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
        for scenario in scenarios:
            before = pool.executed
            found = await verify_references([scenario], pool)
            executed[scenario.scenario_id] = pool.executed - before
            if found:
                mismatches[scenario.scenario_id] = found
        # The one case with no stored reference rows is judged by its stated total:
        # August revenue (CPA + RS + SLS + adjustments) over non-manual rows.
        august_total = await conn.fetchval(
            f"SELECT sum(cpa + rs + sls + adj) FROM {quoted_relation(schema)}"
            " WHERE date >= '2026-08-01' AND date < '2026-09-01' AND NOT is_manual"
        )
        return mismatches, executed, float(august_total)
    finally:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.close()


@pytest.fixture(scope="module")
def reproduction() -> tuple[dict[str, list[str]], dict[str, int], float]:
    return asyncio.run(_reproduce(f"mc_ref_{uuid.uuid4().hex[:12]}"))


def test_every_daily_kpis_reference_reproduces_on_the_built_in_table(
    reproduction: tuple[dict[str, list[str]], dict[str, int], float],
) -> None:
    mismatches, _, _ = reproduction

    assert mismatches == {}, "\n".join(
        f"{case}: {'; '.join(found)}" for case, found in mismatches.items()
    )


def test_every_ladder_case_with_stored_references_ran_them(
    reproduction: tuple[dict[str, list[str]], dict[str, int], float],
) -> None:
    _, executed, _ = reproduction
    without_references = {"weekly-revenue-aug-total"}  # judged by its stated total

    for case in LADDER_CASES:
        if case in without_references:
            continue
        assert executed.get(case, 0) >= 1, f"{case} ran no reference"


def test_weekly_revenue_case_total_is_reproduced(
    reproduction: tuple[dict[str, list[str]], dict[str, int], float],
) -> None:
    """weekly-revenue-aug-total has no reference rows; its stated total must hold."""
    _, _, august_total = reproduction
    stated = [
        item["value"]
        for item in json.loads(
            (SCENARIOS_DIR / "weekly-revenue-aug-total.v1.json").read_text(
                encoding="utf-8"
            )
        )["checklist"][0]["values"]
    ]

    assert math.isclose(august_total, stated[0], rel_tol=0.005), (
        f"August total {august_total:,.2f} vs stated {stated[0]:,.2f}"
    )
