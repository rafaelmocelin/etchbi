"""PostgreSQL identifier quoting — the single source of truth for turning a
stored ``schema_name`` / ``table_name`` into a SQL-safe relation reference.

Every agent that writes SQL (Insight, Configurator, dashboard tiles) and the
deterministic profiler reference the customer table through these helpers so
that identifiers with dots, uppercase letters, spaces, or reserved words are
always quoted consistently. A table literally named ``gold.daily_conversion``
living in the ``public`` schema must be referenced as
``"public"."gold.daily_conversion"`` — never ``gold.daily_conversion`` (which
Postgres parses as schema ``gold`` + table ``daily_conversion``).
"""
from __future__ import annotations

__all__ = ["quote_identifier", "quoted_relation"]


def quote_identifier(name: str) -> str:
    """Quote a single SQL identifier, escaping embedded double quotes.

    ``quote_identifier('gold.daily_conversion')`` -> ``"gold.daily_conversion"``
    ``quote_identifier('My"Table')`` -> ``"My""Table"``
    """
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def quoted_relation(schema_name: str | None, table_name: str) -> str:
    """Build a fully-qualified, double-quoted relation reference.

    ``quoted_relation('public', 'gold.daily_conversion')``
        -> ``"public"."gold.daily_conversion"``

    A missing/blank schema yields the bare quoted table so callers can still
    rely on a valid reference.
    """
    quoted_table = quote_identifier(table_name)
    if not schema_name:
        return quoted_table
    return f"{quote_identifier(schema_name)}.{quoted_table}"
