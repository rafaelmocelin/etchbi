"""Live filter-values SQL — the single builder for control-bar value lists.

A dashboard filter needs its option list to come from the data, not from a
hand-maintained enum: ``SELECT DISTINCT <col> FROM <relation>`` against the
customer database, optionally narrowed by upstream (cascading-parent)
predicates so "Site Name" only offers values live under the selected
"Site Tag".

Safety properties, in order:

1. Identifiers (column + relation) are quoted for the Dataset's dialect. The
   relation reference comes from the stored Dataset row.
2. Upstream predicates go through the dialect's AST injector.
3. The final assembled statement is re-validated by the dialect's read-only
   harness before it is handed to the CustomerPool, which validates again and
   enforces the 30s timeout and row cap.

The default excludes NULL for legacy readers. A picker that supports
missing values can include NULL, ahead of the capped text choices.
"""

from __future__ import annotations

from backend.query.dialect import Dialect
from backend.query.predicate_injector import Predicate

__all__ = ["FILTER_VALUES_CAP", "build_filter_values_sql"]

# Hard cap on the number of distinct values returned to the control bar.
# The query fetches cap + 1 rows so callers can detect truncation without a
# second COUNT round-trip.
FILTER_VALUES_CAP = 200


def build_filter_values_sql(
    *,
    schema_name: str | None,
    table_name: str,
    column: str,
    predicates: list[Predicate],
    cap: int = FILTER_VALUES_CAP,
    include_missing: bool = False,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    """Build the harness-validated DISTINCT-values statement.

    Shape: ``SELECT DISTINCT <col> FROM <relation> WHERE <col> IS NOT NULL
    [AND <upstream predicates>] ORDER BY <col> LIMIT <cap + 1>``.

    Raises ``PredicateInjectionError`` if upstream predicates cannot be
    injected and ``SafetyHarnessError`` if the assembled statement does not
    pass the SELECT-only harness.
    """
    quoted_column = dialect.identifier(column)
    relation = dialect.relation(schema_name, table_name)
    null_order = " NULLS FIRST" if include_missing else dialect.adapter.null_order
    condition = "" if include_missing else f" WHERE {quoted_column} IS NOT NULL"
    base_sql = (
        f"SELECT DISTINCT {quoted_column} FROM {relation}"
        f"{condition}"
        f" ORDER BY {quoted_column}{null_order}"
        f" LIMIT {cap + 1}"
    )

    injection = dialect.adapter.inject_predicates(
        base_sql, predicates, table_name=table_name, schema_name=schema_name
    )
    final_sql = injection.rewritten_sql

    # inject_predicates only re-validates when it rewrites; validate the
    # no-predicate path too so every emitted statement passed the harness.
    dialect.check(final_sql)
    return final_sql
