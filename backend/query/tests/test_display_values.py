from __future__ import annotations

from decimal import Decimal

import pytest

from backend.query.display_values import (
    FORMATS,
    display,
    exact,
    format_error,
    totals_with_display,
    with_display,
    with_shares,
)


@pytest.mark.parametrize(
    ("value", "fmt", "expected"),
    [
        (0.6597, "percent", "66.0%"),
        (Decimal("0.6597"), "percent", "66.0%"),
        (0.2137, "change", "+21.4%"),
        (0.0183, "points", "+1.8 pts"),
        (Decimal("4780605.46"), "currency", "$4.78M"),
        (12717, "count", "12,717"),
        (1234.5678, "number", "1,234.57"),
    ],
)
def test_each_format_reads_the_way_the_plan_table_says(
    value: object, fmt: str, expected: str
) -> None:
    assert display(value, fmt) == expected


def test_rounding_is_half_away_from_zero_never_truncation() -> None:
    assert display(Decimal("0.66650"), "percent") == "66.7%"
    assert display(Decimal("0.0005"), "change") == "+0.1%"
    assert display(Decimal("-0.0005"), "change") == "-0.1%"
    assert display(0.5, "count") == "1"
    assert display(2.675, "number") == "2.68"  # a float's repr, not its binary value


def test_change_and_points_carry_a_sign_and_zero_has_none() -> None:
    assert display(-0.0732, "change") == "-7.3%"
    assert display(-0.0183, "points") == "-1.8 pts"
    assert display(0, "change") == "0.0%"
    assert display(0, "points") == "0.0 pts"
    # The sign follows the rounded value: no "-0.0%" and no "+0.0%".
    assert display(-0.00001, "change") == "0.0%"
    assert display(0.00001, "points") == "0.0 pts"


def test_a_percent_has_no_plus_sign_and_may_exceed_one_hundred() -> None:
    assert display(1.2345, "percent") == "123.5%"
    assert display(-0.05, "percent") == "-5.0%"


def test_currency_is_one_form_the_short_one_from_1000_up() -> None:
    assert display(90_700, "currency") == "$90.7K"
    assert display(89_530.54, "currency") == "$89.5K"
    assert display(1_000, "currency") == "$1.0K"
    # 999,960 rounds to 1000.0K, which is $1.00M, never "$1000.0K".
    assert display(999_960, "currency") == "$1.00M"
    assert display(1_000_000, "currency") == "$1.00M"
    assert display(4_780_605.46, "currency") == "$4.78M"
    # Below 1,000 the full amount is the display.
    assert display(999, "currency") == "$999.00"
    assert display(999.96, "currency") == "$999.96"
    assert display(534.29, "currency") == "$534.29"
    assert display(0, "currency") == "$0.00"


def test_negative_currency_keeps_the_sign_in_front_of_the_dollar() -> None:
    assert display(-1_234.5, "currency") == "-$1.2K"
    assert display(-323_189.55, "currency") == "-$323.2K"
    assert display(-2_500_000, "currency") == "-$2.50M"
    assert display(-0.001, "currency") == "$0.00"


def test_exact_is_the_full_amount_of_money_from_1000_up_only() -> None:
    assert exact(4_780_605.46, "currency") == "$4,780,605.46"
    assert exact(1_000, "currency") == "$1,000.00"
    assert exact(999_960, "currency") == "$999,960.00"
    assert exact(-323_189.55, "currency") == "-$323,189.55"
    assert exact(999.99, "currency") is None
    assert exact(534.29, "currency") is None
    assert exact(-999.99, "currency") is None
    assert exact(0, "currency") is None
    assert exact(12_717, "count") is None
    assert exact(0.5, "percent") is None
    assert exact(None, "currency") is None
    assert exact("4780605.46", "currency") is None
    assert exact("4780605.46", "currency", numeric_text=True) == "$4,780,605.46"
    assert exact(Decimal("1e40"), "currency") is None


def test_null_and_non_numbers_get_no_display_string() -> None:
    for fmt in FORMATS:
        assert display(None, fmt) is None
        assert display("n/a", fmt) is None
        assert display(True, fmt) is None
        assert display(float("nan"), fmt) is None
        assert display(float("inf"), fmt) is None
    assert display("0.5", "percent") is None


def test_numeric_text_is_read_only_when_asked() -> None:
    # The conversation store writes decimals as text.
    assert display("0.6597", "percent", numeric_text=True) == "66.0%"
    assert display("abc", "percent", numeric_text=True) is None


def test_a_value_too_large_for_decimal_precision_gets_no_display_string() -> None:
    assert display(Decimal("1e40"), "currency") is None


def test_display_keys_follow_their_column_and_raw_values_are_untouched() -> None:
    rows: list[dict[str, object]] = [
        {"squad": "Core", "s2d": Decimal("0.6597"), "n": 3},
        {"squad": "North", "s2d": None, "n": 4},
        {"squad": "East", "s2d": "oops", "n": 5},
    ]

    result = with_display(rows, {"s2d": "percent", "missing": "count"})

    assert list(result[0]) == ["squad", "s2d", "s2d (display)", "n"]
    assert result[0]["s2d"] == Decimal("0.6597")
    assert result[0]["s2d (display)"] == "66.0%"
    # Null and non-numeric values get no display key; a missing column is ignored.
    assert list(result[1]) == ["squad", "s2d", "n"]
    assert list(result[2]) == ["squad", "s2d", "n"]
    assert rows[0] == {"squad": "Core", "s2d": Decimal("0.6597"), "n": 3}


def test_totals_get_the_same_display_siblings() -> None:
    totals = totals_with_display(
        {"revenue": 4780605.46, "orders": 12717}, {"revenue": "currency"}
    )

    assert totals == {
        "revenue": 4780605.46,
        "revenue (display)": "$4.78M",
        "revenue (exact)": "$4,780,605.46",
        "orders": 12717,
    }


def test_exact_key_follows_display_only_for_money_from_1000_up() -> None:
    rows: list[dict[str, object]] = [
        {"day": "a", "revenue": Decimal("89530.54"), "n": 3},
        {"day": "b", "revenue": Decimal("534.29"), "n": 4},
        {"day": "c", "revenue": Decimal("-323189.55"), "n": 5},
    ]

    result = with_display(rows, {"revenue": "currency", "n": "count"})

    assert list(result[0]) == [
        "day",
        "revenue",
        "revenue (display)",
        "revenue (exact)",
        "n",
        "n (display)",
    ]
    assert result[0]["revenue (display)"] == "$89.5K"
    assert result[0]["revenue (exact)"] == "$89,530.54"
    assert "revenue (exact)" not in result[1]
    assert result[1]["revenue (display)"] == "$534.29"
    assert result[2]["revenue (display)"] == "-$323.2K"
    assert result[2]["revenue (exact)"] == "-$323,189.55"


def test_a_share_follows_the_exact_amount() -> None:
    rows: list[dict[str, object]] = [
        {"k": "a", "revenue": Decimal("3000")},
        {"k": "b", "revenue": Decimal("1000")},
    ]
    shown = with_display(rows, {"revenue": "currency"})
    shared = with_shares(shown, {"revenue": Decimal("4000")}, ["revenue"])

    assert list(shared[0]) == [
        "k",
        "revenue",
        "revenue (display)",
        "revenue (exact)",
        "revenue (share of total)",
    ]
    assert shared[0]["revenue (share of total)"] == "75.0%"


def test_unknown_format_names_are_an_error_naming_the_column() -> None:
    assert format_error(None) is None
    assert format_error({}) is None
    assert format_error({"s2d": "percent", "n": "count"}) is None
    error = format_error({"s2d": "percentage"})
    assert error is not None
    assert error.startswith("`formats.s2d` must be one of: percent, change")
    assert format_error({"s2d": 3}) is not None
    assert format_error(["percent"]) is not None


def test_each_row_gets_its_share_of_the_total_formatted_as_a_percent() -> None:
    rows = [
        {"squad": "New Markets", "signups": 2217},
        {"squad": "North Hub", "signups": 10935},
    ]
    shared = with_shares(rows, {"signups": 13152}, ["signups"])
    # 16.857% and 83.143%: one decimal, half up.
    assert shared[0]["signups (share of total)"] == "16.9%"
    assert shared[1]["signups (share of total)"] == "83.1%"
    assert list(shared[0]) == ["squad", "signups", "signups (share of total)"]
    assert "signups (share of total)" not in rows[0]  # the input is untouched

    def share(value: float, total: float) -> object:
        return with_shares([{"n": value}], {"n": total}, ["n"])[0]["n (share of total)"]

    assert share(13548.6, 100000) == "13.5%"
    assert share(1, 8) == "12.5%"
    assert share(1, 16) == "6.3%"  # 6.25 rounds half up


def test_the_share_follows_the_display_string_when_there_is_one() -> None:
    rows = [{"squad": "A", "signups": 3, "other": 1}, {"squad": "B", "signups": 1}]
    shown = with_display(rows, {"signups": "count"})
    shared = with_shares(shown, {"signups": 4, "other": 1}, ["signups", "other"])
    assert list(shared[0]) == [
        "squad",
        "signups",
        "signups (display)",
        "signups (share of total)",
        "other",
        "other (share of total)",
    ]
    assert shared[1]["signups (share of total)"] == "25.0%"


def test_no_share_for_a_null_a_negative_a_string_or_a_missing_total() -> None:
    rows: list[dict[str, object]] = [
        {"a": None},
        {"a": -1},
        {"a": "x"},
        {"a": 1},
        {"a": True},
    ]
    shared = with_shares(rows, {"a": 4}, ["a"])
    assert [row.get("a (share of total)") for row in shared] == [
        None,
        None,
        None,
        "25.0%",
        None,
    ]
    for total in ({"a": 0}, {"a": -4}, {}, {"a": "nope"}):
        assert with_shares(rows, total, ["a"]) == rows
    assert with_shares(rows, {"a": 4}, []) == rows


def test_the_store_writes_decimals_as_text_and_shares_read_them_only_when_told() -> (
    None
):
    rows = [{"a": "2217"}, {"a": "10935"}]
    assert with_shares(rows, {"a": 13152}, ["a"]) == rows
    shared = with_shares(rows, {"a": 13152}, ["a"], numeric_text=True)
    assert shared[0]["a (share of total)"] == "16.9%"
