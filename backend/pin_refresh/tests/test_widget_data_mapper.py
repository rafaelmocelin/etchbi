"""What is left of the mapper once it stopped choosing columns.

This file used to be the chooser suite: "from the first column", "the sole
numeric column", "the label alias when the metric is not first", "reject an
ambiguous dimension". Every one of those was a rule for guessing which column
fed a value, and they are gone — `widgets/projection.project` reads the keys the
spec declares, and `widgets/tests/test_projection.py` covers that contract.

What remains here is the one thing this module genuinely owns: a pin may have
been frozen as two statements, and its baseline then lives in the second
result rather than beside its value.
"""

from __future__ import annotations

import pytest

from backend.pin_refresh.widget_data_mapper import remap_widget, remap_widget_bundle
from backend.shared.errors import PinDataShapeMismatchError


def _kpi(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Acquisition",
        "label": "FTDs",
        "value": "87",
        "value_key": "ftds",
        "format": "number",
    }
    spec.update(overrides)
    return spec


def test_a_single_statement_pin_is_projected_over_its_one_result() -> None:
    assert remap_widget(_kpi(), [{"ftds": 120}])["value"] == "120"


def test_a_bundle_of_one_statement_behaves_the_same_way() -> None:
    assert remap_widget_bundle(_kpi(), {"primary": [{"ftds": 120}]})["value"] == "120"


def test_the_baseline_is_read_from_the_comparison_statement() -> None:
    """The reason this seam exists at all.

    Both statements are the same query over different periods, so both call the
    column `ftds`. Flattening them into one row would let the primary overwrite
    the baseline and every delta would quietly read zero — the pill would say
    "0%" on a month that moved 20%.
    """
    spec = _kpi(
        comparison={
            "direction": "down",
            "delta": "7%",
            "label": "vs April",
            "baseline_key": "ftds",
        }
    )

    rebuilt = remap_widget_bundle(
        spec, {"primary": [{"ftds": 120}], "comparison": [{"ftds": 100}]}
    )

    assert rebuilt["value"] == "120"
    comparison = rebuilt["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["delta"] == "20%"
    assert comparison["direction"] == "up"
    # Presentation the agent authored is never rewritten by a refresh.
    assert comparison["label"] == "vs April"


def test_a_comparison_statement_that_returned_nothing_is_a_shape_failure() -> None:
    spec = _kpi(
        comparison={
            "direction": "down",
            "delta": "7%",
            "label": "vs April",
            "baseline_key": "ftds",
        }
    )

    with pytest.raises(PinDataShapeMismatchError):
        remap_widget_bundle(spec, {"primary": [{"ftds": 120}], "comparison": []})


def test_a_trend_ghost_series_comes_from_the_comparison_result() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Time series",
        "title": "Daily FTDs",
        "x_label": "Day",
        "y_label": "FTDs",
        "x_key": "day",
        "series": {
            "name": "This period",
            "value_key": "ftds",
            "points": [{"x": "2026-05-01", "y": 1}],
        },
        "comparison": {
            "name": "Previous period",
            "baseline_key": "ftds",
            "points": [{"x": "2026-04-01", "y": 1}],
        },
    }

    rebuilt = remap_widget_bundle(
        spec,
        {
            "primary": [{"day": "2026-05-01", "ftds": 12}],
            "comparison": [{"day": "2026-04-01", "ftds": 9}],
        },
    )

    series = rebuilt["series"]
    assert isinstance(series, dict)
    assert series["points"] == [{"x": "2026-05-01", "y": 12}]
    comparison = rebuilt["comparison"]
    assert isinstance(comparison, dict)
    # The baseline keeps its own period's x values rather than being stretched
    # over the primary's axis.
    assert comparison["points"] == [{"x": "2026-04-01", "y": 9}]
