from __future__ import annotations

from collections.abc import Mapping

from pydantic import ValidationError

from backend.shared.errors import WidgetSpecError
from backend.widgets.specs import (
    BaseWidgetSpec,
    PivotTableWidgetSpec,
    ProseWidgetSpec,
    RankedBreakdownWidgetSpec,
    SectionHeadingWidgetSpec,
    SingleNumberWidgetSpec,
    TabularWidgetSpec,
    TimeTrendWidgetSpec,
)

# v2 adds result bindings: the KPI, trend and breakdown specs can now name the
# result column each rendered value came from, which `tabular` and `pivot_table`
# always could. Reading the bindings is what makes a rebuilt widget verifiable
# against the displayed one, so a v1 pin is genuinely less capable than a v2 pin
# and the version says so. Adding pivot_table@1 earlier did not earn a bump
# because it changed nothing about an existing pin.
#
# This does not mark any pin stale: `list_stale_pins` compares `skill_version`
# only. Upgrading a v1 pin in place is the existing opt-in "Regenerate with
# latest" action, which preserves story-84 pin immortality.
#
# One owner. Every write site reads this constant — including the pin-create
# route, which used to accept the version from the request body even though the
# server, not the client, is what holds the widget registry.
CATALOG_VERSION = "v2"

WidgetKey = tuple[str, int]
WidgetSpecClass = type[BaseWidgetSpec]
_COMPATIBLE_SPEC_MAP: Mapping[WidgetKey, tuple[WidgetKey, ...]] = {
    ("pivot_table", 1): (("tabular", 1),),
    ("ranked_breakdown", 1): (("tabular", 1),),
    ("tabular", 1): (("ranked_breakdown", 1), ("time_trend", 1), ("pivot_table", 1)),
    ("time_trend", 1): (("tabular", 1),),
}


class WidgetRegistry:
    def __init__(
        self,
        specs: Mapping[WidgetKey, WidgetSpecClass] | None = None,
    ) -> None:
        default_specs: Mapping[WidgetKey, WidgetSpecClass] = {
            ("prose", 1): ProseWidgetSpec,
            ("single_number", 1): SingleNumberWidgetSpec,
            ("time_trend", 1): TimeTrendWidgetSpec,
            ("ranked_breakdown", 1): RankedBreakdownWidgetSpec,
            ("tabular", 1): TabularWidgetSpec,
            ("pivot_table", 1): PivotTableWidgetSpec,
            ("section_heading", 1): SectionHeadingWidgetSpec,
        }
        self._specs: dict[WidgetKey, WidgetSpecClass] = dict(specs or default_specs)

    def lookup(self, name: str, version: int) -> WidgetSpecClass:
        spec_class = self._specs.get((name, version))
        if spec_class is None:
            msg = f"Unsupported widget spec: {name}@{version}"
            raise WidgetSpecError(msg)
        return spec_class

    def registered_widgets(self) -> list[WidgetKey]:
        return sorted(self._specs.keys())

    def compatible_specs(self, name: str, version: int) -> list[WidgetKey]:
        widget_key = (name, version)
        self.lookup(name, version)
        return list(_COMPATIBLE_SPEC_MAP.get(widget_key, ()))

    def parse(self, spec: object) -> BaseWidgetSpec:
        if not isinstance(spec, dict):
            raise WidgetSpecError("Widget spec payload must be an object.")

        widget = spec.get("widget")
        version = spec.get("version")
        if not isinstance(widget, str) or type(version) is not int:
            raise WidgetSpecError(
                "Widget spec must include string widget and int version."
            )

        spec_class = self.lookup(widget, version)
        try:
            return spec_class.model_validate(spec)
        except ValidationError as exc:
            raise WidgetSpecError(str(exc)) from exc
