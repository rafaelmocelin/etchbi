"""Relative date presets ("Reporting period") for dashboard tile data.

A preset is stored and transmitted as a *token* (e.g. ``month_to_date``) and
re-resolved on every view against the Dataset's data anchor —
``latest_data_date = MAX(canonical_timestamp)`` — never against the wall
clock. See ADR 0004 and the CONTEXT.md "Reporting period" / "Latest data
date" glossary entries.

Resolution semantics (all bounds computed from the anchor's calendar date):

- ``today``           → ``[anchor, anchor + 1d)``
- ``last_N_days``     → ``[anchor - (N - 1)d, anchor + 1d)`` — N calendar
  days ending on (and including) the anchor day.
- ``week_to_date``    → ``[Monday of the anchor's ISO week, anchor + 1d)``
- ``month_to_date``   → ``[first of the anchor's month, anchor + 1d)``
- ``quarter_to_date`` → ``[first day of the anchor's calendar quarter,
  anchor + 1d)``
- ``year_to_date``    → ``[Jan 1 of the anchor's year, anchor + 1d)``
- ``last_month``      → the whole calendar month before the month holding
  the anchor: ``[first of that month, first of the anchor's month)``. It is
  the one preset that does not end at the anchor, because "last month" names
  a closed period (a report asking for it compares Aug with Jul, not a
  partial month with its predecessor).

The returned window is half-open: start inclusive, end **exclusive**.
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import StrEnum

__all__ = ["DatePreset", "resolve_preset_window"]


class DatePreset(StrEnum):
    TODAY = "today"
    LAST_7_DAYS = "last_7_days"
    LAST_30_DAYS = "last_30_days"
    LAST_90_DAYS = "last_90_days"
    WEEK_TO_DATE = "week_to_date"
    MONTH_TO_DATE = "month_to_date"
    QUARTER_TO_DATE = "quarter_to_date"
    YEAR_TO_DATE = "year_to_date"
    LAST_MONTH = "last_month"


_LAST_N_DAYS: dict[DatePreset, int] = {
    DatePreset.LAST_7_DAYS: 7,
    DatePreset.LAST_30_DAYS: 30,
    DatePreset.LAST_90_DAYS: 90,
}


def resolve_preset_window(preset: DatePreset, anchor: date) -> tuple[date, date]:
    """Resolve ``preset`` against ``anchor`` to ``(start, end_exclusive)``.

    Pure function of its inputs — the anchor is the Dataset's
    ``latest_data_date`` date, not the wall clock.
    """
    end_exclusive = anchor + timedelta(days=1)

    if preset is DatePreset.TODAY:
        return anchor, end_exclusive

    days = _LAST_N_DAYS.get(preset)
    if days is not None:
        return anchor - timedelta(days=days - 1), end_exclusive

    if preset is DatePreset.WEEK_TO_DATE:
        return anchor - timedelta(days=anchor.weekday()), end_exclusive

    if preset is DatePreset.MONTH_TO_DATE:
        return anchor.replace(day=1), end_exclusive

    if preset is DatePreset.QUARTER_TO_DATE:
        quarter_start_month = ((anchor.month - 1) // 3) * 3 + 1
        return anchor.replace(month=quarter_start_month, day=1), end_exclusive

    if preset is DatePreset.YEAR_TO_DATE:
        return anchor.replace(month=1, day=1), end_exclusive

    if preset is DatePreset.LAST_MONTH:
        this_month = anchor.replace(day=1)
        return (this_month - timedelta(days=1)).replace(day=1), this_month

    raise ValueError(f"Unknown date preset: {preset!r}")  # pragma: no cover
