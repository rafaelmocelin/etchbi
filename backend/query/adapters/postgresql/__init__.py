"""PostgreSQL SQL, including the PostgreSQL reader for approved files."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import date

from pglast import ast, parse_sql
from pglast.enums import SQLValueFunctionOp
from pglast.parser import ParseError, scan
from pglast.stream import RawStream

from backend.query import postgres_catalog, postgres_reads, predicate_injector, safety
from backend.query.adapters import (
    postgresql_connection,
    postgresql_instructions,
    postgresql_pool,
    postgresql_profile,
)
from backend.query.adapters.interface import DatabaseAdapter
from backend.query.date_interval_cast import cast_untyped_date_interval_operands
from backend.query.identifiers import quote_identifier


class PostgreSQL:
    instructions = postgresql_instructions
    open_pool = staticmethod(postgresql_pool.open_pool)
    validate = staticmethod(postgresql_connection.validate)
    probe = staticmethod(postgresql_connection.probe)
    list_relations = staticmethod(postgresql_connection.list_relations)
    list_columns = staticmethod(postgresql_connection.list_columns)
    privilege_snippet = staticmethod(postgresql_connection.privilege_snippet)
    profile = staticmethod(postgresql_profile.profile)
    numeric_cast = "::numeric"
    count_cast = "::bigint"
    null_order = " NULLS LAST"
    relations_sql = postgres_catalog.RELATIONS_SQL
    catalog_sql = staticmethod(postgres_catalog.catalog_sql)
    columns_sql = staticmethod(postgres_catalog.columns_sql)
    identifier = staticmethod(quote_identifier)
    prepare = staticmethod(cast_untyped_date_interval_operands)
    check = staticmethod(safety.validate_select_only)
    check_scalar = staticmethod(predicate_injector.validate_scalar_expression)
    reads_relation = staticmethod(safety.reads_relation)
    inject_predicates = staticmethod(predicate_injector.inject_predicates)
    restrict_reads = staticmethod(predicate_injector.restrict_reads)
    constrained_columns = staticmethod(postgres_reads.constrained_columns)

    @classmethod
    def comparison_key(cls, sql: str) -> tuple[str, ...]:
        """Ignore gaps between tokens, never spaces inside a value or name."""
        if "\x00" in sql:
            return (sql,)
        prepared = cls.prepare(sql)
        try:
            return tuple(prepared[t.start : t.end + 1] for t in scan(prepared))
        except (ParseError, UnicodeError):
            # Matching a prior result is optional. Let execution report SQL errors.
            return (sql,)

    @staticmethod
    def mixed_filters(sql: str) -> tuple[str | None, str | None]:
        total = safety.mixed_filter_sum(sql)
        return total, None if total is not None else safety.mixed_filter_ratio(sql)

    @staticmethod
    def inspection_sql(sql: str) -> str:
        return sql

    @staticmethod
    def string_constants(sql: str) -> Iterable[str]:
        try:
            tree = parse_sql(sql)
        except Exception:
            return ()
        return (
            node.val.sval
            for node in _nodes(tree)
            if isinstance(node, ast.A_Const) and isinstance(node.val, ast.String)
        )

    @staticmethod
    def references_wall_clock(sql: str) -> bool:
        try:
            parsed = parse_sql(sql)
        except Exception:
            return False
        return any(_is_wall_clock(node) for node in _nodes(parsed))

    @staticmethod
    def anchor(sql: str, anchor_date: date) -> str | None:
        try:
            parsed = parse_sql(sql)
        except Exception:  # noqa: BLE001 — the safety harness owns parse failures
            return None

        rewritten = False
        for node in _nodes(parsed):
            for field in type(node).__slots__:
                value = getattr(node, field, None)
                replacement = _replacement_for(value, anchor_date)
                if replacement is not None:
                    setattr(node, field, replacement)
                    rewritten = True
                    continue
                if isinstance(value, tuple | list):
                    items = list(value)
                    changed = False
                    for index, item in enumerate(items):
                        item_replacement = _replacement_for(item, anchor_date)
                        if item_replacement is not None:
                            items[index] = item_replacement
                            changed = True
                    if changed:
                        setattr(node, field, tuple(items))
                        rewritten = True

        if not rewritten:
            return None
        return str(RawStream()(parsed))  # type: ignore[no-untyped-call]


# The wall-clock references a relative window is written against. Each maps to
# the literal it is replaced with: a bare date for date-typed functions, a
# timestamp for the rest, so the rewritten SQL keeps its original types.
_DATE_OPS = frozenset(
    {
        SQLValueFunctionOp.SVFOP_CURRENT_DATE,
    }
)
_TIMESTAMP_OPS = frozenset(
    {
        SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP,
        SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP_N,
        SQLValueFunctionOp.SVFOP_LOCALTIMESTAMP,
        SQLValueFunctionOp.SVFOP_LOCALTIMESTAMP_N,
    }
)
_TIMESTAMP_FUNCTIONS = frozenset(
    {"now", "transaction_timestamp", "statement_timestamp"}
)


def _nodes(value: object) -> Iterator[ast.Node]:
    """Every AST node under `value`, tolerating the tuple `parse_sql` returns."""
    if isinstance(value, ast.Node):
        yield value
        for field in type(value).__slots__:
            yield from _nodes(getattr(value, field, None))
    elif isinstance(value, tuple | list):
        for item in value:
            yield from _nodes(item)


def _replacement_for(value: object, anchor_date: date) -> ast.Node | None:
    if not _is_wall_clock(value):
        return None
    if isinstance(value, ast.SQLValueFunction) and value.op in _DATE_OPS:
        return _date_literal(anchor_date)
    # Everything else stood for a point in time: anchor to the end of the
    # anchor day so `< now()` keeps including that day's rows.
    return _timestamp_literal(anchor_date)


def _is_wall_clock(value: object) -> bool:
    if isinstance(value, ast.SQLValueFunction):
        return value.op in _DATE_OPS or value.op in _TIMESTAMP_OPS
    if isinstance(value, ast.FuncCall):
        names = [getattr(part, "sval", None) for part in (value.funcname or ())]
        return len(names) == 1 and names[0] in _TIMESTAMP_FUNCTIONS and not value.args
    return False


def _date_literal(anchor_date: date) -> ast.TypeCast:
    return _cast(anchor_date.isoformat(), "date")


def _timestamp_literal(anchor_date: date) -> ast.TypeCast:
    return _cast(f"{anchor_date.isoformat()} 23:59:59.999999", "timestamp")


def _cast(literal: str, type_name: str) -> ast.TypeCast:
    # pglast ships no annotations for its node constructors, so each call
    # suppresses the untyped-call error.
    return ast.TypeCast(  # type: ignore[no-untyped-call]
        arg=ast.A_Const(  # type: ignore[no-untyped-call]
            val=ast.String(sval=literal)  # type: ignore[no-untyped-call]
        ),
        typeName=ast.TypeName(  # type: ignore[no-untyped-call]
            names=(ast.String(sval=type_name),)  # type: ignore[no-untyped-call]
        ),
    )


ADAPTER: DatabaseAdapter = PostgreSQL()
