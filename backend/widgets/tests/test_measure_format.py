from __future__ import annotations

from decimal import Decimal

from backend.widgets.measure_format import (
    coerce_plain_number,
    display_equivalent,
    display_is_compact,
    display_quantum,
    format_compact_measure,
    format_measure,
    infer_format_from_display,
)


def test_raw_integer_gets_grouped_thousands() -> None:
    assert format_measure(30560) == "30,560"
    assert format_measure(30560, "integer") == "30,560"
    assert format_measure(30560, "number") == "30,560"
    assert format_measure("30560") == "30,560"


def test_currency_is_full_money_not_compact() -> None:
    assert format_measure(30560, "currency") == "$30,560"
    assert format_measure(30560, "currency") != "$30.56K"
    assert format_measure(Decimal("551.50"), "currency") == "$551.50"


def test_display_is_compact_reads_the_kmb_suffix() -> None:
    assert display_is_compact("$4.94M")
    assert display_is_compact("+$488K")
    assert display_is_compact("1B")
    assert not display_is_compact("$4,942,150.43")
    assert not display_is_compact("30560")
    assert not display_is_compact("0.32%")


def test_format_compact_measure_prefixes_currency_but_not_plain_numbers() -> None:
    assert format_compact_measure(Decimal("4942150.43"), "currency") == "$4.94M"
    assert format_compact_measure(Decimal("4942150"), "number") == "4.94M"
    assert format_compact_measure(Decimal("488000"), "currency") == "$488K"
    assert format_compact_measure(Decimal("500"), "currency") == "$500"


def test_infer_format_from_display_preserves_currency_and_percent() -> None:
    assert infer_format_from_display("$0") == "currency"
    assert infer_format_from_display("$30,560") == "currency"
    assert infer_format_from_display("0.32%") == "percent"
    assert infer_format_from_display("30560") == "integer"


def test_display_quantum_uses_compact_suffix_places() -> None:
    assert display_quantum("$4.42M") == Decimal(10_000)
    assert display_quantum("+$488K") == Decimal(1_000)
    assert display_quantum("4,420,946") == Decimal(1)
    assert display_quantum("0.36%") == Decimal("0.01")


def test_display_equivalent_treats_raw_and_grouped_as_the_same_claim() -> None:
    assert display_equivalent("30560", "30,560")
    assert display_equivalent("$30,560", "30560")
    assert display_equivalent("87", "87")
    assert not display_equivalent("87", "94")
    assert display_equivalent("2026-07-31", "2026-07-31")
    assert not display_equivalent("2026-07-31", "2026-07-30")


def test_coerce_plain_number_accepts_raw_and_grouped_integer_strings() -> None:
    assert coerce_plain_number("30560") == 30560
    assert coerce_plain_number("30,560") == 30560
    assert coerce_plain_number(30560) == 30560
    assert coerce_plain_number("$30560") is None
    assert coerce_plain_number("2026-07-31") is None
    assert coerce_plain_number("GSORG") is None


def test_ratio_keeps_subunit_c2d_instead_of_rounding_to_zero() -> None:
    """Leftover: persist wrote "0.0" for last-30 C2D 0.0033 (ratio :,.1f)."""
    assert format_measure(0.0033, "ratio") == "0.0033"
    assert format_measure(Decimal("0.0033"), "ratio") == "0.0033"
    assert format_measure(0.0033, "ratio") not in {"0", "0.0", "0.00"}
    assert format_measure(0.0, "ratio") == "0"
    assert format_measure(Decimal("306.5"), "ratio") == "306.5"
    assert format_measure(30560, "integer") == "30,560"
