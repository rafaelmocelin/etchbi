"""Cast untyped ISO date strings used with INTERVAL so Postgres type-resolves them.

PostgreSQL treats an unknown string next to ``INTERVAL`` as an interval, so
``'2026-08-06' - INTERVAL '30 days'`` fails with *invalid input syntax for type
interval* before any rows are read. The same statement often already has the
correct form elsewhere (``'2026-09-04'::date - INTERVAL '29 days'``).

This rewrite is AST-local and semantics-preserving: only an untyped ISO
date/timestamp literal whose other operand is interval-typed is wrapped in
``::date`` / ``::timestamp``. Columns, already-cast literals, and strings that
are themselves intervals (``'30 days'``) are left alone.

Pure: no I/O, no model calls. Identity when there is nothing to do.
"""

from __future__ import annotations

import re

from pglast import ast, parse_sql
from pglast.enums import A_Expr_Kind
from pglast.stream import RawStream

from backend.query.safety import _walk_nodes

__all__ = ["cast_untyped_date_interval_operands"]

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?$")
_ARITHMETIC_OPS = frozenset({"+", "-"})


def cast_untyped_date_interval_operands(sql: str) -> str:
    """Return SQL with untyped date/timestamp literals next to INTERVAL cast.

    Unparseable SQL and SQL that needs no rewrite are returned unchanged, so
    callers can apply this unconditionally and still be idempotent.
    """
    try:
        parsed = parse_sql(sql)
    except Exception:  # noqa: BLE001 — unparseable SQL is the harness's problem
        return sql
    if len(parsed) != 1:
        return sql

    rewritten = False
    for node in _walk_nodes(parsed[0]):
        if not isinstance(node, ast.A_Expr) or not _is_plus_or_minus(node):
            continue
        left_cast = _cast_if_untyped_date_against_interval(node.lexpr, node.rexpr)
        if left_cast is not None:
            node.lexpr = left_cast
            rewritten = True
        right_cast = _cast_if_untyped_date_against_interval(node.rexpr, node.lexpr)
        if right_cast is not None:
            node.rexpr = right_cast
            rewritten = True

    if not rewritten:
        return sql
    rendered = RawStream()(parsed)  # type: ignore[no-untyped-call]
    return str(rendered)


def _is_plus_or_minus(node: ast.Node) -> bool:
    if not isinstance(node, ast.A_Expr):
        return False
    if node.kind != A_Expr_Kind.AEXPR_OP:
        return False
    name = node.name
    if not isinstance(name, (list, tuple)):
        return False
    return any(
        isinstance(part, ast.String) and part.sval in _ARITHMETIC_OPS for part in name
    )


def _cast_if_untyped_date_against_interval(
    candidate: object,
    other: object,
) -> ast.TypeCast | None:
    if not _is_interval_typed(other):
        return None
    target = _untyped_temporal_target(candidate)
    if target is None or not isinstance(candidate, ast.A_Const):
        return None
    literal = _const_string(candidate)
    if literal is None:
        return None
    return _cast(literal, target)


def _untyped_temporal_target(node: object) -> str | None:
    if not isinstance(node, ast.A_Const):
        return None
    literal = _const_string(node)
    if literal is None:
        return None
    if _ISO_DATE.fullmatch(literal):
        return "date"
    if _ISO_TIMESTAMP.fullmatch(literal):
        return "timestamp"
    return None


def _is_interval_typed(node: object) -> bool:
    current = node
    while isinstance(current, (ast.TypeCast, ast.CollateClause)):
        if isinstance(current, ast.TypeCast) and _type_name(current) == "interval":
            return True
        current = current.arg
    return False


def _type_name(cast: ast.TypeCast) -> str | None:
    names = getattr(cast.typeName, "names", None) or ()
    parts = [getattr(part, "sval", None) for part in names]
    if not parts or any(part is None for part in parts):
        return None
    return str(parts[-1]).lower()


def _const_string(node: ast.A_Const) -> str | None:
    value = node.val
    if isinstance(value, ast.String):
        return value.sval
    return None


def _cast(literal: str, type_name: str) -> ast.TypeCast:
    return ast.TypeCast(  # type: ignore[no-untyped-call]
        arg=ast.A_Const(  # type: ignore[no-untyped-call]
            val=ast.String(sval=literal)  # type: ignore[no-untyped-call]
        ),
        typeName=ast.TypeName(  # type: ignore[no-untyped-call]
            names=(ast.String(sval=type_name),)  # type: ignore[no-untyped-call]
        ),
    )
