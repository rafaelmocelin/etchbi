"""First safety wall. Read-only Postgres role at connection time is the second."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeGuard

from pglast import ast, parse_sql
from pglast.enums import A_Expr_Kind
from pglast.parser import ParseError, scan
from pglast.stream import RawStream

from backend.shared.errors import SafetyHarnessError

__all__ = [
    "ParsedStatement",
    "mixed_filter_ratio",
    "mixed_filter_sum",
    "reads_relation",
    "validate_select_only",
]

ParsedStatement = ast.RawStmt
_COMMENT_TOKEN_NAMES = frozenset({"C_COMMENT", "SQL_COMMENT"})
# Static parsing cannot inspect function volatility. Deny known PostgreSQL built-ins
# that mutate state, control server resources, or intentionally block execution.
_DISALLOWED_FUNCTION_NAMES = frozenset(
    {
        "dblink_cancel_query",
        "dblink_close",
        "dblink_connect",
        "dblink_connect_u",
        "dblink_disconnect",
        "dblink_exec",
        "dblink_open",
        "dblink_send_query",
        "lo_create",
        "lo_export",
        "lo_from_bytea",
        "lo_import",
        "lo_put",
        "lo_unlink",
        "lowrite",
        "nextval",
        "pg_advisory_lock",
        "pg_advisory_lock_shared",
        "pg_advisory_unlock",
        "pg_advisory_unlock_all",
        "pg_advisory_unlock_shared",
        "pg_advisory_xact_lock",
        "pg_advisory_xact_lock_shared",
        "pg_backup_start",
        "pg_backup_stop",
        "pg_cancel_backend",
        "pg_create_logical_replication_slot",
        "pg_create_physical_replication_slot",
        "pg_create_restore_point",
        "pg_drop_replication_slot",
        "pg_logical_emit_message",
        "pg_notify",
        "pg_promote",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "pg_start_backup",
        "pg_stop_backup",
        "pg_switch_wal",
        "pg_terminate_backend",
        "pg_try_advisory_lock",
        "pg_try_advisory_lock_shared",
        "pg_try_advisory_xact_lock",
        "pg_try_advisory_xact_lock_shared",
        "set_config",
        "setseed",
        "setval",
    }
)


def validate_select_only(sql: str) -> ParsedStatement:
    if "\x00" in sql:
        raise SafetyHarnessError
    try:
        _reject_hidden_statements_in_comments(sql)
        statements = parse_sql(sql)
    except ParseError as exc:
        raise SafetyHarnessError from exc
    if len(statements) != 1:
        raise SafetyHarnessError

    statement = statements[0]
    if not isinstance(statement.stmt, ast.SelectStmt):
        raise SafetyHarnessError
    _validate_select_tree(statement.stmt)

    return statement


def _validate_select_tree(statement: ast.SelectStmt) -> None:
    for node in _walk_nodes(statement):
        if isinstance(node, ast.SelectStmt):
            if node.intoClause is not None or node.lockingClause is not None:
                raise SafetyHarnessError
            with_clause = node.withClause
            if with_clause is None:
                continue
            for cte in with_clause.ctes:
                if not isinstance(cte.ctequery, ast.SelectStmt):
                    raise SafetyHarnessError
            continue

        if isinstance(node, ast.FuncCall) and _is_disallowed_function(node):
            raise SafetyHarnessError


def _iter_child_nodes(node: ast.Node) -> Iterable[ast.Node]:
    for field_name in type(node).__slots__:
        value = getattr(node, field_name)
        if isinstance(value, ast.Node):
            yield value
            continue
        if isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, ast.Node):
                    yield item


def _walk_nodes(node: ast.Node) -> Iterable[ast.Node]:
    yield node
    for child in _iter_child_nodes(node):
        yield from _walk_nodes(child)


def _reject_hidden_statements_in_comments(sql: str) -> None:
    for token in scan(sql):
        if token.name not in _COMMENT_TOKEN_NAMES:
            continue
        if _comment_contains_statement(sql[token.start : token.end + 1]):
            raise SafetyHarnessError


def _comment_contains_statement(comment: str) -> bool:
    if comment.startswith("/*") and comment.endswith("*/"):
        body = comment[2:-2]
    elif comment.startswith("--"):
        body = comment[2:]
    else:
        body = comment

    fragments = (body, *body.split(";"))
    for fragment in fragments:
        candidate = fragment.strip()
        if not candidate:
            continue
        try:
            if parse_sql(candidate):
                return True
        except ParseError:
            continue

    return False


def _is_disallowed_function(function_call: ast.FuncCall) -> bool:
    function_name = _function_name(function_call)
    if function_name is None:
        return False
    return function_name.rsplit(".", maxsplit=1)[-1] in _DISALLOWED_FUNCTION_NAMES


def _function_name(function_call: ast.FuncCall) -> str | None:
    parts: list[str] = []
    for part in function_call.funcname:
        value = getattr(part, "sval", None)
        if value is None:
            return None
        parts.append(str(value).lower())

    if not parts:
        return None

    return ".".join(parts)


def reads_relation(sql: str, *, schema_name: str | None, table_name: str) -> bool:
    """Whether `sql` reads the named table anywhere (FROM, JOIN, CTE, subquery).

    A query that never names the table returns only values typed into it, so
    it cannot be refreshed from the data. Unparseable SQL is reported as not
    reading it; the safety harness already rejects it.
    """
    try:
        statements = parse_sql(sql)
    except ParseError:
        return False
    for raw in statements:
        for node in _walk_nodes(raw.stmt):
            if (
                isinstance(node, ast.RangeVar)
                and node.relname == table_name
                and node.schemaname in (None, schema_name)
            ):
                return True
    return False


#: Aggregates a sum can add together. A call that is not on this list and has no
#: FILTER is not counted, so `1 + SUM(x) FILTER (...)` and `lower(a) || ...` pass.
_AGGREGATE_NAMES = frozenset(
    {
        "array_agg",
        "avg",
        "bool_and",
        "bool_or",
        "count",
        "every",
        "json_agg",
        "jsonb_agg",
        "max",
        "min",
        "percentile_cont",
        "percentile_disc",
        "stddev",
        "stddev_pop",
        "stddev_samp",
        "string_agg",
        "sum",
        "var_pop",
        "var_samp",
        "variance",
    }
)
_FILTER_SUM_EXPRESSION_CAP = 200


def mixed_filter_sum(sql: str) -> str | None:
    """The first sum that adds FILTERed and unfiltered aggregates, else `None`.

    `SUM(a) + SUM(b) FILTER (WHERE ...)` reads every row for `SUM(a)`: a FILTER
    applies only to the aggregate right before it. The operands of a `+` chain
    count when they are aggregate calls (looking through casts, COALESCE and
    NULLIF); `-`, `/`, `*`, window functions and chains where every aggregate
    has a FILTER (or none does) are not flagged. The offending expression is
    returned deparsed, capped at 200 characters. Unparseable SQL returns `None`;
    the safety harness reports parse errors itself.
    """
    try:
        statements = parse_sql(sql)
    except ParseError:
        return None
    for raw in statements:
        for node in _walk_nodes(raw.stmt):
            if not _is_plus(node):
                continue
            filtered = unfiltered = False
            for operand in _plus_operands(node):
                call = _aggregate_call(operand)
                if call is None:
                    continue
                if call.agg_filter is not None:
                    filtered = True
                else:
                    unfiltered = True
            if filtered and unfiltered:
                try:
                    text = RawStream()(node)
                except Exception:  # deparse is for the message only
                    text = "a sum"
                return " ".join(text.split())[:_FILTER_SUM_EXPRESSION_CAP]
    return None


def mixed_filter_ratio(sql: str) -> str | None:
    """The first ratio of an unfiltered aggregate over a FILTERed one, else `None`.

    In `SUM(ftd) / SUM(signups) FILTER (WHERE ...)` the FILTER applies only to
    the denominator, so the numerator reads every row the WHERE allows. The
    other way round (`SUM(x) FILTER (...) / SUM(x)`) is a share of the total and
    is not flagged, nor are ratios where both sides are filtered or neither is.
    A numerator scaled by a constant (`100.0 * SUM(x)`) counts as its aggregate.
    Unparseable SQL returns `None`.
    """
    try:
        statements = parse_sql(sql)
    except ParseError:
        return None
    for raw in statements:
        for node in _walk_nodes(raw.stmt):
            if not _is_operator(node, "/"):
                continue
            numerator = _aggregate_call(_unscaled(node.lexpr))
            denominator = _aggregate_call(node.rexpr)
            if (
                numerator is not None
                and denominator is not None
                and numerator.agg_filter is None
                and denominator.agg_filter is not None
            ):
                try:
                    text = RawStream()(node)
                except Exception:  # deparse is for the message only
                    text = "a ratio"
                return " ".join(text.split())[:_FILTER_SUM_EXPRESSION_CAP]
    return None


def _unscaled(node: ast.Node) -> ast.Node:
    """`100.0 * SUM(x)` or `SUM(x) * 100` as `SUM(x)`; anything else unchanged."""
    if _is_operator(node, "*"):
        if isinstance(node.lexpr, ast.A_Const):
            return node.rexpr
        if isinstance(node.rexpr, ast.A_Const):
            return node.lexpr
    return node


def _is_operator(node: ast.Node, operator: str) -> TypeGuard[ast.A_Expr]:
    return (
        isinstance(node, ast.A_Expr)
        and node.kind == A_Expr_Kind.AEXPR_OP
        and len(node.name) == 1
        and getattr(node.name[0], "sval", None) == operator
        and node.lexpr is not None
        and node.rexpr is not None
    )


def _is_plus(node: ast.Node) -> TypeGuard[ast.A_Expr]:
    return _is_operator(node, "+")


def _plus_operands(node: ast.A_Expr) -> Iterable[ast.Node]:
    for side in (node.lexpr, node.rexpr):
        if _is_plus(side):
            yield from _plus_operands(side)
        else:
            yield side


def _aggregate_call(node: ast.Node) -> ast.FuncCall | None:
    """The aggregate call an operand is, looking through casts, COALESCE and NULLIF."""
    while True:
        if isinstance(node, ast.TypeCast):
            node = node.arg
        elif isinstance(node, ast.CoalesceExpr) and node.args:
            node = node.args[0]
        elif isinstance(node, ast.A_Expr) and node.kind == A_Expr_Kind.AEXPR_NULLIF:
            node = node.lexpr
        else:
            break
    if not isinstance(node, ast.FuncCall) or node.over is not None:
        return None
    if node.agg_filter is not None:
        return node
    name = _function_name(node)
    if name is not None and name.rsplit(".", maxsplit=1)[-1] in _AGGREGATE_NAMES:
        return node
    return None
