from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from pglast import ast, parse_sql
from pglast.enums import A_Expr_Kind, BoolExprType, JoinType, NullTestType
from pglast.stream import RawStream

from backend.query.postgres_reads import _walk_within_select, analyze
from backend.query.safety import (
    _walk_nodes,
    validate_select_only,
)
from backend.shared.errors import (
    ParameterInjectionError,
    PredicateInjectionError,
    SafetyHarnessError,
)

__all__ = [
    "InjectionResult",
    "Predicate",
    "inject_predicates",
    "restrict_reads",
    "validate_scalar_expression",
]


@dataclass(frozen=True, slots=True)
class Predicate:
    """A single WHERE predicate to AND into pin SQL.

    Scalar ops (``=``, ``>=``, ``<``) carry one ``value``; the ``in`` op
    carries one or more ``values`` (SQL ``column IN (...)``). "(All)" has no
    representation here — callers simply omit the column entirely.
    """

    column: str
    op: Literal["=", ">=", "<", "in"]
    value: str | None = None
    values: tuple[str | None, ...] | None = None

    @property
    def choices(self) -> tuple[str, ...]:
        """The IN list excludes NULL, which requires its own IS NULL branch."""
        return tuple(v for v in self.values or () if v is not None)

    @property
    def includes_null(self) -> bool:
        return None in (self.values or ())

    def __post_init__(self) -> None:
        if self.op == "in":
            if not self.values:
                raise ValueError("IN predicates require at least one value.")
            if self.value is not None:
                raise ValueError("IN predicates use values, not value.")
        else:
            if self.value is None:
                raise ValueError(f"{self.op!r} predicates require a value.")
            if self.values is not None:
                raise ValueError(f"{self.op!r} predicates use value, not values.")


@dataclass(frozen=True, slots=True)
class InjectionResult:
    rewritten_sql: str
    applied_columns: tuple[str, ...]
    skipped_columns: tuple[str, ...]


def inject_predicates(
    pin_sql: str,
    predicates: Sequence[Predicate],
    *,
    table_name: str,
    schema_name: str | None = None,
) -> InjectionResult:
    normalized = pin_sql.strip().removesuffix(";").strip()
    if not predicates:
        return InjectionResult(normalized, (), ())
    try:
        sql, count = _filter_reads(
            normalized, predicates, table_name, schema_name, wrap_all=False
        )
    except Exception as exc:
        raise PredicateInjectionError from exc
    columns = _unique(predicate.column for predicate in predicates)
    return InjectionResult(sql, columns if count else (), () if count else columns)


def restrict_reads(
    sql: str,
    predicates: Sequence[Predicate],
    *,
    table_name: str,
    schema_name: str,
) -> tuple[str, int]:
    """Cut every physical source to a benchmark window before aggregation."""
    return _filter_reads(sql, predicates, table_name, schema_name, wrap_all=True)


def _filter_reads(
    sql: str,
    predicates: Sequence[Predicate],
    table_name: str,
    schema_name: str | None,
    *,
    wrap_all: bool,
) -> tuple[str, int]:
    parsed = validate_select_only(sql)
    usage = analyze(parsed.stmt, table_name=table_name, schema_name=schema_name)
    if not usage.reads:
        return sql, 0
    count = 0
    for select, reads in usage.reads:
        count += len(reads)
        _filter_select(select, reads, predicates, wrap_all)
    rewritten = RawStream()(parsed)  # type: ignore[no-untyped-call]
    validate_select_only(rewritten)
    return rewritten, count


def _filter_select(
    select: ast.SelectStmt,
    reads: list[ast.RangeVar],
    predicates: Sequence[Predicate],
    wrap_all: bool,
) -> None:
    """A WHERE on an outer join would remove unmatched rows. Filter those
    sources inside a subquery, also when a join alias hides the table name.
    """
    targets = {id(read) for read in reads}

    def apply(node: ast.Node, wrap: bool) -> ast.Node:
        if isinstance(node, ast.JoinExpr):
            wrap = wrap or node.alias is not None or node.jointype == JoinType.JOIN_FULL
            node.larg = apply(node.larg, wrap or node.jointype == JoinType.JOIN_RIGHT)
            node.rarg = apply(node.rarg, wrap or node.jointype == JoinType.JOIN_LEFT)
            return node
        if not isinstance(node, ast.RangeVar) or id(node) not in targets:
            return node
        if not wrap:
            qualifier = node.alias.aliasname if node.alias else None
            if not qualifier and (
                len(select.fromClause) > 1 or node is not select.fromClause[0]
            ):
                qualifier = node.relname
            _append_conditions(select, predicates, qualifier)
            return node

        alias = node.alias
        if not alias:
            alias = ast.Alias(aliasname=node.relname)  # type: ignore[no-untyped-call]
            # The derived table exposes its alias, never its original schema.
            for ref in _walk_within_select(select):
                if isinstance(ref, ast.ColumnRef) and len(ref.fields) >= 3:
                    schema, table, field = ref.fields[-3:]
                    if schema.sval == node.schemaname and table.sval == node.relname:
                        ref.fields = (table, field)
        node.alias = None
        inner = parse_sql("SELECT *")[0].stmt
        inner.fromClause = (node,)
        _append_conditions(inner, predicates, None)
        return ast.RangeSubselect(  # type: ignore[no-untyped-call]
            lateral=False, subquery=inner, alias=alias
        )

    select.fromClause = tuple(apply(item, wrap_all) for item in select.fromClause)


def _append_conditions(
    select: ast.SelectStmt, predicates: Sequence[Predicate], qualifier: str | None
) -> None:
    for predicate in predicates:
        select.whereClause = _and_expression(
            select.whereClause, _predicate_expression(predicate, qualifier)
        )


def _parse_scalar_expression(expression_sql: str) -> ast.Node:
    """Parse a scalar expression into an AST node, or raise.

    A scalar expression is one SQL **expression** over a Dataset's own columns:
    never a whole clause, a statement, or a subquery that could reach another
    table. ``validate_select_only`` enforces SELECT-only and rejects disallowed
    functions; this helper adds the two remaining bounds a scalar expression
    cannot have:

    * no stray ``FROM`` (e.g. ``MAX(position) FROM users`` would otherwise
      parse and silently drop the foreign table reference);
    * no subquery anywhere in the expression (a scalar ``SubLink`` such as
      ``(SELECT count(*) FROM users)`` would otherwise pass SELECT-only and
      reach another table at execution time).
    """
    wrapped_sql = f"SELECT {expression_sql} AS __etchbi_scalar_expression"
    try:
        parsed = validate_select_only(wrapped_sql)
    except SafetyHarnessError as exc:
        # Normalize every rejection into the single "invalid expression" error.
        raise ParameterInjectionError from exc
    statement = parsed.stmt
    if not isinstance(statement, ast.SelectStmt):
        raise ParameterInjectionError
    # A pure expression has no FROM clause of its own.
    if statement.fromClause:
        raise ParameterInjectionError
    target_list = list(statement.targetList or ())
    if len(target_list) != 1:
        raise ParameterInjectionError
    target = target_list[0]
    if not isinstance(target, ast.ResTarget) or target.val is None:
        raise ParameterInjectionError
    expression = target.val
    # A pure scalar expression never contains a subquery or nested SELECT.
    for node in _walk_nodes(expression):
        if isinstance(node, (ast.SubLink, ast.SelectStmt)):
            raise ParameterInjectionError
    return cast(ast.Node, expression)


def validate_scalar_expression(expression_sql: str) -> None:
    """Confirm `expression_sql` is a pure scalar expression.

    SELECT-only, no subqueries, no stray FROM. The semantic layer uses it to
    check a named metric's expression when it is saved.
    """
    _parse_scalar_expression(expression_sql)


def _predicate_expression(
    predicate: Predicate,
    alias: str | None,
) -> ast.Node:
    fields: tuple[ast.String, ...]
    if alias is None:
        fields = (ast.String(sval=predicate.column),)  # type: ignore[no-untyped-call]
    else:
        fields = (
            ast.String(sval=alias),  # type: ignore[no-untyped-call]
            ast.String(sval=predicate.column),  # type: ignore[no-untyped-call]
        )

    if predicate.op == "in":
        missing = ast.NullTest(  # type: ignore[no-untyped-call]
            arg=ast.ColumnRef(fields=fields),  # type: ignore[no-untyped-call]
            nulltesttype=NullTestType.IS_NULL,
        )
        choices = predicate.choices
        if not choices:
            return missing
        matches = ast.A_Expr(  # type: ignore[no-untyped-call]
            kind=A_Expr_Kind.AEXPR_IN,
            name=(ast.String(sval="="),),  # type: ignore[no-untyped-call]
            lexpr=ast.ColumnRef(fields=fields),  # type: ignore[no-untyped-call]
            rexpr=tuple(
                ast.A_Const(val=ast.String(sval=value))  # type: ignore[no-untyped-call]
                for value in choices
            ),
        )
        if not predicate.includes_null:
            return matches
        return ast.BoolExpr(  # type: ignore[no-untyped-call]
            boolop=BoolExprType.OR_EXPR, args=(matches, missing)
        )

    return ast.A_Expr(  # type: ignore[no-untyped-call]
        kind=A_Expr_Kind.AEXPR_OP,
        name=(ast.String(sval=predicate.op),),  # type: ignore[no-untyped-call]
        lexpr=ast.ColumnRef(fields=fields),  # type: ignore[no-untyped-call]
        rexpr=ast.A_Const(val=ast.String(sval=predicate.value)),  # type: ignore[no-untyped-call]
    )


def _and_expression(
    existing: ast.Node | None,
    new_expression: ast.Node,
) -> ast.Node:
    if existing is None:
        return new_expression
    return ast.BoolExpr(  # type: ignore[no-untyped-call]
        boolop=BoolExprType.AND_EXPR,
        args=(existing, new_expression),
    )


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return tuple(ordered)
