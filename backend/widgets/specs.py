from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

NumericValue = StrictInt | StrictFloat
TabularCellValue = StrictStr | NumericValue | None
ConditionalFormattingOperator = Literal["lt", "lte", "gt", "gte", "eq"]
ConditionalFormattingTone = Literal["ochre", "crimson", "sage"]
PivotTableRowRole = Literal["detail", "subtotal", "total"]

# The name of a column in the SQL result the widget was built from. `tabular` and
# `pivot_table` have always carried these (`columns[].key`, `group_key`); the KPI,
# trend and breakdown widgets record rendered values with no column address, which
# is why every stage that rebuilds them from fresh rows has to guess which column
# a number came from. A key is a column address, so an empty one is never valid.
ResultColumnKey = Annotated[str, Field(min_length=1)]

# What the number *is*, declared by the agent rather than sniffed back out of the
# rendered string. "compact" is deliberately absent: a KPI reading "$30.56K"
# instead of "$30,560" is the defect this field exists to prevent, so the catalog
# does not let a spec ask for it.
SingleNumberFormat = Literal["number", "currency", "percent", "points"]

# Axis, bar, and table-cell number format. Mirrors frontend NumberFormatSchema.
# `compact` is allowed here and forbidden on a KPI: a headline reading "$30.56K"
# is the defect that field exists to prevent, while a chart axis may compact.
ChartNumberFormat = Literal["number", "currency", "percent", "compact", "points"]


def require_complete_bindings(widget: str, bindings: Mapping[str, str | None]) -> None:
    """A spec's result bindings are all present or all absent, never partial.

    Absent is how every pin written before bindings existed stays valid. Partial is
    worse than absent: it reads as addressed and then leaves the rebuild path to
    guess the rest, which is the behaviour the keys exist to remove.
    """
    if all(value is None for value in bindings.values()):
        return
    missing = sorted(name for name, value in bindings.items() if value is None)
    if missing:
        raise ValueError(
            f"{widget} result bindings must be complete or absent; "
            f"missing: {', '.join(missing)}."
        )


class StrictWidgetModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BaseWidgetSpec(StrictWidgetModel):
    widget: str
    version: int
    # The model's own short sentence under the visual: what the numbers are when
    # the title cannot say it. Its text, drawn as written on every surface;
    # EtchBI never checks or rewrites it (unlike `caption`, which is what EtchBI
    # could not draw).
    note: str | None = None

    @field_validator("version", mode="before")
    @classmethod
    def _validate_version_is_int(cls, version: object) -> object:
        if type(version) is not int:
            raise ValueError("Widget spec version must be an integer.")
        return version

    def binding_slots(self) -> dict[str, str | None]:
        """This spec's result-binding slots, by dotted name, declared or not.

        One owner for "which columns does this widget address", so the catalog's
        completeness rule and the authoring check in `widgets/bindings.py` can
        never disagree about the slot names they report. A widget with no slots
        binds nothing: `prose` and `section_heading` hold no result values, and
        `tabular`/`pivot_table` address their columns through `columns[].key`.
        """
        return {}

    @model_validator(mode="after")
    def _validate_bindings_are_complete(self) -> BaseWidgetSpec:
        require_complete_bindings(self.widget, self.binding_slots())
        return self


class ProseWidgetSpec(BaseWidgetSpec):
    widget: Literal["prose"]
    version: Literal[1]
    markdown: str


class SectionHeadingWidgetSpec(BaseWidgetSpec):
    widget: Literal["section_heading"]
    version: Literal[1]
    text: str = Field(min_length=1)
    eyebrow: str | None = None


class SingleNumberComparisonSpec(StrictWidgetModel):
    direction: Literal["up", "down"]
    delta: str
    label: str
    baseline_key: ResultColumnKey | None = None
    baseline_row_value: str | None = None
    """Which row the baseline sits in, when both periods came back in one result.

    Paired with the KPI's own `row_key`: "the row whose `month` is `Apr 2026`".
    """
    baseline: NumericValue | None = None
    """The compared value itself, a number, written by `project()` from the
    baseline row it already reads to compute `delta`. The card shows it as
    "vs July $3.83M"; a spec without it (older specs) draws the pill alone."""


class SingleNumberCardComparisonSpec(StrictWidgetModel):
    """A strip card's comparison: its baseline sits beside it in the same row."""

    direction: Literal["up", "down"]
    delta: str
    label: str
    baseline_key: ResultColumnKey
    baseline: NumericValue | None = None


class SingleNumberCardSpec(StrictWidgetModel):
    """The second and later cards of a strip, each read from the one result row."""

    label: str
    value: str
    value_key: ResultColumnKey
    format: SingleNumberFormat | None = None
    comparison: SingleNumberCardComparisonSpec | None = None


#: A strip is the headline card plus at most this many more.
MAX_STRIP_CARDS = 7


class BoundWidgetSpec(BaseWidgetSpec):
    # A data-only snapshot declares the meaning of every result column.
    # Re-read its labels, types and units exactly, without guessing from values.
    source_values: bool | None = None


class SingleNumberWidgetSpec(BoundWidgetSpec):
    widget: Literal["single_number"]
    version: Literal[1]
    eyebrow: str
    label: str
    value: str
    value_key: ResultColumnKey | None = None
    row_key: ResultColumnKey | None = None
    row_value: str | None = None
    format: SingleNumberFormat | None = None
    comparison: SingleNumberComparisonSpec | None = None
    # A strip: the cards after this one, drawn in a row from the same result
    # row. Each carries its own binding keys and is projected like this card.
    cards: list[SingleNumberCardSpec] | None = Field(
        default=None, min_length=1, max_length=MAX_STRIP_CARDS
    )
    # What EtchBI could not draw of the request, stated where the reader sees it
    # (AV-4). Presentation text about the drawing, never about the data.
    caption: str | None = None

    def binding_slots(self) -> dict[str, str | None]:
        slots: dict[str, str | None] = {"value_key": self.value_key}
        if self.comparison is not None:
            slots["comparison.baseline_key"] = self.comparison.baseline_key
        for index, card in enumerate(self.cards or []):
            slots[f"cards[{index}].value_key"] = card.value_key
            if card.comparison is not None:
                slots[f"cards[{index}].comparison.baseline_key"] = (
                    card.comparison.baseline_key
                )
        return slots

    @model_validator(mode="after")
    def _validate_row_address(self) -> SingleNumberWidgetSpec:
        """A row address is optional, but half of one is not.

        A KPI over a single-row result needs no row address — there is only one
        row to read. Over a grouped result it does, and naming the column
        without the value (or the reverse) would leave exactly the guess the
        keys exist to remove.
        """
        if (self.row_key is None) != (self.row_value is None):
            raise ValueError(
                "single_number row addressing needs both row_key and row_value, "
                "or neither."
            )
        if self.comparison is None or self.comparison.baseline_row_value is None:
            return self
        if self.row_key is None:
            raise ValueError(
                "single_number comparison.baseline_row_value names a row without "
                "a row_key saying which column identifies it."
            )
        if self.comparison.baseline_row_value == self.row_value:
            raise ValueError(
                "single_number comparison reads the same row as its value, so "
                "the delta would always be zero."
            )
        return self


class TimeTrendPointSpec(StrictWidgetModel):
    x: str
    # Gaps in a file series and periods outside one series' range retain x.
    y: NumericValue | None
    y_low: NumericValue | None = None
    y_high: NumericValue | None = None


class TimeTrendSeriesSpec(StrictWidgetModel):
    name: str
    points: list[TimeTrendPointSpec] = Field(min_length=1)
    value_key: ResultColumnKey | None = None


class TimeTrendComparisonPointSpec(StrictWidgetModel):
    x: str
    y: NumericValue


class TimeTrendComparisonSpec(StrictWidgetModel):
    name: str
    points: list[TimeTrendComparisonPointSpec] = Field(min_length=1)
    baseline_key: ResultColumnKey | None = None


# How several series share one y axis.
#
# `absolute` is the axis as drawn: one scale, real values, the only honest way to
# read two measures against each other when they are within reach of each other.
# When they are not — daily clicks in the thousands beside FTDs in single digits
# — the small series flatlines along the axis and the trend the reader asked for
# is invisible. `indexed_to_peak` plots each series against its own maximum, so
# every line keeps its shape and its direction and the levels are no longer
# comparable between series. That trade is only worth making once the levels are
# already unreadable, and it must be stated on the tile: a chart that silently
# rescaled its series would be a chart that lies about magnitude.
#
# The declaration lives in the spec while the values stay real (ADR 0009: the
# spec is a projection over the result). Nothing here rewrites a `y` — the
# renderer scales the geometry and keeps the true value in the tooltip — so a
# refresh, a compare and a remap all still read the numbers the query returned.
TimeTrendSeriesScaling = Literal["absolute", "indexed_to_peak"]


class TimeTrendPivotSpec(StrictWidgetModel):
    """Long-format rows drawn as one line per group value.

    The rows hold one row per (x, group). Each distinct value of `group_key` is
    a series whose y is read from `value_key`; the series are re-derived from
    the rows on every projection, because the groups change with the period
    and the filters.
    """

    group_key: ResultColumnKey
    value_key: ResultColumnKey


class TimeTrendWidgetSpec(BoundWidgetSpec):
    widget: Literal["time_trend"]
    version: Literal[1]
    eyebrow: str
    title: str
    x_label: str
    y_label: str
    x_key: ResultColumnKey | None = None
    subtitle: str | None = None
    y_format: ChartNumberFormat | None = None
    series: (
        TimeTrendSeriesSpec
        | Annotated[list[TimeTrendSeriesSpec], Field(min_length=1, max_length=5)]
    )
    series_scaling: TimeTrendSeriesScaling = "absolute"
    comparison: TimeTrendComparisonSpec | None = None
    pivot: TimeTrendPivotSpec | None = None
    caption: str | None = None

    @model_validator(mode="after")
    def _validate_series_contract(self) -> TimeTrendWidgetSpec:
        if self.pivot is not None and self.comparison is not None:
            raise ValueError("A pivoted time trend draws no comparison.")
        series_list = self.series if isinstance(self.series, list) else [self.series]
        names = [series.name for series in series_list]
        if len(set(names)) != len(names):
            raise ValueError("Time-trend series names must be unique.")

        value_keys = [
            series.value_key for series in series_list if series.value_key is not None
        ]
        if len(set(value_keys)) != len(value_keys):
            raise ValueError("Time-trend series must bind distinct result columns.")

        if len(series_list) == 1:
            if self.series_scaling != "absolute":
                raise ValueError(
                    "Time-trend series_scaling applies to several series sharing "
                    "an axis; one series is already at its own scale."
                )
            if not self.source_values and any(
                point.y is None for point in series_list[0].points
            ):
                raise ValueError("A single-series time trend needs a y at every x.")
            return self

        first_x_values = [point.x for point in series_list[0].points]
        for series in series_list[1:]:
            if [point.x for point in series.points] != first_x_values:
                raise ValueError("Multi-series time trends must share x values.")

        if self.comparison is not None:
            raise ValueError("Time-trend comparison requires a single series.")
        if any(
            point.y_low is not None or point.y_high is not None
            for series in series_list
            for point in series.points
        ):
            raise ValueError("Time-trend confidence bands require a single series.")

        return self

    def binding_slots(self) -> dict[str, str | None]:
        if self.pivot is not None:
            # A pivoted trend's series are named by group values, which are not
            # result columns; the columns it reads are the pivot's own.
            return {
                "x_key": self.x_key,
                "pivot.group_key": self.pivot.group_key,
                "pivot.value_key": self.pivot.value_key,
            }
        is_list = isinstance(self.series, list)
        series_list = self.series if isinstance(self.series, list) else [self.series]
        slots: dict[str, str | None] = {"x_key": self.x_key}
        for index, series in enumerate(series_list):
            name = f"series[{index}].value_key" if is_list else "series.value_key"
            slots[name] = series.value_key
        if self.comparison is not None:
            slots["comparison.baseline_key"] = self.comparison.baseline_key
        return slots


class RankedBreakdownItemDeltaSpec(StrictWidgetModel):
    direction: Literal["up", "down"]
    text: str


class RankedBreakdownSeriesValueSpec(StrictWidgetModel):
    name: str
    value: NumericValue
    value_key: ResultColumnKey | None = None


class RankedBreakdownItemSpec(StrictWidgetModel):
    label: str
    value: NumericValue | None = None
    series: list[RankedBreakdownSeriesValueSpec] | None = None
    delta: RankedBreakdownItemDeltaSpec | None = None
    # The same measure over the comparison period, read from the widget's
    # `comparison.baseline_key`. Absent when the row had no baseline.
    baseline: NumericValue | None = None
    # What is shown after the bar's value (its change, its count), read from the
    # widget's `detail_key`. Absent when the row had none.
    detail: NumericValue | None = None
    # A named detail can carry a complete label such as "81 orders · 3 returns".
    detail_text: StrictStr | None = None

    @model_validator(mode="after")
    def _validate_value_or_series(self) -> RankedBreakdownItemSpec:
        has_series = self.series is not None
        # An explicit null is a gap. An omitted value still needs a series.
        has_value = self.value is not None or (
            not has_series and "value" in self.model_fields_set
        )
        if has_value and has_series:
            raise ValueError("Use either 'value' or 'series' per item, not both.")
        if not has_value and not has_series:
            raise ValueError("Each item requires 'value' or 'series'.")
        if has_series and self.delta is not None:
            raise ValueError("Delta is not supported for multi-series items.")
        if has_series and self.baseline is not None:
            raise ValueError("Baseline is not supported for multi-series items.")
        if self.detail_text is not None and self.detail is not None:
            raise ValueError("A bar has one detail value.")
        if has_series and (self.detail is not None or self.detail_text is not None):
            raise ValueError("Detail is not supported for multi-series items.")
        return self


class RankedBreakdownComparisonSpec(StrictWidgetModel):
    """The reference each bar is compared with: the previous period, say.

    The values live on the items (`baseline`); this names them and binds the
    result column they are read from, so a refresh keeps them.
    """

    name: str
    baseline_key: ResultColumnKey | None = None


class RankedBreakdownWidgetSpec(BoundWidgetSpec):
    widget: Literal["ranked_breakdown"]
    version: Literal[1]
    eyebrow: str
    title: str
    x_label: str
    label_key: ResultColumnKey | None = None
    value_key: ResultColumnKey | None = None
    subtitle: str | None = None
    total: str | None = None
    value_format: ChartNumberFormat | None = None
    comparison: RankedBreakdownComparisonSpec | None = None
    # The result column shown after each bar's value, and how it is written.
    detail_key: ResultColumnKey | None = None
    detail_format: ChartNumberFormat | None = None
    # True when the detail is a change: positives read with a "+" too. Absent,
    # the renderer signs only a detail column that holds a negative.
    detail_signed: bool | None = None
    caption: str | None = None
    items: list[RankedBreakdownItemSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_multi_series_consistency(self) -> RankedBreakdownWidgetSpec:
        multi_items = [item for item in self.items if item.series is not None]
        single_items = [item for item in self.items if item.series is None]

        if not self.source_values and any(item.value is None for item in single_items):
            raise ValueError("Each item requires 'value' or 'series'.")
        if multi_items and single_items:
            raise ValueError("Cannot mix single-value and multi-series items.")

        if not multi_items:
            return self

        if self.comparison is not None:
            raise ValueError("Ranked-breakdown comparison requires single-value items.")
        if (
            self.detail_key is not None
            or self.detail_format is not None
            or self.detail_signed is not None
        ):
            raise ValueError("Ranked-breakdown detail requires single-value items.")
        if self.total is not None:
            raise ValueError("Multi-series mode does not support 'total'.")
        if self.value_key is not None:
            raise ValueError(
                "Multi-series mode binds each series' own value_key, not the "
                "widget-level value_key."
            )

        first_series = multi_items[0].series
        assert first_series is not None  # narrowed by multi_items filter
        first_names = [s.name for s in first_series]
        if len(first_names) < 2 or len(first_names) > 5:
            raise ValueError("Multi-series items must have 2-5 series values.")

        first_name_set = set(first_names)
        if len(first_name_set) != len(first_names):
            raise ValueError("Series names within an item must be unique.")

        first_keys = [s.value_key for s in first_series]
        for item in multi_items[1:]:
            assert item.series is not None  # narrowed by multi_items filter
            names = [s.name for s in item.series]
            if names != first_names:
                raise ValueError(
                    "All items must share the same series names in the same order."
                )
            if [s.value_key for s in item.series] != first_keys:
                raise ValueError(
                    "All items must bind the same result column per series; a "
                    "series cannot read one column on one row and another on the "
                    "next."
                )

        return self

    def binding_slots(self) -> dict[str, str | None]:
        slots: dict[str, str | None] = {"label_key": self.label_key}
        first_series = next(
            (item.series for item in self.items if item.series is not None), None
        )
        if first_series is None:
            slots["value_key"] = self.value_key
        else:
            for index, series in enumerate(first_series):
                slots[f"series[{index}].value_key"] = series.value_key
        if self.comparison is not None:
            slots["comparison.baseline_key"] = self.comparison.baseline_key
        if self.detail_key is not None or any(
            item.detail is not None or item.detail_text is not None
            for item in self.items
        ):
            # A detail with no column to read it from is a partial binding.
            slots["detail_key"] = self.detail_key
        return slots


TabularColumnFormat = Literal["number", "currency", "percent", "compact"]


class TabularColumnSpec(StrictWidgetModel):
    key: str
    label: str
    type: Literal["string", "number"]
    # Presentation format for a numeric column so a rate renders as "0.6%" and a
    # ratio/count as bounded human decimals — never a raw long float. Optional and
    # defaulting to None keeps existing pins (which carry only `type`) valid; the
    # frontend renderer falls back to the coarse `type` when it is absent. Mirrors
    # the frontend `NumberFormat` enum for Pydantic↔Zod parity.
    format: TabularColumnFormat | None = None


class ConditionalFormattingRuleSpec(StrictWidgetModel):
    column_key: str
    operator: ConditionalFormattingOperator
    value: NumericValue
    tone: ConditionalFormattingTone
    scope: Literal["cell", "row"] | None = None
    row_role: PivotTableRowRole | None = None


class TabularWidgetSpec(BoundWidgetSpec):
    widget: Literal["tabular"]
    version: Literal[1]
    eyebrow: str
    title: str
    subtitle: str | None = None
    caption: str | None = None
    columns: list[TabularColumnSpec] = Field(min_length=1)
    rows: list[dict[str, TabularCellValue]] = Field(min_length=1)
    conditional_formatting: list[ConditionalFormattingRuleSpec] | None = Field(
        default=None,
        min_length=1,
        max_length=8,
    )

    @model_validator(mode="after")
    def _validate_conditional_formatting(self) -> TabularWidgetSpec:
        if self.conditional_formatting is None:
            return self

        columns_by_key = {column.key: column for column in self.columns}
        for rule in self.conditional_formatting:
            column = columns_by_key.get(rule.column_key)
            if column is None:
                raise ValueError(
                    "Conditional-formatting rules must reference an existing column."
                )
            if column.type != "number":
                raise ValueError(
                    "Conditional-formatting rules require numeric columns."
                )
            if rule.row_role is not None:
                raise ValueError(
                    "Tabular conditional-formatting rules must not set row_role."
                )
        return self


PivotTableColumnFormat = Literal[
    "string", "integer", "number", "percent", "ratio", "currency"
]


class PivotTableColumnSpec(StrictWidgetModel):
    key: str
    label: str
    format: PivotTableColumnFormat


class PivotTableRowSpec(StrictWidgetModel):
    row_role: PivotTableRowRole
    group: str | None = None
    cells: dict[str, TabularCellValue]

    @model_validator(mode="after")
    def _validate_group_matches_row_role(self) -> PivotTableRowSpec:
        if self.row_role == "total" and self.group is not None:
            raise ValueError("Grand-total rows must not carry a group value.")
        if self.row_role != "total" and self.group is None:
            raise ValueError("Detail and subtotal rows require a group value.")
        return self


class PivotTableWidgetSpec(BaseWidgetSpec):
    """Grouped table whose subtotal/total rows are computed in SQL (ADR 0003).

    Every row is a real SQL result row tagged with a ``row_role``; the renderer
    never aggregates. ``group_key`` names the SQL result column that carries the
    grouping dimension value for each row.
    """

    widget: Literal["pivot_table"]
    version: Literal[1]
    eyebrow: str
    title: str
    subtitle: str | None = None
    group_label: str
    group_key: str
    columns: list[PivotTableColumnSpec] = Field(min_length=1)
    rows: list[PivotTableRowSpec] = Field(min_length=1)
    conditional_formatting: list[ConditionalFormattingRuleSpec] | None = Field(
        default=None,
        min_length=1,
        max_length=8,
    )

    @model_validator(mode="after")
    def _validate_group_contract(self) -> PivotTableWidgetSpec:
        if self.group_key == "row_role":
            raise ValueError("group_key must not use the reserved row_role key.")
        if any(column.key == self.group_key for column in self.columns):
            raise ValueError(
                "group_key must reference the grouping dimension, not a column key."
            )
        expected_keys = {column.key for column in self.columns}
        for index, row in enumerate(self.rows):
            actual_keys = set(row.cells)
            if actual_keys == expected_keys:
                continue
            details: list[str] = []
            missing = sorted(expected_keys - actual_keys)
            extra = sorted(actual_keys - expected_keys)
            if missing:
                details.append(f"missing: {', '.join(missing)}")
            if extra:
                details.append(f"unexpected: {', '.join(extra)}")
            raise ValueError(
                "Pivot-table row "
                f"{index} cells must match the declared columns exactly "
                f"({'; '.join(details)})."
            )
        columns_by_key = {column.key: column for column in self.columns}
        for rule in self.conditional_formatting or ():
            column = columns_by_key.get(rule.column_key)
            if column is None:
                raise ValueError(
                    "Conditional-formatting rules must reference an existing column."
                )
            if column.format == "string":
                raise ValueError(
                    "Conditional-formatting rules require numeric columns."
                )
        return self


WIDGETS_WITH_SUBTITLE = frozenset(
    {"time_trend", "ranked_breakdown", "tabular", "pivot_table"}
)


def widget_family(spec: dict[str, object] | str) -> str:
    raw = spec.get("widget", "") if isinstance(spec, dict) else spec
    return str(raw).split("@", maxsplit=1)[0]


def widget_allows_subtitle(spec: dict[str, object] | str) -> bool:
    return widget_family(spec) in WIDGETS_WITH_SUBTITLE


def strip_forbidden_widget_fields(spec: dict[str, object]) -> dict[str, object]:
    """Drop fields the catalog forbids so a tile can still paint.

    DatePreset used to be written onto every spec as subtitle. KPI
    (single_number) is extra=forbid and has no subtitle; leaving it
    there is Invalid widget specification. Painting the number wins.
    """
    cleaned = dict(spec)
    if not widget_allows_subtitle(cleaned):
        cleaned.pop("subtitle", None)
        cleaned.pop("title", None)
    return cleaned
