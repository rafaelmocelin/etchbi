"""What format a widget declares, and which formats a widget can express.

Two vocabularies met here and disagreed. The analysis contract speaks
``ContractFormat`` — ``integer``, ``percent``, ``currency``, ``duration``,
``ratio`` — which describes a *measure*. A widget spec speaks its own, narrower
catalog: a ``single_number`` accepts ``number``/``currency``/``percent`` and
nothing else. Three of the five contract tokens name a format no KPI can carry.

Checkpoint 8 caught what that costs. A conversion rate reached the model with
``format: "ratio"`` on the contract and ``percent`` on the tile intent in the
same packet; the agent's own trace narrates being cornered, picked the one token
the widget would accept (``number``), and shipped ``0.0033`` where the reader
wanted ``0.33%``. The review then read the *contract* rather than the tile, so
it raised the same mismatch against a table that was rendering ``0.78%``
correctly — a true finding and a false one from one confusion.

So this module owns both halves of that seam:

* ``widget_format`` projects a measure format onto what a widget can express, so
  a token a widget would reject is never handed to it or asked of it.
* ``declared_measure_formats`` reads the formats a spec actually declares, so a
  check about presentation is answered by the artifact the reader is looking at.

``format_satisfies`` then tolerates exactly one thing: a widget that cannot
express the format asked for. ``percent`` on a KPI is expressible, so ``number``
never satisfies it — that tolerance is the defect, not the fix.
"""

from __future__ import annotations

from typing import Final

# The formats each widget's spec accepts, straight from the catalog in
# `specs.py`. A widget absent from this map declares no format at all.
_WIDGET_FORMATS: Final[dict[str, frozenset[str]]] = {
    "single_number": frozenset({"number", "currency", "percent", "points"}),
    "tabular": frozenset({"number", "currency", "percent", "compact"}),
    "pivot_table": frozenset(
        {"string", "integer", "number", "percent", "ratio", "currency"}
    ),
    "time_trend": frozenset({"number", "currency", "percent", "compact", "points"}),
    "ranked_breakdown": frozenset(
        {"number", "currency", "percent", "compact", "points"}
    ),
}

# How a measure format reads when the widget has no such token. `integer` and
# `ratio` are both quantities with a particular precision, and `number` is the
# widget vocabulary's word for a quantity; `duration` has no presentation in any
# widget yet, and a plain number is the honest fallback for one.
_NEAREST_EXPRESSIBLE: Final[dict[str, str]] = {
    "integer": "number",
    "ratio": "number",
    "duration": "number",
}


def widget_format(measure_format: str, widget_type: str) -> str | None:
    """The declaration this widget can carry for ``measure_format``.

    ``None`` when the widget declares no formats, which is not a failure: a
    heading has no measure to format.
    """
    accepted = _WIDGET_FORMATS.get(_base_widget(widget_type))
    if accepted is None:
        return None
    normalized = measure_format.strip().casefold()
    if normalized in accepted:
        return normalized
    nearest = _NEAREST_EXPRESSIBLE.get(normalized)
    return nearest if nearest in accepted else None


def format_satisfies(*, expected: str, actual: str, widget_type: str) -> bool:
    """Whether a tile declaring ``actual`` honours a request for ``expected``.

    Two substitutions are accepted, and both are cases where the reader sees
    what was asked for:

    * The one the widget forces. Asking for ``ratio`` on a KPI that has no ratio
      token is answered by ``number``. Where the widget *can* express what was
      asked for, nothing else will do.
    * A whole-number reading of a number. ``integer`` where ``number`` was asked
      for is the same quantity with the decimals it never had — a count of clicks
      reads ``3,092`` under either token, and a pivot that says ``integer`` has
      been *more* precise about a count than the expectation was. Not the
      reverse: ``number`` where ``integer`` was asked for would show decimals on
      a value that is supposed to be whole.
    """
    normalized_expected = expected.strip().casefold()
    normalized_actual = actual.strip().casefold()
    if normalized_expected == normalized_actual:
        return True
    if normalized_expected == "number" and normalized_actual == "integer":
        return True
    return widget_format(normalized_expected, widget_type) == normalized_actual


def declared_measure_formats(spec: object) -> dict[str, str]:
    """The format each measure is declared with, keyed by the result column.

    Read off the spec the tile renders, so a caller asking "how does this tile
    present its measures" gets the tile's own answer. A measure the spec binds
    but leaves unformatted is absent rather than guessed at — "declared
    nothing" and "declared the wrong thing" are different findings.
    """
    if not isinstance(spec, dict):
        return {}
    widget = _base_widget(str(spec.get("widget", "")))
    if widget == "single_number":
        key = spec.get("value_key")
        declared = spec.get("format")
        if isinstance(key, str) and key and isinstance(declared, str) and declared:
            return {key: declared.casefold()}
        return {}
    if widget == "time_trend":
        declared = spec.get("y_format")
        if not isinstance(declared, str) or not declared:
            return {}
        formats: dict[str, str] = {}
        series = spec.get("series")
        entries: list[object]
        if isinstance(series, list):
            entries = series
        elif isinstance(series, dict):
            entries = [series]
        else:
            entries = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = entry.get("value_key")
            if isinstance(key, str) and key:
                formats.setdefault(key, declared.casefold())
        return formats
    if widget == "ranked_breakdown":
        declared = spec.get("value_format")
        if not isinstance(declared, str) or not declared:
            return {}
        ranked_formats: dict[str, str] = {}
        value_key = spec.get("value_key")
        if isinstance(value_key, str) and value_key:
            ranked_formats[value_key] = declared.casefold()
        items = spec.get("items")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                nested = item.get("series")
                if not isinstance(nested, list):
                    continue
                for entry in nested:
                    if not isinstance(entry, dict):
                        continue
                    key = entry.get("value_key")
                    if isinstance(key, str) and key:
                        ranked_formats.setdefault(key, declared.casefold())
                break
        return ranked_formats
    if widget in {"tabular", "pivot_table"}:
        column_formats: dict[str, str] = {}
        columns = spec.get("columns")
        if not isinstance(columns, list):
            return {}
        for column in columns:
            if not isinstance(column, dict):
                continue
            key = column.get("key")
            declared = column.get("format")
            if isinstance(key, str) and key and isinstance(declared, str) and declared:
                column_formats.setdefault(key, declared.casefold())
        return column_formats
    return {}


def _base_widget(widget: str) -> str:
    return widget.split("@", maxsplit=1)[0].strip().casefold()
