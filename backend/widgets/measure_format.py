"""Shared measure display formatting.

Mirrors ``frontend/src/widgets/formatNumber.ts`` so a raw integer cannot
surface unformatted on any tile — including after pin refresh — and declared
or inferred currency renders as money (``$30,560``), never compact notation
at this size (``$30.56K``).

The tokens match the resolver / widget-spec formats. Callers that only have
an agent-authored display string (a KPI ``value``) pass it as ``display_hint``
so a ``$`` or ``%`` is preserved across refresh even when the raw cell is a
bare number.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

MeasureFormat = Literal[
    "string",
    "integer",
    "number",
    "percent",
    "ratio",
    "currency",
    "compact",
    "points",
]

_CURRENCY_SYMBOLS = "$€£"
_MINUS_SIGNS = frozenset("-−–—")
_SUFFIX_MULTIPLIERS: dict[str, Decimal] = {
    "k": Decimal(1_000),
    "m": Decimal(1_000_000),
    "b": Decimal(1_000_000_000),
}
_DISPLAY_MEASURE = re.compile(
    r"(?P<sign>[+\-\u2212\u2013\u2014])?\s*"
    r"(?P<currency>[$\u20ac\u00a3])?"
    r"(?P<digits>\d[\d,]*(?:\.(?P<decimals>\d+))?)"
    r"(?P<suffix>[KkMmBb])?"
    r"(?:\s*(?P<percent>%))?"
)


# "7.8 pts": a difference between two rates, written in percentage points.
_POINTS_UNIT = re.compile(r"\s*(?:pts?|pp)\s*$", re.IGNORECASE)


def infer_format_from_display(value: str) -> MeasureFormat | None:
    """How an already-written display string wants to be shown next time."""
    stripped = value.strip()
    if not stripped:
        return None
    if _POINTS_UNIT.search(stripped):
        return "points"
    if "%" in stripped:
        return "percent"
    if any(symbol in stripped for symbol in _CURRENCY_SYMBOLS):
        return "currency"
    parsed = parse_measure(stripped)
    if parsed is None:
        return None
    if parsed == parsed.to_integral_value():
        return "integer"
    return "number"


def parse_measure(value: str, fmt: str | None = None) -> Decimal | None:
    """Parse a display string (raw, grouped, currency, compact, percent).

    Passing the format the string was *written* in is what makes re-rendering it
    reproduce it. Under `percent` a `%` in the text means the number has already
    been scaled by 100, so it is unscaled here; without one the string is still a
    fraction. Reading `0.41%` as `0.41` and re-rendering it produced `41%`.
    """
    stripped = value.strip()
    if not stripped:
        return None
    points = _POINTS_UNIT.search(stripped) is not None
    if points:
        stripped = _POINTS_UNIT.sub("", stripped)
    scaled_percent = (fmt == "percent" and "%" in stripped) or points
    for symbol in _CURRENCY_SYMBOLS:
        stripped = stripped.replace(symbol, "")
    stripped = stripped.replace(",", "").replace("%", "").strip()
    if not stripped:
        return None

    suffix = ""
    if stripped[-1].lower() in _SUFFIX_MULTIPLIERS and not stripped[-1].isdigit():
        suffix = stripped[-1].lower()
        stripped = stripped[:-1].strip()
    if stripped[:1] in _MINUS_SIGNS:
        stripped = "-" + stripped[1:]
    elif stripped[:1] == "+":
        stripped = stripped[1:]
    try:
        candidate = Decimal(stripped)
    except (InvalidOperation, ValueError):
        return None
    if not candidate.is_finite():
        return None
    if suffix:
        candidate *= _SUFFIX_MULTIPLIERS[suffix]
    if scaled_percent:
        candidate /= Decimal(100)
    return candidate


def display_quantum(display: str) -> Decimal | None:
    """The coarsest unit the authored string actually commits to.

    ``$4.42M`` is two decimal places of millions (10,000), not the integer
    4,420,000. ``+$488K`` is thousands. A full integer ``4,420,946`` is 1.
    """
    match = _DISPLAY_MEASURE.search(display)
    if match is None:
        return None
    suffix = (match.group("suffix") or "").lower()
    decimals = match.group("decimals")
    places = len(decimals) if decimals else 0
    if suffix in _SUFFIX_MULTIPLIERS:
        exponent = _SUFFIX_MULTIPLIERS[suffix].adjusted() - places
        return Decimal(1).scaleb(exponent)
    if places:
        return Decimal(1).scaleb(-places)
    return Decimal(1)


def display_is_compact(display: str) -> bool:
    """Whether an authored display string used K/M/B compact notation.

    Refresh has to reproduce the AUTHORED style exactly, not re-decide it:
    a KPI the agent wrote as ``$4.94M`` must refresh to ``$4.94M``, never
    ``$4,942,150.43`` — even though a *fresh* currency render always prefers
    full money (``format_measure(..., "currency")`` is deliberately never
    compact; see ``test_currency_is_full_money_not_compact``). Read straight
    off the authored string rather than inferred from magnitude, so a KPI
    the agent chose to write in full (``$4,942,150.43``) stays full on every
    later refresh too, regardless of how large the number is.
    """
    match = _DISPLAY_MEASURE.search(display)
    return bool(match and match.group("suffix"))


def format_compact_measure(value: Decimal, fmt: str | None) -> str:
    """Render `value` compacted (K/M/B), honoring `fmt`'s display prefix.

    The one path that reproduces an authored compact display across a
    refresh — callers reach it only after confirming the authored string
    was itself compact (`display_is_compact`). `fmt` only decides the
    prefix (a bare ``$`` for currency); it never decides whether the
    magnitude compacts, since that was already decided by the authored
    string.
    """
    if fmt == "currency":
        return _compact(value, currency=True)
    return _compact(value)


def display_equivalent(left: str, right: str) -> bool:
    """True when two display strings name the same measure (or are identical).

    ``"30560"`` and ``"30,560"`` are the same claim; a date label is only
    equivalent to itself.
    """
    if left == right:
        return True
    parsed_left = parse_measure(left)
    parsed_right = parse_measure(right)
    if parsed_left is None or parsed_right is None:
        return False
    return parsed_left == parsed_right


def coerce_plain_number(value: object) -> int | float | None:
    """Coerce a unit-less measure cell to a number.

    Native numbers and plain numeric strings (``30560``, ``30,560``) become
    int/float. Currency, percent, and compact authored strings stay strings
    so the display marker is not stripped before render. Dates and labels
    return ``None``.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if any(symbol in stripped for symbol in _CURRENCY_SYMBOLS) or "%" in stripped:
            return None
        if any(character.isalpha() for character in stripped):
            return None
        parsed = parse_measure(stripped)
    else:
        parsed = _as_decimal(value)
    if parsed is None:
        return None
    if _is_integral(parsed):
        return int(parsed)
    return float(parsed)


def format_measure(value: object, fmt: str | None = None) -> str:
    """Format a raw cell for a widget display slot.

    Non-numeric values (dates, labels) stringify the way pin-refresh already
    writes them. Numeric values follow the shared measure rules.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, datetime):
        if value.replace(tzinfo=None).time() == time.min:
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()

    numeric = _as_decimal(value)
    if numeric is None:
        if isinstance(value, str):
            parsed = parse_measure(value)
            if parsed is not None:
                return format_numeric(parsed, fmt)
        return str(value)
    return format_numeric(numeric, fmt)


def format_numeric(value: Decimal, fmt: str | None) -> str:
    """Format an already-numeric measure.

    The rules are `shared/measure-format-fixtures.json`, asserted here and in the
    browser, because a KPI is rendered on the server while a table cell is
    rendered in React — one rule set, or the same measure reads two ways.

    An ``integer`` format on a non-integer shows the fraction rather than
    collapsing to ``0``.
    """
    if fmt == "percent":
        return f"{_percent_body(value * Decimal(100))}%"
    if fmt == "points":
        return _points(value)
    if fmt == "currency":
        return _currency(value)
    if fmt == "compact":
        return _compact(value)
    if fmt == "ratio":
        # Rounded to one decimal first, so a value that becomes whole on the way
        # to the screen renders as a whole number and stays there on re-render.
        if Decimal(0) < abs(value) < Decimal(1):
            return _significant(value, 3)
        return _plain(_fixed(value, 1))
    return _plain_number(value)


def _points(value: Decimal) -> str:
    """A difference of two rates in percentage points: one decimal, always signed.

    0.078 reads `+7.8 pts` and -0.0784 reads `-7.8 pts`. Always signed because a
    difference has a direction; a zero reads `0.0 pts`.
    """
    scaled = _fixed(value * Decimal(100), 1)
    sign = "+" if scaled > 0 else "-" if scaled < 0 else ""
    return f"{sign}{abs(scaled):,.1f} pts"


def _percent_body(scaled: Decimal) -> str:
    """Two decimals, unless two decimals would round the rate away.

    A percentage reads as a percentage: a 0.83% conversion rate is `0.83%`, not
    `0.829%` — three significant digits of a sub-unit percentage is precision the
    underlying count does not have, and a column of them does not line up. The
    fallback is what keeps a genuinely tiny rate honest instead of printing
    `0.00%`.
    """
    rounded = _fixed(scaled, 2)
    if rounded == 0 and scaled != 0:
        return _significant(scaled, 3)
    return _plain(rounded)


def _plain_number(value: Decimal) -> str:
    """Grouped thousands, at most two decimals, never scientific or compact."""
    if Decimal(0) < abs(value) < Decimal(1):
        return _significant(value, 3)
    return _plain(_fixed(value, 2))


def _currency(value: Decimal) -> str:
    """Money, with cents shown only when the rounded amount has cents."""
    sign = "-" if value < 0 else ""
    cents = _fixed(abs(value), 2)
    if _is_integral(cents):
        return f"{sign}${int(cents):,}"
    return f"{sign}${cents:,.2f}"


def _as_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            return None
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    return None


def _is_integral(value: Decimal) -> bool:
    return value == value.to_integral_value()


def _fixed(value: Decimal, places: int) -> Decimal:
    """Round to `places` decimals, half away from zero.

    Python's default on `Decimal` is banker's rounding, which disagreed with the
    browser's `Intl` on every exact half: `$0.125` became `$0.12` on the server
    and `$0.13` on the screen.
    """
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _plain(value: Decimal) -> str:
    """A Decimal as grouped fixed-point text, trailing zeros trimmed.

    `:f` is what keeps a small rate out of exponent notation; `:g` wrote `1e-07`
    into a widget's value.
    """
    sign = "-" if value < 0 else ""
    text = f"{abs(value):f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    whole, dot, frac = text.partition(".")
    grouped = f"{int(whole):,}" if whole.isdigit() else whole
    return sign + grouped + (dot + frac if dot else "")


def _significant(value: Decimal, digits: int) -> str:
    """A sub-unit measure at `digits` significant digits, never collapsed to 0.

    A conversion rate of 0.0041 has to survive as `0.0041`, not `0.00`.
    """
    if value == 0:
        return "0"
    quantum = Decimal(1).scaleb(value.adjusted() - digits + 1)
    return _plain(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _compact(value: Decimal, *, currency: bool = False) -> str:
    """K/M/B above a thousand; below it, exactly what `number`/`currency` would say.

    Deferring keeps compact from being a second opinion about a small value.
    ``currency=True`` (only reached via `format_compact_measure`) prefixes the
    compacted magnitude with ``$`` instead of leaving it bare.
    """
    abs_value = abs(value)
    sign = "-" if value < 0 else ""
    prefix = "$" if currency else ""
    for threshold, suffix in (
        (Decimal(1_000_000_000), "B"),
        (Decimal(1_000_000), "M"),
        (Decimal(1_000), "K"),
    ):
        if abs_value >= threshold:
            return f"{sign}{prefix}{_plain(_fixed(abs_value / threshold, 2))}{suffix}"
    return _currency(value) if currency else _plain_number(value)
