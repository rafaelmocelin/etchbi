"""A tile may only drop a period caption when the query proves it wrong.

A widget's subtitle is prose, but "All time" is a *claim about the data*. The
wrapper may remove that claim only when the stored SQL clearly restricts a time
window — not when a regex fails to find a date predicate, and not when a
dashboard preset disagrees with the agent's spelling.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import re

from backend.widgets.specs import strip_forbidden_widget_fields, widget_allows_subtitle

__all__ = [
    "claims_a_period",
    "sql_filters_a_period",
    "drop_unsupported_period_claim",
]

_PERIOD_CLAIM = re.compile(
    r"\b(?:last\s+\d+\s+(?:complete\s+|full\s+|calendar\s+)?days?"
    r"|past\s+\d+\s+(?:complete\s+|full\s+|calendar\s+)?days?"
    r"|all[\s-]?time|"
    r"year[- ]to[- ]date|month[- ]to[- ]date|week[- ]to[- ]date|"
    r"this\s+(?:week|month|quarter|year)|today|yesterday)\b",
    flags=re.IGNORECASE,
)

_ALL_TIME_CLAIM = re.compile(r"\ball[\s-]?time\b", flags=re.IGNORECASE)

_DATE_PREDICATE = re.compile(
    r"\b(?:date|day|month|timestamp|created_at|ordered_at)\b[^\n]*"
    r"(?:>=|<=|between|>|<)",
    flags=re.IGNORECASE,
)


def claims_a_period(text: str) -> bool:
    """Whether this prose names a time window."""
    return bool(_PERIOD_CLAIM.search(text))


def sql_filters_a_period(sql: str) -> bool:
    """Whether this query restricts itself to a time window."""
    return bool(_DATE_PREDICATE.search(sql))


def _claims_all_time(text: str) -> bool:
    return bool(_ALL_TIME_CLAIM.search(text))


def drop_unsupported_period_claim(
    spec: dict[str, object],
    *,
    sql: str,
) -> dict[str, object]:
    """Remove a subtitle only when the query proves an all-time claim is false.

    A caption naming a bounded window is left alone when the SQL predicate is
    absent or unrecognised — that is unproven, not wrong. The inverted defect
    this fixes is deleting a correct "All time" caption because the regex did
    not see a filter.
    """
    if not widget_allows_subtitle(spec):
        return strip_forbidden_widget_fields(spec)
    subtitle = spec.get("subtitle")
    if not isinstance(subtitle, str) or not subtitle.strip():
        return spec
    if _claims_all_time(subtitle) and sql_filters_a_period(sql):
        remaining = dict(spec)
        remaining.pop("subtitle", None)
        return remaining
    return spec
