from __future__ import annotations

import pytest

from backend.query.identifiers import quote_identifier, quoted_relation


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("orders", '"orders"'),
        ("gold.daily_conversion", '"gold.daily_conversion"'),
        ("MyTable", '"MyTable"'),
        ("table with spaces", '"table with spaces"'),
        ("select", '"select"'),
        ('weird"name', '"weird""name"'),
    ],
)
def test_quote_identifier_quotes_and_escapes(name: str, expected: str) -> None:
    assert quote_identifier(name) == expected


@pytest.mark.parametrize(
    ("schema", "table", "expected"),
    [
        ("public", "orders", '"public"."orders"'),
        # The reported bug: a dotted name living inside public.
        ("public", "gold.daily_conversion", '"public"."gold.daily_conversion"'),
        ("Reporting", "Daily Conversion", '"Reporting"."Daily Conversion"'),
        ("gold", "daily_conversion", '"gold"."daily_conversion"'),
    ],
)
def test_quoted_relation_qualifies_and_quotes(
    schema: str, table: str, expected: str
) -> None:
    assert quoted_relation(schema, table) == expected


def test_quoted_relation_without_schema_returns_bare_quoted_table() -> None:
    assert quoted_relation(None, "orders") == '"orders"'
    assert quoted_relation("", "orders") == '"orders"'
