"""Permute table / pivot ``columns`` by key. Presentation only — SQL is untouched.

The widget spec is a projection over the result (ADR 0007 / 0009): renderers
and pin refresh read columns by key, in spec order. Reordering that list is
safe as long as the keys are an exact permutation of the existing ones.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from backend.shared.errors import WidgetSpecError

REORDERABLE_WIDGETS = frozenset({"tabular", "pivot_table"})


def column_keys(spec: Mapping[str, object]) -> list[str]:
    """Return this table's column keys, in current spec order.

    Raises ``WidgetSpecError`` when the spec is not a table/pivot or the
    columns list is missing keys.
    """
    widget = spec.get("widget")
    if widget not in REORDERABLE_WIDGETS:
        raise WidgetSpecError(
            "Column order can only be changed on table and pivot table widgets."
        )
    raw_columns = spec.get("columns")
    if not isinstance(raw_columns, list) or not raw_columns:
        raise WidgetSpecError("This widget has no columns to reorder.")
    keys: list[str] = []
    for column in raw_columns:
        if not isinstance(column, Mapping):
            raise WidgetSpecError("Widget columns are missing keys.")
        key = column.get("key")
        if not isinstance(key, str) or not key:
            raise WidgetSpecError("Widget columns are missing keys.")
        keys.append(key)
    if len(set(keys)) != len(keys):
        raise WidgetSpecError("Widget columns must have unique keys to reorder.")
    return keys


def reorder_widget_columns(
    spec: Mapping[str, object],
    column_order: Sequence[str],
) -> dict[str, object]:
    """Return a copy of ``spec`` with ``columns`` permuted to ``column_order``.

    ``column_order`` must be an exact permutation of the existing keys.
    Every other field — including SQL-facing row data, formats, and
    ``group_key`` on a pivot — is left unchanged.
    """
    keys = column_keys(spec)
    ordered = list(column_order)
    if ordered == keys:
        return dict(spec)
    if len(ordered) != len(keys) or set(ordered) != set(keys):
        raise WidgetSpecError(
            "column_order must be an exact permutation of the existing column keys."
        )
    raw_columns = spec.get("columns")
    if not isinstance(raw_columns, list):
        raise WidgetSpecError("This widget has no columns to reorder.")
    by_key = {
        column["key"]: column
        for column in raw_columns
        if isinstance(column, Mapping)
    }
    result = dict(spec)
    result["columns"] = [by_key[key] for key in ordered]
    return result
