"""Keep evidence selects a validated SQL run and checks visible claims."""

from __future__ import annotations


def test_widget_run_selection_accepts_unvalidated_kpi_run() -> None:
    """C2 rewind stamps validation on the turn, not the corrected SQL run.

    Keep eligibility already accepted the turn. The pin selector used to
    skip the later run for missing per-run validation, then pair the painted
    $2.96M with the earlier 4.42M query and refuse on fidelity.
    """
    import backend.api.routes.dashboards as dashboard_route
    from backend.pin_refresh.shape_validator import PinShapeValidationError

    painted_rows = [{"last_30d_revenue": "2960471.80"}]
    earlier_rows = [{"last_30d_revenue": "4420946.31"}]
    widget_spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Revenue",
        "value": "$2,960,472",
        "value_key": "last_30d_revenue",
        "format": "currency",
        "label": "Total revenue",
    }
    later_sql = (
        "SELECT SUM(cpa) AS last_30d_revenue FROM t "
        "WHERE date >= current_date - interval '30 day'"
    )
    later_run: dict[str, object] = {
        "sql": later_sql,
        "result_sample": painted_rows,
        "designated": True,
    }
    earlier_run: dict[str, object] = {
        "sql": (
            "SELECT SUM(cpa) AS last_30d_revenue FROM t WHERE date >= DATE '2026-08-06'"
        ),
        "result_sample": earlier_rows,
        "designated": True,
    }

    result = dashboard_route._select_validated_sql_run_for_widget(
        widget_spec,
        [earlier_run, later_run],
    )
    assert not isinstance(result, PinShapeValidationError)
    assert result.sql_run["sql"] == later_sql


def test_widget_run_selection_rejects_a_saved_claim_changed_by_evidence() -> None:
    import backend.api.routes.dashboards as dashboard_route
    from backend.pin_refresh.shape_validator import PinShapeValidationError

    rows = [{"value": 94}]
    result = dashboard_route._select_validated_sql_run_for_widget(
        {
            "widget": "single_number",
            "version": 1,
            "value": "87",
            "value_key": "value",
            "label": "Answer",
        },
        [
            {
                "sql": "SELECT 94 AS value",
                "result_sample": rows,
                "designated": True,
            }
        ],
    )

    assert isinstance(result, PinShapeValidationError)
    assert result.code in {"spec_fidelity_mismatch", "shape_mismatch"}


def test_widget_run_selection_keep_path_still_rejects_a_thousandx_delta() -> None:
    """Keep (the default `enforce_claim_fidelity=True`) still refuses the
    exact historical bug the guard was built for: an authored comparison
    delta that disagrees with its own evidence by 1000x.
    """
    import backend.api.routes.dashboards as dashboard_route
    from backend.pin_refresh.shape_validator import PinShapeValidationError

    rows = [{"current_revenue": "4420946.31", "prior_revenue": "3932717.95"}]
    widget_spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Revenue",
        "value": "4,420,946",
        "value_key": "current_revenue",
        "format": "currency",
        "label": "Revenue",
        "comparison": {
            "direction": "up",
            "delta": "+$0.49K (+12.4%)",
            "label": "vs prior 30 days",
            "baseline_key": "prior_revenue",
        },
    }

    result = dashboard_route._select_validated_sql_run_for_widget(
        widget_spec,
        [
            {
                "sql": "SELECT current_revenue, prior_revenue FROM t",
                "result_sample": rows,
                "designated": True,
            }
        ],
    )

    assert isinstance(result, PinShapeValidationError)
    assert result.code == "spec_fidelity_mismatch"


def test_widget_run_selection_keep_path_freezes_a_visible_percent_kpi() -> None:
    """Keep POST must accept the live 0.36% conversion KPI with a pts pill."""
    import backend.api.routes.dashboards as dashboard_route
    from backend.pin_refresh.shape_validator import PinShapeValidationError

    rows = [{"rate": 0.0036, "prior_rate": 0.0026}]
    widget_spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "value": "0.36%",
        "value_key": "rate",
        "format": "percent",
        "label": "Click-to-FTD conversion rate",
        "comparison": {
            "direction": "up",
            "delta": "+0.10 pts (+35.7%)",
            "label": "vs prior 7 days",
            "baseline_key": "prior_rate",
        },
    }

    result = dashboard_route._select_validated_sql_run_for_widget(
        widget_spec,
        [
            {
                "sql": "SELECT rate, prior_rate FROM t",
                "result_sample": rows,
                "designated": True,
            }
        ],
    )

    assert not isinstance(result, PinShapeValidationError)
    assert result.widget_spec["value"] == "0.36%"
    comparison = result.widget_spec.get("comparison")
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"
    assert comparison["delta"] == "+0.10 pts (+35.7%)"


def test_widget_run_selection_keep_path_freezes_a_two_row_conversion_kpi() -> None:
    """Live Keep 422: LIMIT 2 of conversion_rate without row_key."""
    import backend.api.routes.dashboards as dashboard_route
    from backend.pin_refresh.shape_validator import PinShapeValidationError

    rows = [
        {"week_start": "2026-06-04", "conversion_rate": 0.0036},
        {"week_start": "2026-05-28", "conversion_rate": 0.0026},
    ]
    widget_spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "value": "0.36%",
        "value_key": "conversion_rate",
        "format": "percent",
        "label": "Click-to-FTD conversion rate",
        "comparison": {
            "direction": "up",
            "delta": "+0.10 pts (+35.7%)",
            "label": "vs prior 7 days",
            "baseline_key": "conversion_rate",
        },
    }

    result = dashboard_route._select_validated_sql_run_for_widget(
        widget_spec,
        [
            {
                "sql": (
                    "SELECT week_start, conversion_rate FROM t ORDER BY 1 DESC LIMIT 2"
                ),
                "result_sample": rows,
                "designated": True,
            }
        ],
    )

    assert not isinstance(result, PinShapeValidationError)
    assert result.widget_spec["value"] == "0.36%"
    comparison = result.widget_spec.get("comparison")
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"
