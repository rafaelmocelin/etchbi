"""StarRocks SQL safety and execution limits."""

from __future__ import annotations

from collections.abc import Iterator

from sqlglot import Dialect, exp
from sqlglot.errors import ErrorLevel, SqlglotError
from sqlglot.optimizer.scope import Scope, build_scope
from sqlglot.parsers.starrocks import StarRocksParser
from sqlglot.tokenizer_core import TokenType

from backend.query.adapters.reader import ROW_LIMIT_SENTINEL
from backend.shared.errors import ParameterInjectionError, SafetyHarnessError

_DIALECT = Dialect.get_or_raise("starrocks")
_QUERY_TYPES = (exp.Select, exp.SetOperation, exp.Subquery)
_BLOCKED_NODES = (
    exp.Command,
    exp.DDL,
    exp.DML,
    exp.Hint,
    exp.Into,
    exp.Lock,
    exp.Parameter,
    exp.Placeholder,
    exp.PropertyEQ,
    exp.SessionParameter,
)
# Recognized parser functions with effects outside ordinary SQL evaluation.
_BLOCKED_FUNCTIONS = frozenset(
    {
        "benchmark",
        "current_setting",
        "files",
        "get_lock",
        "http_get",
        "load_file",
        "pg_sleep",
        "read_csv",
        "read_json",
        "read_parquet",
        "release_all_locks",
        "release_lock",
        "set_config",
        "sleep",
    }
)
# StarRocks built-ins that SQLGlot may represent as opaque function calls. An
# unrecognized call could resolve to a UDF, so only admit explicit built-ins.
_ANONYMOUS_BUILTINS = frozenset(
    {
        "approx_count_distinct",
        "array_avg",
        "array_contains",
        "array_distinct",
        "array_length",
        "array_sort",
        "array_sum",
        "bitmap_count",
        "bitmap_union",
        "bitmap_union_count",
        "cardinality",
        "convert_tz",
        "current_version",
        "date_slice",
        "days_add",
        "days_sub",
        "dense_rank",
        "element_at",
        "generate_series",
        "group_concat",
        "hll_cardinality",
        "hll_union_agg",
        "ifnull",
        "json_query",
        "lag",
        "lead",
        "max_by",
        "min_by",
        "months_add",
        "months_sub",
        "multi_distinct_count",
        "multi_distinct_sum",
        "ndv",
        "now",
        "percentile_approx",
        "percentile_cont",
        "percentile_disc",
        "regexp_extract",
        "regexp_replace",
        "row_number",
        "str_to_date",
        "str_to_jodatime",
        "time_slice",
        "timestampadd",
        "timestampdiff",
        "to_bitmap",
        "unnest",
        "weeks_add",
        "weeks_sub",
        "years_add",
        "years_sub",
    }
)


class _ReadParser(StarRocksParser):
    def _warn_unsupported(self) -> None:
        # The default fallback logs the submitted SQL text.
        raise SafetyHarnessError("Unsupported StarRocks SQL syntax.")


def validate_select_only(sql: str) -> exp.Query:
    """Accept one StarRocks SELECT, including CTEs and set operations."""
    query, _ = _parse_read(sql)
    return query


def validate_scalar_expression(expression_sql: str) -> None:
    """A named metric is one expression over this Dataset, never its own query."""
    try:
        query = validate_select_only(f"SELECT {expression_sql} AS __etchbi_metric")
    except SafetyHarnessError as exc:
        raise ParameterInjectionError from exc
    if (
        not isinstance(query, exp.Select)
        or any(value for key, value in query.args.items() if key != "expressions")
        or len(query.expressions) != 1
        or query.expressions[0].alias != "__etchbi_metric"
        or query.expressions[0].find(exp.Query, exp.Table) is not None
        or any(node.comments for node in query.walk())
    ):
        raise ParameterInjectionError


def _parse_read(sql: str) -> tuple[exp.Query, int]:
    try:
        tokens = _DIALECT.tokenize(sql)
        statements = _ReadParser(dialect=_DIALECT).parse(tokens, sql)
    except (SqlglotError, RecursionError):
        raise SafetyHarnessError("Could not parse StarRocks SELECT SQL.") from None

    if len(statements) != 1 or not isinstance(statements[0], _QUERY_TYPES):
        raise SafetyHarnessError("Expected one StarRocks SELECT statement.")
    query = statements[0]
    assert isinstance(query, exp.Query)

    for token in tokens:
        if token.token_type == TokenType.HINT or any(
            comment.lstrip().upper().startswith(("!", "M!", "+"))
            for comment in token.comments
        ):
            raise SafetyHarnessError("Executable comments and hints are unsupported.")
    for node in query.walk():
        if isinstance(node, _BLOCKED_NODES) or _is_unsupported_subquery(node):
            raise SafetyHarnessError("Expected read-only StarRocks SELECT SQL.")
        if isinstance(node, exp.Func):
            anonymous = isinstance(node, exp.Anonymous)
            name = (node.name if anonymous else node.sql_name()).lower()
            if (
                name in _BLOCKED_FUNCTIONS
                or isinstance(node.parent, exp.Dot)
                or (anonymous and name not in _ANONYMOUS_BUILTINS)
            ):
                raise SafetyHarnessError("Unsupported function in read-only SQL.")

    end_index = -2 if tokens[-1].token_type == TokenType.SEMICOLON else -1
    last_token = tokens[end_index]
    return query, last_token.end + 1


def _is_unsupported_subquery(node: exp.Expr) -> bool:
    if not isinstance(node, (exp.CTE, exp.Subquery)) or isinstance(
        node.this, _QUERY_TYPES
    ):
        return False
    # SQLGlot also uses Subquery for parenthesized relations such as (a JOIN b).
    if isinstance(node, exp.Subquery) and isinstance(node.this, exp.Table):
        group = node
        while isinstance(group.parent, exp.Subquery) and group.parent.this is group:
            group = group.parent
        parent = group.parent
        return not isinstance(parent, (exp.From, exp.Join)) or parent.this is not group
    return True


def render_read(query: exp.Query) -> str:
    """Render an execution copy and run it through the read-only harness again."""
    sql = query.sql(dialect="starrocks", unsupported_level=ErrorLevel.RAISE)
    validate_select_only(sql)
    return sql


def bounded_select(sql: str) -> str:
    """Cap the original SQL, preserving native syntax and ORDER BY."""
    query, end = _parse_read(sql)
    while isinstance(query, exp.Subquery) and query.args.get("limit") is None:
        assert isinstance(query.this, exp.Query)
        query = query.this
    limit = query.args.get("limit")
    if limit is None:
        return f"{sql[:end]}\nLIMIT {ROW_LIMIT_SENTINEL}"
    count = limit.expression
    if not isinstance(count, exp.Literal) or not count.is_int:
        raise SafetyHarnessError("The StarRocks LIMIT must be a non-negative integer.")
    start, stop = count.meta.get("start"), count.meta.get("end")
    if not isinstance(start, int) or not isinstance(stop, int):
        raise SafetyHarnessError("Could not locate the StarRocks LIMIT.")
    digits = sql[start : stop + 1]
    if not digits.isascii() or not digits.isdecimal():
        raise SafetyHarnessError("The StarRocks LIMIT must be a non-negative integer.")
    significant = digits.lstrip("0") or "0"
    maximum = str(ROW_LIMIT_SENTINEL)
    if (len(significant), significant) <= (len(maximum), maximum):
        return sql[:end]
    return f"{sql[:start]}{maximum}{sql[stop + 1 : end]}"


def physical_reads(query: exp.Query) -> Iterator[tuple[Scope, exp.Table]]:
    """Physical sources reachable from the query, including joined and CTE reads."""
    root = build_scope(query)
    pending = [root] if root is not None else []
    visited: set[int] = set()
    while pending:
        scope = pending.pop()
        # SQLGlot represents a recursive CTE reference with an extra scope for
        # the same base-arm expression. Visit the actual left arm first.
        key = id(scope.expression)
        if key in visited:
            continue
        visited.add(key)
        pending.extend(scope.subquery_scopes)
        pending.extend(reversed(scope.set_operation_scopes))
        pending.extend(scope.table_scopes)

        tables = scope.tables
        if isinstance(scope.expression, exp.Table):
            # An aliased parenthesized join has a table as its scope root.
            tables = [scope.expression, *tables]
        for table in tables:
            if not isinstance(table.this, exp.Identifier):
                continue
            cte = scope.cte_sources.get(table.name) if not table.db else None
            if isinstance(cte, Scope):
                pending.append(cte)
            else:
                yield scope, table


def reads_relation(sql: str, *, schema_name: str | None, table_name: str) -> bool:
    """Find physical sources, following references through their lexical SQL scope."""
    try:
        return any(
            table.name == table_name
            and table.db in ("", schema_name)
            and table.catalog in ("", "default_catalog")
            for _, table in physical_reads(validate_select_only(sql))
        )
    except (SafetyHarnessError, SqlglotError, RecursionError):
        return False
