"""Native StarRocks examples for the versioned, fixed skills."""

from typing import Any

CONTROL_LANGUAGE = "native StarRocks"
_VERSION = "starrocks-v1"


def instruction_version(base: str) -> str:
    return f"{base}|{_VERSION}"


def answer_instructions(body: str) -> str:
    # The versioned answer skills share these two SQL examples.
    return (
        body.replace("PostgreSQL table", "StarRocks table")
        .replace(
            '`FROM "public"."sales.orders"`. An unquoted name with a dot is '
            "read as schema.table and fails.",
            "Use backticks around identifiers, as in `` FROM `sales`.`orders` ``. "
            "Use single quotes for strings.",
        )
        .replace(
            "`SUM(revenue) FILTER (WHERE order_date >= DATE '2026-03-01')` "
            "for March, and the matching\n"
            "  filter for February.\n"
            "  A `FILTER` applies only to the aggregate right before it, so "
            "repeat it on every term of a sum.",
            "`SUM(CASE WHEN order_date >= DATE '2026-03-01' THEN revenue END)` "
            "for March and the matching condition for February. Apply the "
            "condition to each term. Use `DATE_SUB(d, INTERVAL 1 DAY)` for "
            "date arithmetic and `CAST(value AS DOUBLE)` for a numeric cast.",
        )
    )


_STARROCKS_PROFILE = """**Referencing the table.** Copy the exact relation from
`Query exactly` in Dataset knowledge. Write one native StarRocks SELECT at a
time. Substitute that relation for `` `sales`.`orders` `` in these examples.
Use backticks for identifiers and single quotes for strings.

### Inventory and sample

Start with the supplied column names, types and profile. If needed, inspect
`information_schema.columns` using the actual database and table as string
literals. The tool accepts a complete SQL string without bind parameters.

```sql
SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE
FROM information_schema.columns
WHERE TABLE_SCHEMA = 'sales' AND TABLE_NAME = 'orders'
ORDER BY ORDINAL_POSITION
```

Inspect up to 20 rows. A limited sample may be biased.

```sql
SELECT * FROM `sales`.`orders` LIMIT 20
```

### Distributions

Batch missing column statistics. On large tables start with a bounded
subquery and label the results as sampled. NDV is an estimate.

```sql
SELECT COUNT(*) AS n, COUNT(*) - COUNT(status) AS missing_status,
       NDV(status) AS estimated_status_count,
       MIN(order_date) AS first_day, MAX(order_date) AS last_day
FROM `sales`.`orders`
```

Check likely categories with a grouped query, one column at a time.

```sql
SELECT status, COUNT(*) AS n FROM `sales`.`orders`
GROUP BY status ORDER BY n DESC LIMIT 20
```

"""

_STARROCKS_FRESHNESS = """**Statistics quality.** Set `stats_freshness` to
`full` for complete statistics, `partial` when some columns lack statistics,
or `sample_only` when only a sample is available. Identify estimates and gaps
in `notes_for_insight_agent` and lower confidence for sample-only claims.

"""


def configurator_instructions(body: str) -> str:
    # Keep the business questions, output shape and examples of approved facts
    # in one skill. Only its catalog, sampling and statistics guidance varies.
    start = body.index("**Referencing the table.**")
    end = body.index("### 1f. Targeted exploration", start)
    freshness = body.index("**Statistics quality flag", end)
    resume = body.index("**What NOT to write:**", freshness)
    native = (
        body[:start]
        + _STARROCKS_PROFILE
        + body[end:freshness]
        + _STARROCKS_FRESHNESS
        + body[resume:]
    )
    return (
        native.replace("PostgreSQL table", "StarRocks table")
        .replace("SUM(clicks)::numeric", "SUM(clicks)")
        .replace("`TABLESAMPLE SYSTEM (1)`", "a subquery with `LIMIT 10000`")
    )


def describe_tools(answer_tools: list[dict[str, Any]]) -> None:
    for entry in answer_tools:
        tool = entry["toolSpec"]
        if tool["name"] == "run_sql":
            tool["inputSchema"]["json"]["properties"]["sql"]["description"] = (
                "The native StarRocks query to execute."
            )
            tool["description"] = tool["description"].replace(
                "x::numeric / SUM(x) OVER ()", "x / NULLIF(SUM(x) OVER (), 0)"
            )
        elif tool["name"] == "submit_report":
            tool["description"] = tool["description"].replace(
                "{{period_end}} - INTERVAL '1 month'",
                "DATE_SUB({{period_end}}, INTERVAL 1 MONTH)",
            )


def rejected_query(suffix: str) -> str:
    return (
        f"RUN_SQL_ERROR: StarRocks rejected the query.{suffix} "
        "Use the exact Dataset relation with backticks. Check column names "
        "and use native StarRocks syntax, then try again."
    )
