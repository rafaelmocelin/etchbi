from __future__ import annotations

from dataclasses import dataclass

from backend.pin_refresh.widget_data_mapper import (
    PRIMARY_STATEMENT,
    remap_widget_bundle,
)
from backend.shared.errors import PinDataShapeMismatchError, PinResultEmptyError


@dataclass(frozen=True, slots=True)
class PinShapeValidationError:
    code: str
    message: str
    widget: str
    result_columns: list[str]


@dataclass(frozen=True, slots=True)
class PinShapeValidationResult:
    ok: bool
    widget_spec: dict[str, object] | None
    error: PinShapeValidationError | None


def without_comparison(widget_spec: dict[str, object]) -> dict[str, object] | None:
    """Strip a comparison that cannot be recomputed; None if there is none.

    The floor, not the policy. A pill is dropped only when no projection over
    the Pin's own evidence rebuilds it — keeping a number that stays true rather
    than a delta that quietly goes stale.
    """
    if "comparison" not in widget_spec:
        return None
    reduced = dict(widget_spec)
    reduced.pop("comparison", None)
    return reduced


def rebuildable_widget(
    widget_spec: dict[str, object],
    rows: list[dict[str, object]],
    *,
    rows_by_statement: dict[str, list[dict[str, object]]] | None = None,
) -> dict[str, object] | None:
    """The widget as it can actually be rebuilt, or None if it can't."""
    if not rows:
        return None
    direct = validate_pin_shape(widget_spec, rows, rows_by_statement=rows_by_statement)
    if direct.ok:
        return widget_spec
    reduced = without_comparison(widget_spec)
    if reduced is None:
        return None
    return reduced if validate_pin_shape(reduced, rows).ok else None


def validate_pin_shape(
    widget_spec: dict[str, object],
    rows: list[dict[str, object]],
    *,
    rows_by_statement: dict[str, list[dict[str, object]]] | None = None,
) -> PinShapeValidationResult:
    widget = widget_spec.get("widget")
    widget_name = widget if isinstance(widget, str) else "unknown"
    result_columns = list(rows[0].keys()) if rows else []

    bundle = dict(rows_by_statement or {})
    bundle.setdefault(PRIMARY_STATEMENT, rows)

    try:
        remapped = remap_widget_bundle(widget_spec, bundle)
    except PinResultEmptyError as exc:
        # Distinct from a shape mismatch on purpose. At *pin* time an empty
        # result still means there is nothing to freeze, but the reason is that
        # the query returned nothing — not that the widget is malformed — and
        # the two must not share a code or a message.
        return PinShapeValidationResult(
            ok=False,
            widget_spec=None,
            error=PinShapeValidationError(
                code="empty_result",
                message=str(exc),
                widget=widget_name,
                result_columns=result_columns,
            ),
        )
    except PinDataShapeMismatchError as exc:
        # Catches `UnboundWidgetError` too, by subclass. A widget that never
        # said which columns it reads is a shape mismatch of the most basic
        # kind: no result can be the right one.
        return PinShapeValidationResult(
            ok=False,
            widget_spec=None,
            error=PinShapeValidationError(
                code="shape_mismatch",
                message=str(exc),
                widget=widget_name,
                result_columns=result_columns,
            ),
        )

    return PinShapeValidationResult(
        ok=True,
        widget_spec=remapped,
        error=None,
    )
