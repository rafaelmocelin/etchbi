"""Breakdown slot: the column a report view groups by, chosen by the reader.

A report view may declare a **breakdown**: the columns its rows can be grouped
by and the one shown first. The model writes the slot ``{{breakdown}}`` in the
view's SQL wherever that column goes (``SELECT {{breakdown}}, SUM(ftd) ...
GROUP BY {{breakdown}}``) and EtchBI fills it with the chosen column as a quoted
identifier. Like the period slots, nothing the model wrote is removed or
rewritten, and the value is always one of the declared columns, never reader
text, so the substitution cannot inject SQL.

A declaration is stored on the Pin as::

    {"options": [{"column": "region", "label": "Region"},
                 {"column": "operator", "label": "Operator"}],
     "default": "region"}

``label`` is optional (the reader sees the column's name when it is missing).

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from backend.query.dialect import Dialect
from backend.shared.errors import BreakdownSlotError

__all__ = [
    "BREAKDOWN_SLOT",
    "BreakdownOption",
    "BreakdownSlotError",
    "BreakdownSpec",
    "fill_breakdown",
    "has_breakdown_slot",
    "parse_breakdown_spec",
    "selected_column",
]

BREAKDOWN_SLOT = "breakdown"

#: How many columns one view may offer. A longer list stops being a choice.
MAX_OPTIONS = 8

# Same tolerance as the period slots: a quoted `'{{breakdown}}'` is filled too.
_BREAKDOWN_PATTERN = re.compile(r"'?\{\{\s*breakdown\s*\}\}'?")


class BreakdownOption(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    column: str = Field(min_length=1)
    label: str | None = None


class BreakdownSpec(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    options: tuple[BreakdownOption, ...] = Field(min_length=2, max_length=MAX_OPTIONS)
    default: str

    @model_validator(mode="after")
    def _default_is_an_option(self) -> BreakdownSpec:
        columns = [option.column for option in self.options]
        if len(set(columns)) != len(columns):
            raise ValueError("Each breakdown column may be listed once.")
        if self.default not in columns:
            raise ValueError(
                f"The breakdown default {self.default!r} is not one of its options."
            )
        return self

    def columns(self) -> list[str]:
        return [option.column for option in self.options]

    def label_for(self, column: str) -> str | None:
        for option in self.options:
            if option.column == column:
                return option.label
        return None

    def as_json(self) -> dict[str, object]:
        return {
            "options": [
                {"column": option.column, "label": option.label}
                if option.label
                else {"column": option.column}
                for option in self.options
            ],
            "default": self.default,
        }


def parse_breakdown_spec(raw: object) -> BreakdownSpec | None:
    """The declaration as stored or submitted, or `None` when there is none.

    Raises `BreakdownSlotError` (written for the model) when one is given but
    malformed.
    """
    if raw is None:
        return None
    if isinstance(raw, BreakdownSpec):
        return raw
    if not isinstance(raw, Mapping):
        raise BreakdownSlotError(
            "`breakdown` must be an object with `options` and `default`."
        )
    try:
        return BreakdownSpec.model_validate(dict(raw))
    except ValidationError as exc:
        problems = "; ".join(str(error.get("msg", "")) for error in exc.errors())
        raise BreakdownSlotError(
            "`breakdown` needs at least two `options` (each with a `column`, "
            f"at most {MAX_OPTIONS}) and a `default` that is one of them: {problems}"
        ) from exc


def has_breakdown_slot(sql: str) -> bool:
    return bool(_BREAKDOWN_PATTERN.search(sql))


def selected_column(spec: BreakdownSpec, requested: str | None) -> str:
    """The column to fill: the one requested, else the declared default.

    A requested column that is not a declared option raises
    `BreakdownSlotError`; the API turns that into a 400.
    """
    if requested is None or requested == "":
        return spec.default
    if requested not in spec.columns():
        raise BreakdownSlotError(
            f"{requested!r} is not one of this view's breakdown options."
        )
    return requested


def fill_breakdown(
    sql: str,
    spec: BreakdownSpec | Mapping[str, Any] | None,
    requested: str | None = None,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    """Replace ``{{breakdown}}`` with the chosen column, quoted.

    SQL without the slot is returned unchanged whatever the declaration says.
    SQL with the slot and no declaration raises `BreakdownSlotError`.
    """
    if not has_breakdown_slot(sql):
        return sql
    parsed = parse_breakdown_spec(spec)
    if parsed is None:
        raise BreakdownSlotError(
            "The SQL uses {{breakdown}} but the view declares no `breakdown`. "
            "Add `breakdown` with its options and default, or remove the slot."
        )
    column = dialect.identifier(selected_column(parsed, requested))
    return _BREAKDOWN_PATTERN.sub(lambda _match: column, sql)
