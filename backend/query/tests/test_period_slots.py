"""Period slots: previous-period arithmetic, slot filling and period validation."""

from __future__ import annotations

from datetime import date

import pytest

from backend.query.dialect import Dialect
from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PeriodWindow,
    PresetPeriod,
    fill_slots,
    parse_period_spec,
    resolve_window,
    slots_in,
    typed_period_dates,
)
from backend.query.safety import validate_select_only
from backend.shared.date_presets import DatePreset

ANCHOR = date(2026, 9, 14)


def fixed(start: str, end: str) -> FixedPeriod:
    return FixedPeriod(start=date.fromisoformat(start), end=date.fromisoformat(end))


def window(spec: FixedPeriod | PresetPeriod, anchor: date = ANCHOR) -> tuple[str, ...]:
    result = resolve_window(spec, anchor)
    return tuple(
        value.isoformat()
        for value in (
            result.start,
            result.end,
            result.previous_start,
            result.previous_end,
        )
    )


# -- previous period ------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "expected_previous"),
    [
        # one whole month: the month before
        ("2026-08-01", "2026-09-01", ("2026-07-01", "2026-08-01")),
        # a quarter: the quarter before
        ("2026-07-01", "2026-10-01", ("2026-04-01", "2026-07-01")),
        # three months not on a quarter: the three before
        ("2026-06-01", "2026-09-01", ("2026-03-01", "2026-06-01")),
        # a whole year: the year before
        ("2025-01-01", "2026-01-01", ("2024-01-01", "2025-01-01")),
        # across a year boundary
        ("2026-01-01", "2026-02-01", ("2025-12-01", "2026-01-01")),
        # February in a leap year is still one month
        ("2028-02-01", "2028-03-01", ("2028-01-01", "2028-02-01")),
    ],
)
def test_whole_calendar_months_compare_with_the_months_before(
    start: str, end: str, expected_previous: tuple[str, str]
) -> None:
    assert window(fixed(start, end))[2:] == expected_previous


@pytest.mark.parametrize(
    ("start", "end", "expected_previous"),
    [
        # not on month boundaries: the equal number of days immediately before
        ("2026-08-10", "2026-08-17", ("2026-08-03", "2026-08-10")),
        # starts on the 1st but does not end on one
        ("2026-08-01", "2026-08-16", ("2026-07-17", "2026-08-01")),
        # a single day
        ("2026-08-15", "2026-08-16", ("2026-08-14", "2026-08-15")),
        # across a leap day
        ("2028-03-01", "2028-03-08", ("2028-02-23", "2028-03-01")),
    ],
)
def test_other_ranges_compare_with_the_equal_days_before(
    start: str, end: str, expected_previous: tuple[str, str]
) -> None:
    assert window(fixed(start, end))[2:] == expected_previous


@pytest.mark.parametrize(
    ("preset", "anchor", "expected"),
    [
        # month to date: the same span one month earlier, ending on the same day
        (
            DatePreset.MONTH_TO_DATE,
            date(2026, 9, 14),
            ("2026-09-01", "2026-09-15", "2026-08-01", "2026-08-15"),
        ),
        # quarter to date: three months earlier
        (
            DatePreset.QUARTER_TO_DATE,
            date(2026, 8, 20),
            ("2026-07-01", "2026-08-21", "2026-04-01", "2026-05-21"),
        ),
        # year to date: one year earlier
        (
            DatePreset.YEAR_TO_DATE,
            date(2026, 5, 14),
            ("2026-01-01", "2026-05-15", "2025-01-01", "2025-05-15"),
        ),
        # month end clamps: Mar 31 -> Feb 28 (and the span still ends the next day)
        (
            DatePreset.MONTH_TO_DATE,
            date(2026, 3, 31),
            ("2026-03-01", "2026-04-01", "2026-02-01", "2026-03-01"),
        ),
        # a leap-year February keeps its 29th
        (
            DatePreset.MONTH_TO_DATE,
            date(2028, 3, 31),
            ("2028-03-01", "2028-04-01", "2028-02-01", "2028-03-01"),
        ),
        # last month: the month before it
        (
            DatePreset.LAST_MONTH,
            date(2026, 9, 14),
            ("2026-08-01", "2026-09-01", "2026-07-01", "2026-08-01"),
        ),
        (
            DatePreset.LAST_MONTH,
            date(2026, 1, 3),
            ("2025-12-01", "2026-01-01", "2025-11-01", "2025-12-01"),
        ),
        # rolling windows: the equal days immediately before
        (
            DatePreset.LAST_30_DAYS,
            date(2026, 9, 29),
            ("2026-08-31", "2026-09-30", "2026-08-01", "2026-08-31"),
        ),
        (
            DatePreset.LAST_7_DAYS,
            date(2026, 9, 14),
            ("2026-09-08", "2026-09-15", "2026-09-01", "2026-09-08"),
        ),
        # week to date (a Monday anchor is one day) and today
        (
            DatePreset.WEEK_TO_DATE,
            date(2026, 9, 16),
            ("2026-09-14", "2026-09-17", "2026-09-11", "2026-09-14"),
        ),
        (
            DatePreset.TODAY,
            date(2026, 9, 14),
            ("2026-09-14", "2026-09-15", "2026-09-13", "2026-09-14"),
        ),
    ],
)
def test_preset_windows_and_previous_periods(
    preset: DatePreset, anchor: date, expected: tuple[str, ...]
) -> None:
    assert window(PresetPeriod(preset=preset), anchor) == expected


def test_a_whole_month_to_date_window_follows_the_whole_month_rule() -> None:
    # Anchor on the last day of Aug: MTD is all of August, previous is July.
    assert window(PresetPeriod(preset=DatePreset.MONTH_TO_DATE), date(2026, 8, 31)) == (
        "2026-08-01",
        "2026-09-01",
        "2026-07-01",
        "2026-08-01",
    )


def test_fixed_periods_ignore_the_anchor() -> None:
    spec = fixed("2026-08-01", "2026-09-01")
    assert window(spec, date(2020, 1, 1)) == window(spec, date(2030, 1, 1))


def test_window_serialises_for_the_api() -> None:
    result = resolve_window(fixed("2026-08-01", "2026-09-01"), ANCHOR)
    assert result.as_dict() == {
        "period_start": "2026-08-01",
        "period_end": "2026-09-01",
        "previous_start": "2026-07-01",
        "previous_end": "2026-08-01",
    }


# -- period spec ---------------------------------------------------------------


def test_spec_parses_both_kinds_from_plain_dicts() -> None:
    assert parse_period_spec(
        {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"}
    ) == fixed("2026-08-01", "2026-09-01")
    assert parse_period_spec(
        {"kind": "preset", "preset": "last_month"}
    ) == PresetPeriod(preset=DatePreset.LAST_MONTH)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "last month",
        {},
        {"kind": "fixed", "start": "2026-08-01"},
        {"kind": "fixed", "start": "2026-09-01", "end": "2026-08-01"},
        {"kind": "fixed", "start": "2026-08-01", "end": "2026-08-01"},
        {"kind": "fixed", "start": "August", "end": "September"},
        {"kind": "preset", "preset": "last_fortnight"},
        {"kind": "rolling", "days": 7},
    ],
)
def test_invalid_period_specs_are_an_error_naming_the_fix(raw: object) -> None:
    with pytest.raises(PeriodSlotError) as caught:
        parse_period_spec(raw)
    assert "period" in str(caught.value)


# -- slots ---------------------------------------------------------------------

WINDOW = PeriodWindow(
    start=date(2026, 8, 1),
    end=date(2026, 9, 1),
    previous_start=date(2026, 7, 1),
    previous_end=date(2026, 8, 1),
)


def test_slots_are_replaced_with_typed_date_literals() -> None:
    sql = (
        "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}), "
        "SUM(x) FILTER (WHERE d >= {{previous_start}} AND d < {{previous_end}}) "
        'FROM "public"."t"'
    )
    assert slots_in(sql) == {
        "period_start",
        "period_end",
        "previous_start",
        "previous_end",
    }
    assert fill_slots(sql, WINDOW) == (
        "SELECT SUM(x) FILTER (WHERE d >= DATE '2026-08-01' "
        "AND d < DATE '2026-09-01'), "
        "SUM(x) FILTER (WHERE d >= DATE '2026-07-01' AND d < DATE '2026-08-01') "
        'FROM "public"."t"'
    )


def test_quoted_slots_become_the_same_unquoted_literal() -> None:
    filled = fill_slots(
        "SELECT 1 FROM t WHERE d >= '{{period_start}}' AND d < '{{ period_end }}'",
        WINDOW,
    )
    assert filled == (
        "SELECT 1 FROM t WHERE d >= DATE '2026-08-01' AND d < DATE '2026-09-01'"
    )


def test_a_slot_can_be_cast_or_used_in_arithmetic() -> None:
    filled = fill_slots(
        "SELECT {{period_end}}::date - {{period_start}} AS days", WINDOW
    )
    assert filled == "SELECT DATE '2026-09-01'::date - DATE '2026-08-01' AS days"


def test_an_unknown_slot_is_named_in_the_error() -> None:
    with pytest.raises(PeriodSlotError) as caught:
        fill_slots("SELECT {{period_begin}}, {{period_start}}, {{foo}}", WINDOW)
    message = str(caught.value)
    assert "{{period_begin}}" in message
    assert "{{foo}}" in message
    assert "{{period_start}}" in message  # listed as an allowed slot, not as unknown
    assert "Unknown period slot {{foo}}, {{period_begin}}." in message


def test_sql_without_slots_is_returned_unchanged() -> None:
    sql = 'SELECT COUNT(*) FROM "public"."t" WHERE d >= DATE \'2026-01-01\''
    assert slots_in(sql) == set()
    assert fill_slots(sql, WINDOW) == sql


def test_filled_sql_passes_the_safety_harness() -> None:
    sql = (
        "WITH cur AS (SELECT SUM(v) AS s FROM t WHERE d >= {{period_start}} "
        "AND d < {{period_end}}), prev AS (SELECT SUM(v) AS s FROM t "
        "WHERE d >= '{{previous_start}}' AND d < '{{previous_end}}') "
        "SELECT cur.s, prev.s FROM cur, prev"
    )
    validate_select_only(fill_slots(sql, WINDOW))


# --- the report's own dates typed into a view (RB-11) -----------------------

AUGUST_WINDOW = resolve_window(fixed("2026-08-01", "2026-09-01"), ANCHOR)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (
            "SELECT 1 FROM t WHERE d >= DATE '2026-08-01' AND d < DATE '2026-09-01'",
            [date(2026, 8, 1), date(2026, 9, 1)],
        ),
        # `<=` the last day, and a timestamp string, are the same period.
        (
            "SELECT 1 FROM t WHERE d >= '2026-08-01 00:00:00' AND d <= '2026-08-31'",
            [date(2026, 8, 1), date(2026, 8, 31)],
        ),
        # The previous period counts too.
        ("SELECT 1 FROM t WHERE d >= '2026-07-01'", [date(2026, 7, 1)]),
        # Other dates are another span; slots mean the view follows the period.
        ("SELECT 1 FROM t WHERE d >= '2025-01-01'", []),
        ("SELECT 1 FROM t WHERE d >= {{period_start}} AND d >= '2026-08-01'", []),
        ("SELECT 1 FROM t WHERE d < now() - INTERVAL '1 month'", []),
        ("SELECT FROM WHERE (", []),
    ],
)
def test_typed_period_dates_finds_the_reports_own_dates(
    sql: str, expected: list[date]
) -> None:
    assert typed_period_dates(sql, AUGUST_WINDOW) == expected


def test_starrocks_period_dates_and_native_slot_literals() -> None:
    sql = (
        "SELECT * FROM `gold`.`daily_kpis` "
        "WHERE day >= {{period_start}} AND day < '{{period_end}}'"
    )
    assert typed_period_dates(sql, AUGUST_WINDOW, dialect=Dialect.STARROCKS) == []
    filled = fill_slots(sql, AUGUST_WINDOW)
    Dialect.STARROCKS.check(filled)
    assert typed_period_dates(
        filled + " /* '2026-07-01' */", AUGUST_WINDOW, dialect=Dialect.STARROCKS
    ) == [date(2026, 8, 1), date(2026, 9, 1)]
