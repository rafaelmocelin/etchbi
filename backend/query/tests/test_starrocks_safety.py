from __future__ import annotations

import pytest
from sqlglot import exp

from backend.query.starrocks import reads_relation, validate_select_only
from backend.query.starrocks_safety import bounded_select
from backend.shared.errors import SafetyHarnessError


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT DATE_TRUNC('week', snapshot_date), SUM(clicks) "
        "FROM daily_kpis GROUP BY 1",
        "SELECT multi_distinct_count(site_id) FROM daily_kpis",
        "WITH days AS (SELECT * FROM daily_kpis) SELECT * FROM days",
        "SELECT 1 UNION ALL SELECT 2",
        "SELECT 'literal with /*+ and ;' AS `label;` -- ordinary comment\n;",
        "SELECT * FROM TABLE(generate_series(1, 3))",
        "SELECT * FROM (daily_kpis a JOIN dates d ON a.day = d.day)",
    ],
)
def test_accepts_native_starrocks_reads(sql: str) -> None:
    assert isinstance(validate_select_only(sql), exp.Query)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "SELECT 1; SELECT 2",
        "SET query_timeout = 30",
        "INSERT INTO example SELECT 1",
        "EXPLAIN SELECT * FROM example",
        "WITH cte AS (DELETE FROM example) SELECT * FROM cte",
        "SELECT * FROM example FOR UPDATE",
        "SELECT * FROM example INTO OUTFILE 'unused'",
        "SELECT @value := 1",
        "SELECT /*+ SET_VAR(query_timeout = 30) */ 1",
        "SELECT /*! comment */ 1",
        "SELECT /*M! comment */ 1",
        "SELECT SLEEP(1)",
        "SELECT COALESCE(LOAD_FILE('unused'), 'empty')",
        "SELECT * FROM FILES('path' = 'unused')",
        "SELECT customer_function(1)",
        "SELECT catalog.customer_function(1)",
        "SELECT * FROM (daily_kpis a JOIN dates d ON SLEEP(1))",
    ],
)
def test_rejects_unsafe_sql_without_logging_it(
    sql: str, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(SafetyHarnessError):
        validate_select_only(sql)
    assert not caplog.records


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (
            "SELECT id FROM t ORDER BY id DESC -- note",
            "SELECT id FROM t ORDER BY id DESC\nLIMIT 10001",
        ),
        ("SELECT id FROM t LIMIT 0;", "SELECT id FROM t LIMIT 0"),
        ("SELECT id FROM t LIMIT 00005", "SELECT id FROM t LIMIT 00005"),
        (
            "SELECT id FROM t LIMIT 15000 OFFSET 6",
            "SELECT id FROM t LIMIT 10001 OFFSET 6",
        ),
        ("SELECT id FROM t LIMIT 6, 15000", "SELECT id FROM t LIMIT 6, 10001"),
        ("(SELECT id FROM t LIMIT 15000)", "(SELECT id FROM t LIMIT 10001)"),
        (
            "SELECT 1 UNION ALL SELECT 2 LIMIT 15000",
            "SELECT 1 UNION ALL SELECT 2 LIMIT 10001",
        ),
    ],
)
def test_caps_top_level_reads_without_reserializing_sql(
    sql: str, expected: str
) -> None:
    assert bounded_select(sql) == expected


@pytest.mark.parametrize(
    ("sql", "reads"),
    [
        ("SELECT * FROM `gold`.`daily_kpis`", True),
        ("SELECT * FROM default_catalog.gold.daily_kpis", True),
        ("SELECT * FROM daily_kpis", True),
        ("SELECT * FROM another_catalog.gold.daily_kpis", False),
        ("SELECT * FROM another_schema.daily_kpis", False),
        ("WITH daily_kpis AS (SELECT 1) SELECT * FROM daily_kpis", False),
        ("WITH unused AS (SELECT * FROM gold.daily_kpis) SELECT 1", False),
        ("WITH d AS (SELECT * FROM gold.daily_kpis) SELECT * FROM d", True),
        ("SELECT * FROM (SELECT * FROM gold.daily_kpis) AS d", True),
        ("SELECT 1 WHERE EXISTS (SELECT 1 FROM gold.daily_kpis)", True),
        ("SELECT 1 UNION ALL SELECT 1 FROM gold.daily_kpis", True),
        ("SELECT * FROM (gold.daily_kpis a JOIN dates d ON a.day = d.day)", True),
        ("SELECT * FROM dates d LEFT SEMI JOIN daily_kpis k ON d.day = k.day", True),
        ("SELECT 1; SELECT * FROM daily_kpis", False),
    ],
)
def test_reads_relation_resolves_physical_tables(sql: str, reads: bool) -> None:
    assert reads_relation(sql, schema_name="gold", table_name="daily_kpis") is reads
