"""Detect SQL output columns whose expression is a proven division (rate/ratio).

A result column is a rate when its SQL expression is a division (followed
through CTEs and subqueries) or when the model's widget formats it as a
percent. Treating all columns with values in [0, 1] as rates, or marking
ratio metric input columns as rates, causes totals and shares of input
measures (e.g. signups, FTDs) to be rejected as ungrounded.

This module is a pure function of SQL text. It returns an empty frozenset
on parse failure or when no division is proven, never raising into the
caller's path.
"""

from __future__ import annotations

from typing import Any

_RATIO_FUNCS = frozenset({"round", "trunc", "coalesce", "nullif", "abs"})
_MAX_RESOLVE_DEPTH = 8


def _is_numeric_const(node: Any) -> bool:
    try:
        from pglast import ast
    except ImportError:  # pragma: no cover
        return False
    if isinstance(node, ast.A_Const):
        return True
    if isinstance(node, ast.TypeCast):
        return _is_numeric_const(node.arg)
    return False


def _target_output_name(target: Any) -> str | None:
    try:
        from pglast import ast
    except ImportError:  # pragma: no cover
        return None
    if target.name:
        return str(target.name)
    if isinstance(target.val, ast.ColumnRef):
        fields = target.val.fields or ()
        if fields and isinstance(fields[-1], ast.String):
            return str(fields[-1].sval)
    return None


def _get_leaf_select(select: Any) -> Any:
    current = select
    while getattr(current, "larg", None) is not None:
        current = current.larg
    return current


def _find_target_in_select(
    select: Any,
    col_name: str,
    aliascolnames: tuple[Any, ...] | None = None,
) -> tuple[Any | None, Any]:
    try:
        from pglast import ast
    except ImportError:  # pragma: no cover
        return None, select
    leaf = _get_leaf_select(select)
    norm = col_name.casefold()
    if aliascolnames:
        for idx, alias in enumerate(aliascolnames):
            if isinstance(alias, ast.String) and alias.sval.casefold() == norm:
                targets = leaf.targetList or ()
                if idx < len(targets):
                    return targets[idx].val, leaf
    for target in leaf.targetList or ():
        t_name = _target_output_name(target)
        if t_name and t_name.casefold() == norm:
            return target.val, leaf
    return None, leaf


def _collect_ctes(
    select: Any,
    base_scope: dict[str, tuple[Any, dict[str, Any], tuple[Any, ...] | None]],
) -> dict[str, tuple[Any, dict[str, Any], tuple[Any, ...] | None]]:
    try:
        from pglast import ast
    except ImportError:  # pragma: no cover
        return dict(base_scope)
    scope = dict(base_scope)
    with_clause = getattr(select, "withClause", None)
    if with_clause:
        for cte in with_clause.ctes or ():
            if isinstance(cte.ctequery, ast.SelectStmt):
                name = cte.ctename.casefold()
                cte_scope = _collect_ctes(cte.ctequery, scope)
                alias_cols = tuple(cte.aliascolnames) if cte.aliascolnames else None
                scope[name] = (cte.ctequery, cte_scope, alias_cols)
    return scope


def _is_ratio(
    expr: Any,
    select: Any,
    ctes: dict[str, tuple[Any, dict[str, Any], tuple[Any, ...] | None]],
    depth: int,
) -> bool:
    if depth >= _MAX_RESOLVE_DEPTH or expr is None:
        return False
    try:
        from pglast import ast
    except ImportError:  # pragma: no cover
        return False

    if isinstance(expr, ast.A_Expr):
        op = (
            expr.name[-1].sval
            if expr.name and isinstance(expr.name[-1], ast.String)
            else ""
        )
        if op == "/":
            return True
        if op == "*":
            if _is_numeric_const(expr.lexpr):
                return _is_ratio(expr.rexpr, select, ctes, depth + 1)
            if _is_numeric_const(expr.rexpr):
                return _is_ratio(expr.lexpr, select, ctes, depth + 1)
        return False

    if isinstance(expr, ast.TypeCast):
        return _is_ratio(expr.arg, select, ctes, depth + 1)

    if isinstance(expr, ast.FuncCall):
        func_name = (
            expr.funcname[-1].sval.lower()
            if expr.funcname and isinstance(expr.funcname[-1], ast.String)
            else ""
        )
        if func_name in _RATIO_FUNCS and expr.args:
            return _is_ratio(expr.args[0], select, ctes, depth + 1)
        return False

    if isinstance(expr, ast.ColumnRef):
        fields = expr.fields or ()
        if not fields or not isinstance(fields[-1], ast.String):
            return False
        col_name = str(fields[-1].sval)
        qualifier = (
            fields[-2].sval.casefold()
            if len(fields) > 1 and isinstance(fields[-2], ast.String)
            else None
        )
        from_clause = select.fromClause or ()
        if len(from_clause) != 1:
            return False
        source = next(iter(from_clause))
        if isinstance(source, ast.RangeVar):
            relname = source.relname.casefold()
            alias = source.alias.aliasname.casefold() if source.alias else relname
            if qualifier is not None and qualifier != alias:
                return False
            if relname in ctes:
                cte_select, cte_scope, alias_cols = ctes[relname]
                target_val, target_select = _find_target_in_select(
                    cte_select, col_name, alias_cols
                )
                if target_val is not None:
                    return _is_ratio(target_val, target_select, cte_scope, depth + 1)
        elif isinstance(source, ast.RangeSubselect):
            alias = source.alias.aliasname.casefold() if source.alias else None
            if qualifier is not None and (alias is None or qualifier != alias):
                return False
            subquery = source.subquery
            if isinstance(subquery, ast.SelectStmt):
                sub_ctes = _collect_ctes(subquery, ctes)
                target_val, target_select = _find_target_in_select(subquery, col_name)
                if target_val is not None:
                    return _is_ratio(target_val, target_select, sub_ctes, depth + 1)
        return False

    return False


def ratio_output_columns(sql: str) -> frozenset[str]:
    """Return casefolded output column names whose expression is a proven division."""
    if not isinstance(sql, str) or not sql.strip():
        return frozenset()
    try:
        from pglast import ast, parse_sql
    except ImportError:  # pragma: no cover
        return frozenset()
    try:
        parsed = parse_sql(sql)
    except Exception:
        return frozenset()
    if not parsed or not isinstance(parsed[0].stmt, ast.SelectStmt):
        return frozenset()

    top_select = parsed[0].stmt
    ctes = _collect_ctes(top_select, {})
    leaf = _get_leaf_select(top_select)
    ratios: set[str] = set()
    for target in leaf.targetList or ():
        output_name = _target_output_name(target)
        if output_name and _is_ratio(target.val, leaf, ctes, 0):
            ratios.add(output_name.casefold())
    return frozenset(ratios)
