"""Population filters: added to a view's SQL, never taken out of it (ADR 0024).

A filter chosen on the Control bar (`squad IN ('North Hub')`) narrows the rows a
view reads. `apply_population_filters` adds it to the reads of the Dataset
table before aggregation.

It never removes or rewrites a condition the model wrote. When the view's own SQL
already constrains the filtered column, that filter is left out and reported in
`constrained`, so the caller can say the view sets the column itself instead of
showing a number that silently disagrees with the filter.

A column is *constrained* when referenced in a `SELECT` reading the table or
a direct projection of it, inside its `WHERE`, `HAVING`, a `JOIN ... ON`, or an
aggregate's `FILTER (WHERE ...)`. A mention only in the projection, `GROUP BY`,
`ORDER BY` or a projected `CASE` does not constrain it: narrowing the population
first is still correct for a view that is "by squad".

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from backend.query.dialect import Dialect
from backend.query.predicate_injector import Predicate, _unique

__all__ = [
    "FilterApplication",
    "apply_population_filters",
    "constrained_columns",
]


@dataclass(frozen=True, slots=True)
class FilterApplication:
    #: The SQL to run.
    sql: str
    #: Columns injected.
    applied: tuple[str, ...]
    #: Columns the view's own SQL already constrains (left alone).
    constrained: tuple[str, ...]
    #: Columns that could not attach (no SELECT reads the table).
    skipped: tuple[str, ...]


def constrained_columns(
    sql: str,
    columns: Iterable[str],
    *,
    table_name: str,
    schema_name: str | None = None,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> frozenset[str]:
    """The `columns` the view's own SQL already constrains (see module docstring)."""
    wanted = {column for column in columns}
    if not wanted:
        return frozenset()
    return dialect.adapter.constrained_columns(
        sql, wanted, table_name=table_name, schema_name=schema_name
    )


def apply_population_filters(
    sql: str,
    predicates: Sequence[Predicate],
    *,
    table_name: str,
    schema_name: str | None = None,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> FilterApplication:
    """Inject every predicate whose column the view does not already constrain.

    Predicates on a constrained column are dropped from the injection and named
    in `constrained`; the rest go to `inject_predicates` unchanged. Raises
    `PredicateInjectionError` when the SQL cannot be parsed or rewritten.
    `schema_name` disambiguates qualified reads of the same table name.
    """
    normalized_sql = sql.strip().removesuffix(";").strip()
    if not predicates:
        return FilterApplication(normalized_sql, (), (), ())

    constrained = constrained_columns(
        sql,
        (predicate.column for predicate in predicates),
        table_name=table_name,
        schema_name=schema_name,
        dialect=dialect,
    )
    constrained_in_order = _unique(
        predicate.column for predicate in predicates if predicate.column in constrained
    )
    remaining = [
        predicate for predicate in predicates if predicate.column not in constrained
    ]
    if not remaining:
        return FilterApplication(normalized_sql, (), constrained_in_order, ())

    injection = dialect.adapter.inject_predicates(
        sql, remaining, table_name=table_name, schema_name=schema_name
    )
    return FilterApplication(
        sql=injection.rewritten_sql,
        applied=injection.applied_columns,
        constrained=constrained_in_order,
        skipped=injection.skipped_columns,
    )
