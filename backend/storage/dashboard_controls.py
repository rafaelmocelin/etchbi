"""Dashboard ``controls`` blob — the declared control-bar configuration.

One version-stamped JSONB blob on the dashboard row. A report's controls are its
**Period** (the default period the model asked for, filled into every view's
period slots) and its **filters** (the columns the Control bar can narrow by, with
an optional cascading ``depends_on``). Parameters, By and compare are gone
(ADR 0024). Per the versioning-everywhere rule the blob carries ``"version": 1``;
unknown keys are tolerated and dropped on read, so a blob saved before this
shape (``date_preset``, ``parameters``, ``by``, ``compare``) still loads.

v1 shape::

    {
      "version": 1,
      "period": {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
      "filters": [
        {"column": "site_tag", "kind": "multi_select", "depends_on": null},
        {"column": "site_name", "kind": "multi_select", "depends_on": "site_tag"}
      ]
    }
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from backend.query.period_slots import FixedPeriod, PresetPeriod
from backend.shared.date_presets import DatePreset

__all__ = [
    "ControlFilterDeclaration",
    "ControlSelection",
    "ControlSelectionDateRange",
    "DashboardControlSelections",
    "DashboardControls",
]


class ControlFilterDeclaration(BaseModel):
    """One declared filter on the control bar.

    ``depends_on`` names the cascading parent column: when the parent has a
    selection, this filter's live value list is narrowed to values that exist
    under it.
    """

    column: str = Field(min_length=1)
    kind: Literal["multi_select", "required_single"] = "multi_select"
    depends_on: str | None = None


class ControlSelection(BaseModel):
    column: str = Field(min_length=1)
    values: list[str | None] = Field(min_length=1)
    kind: Literal["multi_select", "required_single"] = "multi_select"

    @model_validator(mode="after")
    def _validate_required_single(self) -> ControlSelection:
        if self.kind == "required_single" and len(self.values) != 1:
            raise ValueError(
                "Required-single selections must contain exactly one value."
            )
        return self


class ControlSelectionDateRange(BaseModel):
    preset: DatePreset | Literal["custom"]
    start: str | None = Field(default=None, min_length=1)
    end: str | None = Field(default=None, min_length=1)
    label: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_custom_bounds(self) -> ControlSelectionDateRange:
        if self.preset == "custom" and (not self.start or not self.end):
            raise ValueError("Custom date-range selections require start and end.")
        return self


class DashboardControlSelections(BaseModel):
    """Saved viewer selections attached to a share link.

    Selections are intentionally separate from ``DashboardControls``: controls
    declare what the bar can show, while this snapshot captures one viewer state
    that can be restored from a share token.
    """

    version: Literal[1] = 1
    filters: list[ControlSelection] = Field(default_factory=list)
    date_range: ControlSelectionDateRange | None = None

    @model_validator(mode="after")
    def _reject_duplicates(self) -> DashboardControlSelections:
        filter_columns = [item.column for item in self.filters]
        duplicate_columns = {
            column for column in filter_columns if filter_columns.count(column) > 1
        }
        if duplicate_columns:
            raise ValueError(
                "Duplicate filter selections: " + ", ".join(sorted(duplicate_columns))
            )
        return self


class DashboardControls(BaseModel):
    version: Literal[1] = 1
    # The report's Period control (ADR 0024): the default period the model
    # asked for, filled into every view's period slots.
    period: (
        Annotated[FixedPeriod | PresetPeriod, Field(discriminator="kind")] | None
    ) = None
    filters: list[ControlFilterDeclaration] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_unset_period(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        """A report without a Period control serialises exactly as it always did."""
        data: dict[str, object] = handler(self)
        if data.get("period") is None:
            data.pop("period", None)
        return data

    @model_validator(mode="after")
    def _validate_dependencies(self) -> DashboardControls:
        declared = [item.column for item in self.filters]
        duplicates = {column for column in declared if declared.count(column) > 1}
        if duplicates:
            raise ValueError(
                "Duplicate filter declarations: " + ", ".join(sorted(duplicates))
            )

        declared_set = set(declared)
        for item in self.filters:
            if item.depends_on is None:
                continue
            if item.depends_on == item.column:
                raise ValueError(f"Filter {item.column!r} cannot depend on itself.")
            if item.depends_on not in declared_set:
                raise ValueError(
                    f"Filter {item.column!r} depends on undeclared column "
                    f"{item.depends_on!r}."
                )

        self._reject_cycles()
        return self

    def _reject_cycles(self) -> None:
        parents = {
            item.column: item.depends_on
            for item in self.filters
            if item.depends_on is not None
        }
        for start in parents:
            seen = {start}
            current = parents.get(start)
            while current is not None:
                if current in seen:
                    raise ValueError(
                        f"Filter dependencies form a cycle through {start!r}."
                    )
                seen.add(current)
                current = parents.get(current)

    def dependency_parent(self, column: str) -> str | None:
        for item in self.filters:
            if item.column == column:
                return item.depends_on
        return None
