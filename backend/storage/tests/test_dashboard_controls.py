from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.storage.dashboard_controls import (
    DashboardControls,
    DashboardControlSelections,
)


def test_dashboard_controls_accepts_valid_dependency_chain() -> None:
    controls = DashboardControls.model_validate(
        {
            "version": 1,
            "period": {"kind": "preset", "preset": "month_to_date"},
            "filters": [
                {"column": "site_tag", "kind": "multi_select"},
                {
                    "column": "site_name",
                    "kind": "required_single",
                    "depends_on": "site_tag",
                },
            ],
        }
    )

    assert controls.dependency_parent("site_tag") is None
    assert controls.dependency_parent("site_name") == "site_tag"
    assert controls.period is not None
    assert controls.period.kind == "preset"


def test_dashboard_controls_reads_a_blob_from_before_parameters_were_removed() -> None:
    """Old keys are ignored on read and dropped on the next write (ADR 0024)."""
    controls = DashboardControls.model_validate(
        {
            "version": 1,
            "date_preset": "month_to_date",
            "filters": [{"column": "site_tag"}],
            "parameters": [{"param_name": "position_metric", "label": "Position"}],
            "by": {"column": "site"},
            "compare": {"mode": "previous_period"},
        }
    )

    assert controls.model_dump(mode="json") == {
        "version": 1,
        "filters": [{"column": "site_tag", "kind": "multi_select", "depends_on": None}],
    }


def test_dashboard_controls_rejects_duplicate_filter_declarations() -> None:
    with pytest.raises(ValidationError, match="Duplicate filter declarations"):
        DashboardControls.model_validate(
            {
                "version": 1,
                "filters": [
                    {"column": "site_tag", "kind": "multi_select"},
                    {"column": "site_tag", "kind": "required_single"},
                ],
            }
        )


def test_dashboard_controls_rejects_unknown_or_cyclic_dependencies() -> None:
    with pytest.raises(ValidationError, match="undeclared column"):
        DashboardControls.model_validate(
            {
                "version": 1,
                "filters": [
                    {
                        "column": "site_name",
                        "kind": "required_single",
                        "depends_on": "site_tag",
                    }
                ],
            }
        )


def test_dashboard_control_selections_validate_saved_view_snapshot() -> None:
    saved_view = DashboardControlSelections.model_validate(
        {
            "version": 1,
            "filters": [
                {
                    "column": "site_tag",
                    "kind": "multi_select",
                    "values": ["OUSC", "EU"],
                },
                {
                    "column": "site_name",
                    "kind": "required_single",
                    "values": ["Casino"],
                },
            ],
            "date_range": {
                "preset": "month_to_date",
                "label": "Month to date",
            },
        }
    )

    assert saved_view.filters[0].values == ["OUSC", "EU"]
    assert saved_view.date_range is not None
    assert saved_view.date_range.preset == "month_to_date"
    # What the saved view carried before parameters, By and compare were removed
    # is dropped, not rejected.
    legacy = DashboardControlSelections.model_validate(
        {
            "version": 1,
            "parameters": [{"param_name": "position_metric", "option_label": "Avg"}],
            "compare_to": {"mode": "previous_period", "label": "Previous period"},
            "breakdowns": [{"tile_id": "pin-1", "column": "site"}],
        }
    )
    assert legacy.model_dump(mode="json", exclude_none=True) == {
        "version": 1,
        "filters": [],
    }


def test_dashboard_control_selections_reject_duplicate_or_invalid_entries() -> None:
    with pytest.raises(ValidationError, match="Duplicate filter selections"):
        DashboardControlSelections.model_validate(
            {
                "version": 1,
                "filters": [
                    {"column": "site_tag", "values": ["OUSC"]},
                    {"column": "site_tag", "values": ["EU"]},
                ],
            }
        )

    with pytest.raises(ValidationError, match="exactly one value"):
        DashboardControlSelections.model_validate(
            {
                "version": 1,
                "filters": [
                    {
                        "column": "site_name",
                        "kind": "required_single",
                        "values": ["Casino", "Sports"],
                    },
                ],
            }
        )

    with pytest.raises(ValidationError, match="Custom date-range selections"):
        DashboardControlSelections.model_validate(
            {
                "version": 1,
                "date_range": {"preset": "custom", "label": "Custom"},
            }
        )

    with pytest.raises(ValidationError, match="at least 1 item"):
        DashboardControlSelections.model_validate(
            {
                "version": 1,
                "filters": [
                    {
                        "column": "site_name",
                        "kind": "required_single",
                        "values": [],
                    },
                ],
            }
        )

    with pytest.raises(ValidationError, match="Input should be 1"):
        DashboardControlSelections.model_validate(
            {
                "version": 2,
                "filters": [],
            }
        )

    with pytest.raises(ValidationError, match="form a cycle"):
        DashboardControls.model_validate(
            {
                "version": 1,
                "filters": [
                    {
                        "column": "site_tag",
                        "kind": "multi_select",
                        "depends_on": "site_name",
                    },
                    {
                        "column": "site_name",
                        "kind": "required_single",
                        "depends_on": "site_tag",
                    },
                ],
            }
        )
