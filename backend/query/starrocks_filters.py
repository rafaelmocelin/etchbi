"""StarRocks population predicates over physical Dataset reads."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from functools import cache

from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, build_scope, walk_in_scope

from backend.query.predicate_injector import InjectionResult, Predicate, _unique
from backend.query.starrocks_safety import (
    physical_reads,
    render_read,
    validate_select_only,
)
from backend.shared.errors import PredicateInjectionError, SafetyHarnessError

_SCALAR_OPERATORS = {"=": exp.EQ, ">=": exp.GTE, "<": exp.LT}


def _is_dataset(table: exp.Table, table_name: str, schema_name: str | None) -> bool:
    return (
        isinstance(table.this, exp.Identifier)
        and table.name == table_name
        and (schema_name is None or table.db in ("", schema_name))
        and table.catalog in ("", "default_catalog")
    )


def _dataset_reads(
    query: exp.Query, table_name: str, schema_name: str | None
) -> Iterator[tuple[Scope, exp.Table]]:
    for scope, table in physical_reads(query):
        if _is_dataset(table, table_name, schema_name):
            yield scope, table


def constrained_columns(
    sql: str, wanted: set[str], *, table_name: str, schema_name: str | None
) -> frozenset[str]:
    dataset = {name: name for name in map(str.casefold, wanted)}
    found: set[str] = set()

    @cache
    def visit(scope: Scope) -> dict[str, str]:
        """Map exposed names to Dataset columns, following only used sources."""
        for child in scope.subquery_scopes:
            visit(child)
        if scope.set_operation_scopes:
            left, right = scope.set_operation_scopes
            # Only carry a name through when both arms expose the same column.
            return dict(visit(left).items() & visit(right).items())

        # SQLGlot includes visible but unused CTEs in sources. A parenthesized
        # join's first table is the scope itself, absent from references.
        references = {alias for alias, _ in scope.references}
        if isinstance(scope.expression, exp.Table):
            references.add(scope.expression.alias_or_name)

        output: dict[str, str] = {}
        conditions = list(_constraint_columns(scope))
        for alias, source in scope.sources.items():
            if isinstance(source, Scope):
                if source.is_cte and alias not in references:
                    continue
                columns = visit(source)
                qualifier: str | exp.Table = alias
            elif _is_dataset(source, table_name, schema_name):
                columns = dataset
                qualifier = source
            else:
                continue
            for column in conditions:
                original = columns.get(column.name.casefold())
                if original and _qualifies_table(column, qualifier, schema_name):
                    found.add(original)
            if columns and alias not in scope.semi_or_anti_join_tables:
                output.update(
                    _projected_columns(scope, qualifier, columns, schema_name)
                )
        return output

    try:
        root = build_scope(validate_select_only(sql))
        if root is not None:
            visit(root)
        return frozenset(column for column in wanted if column.casefold() in found)
    except (SafetyHarnessError, SqlglotError, RecursionError) as exc:
        raise PredicateInjectionError from exc


def _projected_columns(
    scope: Scope,
    source: exp.Table | str,
    columns: dict[str, str],
    schema_name: str | None,
) -> Iterator[tuple[str, str]]:
    """Only a bare column or star passes the original value through."""
    if isinstance(scope.expression, exp.Table):
        yield from columns.items()
        return
    for index, item in enumerate(scope.expression.expressions):
        ref = item.unalias().unnest()
        if scope.outer_columns and ref.is_star:
            # The schema would be needed to align positional aliases after *.
            return
        if isinstance(ref, exp.Column):
            if not _qualifies_table(ref, source, schema_name):
                continue
            if not ref.is_star:
                name = (
                    scope.outer_columns[index]
                    if index < len(scope.outer_columns)
                    else item.output_name
                )
                if original := columns.get(ref.name.casefold()):
                    yield name.casefold(), original
                continue
            ref = ref.this
        if isinstance(ref, exp.Star):
            excluded = {
                expr.output_name.casefold()
                for key in ("except_", "replace")
                for expr in ref.args.get(key) or ()
            }
            for name, original in columns.items():
                if name not in excluded:
                    yield name, original


def _constraint_columns(scope: Scope) -> Iterable[exp.Column]:
    for expression in _constraint_expressions(scope):
        for node in walk_in_scope(expression):
            if isinstance(node, exp.Column):
                yield node
    # A qualified correlation belongs to the outer source unless the inner
    # query binds that alias itself. A bare name is not enough to tell.
    for child in scope.subquery_scopes:
        local = {alias for alias, _ in child.references}
        for column in _constraint_columns(child):
            if column.table and column.table not in local:
                yield column


def _constraint_expressions(scope: Scope) -> Iterable[exp.Expr]:
    statement = scope.expression
    for key in ("where", "having"):
        if expression := statement.args.get(key):
            yield expression
    for node in scope.walk():
        if isinstance(node, exp.Join):
            if condition := node.args.get("on"):
                yield condition
        elif isinstance(node, exp.Filter):
            yield node.expression


def _qualifies_table(
    column: exp.Column, table: exp.Table | str, schema_name: str | None
) -> bool:
    if not column.table:
        return not column.db and not column.catalog
    if isinstance(table, str) or table.alias:
        alias = table if isinstance(table, str) else table.alias
        return column.table == alias and not column.db and not column.catalog
    catalog = table.catalog or "default_catalog"
    return (
        column.table == table.name
        and (not column.db or column.db == (table.db or schema_name))
        and column.catalog in ("", catalog)
    )


def inject_predicates(
    sql: str,
    predicates: Sequence[Predicate],
    *,
    table_name: str,
    schema_name: str | None,
) -> InjectionResult:
    normalized = sql.strip().removesuffix(";").strip()
    if not predicates:
        return InjectionResult(normalized, (), ())
    columns = _unique(predicate.column for predicate in predicates)
    try:
        query = validate_select_only(sql)
        reads = list(_dataset_reads(query, table_name, schema_name))
        if not reads:
            return InjectionResult(normalized, (), columns)
        for scope, table in reads:
            _filter_read(scope, table, predicates, schema_name)
        return InjectionResult(render_read(query), columns, ())
    except (SafetyHarnessError, SqlglotError, RecursionError) as exc:
        raise PredicateInjectionError from exc


def _filter_read(
    scope: Scope,
    table: exp.Table,
    predicates: Sequence[Predicate],
    schema_name: str | None,
) -> None:
    select = scope.expression
    if (
        isinstance(select, exp.Select)
        and not scope.is_null_extended(table.alias_or_name)
        and not any(
            isinstance(node, exp.Join) and node.is_semi_or_anti_join
            for node in scope.walk()
        )
    ):
        select.where(
            *(_predicate(predicate, table) for predicate in predicates), copy=False
        )
        return

    # Filter before an outer/semi/anti join. A WHERE on the result could discard
    # null-extended rows or refer to a source that the join hides.
    _wrap_read(scope, table, predicates, schema_name)


def restrict_reads(
    sql: str,
    predicates: Sequence[Predicate],
    *,
    table_name: str,
    schema_name: str,
) -> tuple[str, int]:
    """Wrap every physical read in a filtered subquery, regardless of join type."""
    query = validate_select_only(sql)
    reads = list(_dataset_reads(query, table_name, schema_name))
    if not reads:
        return sql, 0
    for scope, table in reads:
        _wrap_read(scope, table, predicates, schema_name)
    return render_read(query), len(reads)


def _wrap_read(
    scope: Scope,
    table: exp.Table,
    predicates: Sequence[Predicate],
    schema_name: str | None,
) -> None:
    source = table.copy()
    alias = table.args.get("alias")
    source.set("alias", None)
    source.set("joins", None)
    if alias is None:
        alias = exp.TableAlias(this=table.this.copy())
        for column in (*scope.columns, *scope.stars):
            if (
                isinstance(column, exp.Column)
                and column.db
                and _qualifies_table(column, table, schema_name)
            ):
                column.set("db", None)
                column.set("catalog", None)
    filtered = (
        exp.select("*")
        .from_(source, copy=False)
        .where(*(_predicate(predicate) for predicate in predicates), copy=False)
    )
    replacement = exp.Subquery(
        this=filtered, alias=alias, joins=table.args.get("joins")
    )
    table.replace(replacement)


def _predicate(predicate: Predicate, table: exp.Table | None = None) -> exp.Expr:
    unaliased = table if table is not None and not table.alias else None
    column = exp.column(
        predicate.column,
        table=table.alias_or_name if table is not None else None,
        db=(unaliased.db or None) if unaliased is not None else None,
        catalog=(unaliased.catalog or None) if unaliased is not None else None,
        quoted=True,
    )
    if predicate.op == "in":
        choices = predicate.choices
        if not choices:
            return column.is_(exp.Null())
        matches = exp.In(
            this=column,
            expressions=[exp.Literal.string(value) for value in choices],
        )
        if predicate.includes_null:
            return exp.or_(matches, column.is_(exp.Null()))
        return matches
    operator = _SCALAR_OPERATORS.get(predicate.op)
    if operator is None or predicate.value is None:
        raise PredicateInjectionError
    return operator(this=column, expression=exp.Literal.string(predicate.value))
