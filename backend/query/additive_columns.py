"""Which output columns of a grouped query add up across its rows (ADR 0024).

A result that lists groups (`SELECT week, SUM(revenue) ... GROUP BY 1`) has
rows that are disjoint, so the sum of a `SUM` or `COUNT` column over all rows is
the total of the population the query covers. That total is a fact about the
SQL and the rows: EtchBI prints it next to the rows the model reads, so the model
quotes it instead of adding rows in its head (RB-8).

A share column, `x / SUM(x) OVER ()`, adds up too, but only over a result that
leaves groups out (`LIMIT`, `HAVING`): its total is then the returned groups'
combined share ("the top 10 together"), which the model would otherwise add up
in its head (RB-11). Over every group it would be 100%, so it gets no total.

Everything else is left out because its rows do not add up: averages, minimums
and maximums, distinct counts, ratios, window functions, `CASE` and plain
columns. So are queries whose rows already hold a total (`ROLLUP`, `CUBE`,
`GROUPING SETS`, a `UNION` with a hand-made total row) and queries with no
`GROUP BY`. Pure functions of the SQL text and the rows; unparseable SQL means
nothing is additive and nothing raises.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation

from pglast import ast, parse_sql
from pglast.enums import A_Expr_Kind, SetOperation
from pglast.stream import RawStream

from backend.query.safety import _function_name, _is_operator

__all__ = [
    "additive_output_columns",
    "column_totals",
    "covers_every_group",
    "plain_number",
    "share_columns",
    "share_ratio_columns",
]

#: Casts that keep a sum exact. `::bigint` and the like round each group.
_EXACT_CASTS = frozenset({"numeric", "decimal", "float4", "float8"})


def additive_output_columns(sql: str) -> frozenset[str]:
    """Casefolded names of the top-level output columns whose rows add up."""
    select = _single_select(sql)
    return frozenset() if select is None else _additive_columns(select, {})


def _single_select(sql: str) -> ast.SelectStmt | None:
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        parsed = parse_sql(sql)
    except Exception:
        return None
    if len(parsed) != 1 or not isinstance(parsed[0].stmt, ast.SelectStmt):
        return None
    return parsed[0].stmt


def _additive_columns(
    select: ast.SelectStmt, ctes: Mapping[str, ast.Node]
) -> frozenset[str]:
    if select.op != SetOperation.SETOP_NONE:
        return frozenset()
    ctes = {**ctes, **_ctes_of(select)}
    group = select.groupClause or ()
    if not group:
        return _passed_through(select, ctes)
    if any(isinstance(item, ast.GroupingSet) for item in group):
        return frozenset()

    names: list[str | None] = [_output_name(target) for target in select.targetList]
    additive: set[str] = set()
    for name, target in zip(names, select.targetList, strict=True):
        # A name two columns share is one key in a row: leave it out.
        if name is not None and names.count(name) == 1 and _is_additive(target.val):
            additive.add(name)
    return frozenset(additive)


def _ctes_of(select: ast.SelectStmt) -> dict[str, ast.Node]:
    clause = select.withClause
    if clause is None:
        return {}
    return {
        str(cte.ctename).casefold(): cte.ctequery
        for cte in clause.ctes or ()
        if isinstance(cte, ast.CommonTableExpr) and cte.ctename
    }


def _grouped_source(
    select: ast.SelectStmt, ctes: Mapping[str, ast.Node]
) -> ast.SelectStmt | None:
    """The one relation a select with no `GROUP BY` reads row for row.

    `SELECT week, rev, LAG(rev) OVER (...) FROM weekly` keeps one row per group
    of `weekly`, so `rev` still adds up: adding a change column to a grouped
    query must not take its totals away. A `WHERE`, `DISTINCT` or join on top
    changes which rows there are, so none of those qualify.
    """
    if (
        select.whereClause is not None
        or select.havingClause is not None
        or select.distinctClause
        or len(select.fromClause or ()) != 1
    ):
        return None
    source = select.fromClause[0]
    if isinstance(source, ast.RangeSubselect) and isinstance(
        source.subquery, ast.SelectStmt
    ):
        return source.subquery
    if isinstance(source, ast.RangeVar) and not source.schemaname:
        inner = ctes.get(str(source.relname).casefold())
        return inner if isinstance(inner, ast.SelectStmt) else None
    return None


def _passed_through(
    select: ast.SelectStmt, ctes: Mapping[str, ast.Node]
) -> frozenset[str]:
    """Output columns that pass an additive column of the grouped source on."""
    inner = _grouped_source(select, ctes)
    if inner is None:
        return frozenset()
    inner_additive = _additive_columns(inner, ctes)
    if not inner_additive:
        return frozenset()
    names: list[str | None] = []
    sources: list[str | None] = []
    for target in select.targetList or ():
        referenced = _referenced_column(target.val)
        names.append(str(target.name).casefold() if target.name else referenced)
        sources.append(referenced)
    return frozenset(
        name
        for name, referenced in zip(names, sources, strict=True)
        if name is not None
        and names.count(name) == 1
        and referenced is not None
        and referenced in inner_additive
    )


def _referenced_column(node: ast.Node | None) -> str | None:
    """`rev` or `w.rev` as a bare column reference, casefolded."""
    if not isinstance(node, ast.ColumnRef):
        return None
    last = (node.fields or ())[-1:]
    if not last or not isinstance(last[0], ast.String):
        return None
    return str(last[0].sval).casefold()


def share_ratio_columns(sql: str) -> frozenset[str]:
    """Casefolded names of the output columns that are a share of a total.

    `SUM(x) / SUM(SUM(x)) OVER ()` in a grouped select, or `rev / SUM(rev) OVER ()`
    on top of a grouped CTE or subquery: an additive numerator over the sum of
    the same expression across every group (an empty window, so the window sees
    the groups before any `LIMIT`). Casts and `NULLIF(..., 0)` are allowed.
    """
    select = _single_select(sql)
    return frozenset() if select is None else _share_ratios(select, {})


def _share_ratios(
    select: ast.SelectStmt, ctes: Mapping[str, ast.Node]
) -> frozenset[str]:
    if select.op != SetOperation.SETOP_NONE:
        return frozenset()
    ctes = {**ctes, **_ctes_of(select)}
    group = select.groupClause or ()
    if group:
        if any(isinstance(item, ast.GroupingSet) for item in group):
            return frozenset()
        is_part = _is_additive
    else:
        inner = _grouped_source(select, ctes)
        if inner is None:
            return frozenset()
        inner_additive = _additive_columns(inner, ctes)
        if not inner_additive:
            return frozenset()

        def is_part(node: ast.Node | None) -> bool:
            return _referenced_column(node) in inner_additive

    names: list[str | None] = [_output_name(target) for target in select.targetList]
    return frozenset(
        name
        for name, target in zip(names, select.targetList, strict=True)
        if name is not None
        and names.count(name) == 1
        and _is_share_ratio(target.val, is_part)
    )


def _is_share_ratio(node: ast.Node | None, is_part: Callable[..., bool]) -> bool:
    node = _without_casts(node)
    if not isinstance(node, ast.A_Expr) or not _is_operator(node, "/"):
        return False
    part = _without_casts(node.lexpr)
    whole = _without_casts(node.rexpr)
    if (
        isinstance(whole, ast.A_Expr)
        and whole.kind == A_Expr_Kind.AEXPR_NULLIF
        and _is_numeric_constant(whole.rexpr)
    ):
        whole = _without_casts(whole.lexpr)
    if not isinstance(whole, ast.FuncCall) or not _is_whole_sum(whole):
        return False
    return is_part(part) and _same_expression(_without_casts(whole.args[0]), part)


def _is_whole_sum(call: ast.FuncCall) -> bool:
    """`SUM(e) OVER ()`: one argument, every row of the result in the window."""
    window = call.over
    name = _function_name(call)
    return (
        window is not None
        and not window.partitionClause
        and not window.orderClause
        and not window.refname
        and not window.name
        and not call.agg_distinct
        and call.agg_filter is None
        and name is not None
        and name.rsplit(".", maxsplit=1)[-1] == "sum"
        and len(call.args or ()) == 1
    )


def _without_casts(node: ast.Node | None) -> ast.Node | None:
    while isinstance(node, ast.TypeCast):
        node = node.arg
    return node


def _deparsed(node: ast.Node) -> str:
    # A RawStream keeps state between calls: one per expression.
    stream = RawStream()  # type: ignore[no-untyped-call]
    return str(stream(node)).casefold()


def _same_expression(left: ast.Node | None, right: ast.Node | None) -> bool:
    if left is None or right is None:
        return False
    try:
        return _deparsed(left) == _deparsed(right)
    except Exception:  # pragma: no cover - defensive: deparse of an odd node
        return False


def column_totals(
    sql: str, rows: Sequence[Mapping[str, object]]
) -> dict[str, int | float]:
    """The total of every additive column over all of `rows`, when there are 2+.

    Sums are exact (decimal), then written as the model reads numbers: a whole
    total as an integer, otherwise a float. A column with any value that is not
    a number is left out; NULLs are skipped as SQL does.
    """
    if len(rows) < 2:
        return {}
    additive = additive_output_columns(sql)
    if not covers_every_group(sql):
        additive |= share_ratio_columns(sql)
    if not additive:
        return {}
    totals: dict[str, int | float] = {}
    for key in rows[0]:
        if key.casefold() not in additive:
            continue
        total = _exact_sum(row.get(key) for row in rows)
        if total is not None:
            totals[key] = plain_number(total)
    return totals


def covers_every_group(sql: str) -> bool:
    """Whether the top-level query returns every group it computes.

    False with a `LIMIT`, `OFFSET`, `FETCH` or `HAVING` on the outermost select:
    its rows are then some of the groups, and a share of their total would be
    quoted as a share of everything. When the outermost select only passes a
    grouped CTE or subquery on row for row, that source's own cut counts too.
    Unparseable SQL, several statements and set operations are False.
    """
    select = _single_select(sql)
    return select is not None and _keeps_every_group(select, {})


def _keeps_every_group(select: ast.SelectStmt, ctes: Mapping[str, ast.Node]) -> bool:
    if (
        select.op != SetOperation.SETOP_NONE
        or select.limitCount is not None
        or select.limitOffset is not None
        or select.havingClause is not None
    ):
        return False
    ctes = {**ctes, **_ctes_of(select)}
    if select.groupClause:
        return True
    inner = _grouped_source(select, ctes)
    return inner is None or _keeps_every_group(inner, ctes)


def share_columns(
    sql: str,
    rows: Sequence[Mapping[str, object]],
    totals: Mapping[str, int | float],
) -> list[str]:
    """The total columns whose rows may carry a share of the total.

    Needs a query that lists every group (`covers_every_group`). A column
    qualifies when its total is positive and none of its values is negative or
    not a number: a share of a total that mixes signs means nothing. Decided
    over all rows, so a later reader of a stored sample reaches the same answer.
    """
    if not totals or not covers_every_group(sql):
        return []
    return [
        key
        for key, total in totals.items()
        if total > 0 and all(_is_share_value(row.get(key)) for row in rows)
    ]


def _is_share_value(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return False
    return value >= 0


def plain_number(value: Decimal) -> int | float:
    """A decimal as the model reads it: an integer when whole, else a float."""
    return int(value) if value % 1 == 0 else float(value)


def _exact_sum(values: Iterable[object]) -> Decimal | None:
    total = Decimal(0)
    seen = False
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
            return None
        try:
            number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
        except InvalidOperation:  # pragma: no cover - defensive
            return None
        if not number.is_finite():
            return None
        total += number
        seen = True
    return total if seen else None


def _output_name(target: ast.ResTarget) -> str | None:
    """The column's name in the result: its alias, or the aggregate's own name
    (`sum`, `count`) when it has none. Other unnamed expressions are `None`."""
    if target.name:
        return str(target.name).casefold()
    if isinstance(target.val, ast.FuncCall):
        name = _function_name(target.val)
        if name is not None:
            return name.rsplit(".", maxsplit=1)[-1]
    return None


def _is_additive(node: ast.Node | None) -> bool:
    if isinstance(node, ast.FuncCall):
        return _is_additive_aggregate(node)
    if isinstance(node, ast.TypeCast):
        names = [getattr(part, "sval", None) for part in node.typeName.names or ()]
        return bool(names) and names[-1] in _EXACT_CASTS and _is_additive(node.arg)
    if isinstance(node, ast.CoalesceExpr):
        args = list(node.args or ())
        return (
            len(args) == 2 and _is_additive(args[0]) and _is_numeric_constant(args[1])
        )
    if isinstance(node, ast.A_Expr):
        left, right = node.lexpr, node.rexpr
        if _is_operator(node, "+") or _is_operator(node, "-"):
            return _is_additive(left) and _is_additive(right)
        if _is_operator(node, "*"):
            return (_is_numeric_constant(left) and _is_additive(right)) or (
                _is_numeric_constant(right) and _is_additive(left)
            )
    return False


def _is_additive_aggregate(call: ast.FuncCall) -> bool:
    """`SUM(x)`, `COUNT(*)` or `COUNT(x)`, optionally FILTERed; never DISTINCT."""
    if call.over is not None or call.agg_distinct:
        return False
    name = _function_name(call)
    if name is None:
        return False
    name = name.rsplit(".", maxsplit=1)[-1]
    if name == "sum":
        return len(call.args or ()) == 1
    return name == "count" and (call.agg_star or len(call.args or ()) == 1)


def _is_numeric_constant(node: ast.Node | None) -> bool:
    while isinstance(node, ast.TypeCast):
        node = node.arg
    if not isinstance(node, ast.A_Const) or node.isnull:
        return False
    return isinstance(node.val, ast.Integer | ast.Float)
