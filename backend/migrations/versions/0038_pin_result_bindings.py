"""Stamp result bindings onto pins written before the agent had to declare them.

Slice 2 made the agent name the result column behind every value; slice 3 makes
that name the *only* way any stage reads a value. Between those two facts sit
the pins that already existed: a `single_number`, `time_trend` or
`ranked_breakdown` frozen before v4 carries rendered numbers and no column
address at all. Under strict projection every one of them would stop
refreshing, filtering and comparing on the day the choosers were deleted.

So the guess happens exactly once, here, and only where it can be *proven*.
Each pin already stores the rows it was built from (`last_result_rows`)
alongside the widget it rendered from them, so the binding is recoverable by
matching what the widget displays against what the result holds — the same
proof-by-reproduction the pin recipe used, but recorded permanently instead of
re-derived on every read. A pin whose keys cannot be proven is left exactly as
it is: it keeps rendering from its stored rows, and slice 4's repair path is
what offers to re-author it. Nothing is deleted and nothing is guessed at.

Deliberately self-contained. A migration that imports application code is a
migration that breaks the first time that code is refactored — and this one
exists precisely because the code it mirrors is about to be deleted.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from alembic import context, op

revision = "0038_pin_result_bindings"
down_revision = "0037_pin_statements"
branch_labels = None
depends_on = None

_BINDABLE = ("single_number", "time_trend", "ranked_breakdown")


def upgrade() -> None:
    if context.is_offline_mode():
        # This migration derives each pin's keys from that pin's own stored
        # rows, so there is no SQL to emit without a database to read. `--sql`
        # renders the schema; the backfill runs online or not at all.
        return

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT id, widget_spec, last_result_rows
            FROM pins
            WHERE widget_spec->>'widget' = ANY(:widgets)
              AND last_result_rows IS NOT NULL
              AND jsonb_array_length(last_result_rows) > 0
            """
        ),
        {"widgets": list(_BINDABLE)},
    ).fetchall()

    for pin_id, raw_spec, raw_rows in rows:
        spec = _as_json(raw_spec)
        result_rows = _as_json(raw_rows)
        if not isinstance(spec, dict) or not isinstance(result_rows, list):
            continue
        bound = _bind(spec, [row for row in result_rows if isinstance(row, dict)])
        if bound is None:
            continue
        bind.execute(
            sa.text("UPDATE pins SET widget_spec = :spec WHERE id = :id"),
            {"spec": json.dumps(bound), "id": pin_id},
        )


def downgrade() -> None:
    """Deliberately a no-op.

    Stripping the keys back off would take them from agent-authored pins too —
    nothing on the row records which keys this migration added versus which the
    model declared, and guessing that is the exact class of mistake the keys
    exist to end. Leaving them costs nothing: `value_key`, `x_key` and
    `label_key` are optional catalog fields, so a pin carrying one still parses
    and renders identically on the earlier revision.
    """


# --------------------------------------------------------------------------
# Proof-based derivation. Each returns the updated spec, or None to leave the
# pin alone — never a partially-bound spec, which the catalog rejects anyway.
# --------------------------------------------------------------------------


def _bind(spec: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    widget = spec.get("widget")
    if widget == "single_number":
        return _bind_single_number(spec, rows)
    if widget == "time_trend":
        return _bind_time_trend(spec, rows)
    if widget == "ranked_breakdown":
        return _bind_ranked_breakdown(spec, rows)
    return None


def _bind_single_number(
    spec: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if spec.get("value_key") is not None:
        return None
    # Strict projection reads a KPI from a single row, so a multi-row result has
    # no provable answer to "which row was the headline" and is left alone.
    if len(rows) != 1:
        return None
    displayed = spec.get("value")
    if not isinstance(displayed, str):
        return None
    matches = [key for key, value in rows[0].items() if _same_display(value, displayed)]
    if len(matches) != 1:
        return None

    updated = dict(spec)
    updated["value_key"] = matches[0]
    if updated.get("format") is None:
        updated["format"] = _format_of(displayed)

    comparison = spec.get("comparison")
    if isinstance(comparison, dict):
        delta = comparison.get("delta")
        if not isinstance(delta, str):
            return None
        # A comparison is arithmetic, so the headline has to be a number and not
        # merely a string the column reproduces. One pin displayed a timestamp
        # under the label "Total orders"; binding it faithfully would record a
        # projection that can never compute a delta.
        if _decimal(rows[0].get(matches[0])) is None:
            return None
        baselines = [
            key
            for key, value in rows[0].items()
            if key != matches[0] and _same_display(value, delta)
        ]
        if len(baselines) != 1:
            return None
        updated["comparison"] = {**comparison, "baseline_key": baselines[0]}
    return updated


def _bind_time_trend(
    spec: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    raw_series = spec.get("series")
    candidates = raw_series if isinstance(raw_series, list) else [raw_series]
    series_list: list[dict[str, Any]] = [
        series for series in candidates if isinstance(series, dict)
    ]
    if len(series_list) != len(candidates):
        return None
    if spec.get("x_key") is not None or any(
        series.get("value_key") is not None for series in series_list
    ):
        return None

    first_points = series_list[0].get("points")
    if not isinstance(first_points, list) or not first_points:
        return None

    x_key = _column_matching(
        rows, [point.get("x") for point in first_points], _same_text
    )
    if x_key is None:
        return None

    value_keys: list[str] = []
    for series in series_list:
        points = series.get("points")
        if not isinstance(points, list) or len(points) != len(rows):
            return None
        key = _column_matching(
            rows, [point.get("y") for point in points], _same_number, exclude={x_key}
        )
        if key is None or key in value_keys:
            return None
        value_keys.append(key)

    updated = dict(spec)
    updated["x_key"] = x_key
    bound_series = [
        {**series, "value_key": value_keys[index]}
        for index, series in enumerate(series_list)
    ]
    updated["series"] = (
        bound_series if isinstance(raw_series, list) else bound_series[0]
    )

    comparison = spec.get("comparison")
    if isinstance(comparison, dict):
        points = comparison.get("points")
        if not isinstance(points, list) or len(points) != len(rows):
            return None
        baseline = _column_matching(
            rows,
            [point.get("y") for point in points],
            _same_number,
            exclude={x_key, *value_keys},
        )
        if baseline is None:
            return None
        updated["comparison"] = {**comparison, "baseline_key": baseline}
    return updated


def _bind_ranked_breakdown(
    spec: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    items = spec.get("items")
    if not isinstance(items, list) or len(items) != len(rows):
        return None
    if not all(isinstance(item, dict) for item in items):
        return None
    if spec.get("label_key") is not None or spec.get("value_key") is not None:
        return None

    label_key = _column_matching(
        rows, [item.get("label") for item in items], _same_text
    )
    if label_key is None:
        return None

    updated = dict(spec)
    updated["label_key"] = label_key

    first_series = next(
        (item["series"] for item in items if isinstance(item.get("series"), list)), None
    )
    if first_series is None:
        value_key = _column_matching(
            rows,
            [item.get("value") for item in items],
            _same_number,
            exclude={label_key},
        )
        if value_key is None:
            return None
        updated["value_key"] = value_key
        return updated

    used = {label_key}
    bound_items: list[dict[str, Any]] = []
    series_keys: list[str] = []
    for position in range(len(first_series)):
        values = [
            item["series"][position].get("value")
            for item in items
            if isinstance(item.get("series"), list)
            and len(item["series"]) > position
            and isinstance(item["series"][position], dict)
        ]
        if len(values) != len(rows):
            return None
        key = _column_matching(rows, values, _same_number, exclude=used)
        if key is None:
            return None
        used.add(key)
        series_keys.append(key)

    for item in items:
        series = item.get("series")
        if not isinstance(series, list) or len(series) != len(series_keys):
            return None
        bound_items.append(
            {
                **item,
                "series": [
                    {**entry, "value_key": series_keys[index]}
                    for index, entry in enumerate(series)
                ],
            }
        )
    updated["items"] = bound_items
    return updated


# --------------------------------------------------------------------------
# Matching. A column qualifies only when it reproduces every displayed value,
# and only when it is the *only* column that does.
# --------------------------------------------------------------------------


def _column_matching(
    rows: list[dict[str, Any]],
    wanted: list[Any],
    same: Any,
    *,
    exclude: set[str] | None = None,
) -> str | None:
    if len(wanted) != len(rows) or any(value is None for value in wanted):
        return None
    skip = exclude or set()
    matches = [
        key
        for key in rows[0]
        if key not in skip
        and key != "row_role"
        and all(same(row.get(key), wanted[index]) for index, row in enumerate(rows))
    ]
    return matches[0] if len(matches) == 1 else None


def _same_text(cell: Any, displayed: Any) -> bool:
    return cell is not None and str(cell) == str(displayed)


def _same_display(cell: Any, displayed: str) -> bool:
    """Whether this cell is the thing the headline shows.

    A KPI's value slot is a *string*, and four honest things get written into
    it: the number itself, a rounded number ("0.00412" for a rate carrying
    twenty digits), a date, and a midnight timestamp written as its date. All
    four have to be recognised or the pin stays unbound for a cosmetic reason.
    Each candidate still has to be the only column that reproduces the string,
    so widening what counts as a match never widens what counts as proof.
    """
    if cell is None:
        return False
    if _same_number(cell, displayed):
        return True
    if _same_text(cell, displayed):
        return True
    if _same_text(_date_part(cell), displayed):
        return True
    return _same_rounded(cell, displayed)


def _date_part(cell: Any) -> str | None:
    """The date of a midnight timestamp — the same claim, written shorter."""
    text = str(cell)
    prefix, separator, remainder = text.partition(" ")
    if not separator or not remainder.startswith("00:00:00"):
        return None
    return prefix


def _same_rounded(cell: Any, displayed: str) -> bool:
    value = _decimal(cell)
    shown = _decimal(displayed)
    if value is None or shown is None:
        return False
    decimals = len(displayed.strip().partition(".")[2].rstrip("%"))
    if decimals == 0:
        return False
    quantum = Decimal(1).scaleb(-decimals)
    try:
        return value.quantize(quantum) == shown.quantize(quantum)
    except InvalidOperation:
        return False


def _same_number(cell: Any, displayed: Any) -> bool:
    """Whether this cell is the number the widget drew.

    Exact equality is not enough. A rate computed as `numeric` carries more
    digits than the JSON double a frozen point holds, so a trend of
    `sum(ftds) / sum(clicks)` stores `0.017699115044247787` against a cell of
    `0.01769911504424778761` — the same number, written out shorter, and never
    equal as decimals. Comparing both as doubles asks the question that
    actually matters: is the displayed number this cell as it was serialised?
    Uniqueness still decides the binding, so accepting the rendering widens
    what counts as reproduction without widening what counts as proof.
    """
    left = _decimal(cell)
    right = _decimal(displayed)
    if left is None or right is None:
        return False
    if left == right:
        return True
    try:
        return float(left) == float(right)
    except (OverflowError, ValueError):
        return False


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            candidate = Decimal(str(value))
        except InvalidOperation:
            return None
        return candidate if candidate.is_finite() else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("$", "").replace("%", "")
        if cleaned[:1] in "\u2212\u2013\u2014":
            cleaned = "-" + cleaned[1:]
        try:
            candidate = Decimal(cleaned)
        except InvalidOperation:
            return None
        return candidate if candidate.is_finite() else None
    return None


def _format_of(displayed: str) -> str:
    if "$" in displayed:
        return "currency"
    if "%" in displayed:
        return "percent"
    return "number"


def _as_json(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value
