"""A widget built in this codebase must say which columns it reads.

Slice 3 deleted eleven functions whose job was to look at a result and decide,
on the agent's behalf, which column was the number. They were each individually
reasonable and collectively responsible for the defect this work exists to fix:
a tile that says "FTDs" and draws clicks, and agrees with itself at every later
stage because the guess was re-made identically each time.

The risk is not that someone restores `_agent_chosen_measure_key` by name. It
is that the next blank chart is fixed by writing a *new* one, with a new name,
in a new module — synthesis always looks like the helpful thing to do at the
moment a widget will not render. So this guard does not check for names. It
checks the invariant that made the guesses necessary: **a bindable widget spec
constructed in production code must declare its binding slots in the same
literal.** A synthesizer that picks a column cannot satisfy that without
writing the key down, and a key written down is a claim that can be checked.

`widgets/swap.py` is in scope deliberately: swapping a table to a bar chart is
a user's gesture, but *which* column becomes the bar is still a decision, and
it must be recorded like any other.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from backend.widgets.registry import WidgetRegistry

BACKEND = Path(__file__).resolve().parents[2]

# Data-bearing fields: their presence is what makes a literal a *painted*
# widget rather than a reference to one. A dict carrying only a title and an
# eyebrow is metadata and is not asserted on.
_PAINTED_FIELDS = frozenset({"value", "items", "series", "points", "rows", "cells"})

# A *row* address, unlike a column binding, is only required when the result has
# more than one row to choose between, so a single-row KPI legitimately omits it.
# `project` demands it at the point it is actually needed and names it there.
_OPTIONAL_ADDRESSES = frozenset({"row_key"})

_SKIPPED_DIRECTORIES = frozenset(
    {
        "tests",
        "evaluation",  # the quality corpus authors deliberately malformed specs
        "migrations",  # 0038 backfills bindings onto specs that predate them
    }
)


def _binding_slots_by_widget() -> dict[str, frozenset[str]]:
    """The slots each widget type must declare, straight from the specs.

    Read from the registry rather than restated here, so a new bindable widget
    is covered by this guard the day it is added and not the day someone
    remembers to update a list in a test.
    """
    registry = WidgetRegistry()
    slots: dict[str, frozenset[str]] = {}
    for name, version in registry.registered_widgets():
        model = registry.lookup(name, version)
        declared = frozenset(
            field
            for field in model.model_fields
            if field.endswith("_key") and field not in _OPTIONAL_ADDRESSES
        )
        if declared:
            slots[name] = declared
    return slots


def _production_sources() -> list[Path]:
    return [
        path
        for path in BACKEND.rglob("*.py")
        if not _SKIPPED_DIRECTORIES.intersection(path.relative_to(BACKEND).parts)
    ]


def _literal_key(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _declared_keys(node: ast.Dict) -> set[str]:
    return {
        key for key in (_literal_key(entry) for entry in node.keys) if key is not None
    }


def _value_of(node: ast.Dict, field: str) -> ast.expr | None:
    for key, value in zip(node.keys, node.values, strict=True):
        if _literal_key(key) == field:
            return value
    return None


def _dict_literals(node: ast.expr | None) -> list[ast.Dict]:
    if node is None:
        return []
    entries = node.elts if isinstance(node, ast.List) else [node]
    return [entry for entry in entries if isinstance(entry, ast.Dict)]


def _series_bind_their_values(series: ast.expr | None) -> bool:
    """Whether each series entry names the column its points are read from.

    A series can be one dict, a list of them, or a comprehension, and it is
    frequently assembled into a variable before the widget literal is written.
    Only a literal is checkable; anything else is left to `project`, which
    refuses an unbound series at runtime and names the slot when it does.
    """
    literals = _dict_literals(series)
    return all("value_key" in _declared_keys(entry) for entry in literals)


def _unbound_widget_literals(path: Path) -> list[tuple[int, str, set[str]]]:
    slots_by_widget = _binding_slots_by_widget()
    tree = ast.parse(path.read_text(), filename=str(path))
    findings: list[tuple[int, str, set[str]]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = _declared_keys(node)
        if "widget" not in keys or not keys & _PAINTED_FIELDS:
            continue
        widget = next(
            (
                _literal_key(value)
                for key, value in zip(node.keys, node.values, strict=True)
                if _literal_key(key) == "widget"
            ),
            None,
        )
        required = slots_by_widget.get(widget or "")
        if not required:
            continue

        missing = {slot for slot in required if slot not in keys}
        # A comparison only needs a baseline when there is a comparison.
        if _value_of(node, "comparison") is None:
            missing.discard("baseline_key")
        # A detail column is optional; it only has to be declared by a literal
        # whose items paint a `detail`.
        if not any(
            "detail" in _declared_keys(item)
            for item in _dict_literals(_value_of(node, "items"))
        ):
            missing.discard("detail_key")
        # Series carry their own value_key, in place of the widget's.
        item_series = [
            _value_of(item, "series")
            for item in _dict_literals(_value_of(node, "items"))
        ]
        nested = [series for series in item_series if series is not None]
        if nested:
            missing.discard("value_key")
            if not all(_series_bind_their_values(series) for series in nested):
                missing.add("items[].series[].value_key")
        if "series" in keys:
            missing.discard("value_key")
            if not _series_bind_their_values(_value_of(node, "series")):
                missing.add("series[].value_key")
        if missing:
            findings.append((node.lineno, widget or "?", missing))
    return findings


def test_no_production_code_paints_a_widget_without_saying_what_it_read() -> None:
    offenders: list[str] = []
    for path in _production_sources():
        for lineno, widget, missing in _unbound_widget_literals(path):
            offenders.append(
                f"{path.relative_to(BACKEND)}:{lineno}: {widget} is painted "
                f"without declaring {', '.join(sorted(missing))}"
            )

    assert not offenders, (
        "A widget is being built from a result without recording which columns "
        "it read. Whatever picked those columns is a chooser, and the tile it "
        "produces cannot be checked against the agent's intent:\n  "
        + "\n  ".join(offenders)
    )


@pytest.mark.parametrize(
    "chooser",
    [
        "_agent_chosen_measure_key",
        "_names_align",
        "_pick_label_key",
        "_exact_result_key",
        "_match_result_key",
        "derive_projection",
        "derive_column_binding",
        "synthesize_chart_from_result",
    ],
)
def test_the_deleted_choosers_are_still_deleted(chooser: str) -> None:
    """The weaker half of the guard, kept for the name it puts in the failure.

    The invariant test above is the real one. This exists so that a literal
    revert fails with the name of the thing being reverted rather than with a
    line number in a dict literal.
    """
    survivors = [
        str(path.relative_to(BACKEND))
        for path in _production_sources()
        if f"def {chooser}(" in path.read_text()
    ]
    assert not survivors, f"{chooser} is back in {survivors}"
