"""Period slots (ADR 0024): the report Period control, filled into the model's SQL.

A report view's SQL is written by the model against four slots:

- ``{{period_start}}`` / ``{{period_end}}``: the selected period, half-open
  (``period_end`` is the first day *after* it);
- ``{{previous_start}}`` / ``{{previous_end}}``: the previous period.

EtchBI computes the four dates and substitutes a typed literal
(``DATE '2026-08-01'``). Nothing the model wrote is removed or rewritten: the
previous period lives in the SQL itself, so a view that compares two periods
moves with the control exactly as it was written. The values are EtchBI's own
dates, never user text, so the substitution cannot inject SQL.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from backend.query.dialect import Dialect
from backend.shared.date_presets import DatePreset, resolve_preset_window
from backend.shared.errors import PeriodSlotError

__all__ = [
    "SLOT_NAMES",
    "FixedPeriod",
    "PeriodSlotError",
    "PeriodSpec",
    "PeriodWindow",
    "PresetPeriod",
    "fill_slots",
    "parse_period_spec",
    "period_slots_in",
    "resolve_window",
    "slots_in",
    "typed_period_dates",
]

SLOT_NAMES: tuple[str, ...] = (
    "period_start",
    "period_end",
    "previous_start",
    "previous_end",
)

# `'{{name}}'` (the model quoted it by habit) and `{{name}}` both become one
# unquoted typed literal; a slot inside a longer string literal is left as a
# mangled literal, which the safety harness or the database then rejects as
# an ordinary mechanical error.
_SLOT_PATTERN = re.compile(r"'?\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}'?")

_TO_DATE_PRESET_MONTHS: dict[DatePreset, int] = {
    DatePreset.MONTH_TO_DATE: 1,
    DatePreset.QUARTER_TO_DATE: 3,
    DatePreset.YEAR_TO_DATE: 12,
}


class FixedPeriod(BaseModel):
    """A named period as half-open dates: ``[start, end)``."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["fixed"] = "fixed"
    start: date
    end: date

    def model_post_init(self, __context: Any) -> None:
        if self.end <= self.start:
            raise ValueError("`end` must be after `start` (it is exclusive).")


class PresetPeriod(BaseModel):
    """A relative period, resolved against the Dataset's latest data date."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["preset"] = "preset"
    preset: DatePreset


PeriodSpec = Annotated[FixedPeriod | PresetPeriod, Field(discriminator="kind")]
_SPEC_ADAPTER: TypeAdapter[FixedPeriod | PresetPeriod] = TypeAdapter(PeriodSpec)


@dataclass(frozen=True, slots=True)
class PeriodWindow:
    """The selected and previous periods, each ``[start, end)``."""

    start: date
    end: date
    previous_start: date
    previous_end: date

    def as_dict(self) -> dict[str, str]:
        return {
            "period_start": self.start.isoformat(),
            "period_end": self.end.isoformat(),
            "previous_start": self.previous_start.isoformat(),
            "previous_end": self.previous_end.isoformat(),
        }

    def values(self) -> dict[str, date]:
        return {
            "period_start": self.start,
            "period_end": self.end,
            "previous_start": self.previous_start,
            "previous_end": self.previous_end,
        }


def parse_period_spec(raw: object) -> FixedPeriod | PresetPeriod:
    """Validate a period spec as the model or a stored report wrote it.

    Raises `PeriodSlotError` with copy that names the fix.
    """
    if isinstance(raw, (FixedPeriod, PresetPeriod)):
        return raw
    if not isinstance(raw, Mapping):
        raise PeriodSlotError(
            '`period` must be {"kind": "fixed", "start": "YYYY-MM-DD", '
            '"end": "YYYY-MM-DD"} (end is exclusive) or '
            '{"kind": "preset", "preset": "<preset>"}.'
        )
    try:
        return _SPEC_ADAPTER.validate_python(dict(raw))
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'period'}: "
            f"{error['msg']}"
            for error in exc.errors()
        )
        presets = ", ".join(preset.value for preset in DatePreset)
        raise PeriodSlotError(
            f"`period` is not valid ({detail}). Use a fixed period with "
            'half-open ISO dates ({"kind": "fixed", "start": "2026-08-01", '
            '"end": "2026-09-01"}) or a preset '
            f'({{"kind": "preset", "preset": ...}}) with one of: {presets}.'
        ) from exc


def resolve_window(
    spec: FixedPeriod | PresetPeriod | Mapping[str, object], anchor: date
) -> PeriodWindow:
    """The selected period and its previous period.

    ``anchor`` is the Dataset's latest data date; only presets use it.

    The previous period is the same kind of span immediately before:

    - whole calendar months (both ends on the 1st): the same number of
      months before (Aug is compared with Jul, Q3 with Q2, a year with the
      year before);
    - month/quarter/year to date: the same span shifted back 1/3/12 months,
      ending on the same day of the month, clamped to the shorter month;
    - anything else: the equal number of days immediately before.
    """
    parsed = parse_period_spec(spec)
    if isinstance(parsed, FixedPeriod):
        start, end = parsed.start, parsed.end
        months = None
    else:
        start, end = resolve_preset_window(parsed.preset, anchor)
        months = _TO_DATE_PRESET_MONTHS.get(parsed.preset)

    if months is not None:
        previous_start = _shift_months(start, -months)
        previous_end = _shift_months(end - timedelta(days=1), -months) + timedelta(
            days=1
        )
    else:
        whole_months = _whole_calendar_months(start, end)
        if whole_months is not None:
            previous_start = _shift_months(start, -whole_months)
            previous_end = start
        else:
            previous_start = start - (end - start)
            previous_end = start
    return PeriodWindow(
        start=start, end=end, previous_start=previous_start, previous_end=previous_end
    )


def slots_in(sql: str) -> set[str]:
    """Every ``{{name}}`` the SQL contains (known or not)."""
    return {match.group(1) for match in _SLOT_PATTERN.finditer(sql)}


def period_slots_in(sql: str) -> set[str]:
    """Every ``{{name}}`` in the SQL except the breakdown slot.

    ``{{breakdown}}`` is filled by `backend.query.breakdown_slots`, not by the
    Period control, so it never makes a view "follow the period".
    """
    return slots_in(sql) - {"breakdown"}


def fill_slots(sql: str, window: PeriodWindow) -> str:
    """Replace each slot with a typed date literal for ``window``.

    Raises `PeriodSlotError` naming any slot that is not one of the four.
    """
    unknown = sorted(name for name in slots_in(sql) if name not in SLOT_NAMES)
    if unknown:
        shown = ", ".join("{{" + name + "}}" for name in unknown)
        allowed = ", ".join("{{" + name + "}}" for name in SLOT_NAMES)
        raise PeriodSlotError(
            f"Unknown period slot {shown}. The only slots are {allowed}."
        )
    values = window.values()

    def literal(match: re.Match[str]) -> str:
        return f"DATE '{values[match.group(1)].isoformat()}'"

    return _SLOT_PATTERN.sub(literal, sql)


def typed_period_dates(
    sql: str, window: PeriodWindow, *, dialect: Dialect = Dialect.POSTGRESQL
) -> list[date]:
    """The report's own dates typed into a view's SQL that has no slots.

    A view without slots does not follow the Period control. That is right for a
    view about another span ("all-time top operators"), never for one that types
    the report's own period: `date >= '2026-08-01' AND date < '2026-09-01'` in an
    August report still shows August after the period is switched to July (RB-11).
    The dates looked for are each period's first day, its end (exclusive) and its
    last day (for `<=`). A fact of the SQL; unparseable SQL finds nothing.
    """
    if slots_in(sql):
        return []
    day = timedelta(days=1)
    period_days = {
        window.start,
        window.end,
        window.end - day,
        window.previous_start,
        window.previous_end,
        window.previous_end - day,
    }
    return sorted(_date_literals(dialect.adapter.string_constants(sql)) & period_days)


_ISO_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T].*)?")


def _date_literals(values: Iterable[str]) -> set[date]:
    found: set[date] = set()
    for value in values:
        match = _ISO_DATE.fullmatch(value.strip())
        if match is None:
            continue
        try:
            found.add(date.fromisoformat(match.group(1)))
        except ValueError:
            continue
    return found


# -- calendar arithmetic ------------------------------------------------------


def _shift_months(day: date, months: int) -> date:
    """``day`` moved by ``months``, clamping the day of month (Mar 31 -> Feb 28)."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _whole_calendar_months(start: date, end: date) -> int | None:
    """The month count when ``[start, end)`` is whole calendar months, else None."""
    if start.day != 1 or end.day != 1 or end <= start:
        return None
    return (end.year - start.year) * 12 + (end.month - start.month)
