"""Relation preview — catalog lookup + a five-row sample for one table or
view on a customer connection, used by the "New dataset" table picker so an
admin can see what a table looks like before a Dataset is created from it.

Public interface:
  catalog_sql(schema_name, table_name) -> str
  columns_sql(schema_name, table_name) -> str
  sample_rows_sql(schema_name, table_name) -> str
  assemble_preview(schema_name, table_name, catalog_rows=, column_rows=,
                    sample_rows=) -> RelationPreview

The three SQL builders are pure string assembly (no I/O) so callers can run
them through any executor — in production that is ``CustomerPool``, in tests
it is nothing at all. ``assemble_preview`` is likewise pure: it takes already
-fetched row lists and either returns a ``RelationPreview`` or raises
``RelationNotFoundError``, so both the happy path and the not-found path are
testable without a database.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.query.dialect import Dialect
from backend.shared.errors import RelationNotFoundError
from backend.shared.jsonable import json_safe_rows

__all__ = [
    "SAMPLE_ROW_LIMIT",
    "RelationColumn",
    "RelationPreview",
    "catalog_sql",
    "columns_sql",
    "sample_rows_sql",
    "assemble_preview",
]

SAMPLE_ROW_LIMIT = 5


@dataclass(frozen=True, slots=True)
class RelationColumn:
    name: str
    data_type: str


@dataclass(frozen=True, slots=True)
class RelationPreview:
    schema_name: str
    table_name: str
    kind: str  # "table" | "view"
    row_estimate: int | None
    columns: list[RelationColumn]
    sample_rows: list[dict[str, object]]


def catalog_sql(
    schema_name: str, table_name: str, *, dialect: Dialect = Dialect.POSTGRESQL
) -> str:
    return dialect.adapter.catalog_sql(schema_name, table_name)


def columns_sql(
    schema_name: str, table_name: str, *, dialect: Dialect = Dialect.POSTGRESQL
) -> str:
    return dialect.adapter.columns_sql(schema_name, table_name)


def sample_rows_sql(
    schema_name: str, table_name: str, *, dialect: Dialect = Dialect.POSTGRESQL
) -> str:
    """At most ``SAMPLE_ROW_LIMIT`` rows, unordered — a preview, not a
    profile. Callers should only run this after confirming the relation has
    columns (see ``assemble_preview``'s not-found contract); running it
    against a nonexistent relation raises a raw Postgres error instead of the
    typed ``RelationNotFoundError``.
    """
    relation = dialect.relation(schema_name, table_name)
    return f"SELECT * FROM {relation} LIMIT {SAMPLE_ROW_LIMIT}"


def assemble_preview(
    schema_name: str,
    table_name: str,
    *,
    catalog_rows: list[dict[str, object]],
    column_rows: list[dict[str, object]],
    sample_rows: list[dict[str, object]],
) -> RelationPreview:
    """Pure assembly of a ``RelationPreview`` from already-fetched rows.

    Raises ``RelationNotFoundError`` when either row list is empty. A real
    table or view always has at least one live column and one privilege-
    filtered catalog row, so an empty list means the schema/table pair is
    not previewable by this role — it never existed, it was dropped since
    the caller last listed tables, or the read-only role cannot SELECT it.
    All three are the same answer to the caller, and all three must skip the
    sample-rows query rather than let it fail with a raw driver error.
    """
    if not catalog_rows or not column_rows:
        raise RelationNotFoundError(
            f'Relation "{schema_name}"."{table_name}" was not found.'
        )

    catalog_row = catalog_rows[0]
    kind = "view" if catalog_row.get("relkind") in ("v", "m") else "table"
    row_estimate_raw = catalog_row.get("row_estimate")
    row_estimate = (
        int(row_estimate_raw) if isinstance(row_estimate_raw, (int, float)) else None
    )

    columns = [
        RelationColumn(name=str(row["name"]), data_type=str(row["data_type"]))
        for row in column_rows
    ]

    return RelationPreview(
        schema_name=schema_name,
        table_name=table_name,
        kind=kind,
        row_estimate=row_estimate,
        columns=columns,
        sample_rows=json_safe_rows(sample_rows),
    )
