"""Turn long-format rows into the wide rows a multi-line trend is drawn from.

A result can hold one row per (x, group), such as ``date, region, ftd``. A line
chart asked to draw one line per group reads those rows through this module:
each distinct group value becomes a column, each x one wide row. Build
(``from_result``) and every later projection (``projection``) share it, so the
lines a report draws are re-derived from whatever groups the rows hold now.

The lines drawn are the ``limit`` groups with the largest total, ties broken by
group text. What is left out is counted, so the chart can say so.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from backend.widgets.measure_format import parse_measure

type Row = Mapping[str, object]

#: How a group whose value is NULL is named, as a line and as a legend entry.
NULL_GROUP_LABEL = "(none)"

#: How many lines a pivoted trend draws: the catalog's series cap.
PIVOT_MAX_LINES = 5

_TOP_LINES_SENTENCE = re.compile(r"\s*Showing the top \d+ of \d+ lines\.")


def group_text(value: object) -> str:
    """A group value as the text its line is named by."""
    if value is None:
        return NULL_GROUP_LABEL
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def top_lines_sentence(shown: int, total: int) -> str:
    """The caption sentence saying that only ``shown`` of ``total`` lines are drawn."""
    return f"Showing the top {shown} of {total} lines."


def without_top_lines_sentence(caption: str | None) -> str:
    """``caption`` with any earlier top-lines sentence removed, so it is not doubled."""
    if not caption:
        return ""
    return _TOP_LINES_SENTENCE.sub("", caption).strip()


def has_repeated_pairs(rows: Sequence[Row], x_key: str, group_key: str) -> bool:
    """Whether some (x, group) pair appears on more than one row.

    A long-format trend has one point per (x, group); a repeated pair is two
    points in one place, which no line can show.
    """
    seen: set[tuple[str, str]] = set()
    for row in rows:
        pair = (str(row.get(x_key)), group_text(row.get(group_key)))
        if pair in seen:
            return True
        seen.add(pair)
    return False


def pivot_long_rows(
    rows: Sequence[Row],
    x_key: str,
    group_key: str,
    value_key: str,
    limit: int,
) -> tuple[list[dict[str, object]], list[str], int]:
    """Pivot long rows into ``(wide_rows, group_names, total_groups)``.

    ``wide_rows`` has one row per distinct x, in first-seen order, holding the
    raw x value under ``x_key`` and, under each kept group name, that group's
    value at that x (``None`` where the group has no row). ``group_names`` are
    the ``limit`` groups with the largest total of ``value_key``, largest
    first; ``total_groups`` counts every group in ``rows``.
    """
    totals: dict[str, Decimal] = {}
    for row in rows:
        name = group_text(row.get(group_key))
        totals.setdefault(name, Decimal(0))
        amount = _amount(row.get(value_key))
        if amount is not None:
            totals[name] += amount
    ordered = sorted(totals, key=lambda name: (-totals[name], name))
    kept = ordered[:limit]
    kept_set = set(kept)

    x_order: list[str] = []
    x_raw: dict[str, object] = {}
    values: dict[str, dict[str, object]] = {}
    for row in rows:
        name = group_text(row.get(group_key))
        if name not in kept_set:
            continue
        x_identity = str(row.get(x_key))
        if x_identity not in values:
            x_order.append(x_identity)
            x_raw[x_identity] = row.get(x_key)
            values[x_identity] = {}
        values[x_identity].setdefault(name, row.get(value_key))

    wide: list[dict[str, object]] = []
    for x_identity in x_order:
        wide_row: dict[str, object] = {x_key: x_raw[x_identity]}
        for name in kept:
            wide_row[name] = values[x_identity].get(name)
        wide.append(wide_row)
    return wide, kept, len(ordered)


def _amount(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        finite = value == value and abs(value) != float("inf")
        return Decimal(str(value)) if finite else None
    if isinstance(value, str):
        return parse_measure(value)
    return None
