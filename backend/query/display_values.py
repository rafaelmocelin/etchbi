"""Display strings for the numbers the model quotes (ADR 0024, RB-9).

The model declares what a result column is (`formats`: `{"s2d": "percent"}`) and
EtchBI writes its display form next to the raw value (`"s2d (display)": "66.0%"`),
so the model quotes a string instead of turning 0.6597 into a percentage in its
head. Nothing is guessed from a column's name: an undeclared column has no
display string, because a wrong one would be quoted.

Pure and `Decimal`-based. Rounding is half away from zero, never truncation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

__all__ = [
    "FORMATS",
    "display",
    "exact",
    "format_error",
    "totals_with_display",
    "with_display",
    "with_shares",
]

FORMATS = ("percent", "change", "points", "currency", "count", "number")

DISPLAY_SUFFIX = " (display)"
EXACT_SUFFIX = " (exact)"
SHARE_SUFFIX = " (share of total)"

_HUNDRED = Decimal(100)
_THOUSAND = Decimal(1000)
_MILLION = Decimal(1_000_000)


def format_error(formats: object) -> str | None:
    """Why `formats` cannot be used, or `None` when it is fine to apply."""
    if formats is None:
        return None
    options = ", ".join(FORMATS)
    if not isinstance(formats, Mapping):
        return f"`formats` must map a column name to one of: {options}."
    for column, name in formats.items():
        if name not in FORMATS:
            return f"`formats.{column}` must be one of: {options}."
    return None


def display(value: object, fmt: str, *, numeric_text: bool = False) -> str | None:
    """`value` as its display string, or `None` when it is not a number.

    `numeric_text` also reads a string that spells a number: the conversation
    store writes decimals as text.
    """
    number = _number(value, numeric_text=numeric_text)
    if number is None:
        return None
    try:
        return _render(number, fmt)
    except InvalidOperation:  # beyond Decimal's precision: no display beats a wrong one
        return None


def exact(value: object, fmt: str, *, numeric_text: bool = False) -> str | None:
    """The full amount behind a short money display, or `None` when there is none.

    Only `currency` of 1,000 or more has one: `$4,780,605.46` behind `$4.78M`.
    Everything else already shows its full value in the display string.
    """
    if fmt != "currency":
        return None
    number = _number(value, numeric_text=numeric_text)
    if number is None:
        return None
    try:
        cents = _round(number, 2)
    except InvalidOperation:
        return None
    if abs(cents) < _THOUSAND:
        return None
    return _dollars(cents, 2)


def _render(number: Decimal, fmt: str) -> str | None:
    if fmt == "percent":
        return f"{_signed(number * _HUNDRED, 1, plus=False)}%"
    if fmt == "change":
        return f"{_signed(number * _HUNDRED, 1, plus=True)}%"
    if fmt == "points":
        return f"{_signed(number * _HUNDRED, 1, plus=True)} pts"
    if fmt == "currency":
        return _currency(number)
    if fmt == "count":
        return _signed(number, 0, plus=False)
    if fmt == "number":
        return _signed(number, 2, plus=False)
    return None


def with_display(
    rows: Sequence[Mapping[str, object]],
    formats: Mapping[str, str],
    *,
    numeric_text: bool = False,
) -> list[dict[str, object]]:
    """Each row with `"<column> (display)"` right after every declared column.

    Money of 1,000 or more also gets `"<column> (exact)"` right after its
    display key. Raw values are untouched. A column the rows do not have is
    ignored, and a value that is not a number gets no display key.
    """
    result: list[dict[str, object]] = []
    for row in rows:
        out: dict[str, object] = {}
        for key, value in row.items():
            out[key] = value
            fmt = formats.get(key)
            if fmt is not None:
                text = display(value, fmt, numeric_text=numeric_text)
                if text is not None:
                    out[key + DISPLAY_SUFFIX] = text
                    full = exact(value, fmt, numeric_text=numeric_text)
                    if full is not None:
                        out[key + EXACT_SUFFIX] = full
        result.append(out)
    return result


def with_shares(
    rows: Sequence[Mapping[str, object]],
    totals: Mapping[str, object],
    columns: Sequence[str],
    *,
    numeric_text: bool = False,
) -> list[dict[str, object]]:
    """Each row with `"<column> (share of total)": "16.9%"` for the given columns.

    The string follows the column, or its last `(display)` / `(exact)` sibling
    when it has one.
    The share is the row's value over the column's total, formatted as
    `percent`. A column with no positive total gets none, and neither does a
    NULL, a negative or a non-numeric value. Which columns qualify is decided
    over all rows by `additive_columns.share_columns`.
    """
    divisors: dict[str, Decimal] = {}
    for column in columns:
        total = _number(totals.get(column), numeric_text=numeric_text)
        if total is not None and total > 0:
            divisors[column] = total
    result: list[dict[str, object]] = []
    for row in rows:
        out: dict[str, object] = {}
        for key, value in row.items():
            out[key] = value
            base = key
            for suffix in (DISPLAY_SUFFIX, EXACT_SUFFIX):
                if key.endswith(suffix):
                    base = key.removesuffix(suffix)
                    break
            if base not in divisors:
                continue
            if key == base and base + DISPLAY_SUFFIX in row:
                continue  # the share goes after the display string
            if key == base + DISPLAY_SUFFIX and base + EXACT_SUFFIX in row:
                continue  # ... or after the exact amount that follows it
            share = _share(row.get(base), divisors[base], numeric_text=numeric_text)
            if share is not None:
                out[base + SHARE_SUFFIX] = share
        result.append(out)
    return result


def _share(value: object, total: Decimal, *, numeric_text: bool) -> str | None:
    number = _number(value, numeric_text=numeric_text)
    if number is None or number < 0:
        return None
    try:
        return display(number / total, "percent")
    except InvalidOperation:  # pragma: no cover - defensive
        return None


def totals_with_display(
    totals: Mapping[str, object],
    formats: Mapping[str, str],
    *,
    numeric_text: bool = False,
) -> dict[str, object]:
    """`totals` with a `(display)` sibling after each declared column's total."""
    return with_display([totals], formats, numeric_text=numeric_text)[0]


def _number(value: object, *, numeric_text: bool) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            number = Decimal(str(value))
        elif numeric_text and isinstance(value, str):
            number = Decimal(value.strip())
        else:
            return None
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _signed(value: Decimal, places: int, *, plus: bool) -> str:
    """`value` rounded to `places` with thousands separators; `plus` marks gains.

    The sign follows the rounded value, so a tiny change reads `0.0`, never
    `-0.0` or `+0.0`.
    """
    rounded = _round(value, places)
    text = f"{abs(rounded):,.{places}f}"
    if rounded < 0:
        return f"-{text}"
    return f"+{text}" if plus and rounded > 0 else text


def _currency(value: Decimal) -> str:
    """`$4.78M`: one form. From 1,000 up the short form, below it the amount.

    The unit comes from the rounded value, so 999,960 reads `$1.00M` and never
    `$1000.0K`. The full amount of money from 1,000 up is `exact()`.
    """
    cents = _round(value, 2)
    magnitude = abs(cents)
    if magnitude < _THOUSAND:
        return _dollars(cents, 2)
    sign = -1 if cents < 0 else 1
    thousands = _round(magnitude / _THOUSAND, 1)
    if thousands < _THOUSAND:
        return _dollars(sign * thousands, 1, "K")
    return _dollars(sign * _round(magnitude / _MILLION, 2), 2, "M")


def _dollars(value: Decimal, places: int, unit: str = "") -> str:
    text = f"${abs(value):,.{places}f}{unit}"
    return f"-{text}" if value < 0 else text
