"""Which query a Kept Answer freezes, and whether its widget survives the rebuild.

Keep freezes the query the model designated. `select_widget_sql_run` picks that
run and checks that the widget can be remapped from its rows (missing keys, an
unbound spec or an empty result refuse). `check_spec_fidelity` then checks that
the rebuilt widget makes the same numeric claim as the one on screen, allowing
for display rounding. A widget whose rebuild would change what it says is refused
rather than saved.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import cast

from backend.pin_refresh.shape_validator import (
    PinShapeValidationError,
    validate_pin_shape,
)
from backend.pin_refresh.widget_data_mapper import (
    PRIMARY_STATEMENT,
    remap_widget_bundle,
)
from backend.widgets.measure_format import (
    display_quantum,
    format_measure,
    parse_measure,
)

_DELTA_MEASURE = re.compile(
    r"(?P<sign>[+\-\u2212\u2013\u2014])?\s*"
    r"(?P<currency>[$\u20ac\u00a3])?"
    r"(?P<digits>\d[\d,]*(?:\.(?P<decimals>\d+))?)"
    r"(?P<suffix>[KkMmBb])?"
    r"(?:\s*(?P<percent>%))?"
)
_POINTS_UNIT = re.compile(r"\b(?:points|pts?|pp)\b", re.IGNORECASE)

DEGRADED_NO_BASELINE = (
    "The comparison was not saved: no saved query reproduces the delta that was "
    "shown, so it could not be recomputed on refresh."
)
DEGRADED_SPEC_CHANGED = (
    "The rebuilt widget makes a different numeric claim from the authored widget."
)
DEGRADED_SPEC_UNGROUNDED = (
    "The rebuilt widget's numeric claim cannot be reproduced from its source rows."
)

type Row = dict[str, object]
type Run = dict[str, object]


@dataclass(frozen=True, slots=True)
class SpecFidelityVerdict:
    """Whether a rebuilt widget preserves its authored, evidence-backed claim."""

    ok: bool
    degraded_reason: str | None


def run_rows(run: Run) -> list[Row]:
    rows = run.get("result_rows", run.get("result_sample"))
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if isinstance(row, dict)]


@dataclass(frozen=True, slots=True)
class SelectedWidgetRun:
    sql_run: dict[str, object]
    rows: list[Row]
    widget_spec: dict[str, object]


def select_widget_sql_run(
    widget_spec: dict[str, object],
    sql_runs: Sequence[Mapping[str, object]],
    *,
    enforce_claim_fidelity: bool = True,
) -> SelectedWidgetRun | PinShapeValidationError:
    """The latest SQL run whose rows can rebuild this widget.

    Keep eligibility and Keep POST both call this so the button cannot light
    for an answer the save will 422. A trailing diagnostic that happens to
    share column names is skipped when its numbers are not the ones on screen.

    Keep (``enforce_claim_fidelity=True``) returns the **published** spec —
    the card — so first paint cannot become a shorter chart. Remap over the
    run's rows still has to succeed and match the numeric claim. Regeneration
    (``enforce_claim_fidelity=False``) returns the remapped projection: it is
    replacing an existing pin with a new turn, including placeholder items.
    """
    fallback_error: PinShapeValidationError | None = None
    for raw_sql_run in reversed(sql_runs):
        # An Answer is frozen from the query the model designated and stood
        # behind (ADR 0024). A diagnostic run that happens to share column
        # names must never be picked, and a turn with no designated run has
        # nothing to keep.
        if raw_sql_run.get("designated") is not True:
            continue
        sql_run = dict(raw_sql_run)
        result_rows = run_rows(sql_run)
        validation = validate_pin_shape(widget_spec, result_rows)
        if validation.ok and validation.widget_spec is not None:
            if enforce_claim_fidelity:
                fidelity = check_spec_fidelity(
                    widget_spec,
                    validation.widget_spec,
                    result_rows,
                )
                if not fidelity.ok:
                    if fallback_error is None:
                        fallback_error = PinShapeValidationError(
                            code="spec_fidelity_mismatch",
                            message=(
                                fidelity.degraded_reason
                                or "The saved view would change the answer's "
                                "numeric claim."
                            ),
                            widget=str(widget_spec.get("widget") or "unknown"),
                            result_columns=(
                                list(result_rows[0]) if result_rows else []
                            ),
                        )
                    continue
                persisted_spec = dict(widget_spec)
            else:
                persisted_spec = dict(validation.widget_spec)
            return SelectedWidgetRun(
                sql_run=sql_run,
                rows=result_rows,
                widget_spec=persisted_spec,
            )
        if fallback_error is None and validation.error is not None:
            fallback_error = validation.error

    widget = widget_spec.get("widget")
    return fallback_error or PinShapeValidationError(
        code="unvalidated_sql_run",
        message="Turn has no validated SQL result matching the widget specification.",
        widget=widget if isinstance(widget, str) else "unknown",
        result_columns=[],
    )


def reproduces_display(
    widget_spec: dict[str, object],
    rows_by_statement: dict[str, list[Row]],
) -> bool:
    """Whether re-projecting this widget over these rows gives back what it shows.

    Used to rank SQL runs during a turn and to decide whether a comparison pill
    is honest. It is not a Pin-save gate: charts and tables pin from remap
    success, not from painted-field equality.
    """
    try:
        remapped = remap_widget_bundle(widget_spec, rows_by_statement)
    except Exception:  # noqa: BLE001 — an unbuildable widget is simply not one
        return False
    return _claims_match(widget_spec, remapped)


def check_spec_fidelity(
    authored_spec: dict[str, object],
    rebuilt_spec: dict[str, object],
    rows: Sequence[Mapping[str, object]],
) -> SpecFidelityVerdict:
    """Check that a persistence candidate keeps the source's grounded claim.

    This is deliberately a verdict rather than a save gate. Construction can
    choose to surface an evidence-corrected rebuild, while Keep can decline a
    materially changed claim.
    """
    if not reproduces_display(
        rebuilt_spec, {PRIMARY_STATEMENT: [dict(row) for row in rows]}
    ):
        return SpecFidelityVerdict(ok=False, degraded_reason=DEGRADED_SPEC_UNGROUNDED)
    if not _claims_match(authored_spec, rebuilt_spec):
        return SpecFidelityVerdict(ok=False, degraded_reason=DEGRADED_SPEC_CHANGED)
    return SpecFidelityVerdict(ok=True, degraded_reason=None)


def _claims_match(
    original_spec: dict[str, object], rebuilt_spec: dict[str, object]
) -> bool:
    """Whether two specs make the same data claim, ignoring presentation copy."""
    if original_spec.get("widget") != rebuilt_spec.get("widget"):
        return False
    for field in ("value", "rows", "items", "series"):
        if (field in original_spec) != (field in rebuilt_spec):
            return False
        if field not in original_spec:
            continue
        original = original_spec.get(field)
        rebuilt_field = rebuilt_spec.get(field)
        if original == rebuilt_field:
            continue
        if not _same_field_claim(field, original, rebuilt_field, rebuilt_spec):
            return False
    return _comparison_claim_matches(original_spec, rebuilt_spec)


def _same_field_claim(
    field: str,
    original: object,
    rebuilt: object,
    rebuilt_spec: dict[str, object],
) -> bool:
    """Whether a non-identical `value`/`items`/`series`/`rows` is still the same claim.

    Every family displays its numbers at a declared precision — a KPI's
    `format`, a breakdown's `value_format`, a trend's `y_format`, or a table
    column's own `format`. A raw float that round-trips through SQL and back
    can land one ULP away in its 16th significant digit and still be the exact
    number the widget renders; only a difference *at the precision actually
    shown* is a changed claim. Label spelling is presentation: `_same_items_claim`
    and `_same_points_claim` ignore it when the numbers still agree.
    """
    if field == "value":
        return _same_kpi_number(
            original, rebuilt, _format_token(rebuilt_spec, "format")
        )
    if field == "items":
        return _same_items_claim(original, rebuilt, rebuilt_spec)
    if field == "series":
        return _same_series_claim(original, rebuilt, rebuilt_spec)
    if field == "rows":
        return _same_rows_claim(original, rebuilt, rebuilt_spec)
    return False


def _format_token(spec: dict[str, object], key: str) -> str | None:
    value = spec.get(key)
    return value if isinstance(value, str) else None


def _index_by(items: object, key: str) -> dict[str, dict[str, object]] | None:
    """Key a list of dicts by one of their own string fields.

    `None` means the list is not shaped that way (not a list, an element is
    not a dict, or the key field is missing, blank, or repeated) — the caller
    fails closed on that rather than guessing which entries correspond.
    """
    if not isinstance(items, list):
        return None
    index: dict[str, dict[str, object]] = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        marker = item.get(key)
        if not isinstance(marker, str) or marker in index:
            return None
        index[marker] = item
    return index


def _same_measure_claim(original: object, rebuilt: object, fmt: str | None) -> bool:
    """Whether two raw cell/point/item numbers agree at `fmt`'s display precision.

    `format_measure` is the same renderer that draws the widget (mirrors
    `frontend/src/widgets/formatNumber.ts`), so formatting both sides with it
    reproduces exactly what a viewer would see — then `_same_kpi_number`'s
    existing tolerant comparison decides whether those renderings agree.
    """
    if original == rebuilt:
        return True
    if original is None or rebuilt is None:
        return False
    original_text = (
        original if isinstance(original, str) else format_measure(original, fmt)
    )
    rebuilt_text = rebuilt if isinstance(rebuilt, str) else format_measure(rebuilt, fmt)
    return _same_kpi_number(original_text, rebuilt_text, fmt)


def _same_items_claim(
    original: object, rebuilt: object, spec: dict[str, object]
) -> bool:
    """A `ranked_breakdown`'s items: numbers are the claim, labels are not.

    Same labels still pair across sort order. When our own projection rewrote
    `North America` to `north-america`, the label sets disagree — pair by the
    numbers instead of refusing the answer that was on screen.
    """
    fmt = _format_token(spec, "value_format")
    original_by_label = _index_by(original, "label")
    rebuilt_by_label = _index_by(rebuilt, "label")
    if (
        original_by_label is not None
        and rebuilt_by_label is not None
        and set(original_by_label) == set(rebuilt_by_label)
    ):
        return all(
            _same_breakdown_item(original_by_label[label], rebuilt_by_label[label], fmt)
            for label in original_by_label
        )
    aligned = _align_dicts_by_measure(original, rebuilt, fmt)
    if aligned is None:
        return False
    return all(_same_breakdown_item(left, right, fmt) for left, right in aligned)


def _align_dicts_by_measure(
    original: object,
    rebuilt: object,
    fmt: str | None,
) -> list[tuple[dict[str, object], dict[str, object]]] | None:
    """Pair two item lists by their numeric claim when labels disagree.

    Unique value matches first. Duplicate values fall back to order, which is
    still a comparison of numbers rather than of spelling.
    """
    if not isinstance(original, list) or not isinstance(rebuilt, list):
        return None
    if len(original) != len(rebuilt):
        return None
    if not all(isinstance(item, dict) for item in original) or not all(
        isinstance(item, dict) for item in rebuilt
    ):
        return None
    original_items = cast(list[dict[str, object]], original)
    rebuilt_items = cast(list[dict[str, object]], rebuilt)
    used: set[int] = set()
    pairs: list[tuple[dict[str, object], dict[str, object]]] = []
    for left in original_items:
        matches = [
            index
            for index, right in enumerate(rebuilt_items)
            if index not in used
            and _same_measure_claim(left.get("value"), right.get("value"), fmt)
            and _same_item_series(left.get("series"), right.get("series"), fmt)
        ]
        if len(matches) != 1:
            return [
                (original_items[index], rebuilt_items[index])
                for index in range(len(original_items))
            ]
        used.add(matches[0])
        pairs.append((left, rebuilt_items[matches[0]]))
    return pairs


def _same_breakdown_item(
    original: dict[str, object], rebuilt: dict[str, object], fmt: str | None
) -> bool:
    if not _same_measure_claim(original.get("value"), rebuilt.get("value"), fmt):
        return False
    if not _same_item_series(original.get("series"), rebuilt.get("series"), fmt):
        return False
    return _same_item_delta(original.get("delta"), rebuilt.get("delta"))


def _same_item_series(original: object, rebuilt: object, fmt: str | None) -> bool:
    """A multi-series item's per-series values, matched by series name."""
    if original == rebuilt:
        return True
    original_by_name = _index_by(original, "name")
    rebuilt_by_name = _index_by(rebuilt, "name")
    if original_by_name is None or rebuilt_by_name is None:
        return False
    if set(original_by_name) != set(rebuilt_by_name):
        return False
    return all(
        _same_measure_claim(
            original_by_name[name].get("value"),
            rebuilt_by_name[name].get("value"),
            fmt,
        )
        for name in original_by_name
    )


def _same_item_delta(original: object, rebuilt: object) -> bool:
    """Per-item delta is rebuilt or excluded — never authored, dropped, missed.

    Projection has no baseline column to recompute a bar's pill from. Treating
    a dropped pill as a different numeric claim refused every ranked breakdown
    that showed deltas, after the reader had already seen them.
    """
    if not isinstance(original, dict):
        return not isinstance(rebuilt, dict) and original == rebuilt
    if not isinstance(rebuilt, dict):
        return True
    if original.get("direction") != rebuilt.get("direction"):
        return False
    return _same_delta_text(original.get("text"), rebuilt.get("text"))


def _same_series_claim(
    original: object, rebuilt: object, spec: dict[str, object]
) -> bool:
    """A `time_trend`'s series (single dict or list), matched by series name."""
    original_list = original if isinstance(original, list) else [original]
    rebuilt_list = rebuilt if isinstance(rebuilt, list) else [rebuilt]
    original_by_name = _index_by(original_list, "name")
    rebuilt_by_name = _index_by(rebuilt_list, "name")
    if original_by_name is None or rebuilt_by_name is None:
        return False
    if set(original_by_name) != set(rebuilt_by_name):
        return False
    fmt = _format_token(spec, "y_format")
    return all(
        _same_points_claim(
            original_by_name[name].get("points"),
            rebuilt_by_name[name].get("points"),
            fmt,
        )
        for name in original_by_name
    )


def _same_points_claim(original: object, rebuilt: object, fmt: str | None) -> bool:
    """A series' points: y is the claim, x spelling is not.

    Same `x` labels still pair across order. When projection rewrote `May 28`
    to `2026-05-28`, the x sets disagree — compare the numbers in order.
    """
    original_by_x = _index_by(original, "x")
    rebuilt_by_x = _index_by(rebuilt, "x")
    if (
        original_by_x is not None
        and rebuilt_by_x is not None
        and set(original_by_x) == set(rebuilt_by_x)
    ):
        return all(
            _same_point_claim(original_by_x[x], rebuilt_by_x[x], fmt)
            for x in original_by_x
        )
    if not isinstance(original, list) or not isinstance(rebuilt, list):
        return False
    if len(original) != len(rebuilt):
        return False
    typed_pairs: list[tuple[dict[str, object], dict[str, object]]] = []
    for left, right in zip(original, rebuilt, strict=True):
        if not isinstance(left, dict) or not isinstance(right, dict):
            return False
        typed_pairs.append((left, right))
    return all(_same_point_claim(left, right, fmt) for left, right in typed_pairs)


def _same_point_claim(
    original: dict[str, object], rebuilt: dict[str, object], fmt: str | None
) -> bool:
    return all(
        _same_measure_claim(original.get(key), rebuilt.get(key), fmt)
        for key in ("y", "y_low", "y_high")
    )


def _same_rows_claim(
    original: object, rebuilt: object, spec: dict[str, object]
) -> bool:
    """A `tabular`/`pivot_table` widget's rows, cell-for-cell at column precision."""
    if not isinstance(original, list) or not isinstance(rebuilt, list):
        return False
    if len(original) != len(rebuilt):
        return False
    formats = _column_formats(spec)
    if spec.get("widget") == "pivot_table":
        return all(
            _same_pivot_row_claim(o, r, formats)
            for o, r in zip(original, rebuilt, strict=True)
        )
    return all(
        _same_row_cells(o, r, formats) for o, r in zip(original, rebuilt, strict=True)
    )


def _column_formats(spec: dict[str, object]) -> dict[str, str | None]:
    columns = spec.get("columns")
    if not isinstance(columns, list):
        return {}
    formats: dict[str, str | None] = {}
    for column in columns:
        if isinstance(column, dict) and isinstance(column.get("key"), str):
            formats[column["key"]] = _format_token(column, "format")  # type: ignore[index]
    return formats


def _same_row_cells(
    original: object, rebuilt: object, formats: dict[str, str | None]
) -> bool:
    if not isinstance(original, dict) or not isinstance(rebuilt, dict):
        return original == rebuilt
    if set(original) != set(rebuilt):
        return False
    return all(
        _same_measure_claim(original[key], rebuilt[key], formats.get(key))
        for key in original
    )


def _same_pivot_row_claim(
    original: object, rebuilt: object, formats: dict[str, str | None]
) -> bool:
    if not isinstance(original, dict) or not isinstance(rebuilt, dict):
        return original == rebuilt
    if original.get("row_role") != rebuilt.get("row_role"):
        return False
    if original.get("group") != rebuilt.get("group"):
        return False
    return _same_row_cells(original.get("cells"), rebuilt.get("cells"), formats)


def _comparison_claim_matches(
    original_spec: dict[str, object], rebuilt_spec: dict[str, object]
) -> bool:
    """Direction plus the numeric claim; `pts` vs `pp` is presentation.

    A rate pill is often ``+0.10 pts (+35.7%)``. Rebuild may spell the
    parenthetical relative % from the rows (``+38.5%``) while the point
    gap is the same movement the reader saw. That is not a different
    headline. A count pill with no points unit still has to match every
    number, so an authored ``41%`` against a remapped ``0%`` still degrades.
    """
    original = original_spec.get("comparison")
    rebuilt = rebuilt_spec.get("comparison")
    if not isinstance(original, dict):
        return not isinstance(rebuilt, dict)
    if not isinstance(rebuilt, dict):
        return False
    if rebuilt.get("direction") != original.get("direction"):
        return False
    return _same_delta_text(original.get("delta"), rebuilt.get("delta"))


def _same_kpi_number(original: object, remapped: object, fmt: str | None) -> bool:
    """Format fill may rewrite ``42,000`` as ``$42,000`` without changing the number.

    Authored integer rounding (``4,420,946``) and compact deltas (``+$488K``)
    are the same claim as the more precise rebuild from the source rows
    (``$4,420,946.31``, ``+$488.23K``). String equality rejected those and
    blocked Keep on a correct KPI. ``fmt`` is the format the *value itself* was
    declared in (a KPI's ``format``, a breakdown's ``value_format``, a
    column's own ``format``) — every family routes its own declared token
    through here rather than this function guessing one.
    """
    if not isinstance(original, str) or not isinstance(remapped, str):
        return False
    parsed_original = parse_measure(original, fmt)
    parsed_remapped = parse_measure(remapped, fmt)
    if parsed_original is None or parsed_remapped is None:
        return False
    if parsed_original == parsed_remapped:
        return True
    quantum = _coarser_quantum(original, remapped, fmt)
    if quantum is None:
        return False
    try:
        return parsed_original.quantize(
            quantum, rounding=ROUND_HALF_UP
        ) == parsed_remapped.quantize(quantum, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return False


def _same_delta_text(original: object, rebuilt: object) -> bool:
    if original == rebuilt:
        return True
    if not isinstance(original, str) or not isinstance(rebuilt, str):
        return False
    original_parts = list(_DELTA_MEASURE.finditer(original))
    rebuilt_parts = list(_DELTA_MEASURE.finditer(rebuilt))
    if not original_parts or len(original_parts) != len(rebuilt_parts):
        return False
    if _POINTS_UNIT.search(original) or _POINTS_UNIT.search(rebuilt):
        # The point gap is the rate's own unit. The parenthetical relative %
        # is derived from the same two rows and may round differently than
        # the agent wrote; Keep of a visible 0.36% KPI refused on that.
        return _same_kpi_number(
            original_parts[0].group(0), rebuilt_parts[0].group(0), None
        )
    return all(
        _same_kpi_number(left.group(0), right.group(0), None)
        for left, right in zip(original_parts, rebuilt_parts, strict=True)
    )


def _coarser_quantum(original: str, rebuilt: str, fmt: str | None) -> Decimal | None:
    quanta = [
        _display_scale_quantum(original, fmt),
        _display_scale_quantum(rebuilt, fmt),
    ]
    present = [quantum for quantum in quanta if quantum is not None]
    if not present:
        return None
    return max(present)


def _display_scale_quantum(display: str, fmt: str | None) -> Decimal | None:
    """The coarsest unit a display string commits to, in the *parsed* value's
    own scale.

    `display_quantum` reads granularity off the text as written: a percent
    string is precise to percentage points (``64.48%`` -> ``0.01``). Under
    `fmt="percent"`, `parse_measure` un-scales that same string back to a
    fraction (``0.6448``) before comparison, so the quantum has to make the
    same /100 trip or it is being applied a hundredfold too coarse — two
    genuinely different rates (``64.48%`` and ``72%``) both round to the same
    whole number and read as an unchanged claim.
    """
    quantum = display_quantum(display)
    if quantum is None:
        return None
    if (fmt == "percent" and "%" in display) or (
        fmt == "points" and _POINTS_UNIT.search(display)
    ):
        return quantum / Decimal(100)
    return quantum
