"""Exact comparisons for a requested ratio. No SQL or inferred measure names."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Annotated, Any

from pydantic import BaseModel, Field

_Name = Annotated[str, Field(min_length=1, max_length=128)]
_Rows = list[dict[str, Any]]


class RateUnavailable(ValueError):
    """A safe, mechanical tool error."""


class Rate(BaseModel, extra="forbid"):
    numerator: _Name
    denominator: _Name
    group_by: _Name | None = None
    split_by: _Name | None = None
    visual_id: _Name | None = None


def _sum(rows: _Rows, key: str) -> Decimal | None:
    total = Decimal(0)
    for row in rows:
        value = row[key]
        if value is None:
            return None
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            raise RateUnavailable("Use numeric measures.") from None
        if (
            not number.is_finite()
            or abs(number.adjusted()) > 2_016
            or len(number.as_tuple().digits) > 2_016
        ):
            raise RateUnavailable("Use finite numeric measures in range.")
        total += number
    return total


def _wire(value: Decimal | None) -> str | int | None:
    if value is None:
        return None
    if value == int(value) and abs(value) < 2**53:
        return int(value)
    return format(value, "f")


def _percent(value: Fraction) -> str:
    # Round only the display, half away from zero, to two percentage places.
    scaled = abs(value) * 10_000
    cents = int(scaled + Fraction(1, 2))
    sign = "-" if value < 0 and cents else ""
    return f"{sign}{cents // 100}.{cents % 100:02d}%"


def _totals(
    rows: _Rows, rate: Rate
) -> tuple[dict[str, Any], Decimal | None, Fraction | None]:
    n, d = _sum(rows, rate.numerator), _sum(rows, rate.denominator)
    fields: dict[str, Any] = {"numerator": _wire(n), "denominator": _wire(d)}
    ratio = None
    if n is None or d is None:
        fields["reason"] = "missing_value"
    elif d == 0:
        fields["reason"] = "zero_denominator"
    else:
        ratio = Fraction(n) / Fraction(d)
    fields["percent"] = _percent(ratio) if ratio is not None else None
    return fields, n, ratio


def _partition(rows: _Rows, key: str) -> dict[Any, _Rows]:
    result: dict[Any, _Rows] = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def _leaders(values: dict[Any, Any]) -> list[Any]:
    best = max(values.values(), default=None)
    return [name for name, value in values.items() if value == best]


def _scope(rows: _Rows, rate: Rate) -> dict[str, Any]:
    result, numerator, _ = _totals(rows, rate)
    if rate.group_by:
        groups = []
        counts, ratios = {}, {}
        for key, group in _partition(rows, rate.group_by).items():
            values, n, ratio = _totals(group, rate)
            groups.append({"group": key, **values})
            if n is not None:
                counts[key] = n
            if ratio is not None:
                ratios[key] = ratio
        result.update(
            groups=groups,
            highest_numerator=_leaders(counts) if numerator is not None else None,
            highest_rate=None
            if result.get("reason") == "missing_value"
            else _leaders(ratios),
        )
    return result


def summarize(rows: _Rows, rate: Rate) -> dict[str, Any]:
    if rate.split_by and rate.split_by == rate.group_by:
        raise RateUnavailable("Use different grouping and split columns.")
    columns = {rate.numerator, rate.denominator, rate.group_by, rate.split_by} - {None}
    if not rows or not all(columns <= row.keys() for row in rows):
        raise RateUnavailable("Choose columns present in the current rows.")
    with localcontext() as context:
        # File numbers allow 1,000 digits and a 1,000-place exponent.
        # Keep both extremes and carries when summing up to 200 groups.
        context.prec = 6_100
        result = rate.model_dump(exclude_none=True)
        result["overall"] = _scope(rows, rate)
        if rate.split_by:
            result["splits"] = [
                {"split": key, **_scope(part, rate)}
                for key, part in _partition(rows, rate.split_by).items()
            ]
        return result


def from_report(visuals: _Rows, rate: Rate) -> dict[str, Any]:
    """Read only the rows the caller received. A preview never supports a total."""
    matches = [
        visual
        for visual in visuals
        if (rate.visual_id is None or rate.visual_id == visual["visual_id"])
        and visual.get("detail_coverage") is not None
    ]
    if len(matches) != 1:
        raise RateUnavailable("Select one published detail table by visual_id.")
    view = matches[0]
    if (
        view["status"] != "current"
        or view["detail_coverage"] != "complete"
        or view["rows_truncated"]
        or not view["rows"]
    ):
        raise RateUnavailable(
            "A rate needs complete, current rows. This table is a preview."
        )
    numeric = {
        column["key"]
        for column in (view.get("widget_spec") or {}).get("columns", [])
        if column.get("type") == "number"
    }
    if not {rate.numerator, rate.denominator} <= numeric:
        raise RateUnavailable("Choose two numeric columns from the detail table.")
    result = summarize(view["rows"], rate)
    result["visual_id"] = view["visual_id"]
    result["date_range"] = view.get("date_range")
    result["source_rows"] = len(view["rows"])
    return result
