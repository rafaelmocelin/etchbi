"""Whether the widget the reader sees actually projects the planned measures.

A live dashboard titled "Top operators by FTDs & conversion rate" ranked by
FTDs alone. The SQL returned ``c2d_rate``. The analysis contract listed it.
Validation said ``pass``. Commensurability never ran, because a single-series
bar has nothing to be incommensurable with. The second measure died in the
gap between "the query computed it" and "the spec bound it".

This module is that gap. A measure the plan named, that the result contains,
must appear in the widget's bindings. Alias-aware: ``c2d`` covers
``c2d_rate``, and ``ftds`` covers ``total_ftds``. Ingredients of a bound
ratio still count as omitted when they are themselves planned measures —
hiding conversion to keep a pretty bar is the defect, not a presentation
choice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict

from backend.shared.text import join_names
from backend.widgets.measure_aliases import aliases_for, names_refer_to_same_measure


class MeasureProjectionFix(BaseModel):
    model_config = ConfigDict(frozen=True)

    spec: dict[str, Any]
    note: str
    role_changed: bool


def widget_bound_columns(spec: Mapping[str, object]) -> tuple[str, ...]:
    """Result columns the spec actually paints, original spelling, first seen."""

    keys: list[str] = []
    seen: set[str] = set()
    _add_key(keys, seen, spec.get("value_key"))
    _add_series_keys(keys, seen, spec.get("series"))
    columns = spec.get("columns")
    if isinstance(columns, list):
        for column in columns:
            if isinstance(column, dict):
                _add_key(keys, seen, column.get("key"))
    items = spec.get("items")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                _add_series_keys(keys, seen, item.get("series"))
    return tuple(keys)


def widget_bound_keys(spec: Mapping[str, object]) -> frozenset[str]:
    """Result columns the spec actually paints, casefolded."""

    return frozenset(key.casefold() for key in widget_bound_columns(spec))


def unprojected_measures(
    *,
    measures: Sequence[str],
    spec: Mapping[str, object],
    result_columns: Sequence[str],
    identifiers: Mapping[str, Sequence[str]] | None = None,
) -> tuple[str, ...]:
    """Planned measures the result has and the widget does not bind."""

    bound = widget_bound_columns(spec)
    omitted: list[str] = []
    for measure in measures:
        if not measure.strip():
            continue
        aliases = aliases_for(measure, identifiers)
        if not any(
            names_refer_to_same_measure(column, alias)
            for column in result_columns
            for alias in aliases
        ):
            continue
        if any(
            names_refer_to_same_measure(key, alias)
            for key in bound
            for alias in aliases
        ):
            continue
        omitted.append(measure)
    return tuple(omitted)


def _add_key(keys: list[str], seen: set[str], value: object) -> None:
    if isinstance(value, str) and value.strip():
        folded = value.casefold()
        if folded not in seen:
            seen.add(folded)
            keys.append(value)


def _add_series_keys(keys: list[str], seen: set[str], series: object) -> None:
    entries: list[object]
    if isinstance(series, Mapping):
        entries = [series]
    elif isinstance(series, list):
        entries = series
    else:
        return
    for entry in entries:
        if isinstance(entry, Mapping):
            _add_key(keys, seen, entry.get("value_key"))


def omitted_measures_note(omitted: Sequence[str], *, actual_widget: str) -> str:
    shown = "table" if actual_widget == "tabular" else actual_widget.replace("_", " ")
    names = join_names(omitted)
    verb = "was" if len(omitted) == 1 else "were"
    return (
        f"Shown as a {shown}: {names} {verb} on the query and not on the tile."
    )
