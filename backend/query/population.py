"""Which rows a report view counts: the conditions its own SQL puts on them (RB-11).

A report's views should usually count the same rows. When one view leaves out a
condition the others have (`is_manual = false`, `squad IN (...)`), its numbers
are true for its SQL and still disagree with the rest of the report, and nothing
on the page says why. Each view therefore states its conditions, and a view
whose conditions differ from the other views' is named, to the user. Nothing
here goes to the model or judges what it meant (ADR 0024).

A condition counts only when it restricts the dataset table's own rows: it sits
in the `WHERE` of a select whose `FROM` is that table directly (a real relation,
not a CTE name, a subquery or a join), and it names only that table's columns.
Every CTE, `UNION` branch and subquery is walked. A label a query computes in a
CTE and filters on later (`WHERE a.period = 'Current'`) is not a condition on
the rows. The base relation is whatever real relation the select reads; a
dataset is one table, so nothing needs passing in. Period conditions (a period
slot, a date literal, an interval) are left out: the Period control owns them.
Equivalent forms are written the same way (`NOT is_manual` and
`is_manual = FALSE` are both `is_manual = false`; `IN` lists are sorted), so
only a real difference shows. Pure: unparseable SQL has no conditions.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from pglast import ast, parse_sql
from pglast.enums import A_Expr_Kind, BoolExprType, BoolTestType
from pglast.stream import RawStream

from backend.query.dialect import Dialect
from backend.query.period_slots import slots_in

__all__ = ["population_conditions", "views_counting_different_rows"]

_SLOT = re.compile(r"'?\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}'?")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[ T].*)?")


def population_conditions(
    sql: str, *, dialect: Dialect = Dialect.POSTGRESQL
) -> list[str]:
    """The view's own conditions on its rows, normalised and sorted."""
    if not isinstance(sql, str) or not sql.strip():
        return []
    # Slots are dates: a placeholder date keeps the SQL parseable, and the
    # conditions holding it are period conditions, left out below.
    text = _SLOT.sub("DATE '2000-01-01'", sql) if slots_in(sql) else sql
    try:
        parsed = parse_sql(dialect.inspection_sql(text))
    except Exception:
        return []
    if len(parsed) != 1 or not isinstance(parsed[0].stmt, ast.SelectStmt):
        return []
    found = {
        rendered
        for where in _base_wheres(parsed[0].stmt, frozenset())
        for conjunct in _conjuncts(where)
        if not _is_period_condition(conjunct)
        for rendered in [_render(conjunct)]
        if rendered
    }
    return sorted(found)


def views_counting_different_rows(
    views: Sequence[tuple[str, str]], *, dialect: Dialect = Dialect.POSTGRESQL
) -> list[str]:
    """The ids of the views whose conditions differ from the other views'.

    `views` is `(id, sql)`. When every view has the same conditions, none. When
    one set of conditions is the most common, held by two or more views, the
    views without it. Otherwise (no shared majority) every view.
    """
    if len(views) < 2:
        return []
    sets = {
        view_id: tuple(population_conditions(sql, dialect=dialect))
        for view_id, sql in views
    }
    counts = Counter(sets.values())
    if len(counts) == 1:
        return []
    ranked = counts.most_common()
    top, top_count = ranked[0]
    if top_count >= 2 and (len(ranked) == 1 or ranked[1][1] < top_count):
        return [view_id for view_id, conditions in sets.items() if conditions != top]
    return [view_id for view_id, _sql in views]


def _base_wheres(node: object, ctes: frozenset[str]) -> list[ast.Node]:
    """The `WHERE`s, anywhere under `node`, that restrict a base relation's rows."""
    if isinstance(node, tuple):
        return [w for item in node for w in _base_wheres(item, ctes)]
    if not isinstance(node, ast.Node):
        return []
    if isinstance(node, ast.SelectStmt):
        if node.withClause:
            names = {
                str(cte.ctename).casefold()
                for cte in node.withClause.ctes or ()
                if isinstance(cte, ast.CommonTableExpr)
            }
            ctes = ctes | names
        found: list[ast.Node] = []
        if node.whereClause is not None and _reads_base_relation(node, ctes):
            found.append(node.whereClause)
        for name in node:
            found.extend(_base_wheres(getattr(node, name, None), ctes))
        return found
    return [w for name in node for w in _base_wheres(getattr(node, name, None), ctes)]


def _reads_base_relation(select: ast.SelectStmt, ctes: frozenset[str]) -> bool:
    """The select's `FROM` is one real relation, and its `WHERE` is on that
    relation's own columns (no subquery, no other relation's qualifier)."""
    sources = list(select.fromClause or ())
    if len(sources) != 1 or not isinstance(sources[0], ast.RangeVar):
        return False
    source = sources[0]
    if not source.schemaname and str(source.relname).casefold() in ctes:
        return False
    own = {str(source.relname).casefold()}
    if source.alias is not None:
        own = {str(source.alias.aliasname).casefold()}
    return _only_own_columns(select.whereClause, own)


def _only_own_columns(node: object, own: set[str]) -> bool:
    if isinstance(node, tuple):
        return all(_only_own_columns(item, own) for item in node)
    if not isinstance(node, ast.Node):
        return True
    if isinstance(node, ast.SubLink):
        return False
    if isinstance(node, ast.ColumnRef):
        fields = [f for f in node.fields or ()]
        if len(fields) >= 2:
            qualifier = getattr(fields[-2], "sval", None)
            if qualifier is None or str(qualifier).casefold() not in own:
                return False
        return True
    return all(_only_own_columns(getattr(node, name, None), own) for name in node)


def _conjuncts(node: ast.Node) -> list[ast.Node]:
    if isinstance(node, ast.BoolExpr) and node.boolop == BoolExprType.AND_EXPR:
        return [part for arg in node.args or () for part in _conjuncts(arg)]
    return [node]


def _is_period_condition(node: ast.Node) -> bool:
    """A condition on a date or a span: the Period control's, not the population's."""
    for value in _constants(node):
        if isinstance(value, str) and _ISO_DATE.fullmatch(value.strip()):
            return True
    text = _deparse(node).casefold()
    return "interval" in text or "now()" in text or "current_date" in text


def _constants(node: object) -> list[object]:
    found: list[object] = []
    if isinstance(node, ast.A_Const):
        found.append(getattr(node.val, "sval", None))
    if isinstance(node, ast.Node):
        for name in node:
            child = getattr(node, name, None)
            for item in child if isinstance(child, tuple) else (child,):
                if isinstance(item, ast.Node):
                    found.extend(_constants(item))
    return found


def _render(node: ast.Node) -> str:
    column = _column(node)
    if column is not None:
        return f"{column} = true"
    if (
        isinstance(node, ast.BoolExpr)
        and node.boolop == BoolExprType.NOT_EXPR
        and len(node.args or ()) == 1
    ):
        negated = _column(node.args[0])
        if negated is not None:
            return f"{negated} = false"
    if isinstance(node, ast.BooleanTest):
        tested = _column(node.arg)
        if tested is not None:
            return {
                BoolTestType.IS_TRUE: f"{tested} = true",
                BoolTestType.IS_FALSE: f"{tested} = false",
                BoolTestType.IS_NOT_TRUE: f"{tested} is not true",
                BoolTestType.IS_NOT_FALSE: f"{tested} is not false",
            }.get(node.booltesttype, _deparse(node))
    if isinstance(node, ast.A_Expr):
        left = _column(node.lexpr)
        if left is not None and node.kind == A_Expr_Kind.AEXPR_IN:
            values = sorted(_deparse(item) for item in node.rexpr or ())
            operator = "not in" if _operator(node) == "<>" else "in"
            return f"{left} {operator} ({', '.join(values)})"
        if left is not None and node.kind == A_Expr_Kind.AEXPR_OP:
            right = node.rexpr
            if isinstance(right, ast.A_Const) and isinstance(right.val, ast.Boolean):
                value = "true" if right.val.boolval else "false"
                if _operator(node) in {"=", "<>"}:
                    negate = _operator(node) == "<>"
                    flipped = {"true": "false", "false": "true"}[value]
                    return f"{left} = {flipped if negate else value}"
            return f"{left} {_operator(node)} {_deparse(right)}"
    return _deparse(node)


def _column(node: ast.Node | None) -> str | None:
    """`is_manual` or `t.is_manual` as a bare, casefolded column name."""
    if not isinstance(node, ast.ColumnRef):
        return None
    last = (node.fields or ())[-1:]
    if not last or not isinstance(last[0], ast.String):
        return None
    return str(last[0].sval).casefold()


def _operator(node: ast.A_Expr) -> str:
    names = [getattr(part, "sval", "") for part in node.name or ()]
    return names[-1] if names else ""


def _deparse(node: ast.Node | None) -> str:
    if node is None:
        return ""
    try:
        stream = RawStream()  # type: ignore[no-untyped-call]
        return str(stream(node))
    except Exception:  # pragma: no cover - defensive: an odd node
        return ""
