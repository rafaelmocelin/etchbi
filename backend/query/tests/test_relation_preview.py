from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from backend.query.relation_preview import (
    SAMPLE_ROW_LIMIT,
    RelationColumn,
    RelationPreview,
    assemble_preview,
    catalog_sql,
    columns_sql,
    sample_rows_sql,
)
from backend.shared.errors import RelationNotFoundError

# --- SQL builders: pure string assembly, no I/O -----------------------------


def test_catalog_sql_filters_by_schema_and_table_and_relkind() -> None:
    sql = catalog_sql("gold", "daily_conversion")
    assert "n.nspname = 'gold'" in sql
    assert "c.relname = 'daily_conversion'" in sql
    assert "relkind IN ('r', 'p', 'v', 'm', 'f')" in sql
    assert "reltuples < 0" in sql
    # Load-bearing: a relation this role cannot SELECT must come back with no
    # catalog row so the preview answers "not found" instead of failing on the
    # sample query.
    assert "has_table_privilege(current_user, c.oid, 'SELECT')" in sql


def test_catalog_sql_escapes_embedded_quotes() -> None:
    sql = catalog_sql("go'ld", "dai'ly")
    assert "go''ld" in sql
    assert "dai''ly" in sql


def test_columns_sql_uses_pg_attribute_and_orders_by_attnum() -> None:
    sql = columns_sql("gold", "daily_conversion")
    assert "pg_catalog.pg_attribute" in sql
    assert "n.nspname = 'gold'" in sql
    assert "c.relname = 'daily_conversion'" in sql
    assert "NOT a.attisdropped" in sql
    assert "ORDER BY a.attnum" in sql


def test_columns_sql_escapes_embedded_quotes() -> None:
    sql = columns_sql("go'ld", "dai'ly")
    assert "go''ld" in sql
    assert "dai''ly" in sql


def test_sample_rows_sql_uses_quoted_relation_and_limit() -> None:
    sql = sample_rows_sql("gold", "daily_conversion")
    assert sql == (f'SELECT * FROM "gold"."daily_conversion" LIMIT {SAMPLE_ROW_LIMIT}')
    assert SAMPLE_ROW_LIMIT == 5


def test_sample_rows_sql_qualifies_dotted_table_names() -> None:
    """A table literally named ``gold.daily_conversion`` inside ``public``
    must stay one quoted identifier — never parsed as schema.table."""
    sql = sample_rows_sql("public", "gold.daily_conversion")
    assert sql == (
        f'SELECT * FROM "public"."gold.daily_conversion" LIMIT {SAMPLE_ROW_LIMIT}'
    )


# --- assemble_preview(): pure assembly, no I/O ------------------------------


def test_assemble_preview_happy_path_table() -> None:
    preview = assemble_preview(
        "gold",
        "daily_conversion",
        catalog_rows=[{"relkind": "r", "row_estimate": 86000}],
        column_rows=[
            {"name": "date", "data_type": "date"},
            {"name": "clicks", "data_type": "integer"},
        ],
        sample_rows=[{"date": date(2026, 8, 16), "clicks": 4182}],
    )
    assert preview == RelationPreview(
        schema_name="gold",
        table_name="daily_conversion",
        kind="table",
        row_estimate=86000,
        columns=[
            RelationColumn(name="date", data_type="date"),
            RelationColumn(name="clicks", data_type="integer"),
        ],
        sample_rows=[{"date": "2026-08-16", "clicks": 4182}],
    )


def test_assemble_preview_view_kind() -> None:
    preview = assemble_preview(
        "gold",
        "daily_conversion_v",
        catalog_rows=[{"relkind": "v", "row_estimate": 100}],
        column_rows=[{"name": "date", "data_type": "date"}],
        sample_rows=[],
    )
    assert preview.kind == "view"


def test_assemble_preview_row_estimate_null_when_never_analyzed() -> None:
    """The catalog query already nulls out reltuples=-1, so the assembler
    just has to pass a ``None`` row_estimate through untouched."""
    preview = assemble_preview(
        "public",
        "brand_new_table",
        catalog_rows=[{"relkind": "r", "row_estimate": None}],
        column_rows=[{"name": "id", "data_type": "integer"}],
        sample_rows=[],
    )
    assert preview.row_estimate is None


def test_assemble_preview_missing_catalog_row_raises_relation_not_found() -> None:
    """`pg_attribute` is not privilege-filtered but the catalog lookup is, so
    columns-without-a-catalog-row is exactly the shape a relation this role
    cannot SELECT produces. That is "not previewable", not a preview with a
    guessed kind — and it must not go on to run the sample query."""
    with pytest.raises(RelationNotFoundError):
        assemble_preview(
            "gold",
            "daily_conversion",
            catalog_rows=[],
            column_rows=[{"name": "date", "data_type": "date"}],
            sample_rows=[],
        )


def test_assemble_preview_no_columns_raises_relation_not_found() -> None:
    with pytest.raises(RelationNotFoundError):
        assemble_preview(
            "gold",
            "does_not_exist",
            catalog_rows=[],
            column_rows=[],
            sample_rows=[],
        )


def test_assemble_preview_no_columns_raises_even_with_a_catalog_row() -> None:
    """The empty column list is the authoritative not-found signal — a
    caller must not skip the sample-rows query based on the catalog result
    alone."""
    with pytest.raises(RelationNotFoundError):
        assemble_preview(
            "gold",
            "does_not_exist",
            catalog_rows=[{"relkind": "r", "row_estimate": 0}],
            column_rows=[],
            sample_rows=[],
        )


def test_assemble_preview_error_message_names_the_relation() -> None:
    with pytest.raises(RelationNotFoundError, match='"gold"."ghost"'):
        assemble_preview(
            "gold", "ghost", catalog_rows=[], column_rows=[], sample_rows=[]
        )


# --- JSON-safety of sample row values ---------------------------------------


def test_assemble_preview_sample_rows_are_json_safe() -> None:
    preview = assemble_preview(
        "gold",
        "daily_conversion",
        catalog_rows=[{"relkind": "r", "row_estimate": 1}],
        column_rows=[{"name": "amount", "data_type": "numeric"}],
        sample_rows=[
            {
                "amount": Decimal("19.99"),
                "created_at": datetime(2026, 8, 16, 12, 30, 0),
                "created_date": date(2026, 8, 16),
                "note": None,
            }
        ],
    )
    [row] = preview.sample_rows
    assert row["amount"] == "19.99"
    assert row["created_at"] == "2026-08-16 12:30:00"
    assert row["created_date"] == "2026-08-16"
    assert row["note"] is None
    # Every value round-tripped through json.dumps/json.loads already —
    # nothing left that a real JSON response encoder could choke on.
    import json

    json.dumps(preview.sample_rows)


def test_assemble_preview_empty_sample_rows_is_not_an_error() -> None:
    """An empty *sample* is a valid, non-empty table — only an empty
    *column* list means "not found"."""
    preview = assemble_preview(
        "gold",
        "daily_conversion",
        catalog_rows=[{"relkind": "r", "row_estimate": 0}],
        column_rows=[{"name": "date", "data_type": "date"}],
        sample_rows=[],
    )
    assert preview.sample_rows == []
