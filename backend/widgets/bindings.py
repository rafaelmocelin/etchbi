"""The authoring contract for result bindings: a new widget names its columns.

The catalog in `specs.py` accepts a spec with no bindings, because every pin
written before bindings existed has none and must stay readable. This module is
the other half of that split: what the catalog will *store*, versus what the
agent is allowed to *author*. A widget authored from now on has to say which
result column each rendered value came from, and those columns have to be real.

The check is deterministic and runs inside the turn, while the model still has
its tool loop and can correct itself. That ordering is the point — a binding that
names a column the query never returned is caught against the actual result
schema, not discovered later by a rebuild that has no way to ask.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from backend.widgets.specs import (
    BaseWidgetSpec,
    RankedBreakdownWidgetSpec,
    SingleNumberWidgetSpec,
    TimeTrendWidgetSpec,
)


class BindingFinding(BaseModel):
    """One typed reason an authored widget is not bindable to its own result.

    Deliberately the same field vocabulary as `analysis.ContractFinding` and
    `quality.FinalizationFinding` — code, stage, severity, expected/actual, a
    repair instruction — so the loop can hand it back to the model in the shape
    it already receives findings in, and every one of these is `repairable`
    rather than fatal: the agent gets told exactly which key is wrong and which
    columns exist, and emits a corrected spec. Nothing downstream synthesises a
    binding on the model's behalf.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    stage: Literal["widget"] = "widget"
    severity: Literal["repairable"] = "repairable"
    message: str
    expected: str | None = None
    actual: str | None = None
    repair_instruction: str


def binds_result_columns(spec: BaseWidgetSpec) -> bool:
    """Whether this widget addresses result columns through binding slots."""
    return bool(spec.binding_slots())


def declared_bindings(spec: BaseWidgetSpec) -> dict[str, str]:
    """The slots this spec actually filled in, by dotted slot name."""
    return {
        name: key for name, key in spec.binding_slots().items() if key is not None
    }


def validate_authored_bindings(
    spec: BaseWidgetSpec,
    result_column_sets: Sequence[Collection[str]],
) -> tuple[BindingFinding, ...]:
    """Check an agent-authored spec against the results it could have come from.

    `result_column_sets` is the column names of each successful SQL run in the
    turn, most recent first. Every binding has to resolve against **one** of
    those runs rather than the union of all of them: a spec that reads its label
    from one query and its value from another cannot be re-projected from a
    single result later, which is the whole reason the keys exist.
    """
    findings: list[BindingFinding] = []
    slots = spec.binding_slots()

    if slots:
        declared = declared_bindings(spec)
        if not declared:
            findings.append(_missing_bindings_finding(spec, slots))
        else:
            unresolved = _unresolved_bindings_finding(
                spec, declared, result_column_sets
            )
            if unresolved is not None:
                findings.append(unresolved)

    if isinstance(spec, SingleNumberWidgetSpec) and spec.format is None:
        findings.append(
            BindingFinding(
                code="single_number_format_not_declared",
                message=(
                    "This KPI does not declare what its number is, so the only "
                    "thing left to format it by is the rendered string."
                ),
                expected="one of: number, currency, percent",
                actual="format not declared",
                repair_instruction=(
                    "Set 'format' to 'currency' for money, 'percent' for a 0–1 "
                    "rate, 'number' for a count."
                ),
            )
        )

    if isinstance(spec, TimeTrendWidgetSpec):
        series_list = spec.series if isinstance(spec.series, list) else [spec.series]
        if len(series_list) == 1 and spec.y_format is None:
            findings.append(
                BindingFinding(
                    code="time_trend_y_format_not_declared",
                    message=(
                        "This time trend does not declare what its y axis is, so "
                        "the only thing left to format it by is the rendered "
                        "number."
                    ),
                    expected="one of: number, currency, percent, compact",
                    actual="y_format not declared",
                    repair_instruction=(
                        "Set 'y_format' to 'currency' for money, 'percent' for "
                        "a 0–1 rate, 'number' for a count."
                    ),
                )
            )

    if isinstance(spec, RankedBreakdownWidgetSpec):
        is_single_series = all(item.series is None for item in spec.items)
        if is_single_series and spec.value_format is None:
            findings.append(
                BindingFinding(
                    code="ranked_breakdown_value_format_not_declared",
                    message=(
                        "This ranked breakdown does not declare what its bars "
                        "are, so the only thing left to format them by is the "
                        "rendered number."
                    ),
                    expected="one of: number, currency, percent, compact",
                    actual="value_format not declared",
                    repair_instruction=(
                        "Set 'value_format' to 'currency' for money, 'percent' "
                        "for a 0–1 rate, 'number' for a count."
                    ),
                )
            )

    return tuple(findings)


def _missing_bindings_finding(
    spec: BaseWidgetSpec, slots: dict[str, str | None]
) -> BindingFinding:
    return BindingFinding(
        code="widget_bindings_not_declared",
        message=(
            f"This {spec.widget} renders values without saying which result "
            "column each one came from, so nothing can rebuild it from fresh "
            "rows without guessing."
        ),
        expected=", ".join(sorted(slots)),
        actual="no result bindings declared",
        repair_instruction=(
            "Re-emit the spec with every binding set to the SQL alias the value "
            f"was read from: {', '.join(sorted(slots))}."
        ),
    )


def _unresolved_bindings_finding(
    spec: BaseWidgetSpec,
    declared: dict[str, str],
    result_column_sets: Sequence[Collection[str]],
) -> BindingFinding | None:
    wanted = set(declared.values())
    if not result_column_sets:
        return BindingFinding(
            code="widget_bindings_unresolved",
            message=(
                f"This {spec.widget} declares result bindings, but no SQL query "
                "in this turn returned a result for them to name."
            ),
            expected=", ".join(
                f"{name}={key!r}" for name, key in sorted(declared.items())
            ),
            actual="no successful SQL result in this turn",
            repair_instruction=(
                "Run the query that produces these values, then bind each slot "
                "to a column of that result."
            ),
        )

    # Report against the closest result rather than the first, so a model that
    # bound one key wrong is told about the query it actually meant.
    best = min(result_column_sets, key=lambda columns: len(wanted - set(columns)))
    available = set(best)
    if not wanted - available:
        return None

    unresolved = sorted(
        f"{name}={key!r}" for name, key in declared.items() if key not in available
    )
    folded = {column.casefold(): column for column in available}
    suggestions = sorted(
        f"{key!r} -> {folded[key.casefold()]!r}"
        for key in wanted - available
        if key.casefold() in folded
    )
    instruction = (
        "Bind every slot to a column name exactly as the result returns it, "
        "from a single query's result."
    )
    if suggestions:
        instruction += f" Case does not match on: {'; '.join(suggestions)}."
    return BindingFinding(
        code="widget_bindings_unresolved",
        message=(
            f"These {spec.widget} bindings name columns the result does not "
            f"have: {', '.join(unresolved)}."
        ),
        expected=", ".join(sorted(available)),
        actual=", ".join(unresolved),
        repair_instruction=instruction,
    )
