"""Trace PostgreSQL Dataset reads and direct column projections in pglast.

CTEs bind in their declaring scope. Visit a CTE only when it is referenced,
once even in recursive queries. Quoted identifiers keep their exact case.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial

from pglast import ast

from backend.query.safety import _iter_child_nodes, validate_select_only
from backend.shared.errors import PredicateInjectionError

type _Columns = dict[str, str]
type _Sources = dict[str, _Columns]
type _CTEs = dict[str, Callable[[], _Columns]]


@dataclass(slots=True)
class DatasetUsage:
    reads: list[tuple[ast.SelectStmt, list[ast.RangeVar]]] = field(default_factory=list)
    constrained: set[str] = field(default_factory=set)


def analyze(
    statement: ast.SelectStmt,
    *,
    table_name: str,
    schema_name: str | None,
    wanted: Iterable[str] = (),
) -> DatasetUsage:
    usage = DatasetUsage()
    dataset = {name: name for name in wanted}
    visited: dict[int, _Columns] = {}

    def visit(
        select: ast.SelectStmt,
        ctes: _CTEs,
        outer: _Sources,
        names: tuple[ast.String, ...] = (),
    ) -> _Columns:
        if id(select) in visited:
            return visited[id(select)]
        output: _Columns = {}
        visited[id(select)] = output
        if clause := select.withClause:
            ctes = ctes.copy()
            for cte in clause.ctes:
                visible = ctes if clause.recursive else ctes.copy()
                ctes[cte.ctename] = partial(
                    visit, cte.ctequery, visible, outer, cte.aliascolnames or ()
                )
        if select.larg is not None:
            left = visit(select.larg, ctes, outer, names)
            right = visit(select.rarg, ctes, outer, names)
            output.update(left.items() & right.items())
            return output

        sources: _Sources = {}
        reads: list[ast.RangeVar] = []

        def source(item: ast.Node) -> _Sources:
            if isinstance(item, ast.JoinExpr):
                joined = source(item.larg) | source(item.rarg)
                if item.alias is None:
                    return joined
                return {item.alias.aliasname: _merge(joined)}
            if isinstance(item, ast.RangeSubselect):
                alias = item.alias
                columns = visit(
                    item.subquery,
                    ctes,
                    outer | sources if item.lateral else outer,
                    alias.colnames or () if alias else (),
                )
                return {alias.aliasname if alias else "": columns}
            if not isinstance(item, ast.RangeVar):
                return {}
            alias = item.alias.aliasname if item.alias else None
            columns = {}
            if not item.schemaname and item.relname in ctes:
                columns = ctes[item.relname]()
            elif item.relname == table_name and (
                schema_name is None or item.schemaname in (None, schema_name)
            ):
                reads.append(item)
                columns = dataset
            return {alias or item.relname: columns}

        for item in select.fromClause or ():
            sources.update(source(item))
        if reads:
            usage.reads.append((select, reads))
        visible_sources = outer | sources
        for node in _walk_within_select(select):
            if isinstance(node, ast.SubLink):
                visit(node.subselect, ctes, visible_sources)

        if not dataset:
            return output
        bare = _merge(sources)
        for expression in _constraint_expressions(select):
            for ref in _walk_within_select(expression):
                if isinstance(ref, ast.ColumnRef):
                    qualifier, column = _columnref_qualifier_and_name(ref)
                    columns = visible_sources.get(qualifier, {}) if qualifier else bare
                    if column and column in columns:
                        usage.constrained.add(columns[column])
        for index, target in enumerate(select.targetList or ()):
            ref = target.val
            if not isinstance(ref, ast.ColumnRef):
                continue
            qualifier, column = _columnref_qualifier_and_name(ref)
            columns = sources.get(qualifier, {}) if qualifier else bare
            if isinstance(ref.fields[-1], ast.A_Star):
                if names:  # Positional aliases after * require the full schema.
                    break
                output.update(columns)
            elif column and column in columns:
                name = (
                    names[index].sval if index < len(names) else target.name or column
                )
                output[name] = columns[column]
        return output

    visit(statement, {}, {})
    return usage


def _merge(sources: _Sources) -> _Columns:
    return {
        name: original for cols in sources.values() for name, original in cols.items()
    }


def constrained_columns(
    sql: str, wanted: set[str], *, table_name: str, schema_name: str | None
) -> frozenset[str]:
    try:
        parsed = validate_select_only(sql)
        usage = analyze(
            parsed.stmt, table_name=table_name, schema_name=schema_name, wanted=wanted
        )
        return frozenset(usage.constrained)
    except Exception as exc:
        raise PredicateInjectionError from exc


def _columnref_qualifier_and_name(
    expr: ast.Node | None,
) -> tuple[str | None, str | None]:
    """Return ``(qualifier, column)`` for a ColumnRef.

    A bare ``site_tag`` yields ``(None, "site_tag")``; a qualified ``x.site_tag``
    yields ``("x", "site_tag")``. The qualifier is the field immediately before
    the column name (the relation alias or name), or ``None`` when absent.
    """
    if not isinstance(expr, ast.ColumnRef):
        return (None, None)
    fields = expr.fields or ()
    if not fields:
        return (None, None)
    last = fields[-1]
    column = last.sval if isinstance(last, ast.String) else None
    qualifier: str | None = None
    if len(fields) >= 2:
        prev = fields[-2]
        if isinstance(prev, ast.String):
            qualifier = prev.sval
    return (qualifier, column)


def _constraint_expressions(select: ast.SelectStmt) -> Iterable[ast.Node]:
    """The parts of one SELECT that can constrain which rows it reads.

    Its WHERE and HAVING, every JOIN's ON, and the FILTER of each aggregate in
    its projection, HAVING or ORDER BY.
    """
    if select.whereClause is not None:
        yield select.whereClause
    if select.havingClause is not None:
        yield select.havingClause
    for from_item in select.fromClause or ():
        for candidate in _walk_within_select(from_item):
            if isinstance(candidate, ast.JoinExpr) and candidate.quals is not None:
                yield candidate.quals
    roots = (
        *(select.targetList or ()),
        *((select.havingClause,) if select.havingClause is not None else ()),
        *(select.sortClause or ()),
    )
    for root in roots:
        for candidate in _walk_within_select(root):
            if isinstance(candidate, ast.FuncCall) and candidate.agg_filter is not None:
                yield candidate.agg_filter


def _walk_within_select(node: ast.Node) -> Iterable[ast.Node]:
    """`node` and what it holds, without crossing into a nested SELECT.

    A nested SELECT is judged on its own when the caller reaches it, so a column
    it mentions is not attributed to the SELECT that contains it.
    """
    yield node
    for child in _iter_child_nodes(node):
        if isinstance(child, ast.SelectStmt):
            continue
        yield from _walk_within_select(child)
