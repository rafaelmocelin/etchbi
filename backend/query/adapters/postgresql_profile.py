"""Read PostgreSQL table statistics, including for installed file snapshots."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.query.adapters.profile import (
    SAMPLE_LIMIT,
    ColumnProfile,
    ProfilingResult,
    ReadRows,
)
from backend.query.identifiers import quoted_relation

TOP_K = 10


async def profile(schema: str, table: str, read: ReadRows) -> ProfilingResult:
    return _assemble(
        await read(_columns_sql(schema, table)),
        await read(_row_count_sql(schema, table)),
        await read(_stats_sql(schema, table)),
        await read(_sample_sql(schema, table)),
    )


def _esc_literal(value: str) -> str:
    return value.replace("'", "''")


def _columns_sql(schema: str, table: str) -> str:
    s, t = _esc_literal(schema), _esc_literal(table)
    return (
        "SELECT a.attname AS column_name,"
        " pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type"
        " FROM pg_catalog.pg_attribute a"
        " JOIN pg_catalog.pg_class c ON c.oid = a.attrelid"
        " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
        f" WHERE n.nspname = '{s}'"
        f" AND c.relname = '{t}'"
        " AND a.attnum > 0"
        " AND NOT a.attisdropped"
        " ORDER BY a.attnum"
    )


def _row_count_sql(schema: str, table: str) -> str:
    s, t = _esc_literal(schema), _esc_literal(table)
    return (
        "SELECT reltuples::bigint AS row_count"
        " FROM pg_catalog.pg_class c"
        " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
        f" WHERE n.nspname = '{s}'"
        f" AND c.relname = '{t}'"
    )


def _stats_sql(schema: str, table: str) -> str:
    s, t = _esc_literal(schema), _esc_literal(table)
    # pg_stats exposes most_common_vals and histogram_bounds as anyarray — a
    # polymorphic pseudo-type asyncpg cannot resolve at prepare time. Casting
    # to text produces the Postgres array-literal representation ({a,b,c})
    # which we parse back to a list in _assemble. Adding LIMIT prevents
    # CustomerPool from wrapping the query in a subquery.
    return (
        "SELECT attname, null_frac, n_distinct,"
        " most_common_vals::text AS most_common_vals,"
        " most_common_freqs,"
        " histogram_bounds::text AS histogram_bounds"
        " FROM pg_stats"
        f" WHERE schemaname = '{s}'"
        f" AND tablename = '{t}'"
        " LIMIT 10000"
    )


def _sample_sql(schema: str, table: str) -> str:
    return f"SELECT * FROM {quoted_relation(schema, table)} LIMIT {SAMPLE_LIMIT}"


# ── assembly ──────────────────────────────────────────────────────────────────


def _parse_pg_array(text: str) -> list[str]:
    """Parse a PostgreSQL array literal like {a,"b c",d} into a list of strings."""
    text = text.strip()
    if not (text.startswith("{") and text.endswith("}")):
        return []
    inner = text[1:-1]
    if not inner:
        return []
    items: list[str] = []
    buf: list[str] = []
    in_quotes = False
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch == '"' and not in_quotes:
            in_quotes = True
        elif ch == '"' and in_quotes:
            if i + 1 < len(inner) and inner[i + 1] == '"':
                buf.append('"')
                i += 1
            else:
                in_quotes = False
        elif ch == "," and not in_quotes:
            items.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    items.append("".join(buf))
    return [v for v in items if v != "NULL"]


def _assemble(
    column_rows: list[dict[str, object]],
    row_count_rows: list[dict[str, object]],
    stats_rows: list[dict[str, object]],
    sample_rows: list[dict[str, object]],
) -> ProfilingResult:
    # reltuples=-1 means the table has never been ANALYZEd; treat as 0.
    row_count_value = row_count_rows[0].get("row_count", 0) if row_count_rows else 0
    row_count = max(
        0,
        int(row_count_value) if isinstance(row_count_value, (int, float, str)) else 0,
    )

    stats_by_col: dict[str, dict[str, object]] = {
        str(row["attname"]): row for row in stats_rows
    }

    columns: list[ColumnProfile] = []
    for col_row in column_rows:
        col_name = str(col_row["column_name"])
        col_type = str(col_row["data_type"])
        stats = stats_by_col.get(col_name, {})

        null_frac_value = stats.get("null_frac") or 0.0
        null_frac = (
            float(null_frac_value)
            if isinstance(null_frac_value, (int, float, str))
            else 0.0
        )
        n_distinct_value = stats.get("n_distinct") or 0.0
        n_distinct = (
            float(n_distinct_value)
            if isinstance(n_distinct_value, (int, float, str))
            else 0.0
        )

        mcv = stats.get("most_common_vals")
        mcv_items = (
            _parse_pg_array(mcv)
            if isinstance(mcv, str)
            else ([str(v) for v in list(mcv)] if isinstance(mcv, (list, tuple)) else [])
        )
        top_values: list[str] = mcv_items[:TOP_K]

        hb = stats.get("histogram_bounds")
        hb_items = (
            _parse_pg_array(hb)
            if isinstance(hb, str)
            else ([str(v) for v in list(hb)] if isinstance(hb, (list, tuple)) else [])
        )
        if len(hb_items) >= 2:
            min_value: str | None = hb_items[0]
            max_value: str | None = hb_items[-1]
        else:
            min_value = None
            max_value = None

        columns.append(
            ColumnProfile(
                name=col_name,
                data_type=col_type,
                nullable_fraction=null_frac,
                n_distinct=n_distinct,
                top_values=top_values,
                min_value=min_value,
                max_value=max_value,
            )
        )

    return ProfilingResult(
        row_count=row_count,
        column_count=len(columns),
        columns=columns,
        sample_rows=sample_rows,
        profiled_at=datetime.now(UTC).isoformat(),
    )
