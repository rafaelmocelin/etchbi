"""Table tests for relative date preset resolution.

Every window is ``[start_inclusive, end_exclusive)`` and resolves against the
*anchor* (the Dataset's latest data date) — never the wall clock.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from backend.shared.date_presets import DatePreset, resolve_preset_window

# A Thursday in mid-quarter, mid-month — the "ordinary" anchor.
ORDINARY_ANCHOR = date(2026, 5, 14)


@pytest.mark.parametrize(
    ("preset", "anchor", "expected_start", "expected_end_exclusive"),
    [
        # ── today ──────────────────────────────────────────────────────────
        (DatePreset.TODAY, ORDINARY_ANCHOR, date(2026, 5, 14), date(2026, 5, 15)),
        # ── last N days: N calendar days ending on the anchor day ──────────
        (DatePreset.LAST_7_DAYS, ORDINARY_ANCHOR, date(2026, 5, 8), date(2026, 5, 15)),
        (
            DatePreset.LAST_30_DAYS,
            ORDINARY_ANCHOR,
            date(2026, 4, 15),
            date(2026, 5, 15),
        ),
        (
            DatePreset.LAST_90_DAYS,
            ORDINARY_ANCHOR,
            date(2026, 2, 14),
            date(2026, 5, 15),
        ),
        # last N days spanning a year boundary
        (
            DatePreset.LAST_30_DAYS,
            date(2026, 1, 10),
            date(2025, 12, 12),
            date(2026, 1, 11),
        ),
        # ── week to date (ISO week, Monday start) ──────────────────────────
        # 2026-05-14 is a Thursday → Monday 2026-05-11.
        (
            DatePreset.WEEK_TO_DATE,
            ORDINARY_ANCHOR,
            date(2026, 5, 11),
            date(2026, 5, 15),
        ),
        # anchor on a Monday → single-day window
        (DatePreset.WEEK_TO_DATE, date(2026, 6, 8), date(2026, 6, 8), date(2026, 6, 9)),
        # ISO week spanning a month boundary (Wed 2026-04-01 → Mon 2026-03-30)
        (
            DatePreset.WEEK_TO_DATE,
            date(2026, 4, 1),
            date(2026, 3, 30),
            date(2026, 4, 2),
        ),
        # ── month to date ───────────────────────────────────────────────────
        (
            DatePreset.MONTH_TO_DATE,
            ORDINARY_ANCHOR,
            date(2026, 5, 1),
            date(2026, 5, 15),
        ),
        # anchor on the first of the month → single-day window
        (
            DatePreset.MONTH_TO_DATE,
            date(2026, 5, 1),
            date(2026, 5, 1),
            date(2026, 5, 2),
        ),
        # leap day anchor
        (
            DatePreset.MONTH_TO_DATE,
            date(2024, 2, 29),
            date(2024, 2, 1),
            date(2024, 3, 1),
        ),
        # ── quarter to date ─────────────────────────────────────────────────
        (
            DatePreset.QUARTER_TO_DATE,
            ORDINARY_ANCHOR,
            date(2026, 4, 1),
            date(2026, 5, 15),
        ),
        # each quarter start maps to itself
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 1, 1),
            date(2026, 1, 1),
            date(2026, 1, 2),
        ),
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 4, 1),
            date(2026, 4, 1),
            date(2026, 4, 2),
        ),
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 7, 1),
            date(2026, 7, 1),
            date(2026, 7, 2),
        ),
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 10, 1),
            date(2026, 10, 1),
            date(2026, 10, 2),
        ),
        # last day of a quarter
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 12, 31),
            date(2026, 10, 1),
            date(2027, 1, 1),
        ),
        # ── year to date ────────────────────────────────────────────────────
        (
            DatePreset.YEAR_TO_DATE,
            ORDINARY_ANCHOR,
            date(2026, 1, 1),
            date(2026, 5, 15),
        ),
        # Jan 1 anchor → single-day window
        (
            DatePreset.YEAR_TO_DATE,
            date(2026, 1, 1),
            date(2026, 1, 1),
            date(2026, 1, 2),
        ),
        # leap year YTD includes Feb 29
        (
            DatePreset.YEAR_TO_DATE,
            date(2024, 3, 1),
            date(2024, 1, 1),
            date(2024, 3, 2),
        ),
        # Dec 31 anchor → full year, end exclusive rolls into next year
        (
            DatePreset.YEAR_TO_DATE,
            date(2026, 12, 31),
            date(2026, 1, 1),
            date(2027, 1, 1),
        ),
    ],
)
def test_resolve_preset_window(
    preset: DatePreset,
    anchor: date,
    expected_start: date,
    expected_end_exclusive: date,
) -> None:
    assert resolve_preset_window(preset, anchor) == (
        expected_start,
        expected_end_exclusive,
    )


def test_every_preset_window_is_end_exclusive_of_the_anchor_day() -> None:
    anchor = date(2026, 5, 14)
    for preset in DatePreset:
        if preset is DatePreset.LAST_MONTH:
            continue  # a closed period; covered below
        start, end_exclusive = resolve_preset_window(preset, anchor)
        assert end_exclusive == anchor + timedelta(days=1)
        assert start <= anchor


def test_token_round_trip_for_all_presets() -> None:
    tokens = [
        "today",
        "last_7_days",
        "last_30_days",
        "last_90_days",
        "week_to_date",
        "month_to_date",
        "quarter_to_date",
        "year_to_date",
        "last_month",
    ]
    assert [preset.value for preset in DatePreset] == tokens
    for token in tokens:
        assert DatePreset(token).value == token


def test_unknown_token_raises_value_error() -> None:
    with pytest.raises(ValueError):
        DatePreset("last_14_days")


@pytest.mark.parametrize(
    ("anchor", "expected_start", "expected_end_exclusive"),
    [
        # Mid-month anchor: the whole previous month, ending on the 1st.
        (date(2026, 9, 14), date(2026, 8, 1), date(2026, 9, 1)),
        # Anchor on the 1st and on the last day of its month give the same window.
        (date(2026, 9, 1), date(2026, 8, 1), date(2026, 9, 1)),
        (date(2026, 9, 30), date(2026, 8, 1), date(2026, 9, 1)),
        # Year boundary.
        (date(2026, 1, 20), date(2025, 12, 1), date(2026, 1, 1)),
        # Leap-year February is the whole month.
        (date(2028, 3, 5), date(2028, 2, 1), date(2028, 3, 1)),
    ],
)
def test_last_month_is_the_whole_calendar_month_before_the_anchors(
    anchor: date, expected_start: date, expected_end_exclusive: date
) -> None:
    assert resolve_preset_window(DatePreset.LAST_MONTH, anchor) == (
        expected_start,
        expected_end_exclusive,
    )
