from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from backend.kept_answers.eligibility import evaluate_keep_eligibility


@dataclass
class _Turn:
    role: str = "assistant"
    state: str = "complete"
    widget_spec: dict[str, object] | None = None
    semantic_layer_version: str | None = "semantic-v1"
    sql_runs: list[dict[str, object]] = field(default_factory=list)


def _widget() -> dict[str, object]:
    return {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Orders",
        "value": "42",
        "value_key": "orders",
    }


def _sql_run(
    *, rows: list[dict[str, object]], sql: str = "SELECT COUNT(*) AS orders FROM orders"
) -> dict[str, object]:
    """The query the model designated, as the answer loop stores it."""
    return {
        "sql": sql,
        "purpose": "answer",
        "row_count": len(rows),
        "result_sample": rows,
        "designated": True,
    }


def _diagnostic_run(*, rows: list[dict[str, object]], sql: str) -> dict[str, object]:
    """A query the model ran along the way but did not stand behind."""
    return {
        "sql": sql,
        "purpose": "explore",
        "row_count": len(rows),
        "result_sample": rows,
    }


def test_complete_widget_is_eligible() -> None:
    turn = _Turn(
        widget_spec=_widget(),
        sql_runs=[_sql_run(rows=[{"orders": 42}])],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.widget_spec is not None


def test_user_turn_is_not_eligible() -> None:
    decision = evaluate_keep_eligibility(_Turn(role="user"))
    assert decision.eligible is False
    assert decision.reason is not None


def _designated_run(
    rows: list[dict[str, object]],
    sql: str = "SELECT COUNT(*) AS orders FROM orders",
    **extra: object,
) -> dict[str, object]:
    """A run as the chat answer loop stores it: no envelope, no validation."""
    return {
        "sql": sql,
        "purpose": "answer",
        "row_count": len(rows),
        "result_sample": rows,
        "designated": True,
        **extra,
    }


def test_a_new_shape_turn_is_eligible_without_contract_validation_or_envelope() -> None:
    turn = _Turn(
        widget_spec=_widget(),
        sql_runs=[_designated_run([{"orders": 42}])],
    )

    decision = evaluate_keep_eligibility(turn)

    assert decision.eligible is True
    assert decision.sql == "SELECT COUNT(*) AS orders FROM orders"
    assert decision.widget_spec is not None


def test_a_turn_with_no_designated_run_or_evidence_is_not_eligible() -> None:
    exploratory = {
        "sql": "SELECT COUNT(*) AS orders FROM orders",
        "purpose": "explore",
        "row_count": 1,
        "result_sample": [{"orders": 42}],
    }

    decision = evaluate_keep_eligibility(
        _Turn(widget_spec=_widget(), sql_runs=[exploratory])
    )

    assert decision.eligible is False
    assert decision.reason


def test_a_designated_run_with_zero_rows_gives_the_empty_result_message() -> None:
    turn = _Turn(widget_spec=None, sql_runs=[_designated_run([])])

    decision = evaluate_keep_eligibility(turn)

    assert decision.eligible is False
    assert decision.empty_result is True
    assert "no rows" in (decision.reason or "").lower()


def test_an_answer_with_no_chart_is_not_eligible() -> None:
    decision = evaluate_keep_eligibility(
        _Turn(widget_spec=None, sql_runs=[_designated_run([{"orders": 42}])])
    )

    assert decision.eligible is False
    assert "no chart or table" in (decision.reason or "")


def test_only_the_designated_run_is_frozen_never_a_diagnostic_that_remaps() -> None:
    """A later query with the same columns and a different number is not the answer."""
    turn = _Turn(
        widget_spec=_widget(),
        sql_runs=[
            _designated_run([{"orders": 42}]),
            {
                "sql": "SELECT 7 AS orders",
                "purpose": "explore",
                "row_count": 1,
                "result_sample": [{"orders": 7}],
            },
        ],
    )

    decision = evaluate_keep_eligibility(turn)

    assert decision.eligible is True
    assert decision.sql == "SELECT COUNT(*) AS orders FROM orders"


def test_an_incomplete_new_shape_turn_is_not_eligible() -> None:
    decision = evaluate_keep_eligibility(
        _Turn(
            state="incomplete",
            widget_spec=_widget(),
            sql_runs=[_designated_run([{"orders": 42}])],
        )
    )

    assert decision.eligible is False


def test_empty_result_is_not_eligible_as_a_chart() -> None:
    turn = _Turn(
        widget_spec=_widget(),
        sql_runs=[_sql_run(rows=[])],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is False
    assert decision.empty_result is True
    assert "no rows" in (decision.reason or "").lower()


def _conversion_kpi() -> dict[str, object]:
    return {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "label": "Click-to-FTD conversion rate",
        "value": "0.36%",
        "value_key": "rate",
        "format": "percent",
        "comparison": {
            "direction": "up",
            "delta": "+0.10 pts (+35.7%)",
            "label": "vs prior 7 days",
            "baseline_key": "prior_rate",
        },
    }


def test_visible_conversion_kpi_is_keep_eligible() -> None:
    """Keep button and POST must agree on the live 0.36% conversion KPI."""
    turn = _Turn(
        widget_spec=_conversion_kpi(),
        sql_runs=[_sql_run(rows=[{"rate": 0.0036, "prior_rate": 0.0026}])],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.widget_spec is not None


def test_two_row_conversion_kpi_is_keep_eligible() -> None:
    """LIMIT 2 of the same rate column must Keep the 0.36% card, not 422 row_key."""
    turn = _Turn(
        widget_spec={
            **_conversion_kpi(),
            "value_key": "conversion_rate",
            "comparison": {
                "direction": "up",
                "delta": "+0.10 pts (+35.7%)",
                "label": "vs prior 7 days",
                "baseline_key": "conversion_rate",
            },
        },
        sql_runs=[
            _sql_run(
                rows=[
                    {"week_start": "2026-06-04", "conversion_rate": 0.0036},
                    {"week_start": "2026-05-28", "conversion_rate": 0.0026},
                ],
                sql="SELECT week_start, conversion_rate FROM t ORDER BY 1 DESC LIMIT 2",
            )
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.widget_spec is not None
    assert decision.widget_spec["value"] == "0.36%"
    comparison = decision.widget_spec.get("comparison")
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"


def test_keep_eligibility_matches_post_when_the_numeric_claim_changed() -> None:
    """A shown answer whose rebuild is a different number must not light Keep."""
    turn = _Turn(
        widget_spec=_widget(),
        sql_runs=[_sql_run(rows=[{"orders": 94}])],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is False
    assert decision.reason is not None
    assert "different numeric claim" in decision.reason


def _breakdown_widget() -> dict[str, object]:
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Operators",
        "title": "FTDs by operator",
        "x_label": "FTDs",
        "label_key": "operator",
        "value_key": "total_ftds",
        "items": [
            {"label": "WCINO", "value": 17},
            {"label": "LKRBL", "value": 16},
        ],
    }


def test_keep_eligibility_prefers_an_earlier_run_that_projects_the_widget() -> None:
    """A trailing diagnostic envelope must not hide the chart query."""
    chart_rows = [
        {"operator": "WCINO", "total_ftds": 17},
        {"operator": "LKRBL", "total_ftds": 16},
    ]
    turn = _Turn(
        widget_spec=_breakdown_widget(),
        sql_runs=[
            _sql_run(
                rows=chart_rows,
                sql="SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1",
            ),
            _diagnostic_run(rows=[{"ok": 1}], sql="SELECT 1 AS ok"),
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.sql == (
        "SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1"
    )
    assert decision.widget_spec is not None
    assert decision.widget_spec["items"] == [
        {"label": "WCINO", "value": 17},
        {"label": "LKRBL", "value": 16},
    ]


def test_ranked_breakdown_with_item_delta_is_keep_eligible() -> None:
    """Delta pills on screen must not make Keep refuse its own rebuild."""
    widget = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Region",
        "title": "Revenue by region",
        "x_label": "Revenue",
        "label_key": "region",
        "value_key": "revenue",
        "items": [
            {
                "label": "North America",
                "value": 1040000,
                "delta": {"direction": "up", "text": "+10%"},
            },
            {
                "label": "Europe",
                "value": 687000,
                "delta": {"direction": "down", "text": "\u22123%"},
            },
        ],
    }
    rows = [
        {"region": "north-america", "revenue": 1040000},
        {"region": "europe", "revenue": 687000},
    ]
    turn = _Turn(
        widget_spec=widget,
        sql_runs=[
            _sql_run(
                rows=rows,
                sql="SELECT region, SUM(amount) AS revenue FROM t GROUP BY 1",
            )
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.widget_spec is not None
    assert decision.widget_spec["items"] == [
        {
            "label": "North America",
            "value": 1040000,
            "delta": {"direction": "up", "text": "+10%"},
        },
        {
            "label": "Europe",
            "value": 687000,
            "delta": {"direction": "down", "text": "\u22123%"},
        },
    ]


def test_ranked_breakdown_with_delta_stays_eligible_past_a_trailing_grain_rename() -> (
    None
):
    """Keep POST used to 422 the chart because the last envelope was a grain rename."""
    widget = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Operators",
        "title": "FTDs vs last week",
        "x_label": "FTDs",
        "label_key": "operator",
        "value_key": "total_ftds",
        "items": [
            {
                "label": "Apex Play",
                "value": 120,
                "delta": {"direction": "up", "text": "+12%"},
            },
            {
                "label": "Goldline",
                "value": 80,
                "delta": {"direction": "down", "text": "\u22125%"},
            },
        ],
    }
    chart_rows = [
        {"operator": "apex-play", "total_ftds": 120},
        {"operator": "goldline", "total_ftds": 80},
    ]
    turn = _Turn(
        widget_spec=widget,
        sql_runs=[
            _sql_run(
                rows=chart_rows,
                sql="SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1",
            ),
            _diagnostic_run(
                rows=[{"grain": "week"}],
                sql="SELECT 'week' AS grain",
            ),
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.sql == (
        "SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1"
    )
    assert decision.widget_spec is not None
    assert decision.widget_spec["items"] == [
        {
            "label": "Apex Play",
            "value": 120,
            "delta": {"direction": "up", "text": "+12%"},
        },
        {
            "label": "Goldline",
            "value": 80,
            "delta": {"direction": "down", "text": "\u22125%"},
        },
    ]


def test_ranked_breakdown_skips_a_trailing_query_that_reuses_the_chart_columns() -> (
    None
):
    """Same keys, different numbers: that is a diagnostic, not the freeze."""
    widget = _breakdown_widget()
    turn = _Turn(
        widget_spec=widget,
        sql_runs=[
            _sql_run(
                rows=[
                    {"operator": "WCINO", "total_ftds": 17},
                    {"operator": "LKRBL", "total_ftds": 16},
                ],
                sql="SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1",
            ),
            _diagnostic_run(
                rows=[{"operator": "week", "total_ftds": 1}],
                sql="SELECT 'week' AS operator, 1 AS total_ftds",
            ),
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.sql == (
        "SELECT operator, SUM(ftds) AS total_ftds FROM t GROUP BY 1"
    )


def _region_items() -> list[tuple[str, int]]:
    return [
        ("Nordics", 3312),
        ("DACH", 2200),
        ("LATAM", 1489),
        ("UKI", 1007),
        ("Iberia", 398),
        ("Benelux", 382),
    ]


def _region_widget(item_count: int = 6) -> dict[str, object]:
    items = _region_items()[:item_count]
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Region",
        "title": "FTDs by region",
        "x_label": "FTDs",
        "label_key": "region",
        "value_key": "ftds",
        "items": [{"label": name, "value": value} for name, value in items],
    }


def test_six_region_breakdown_keeps_the_published_items() -> None:
    items = _region_items()
    rows = [{"region": name, "ftds": value} for name, value in items]
    turn = _Turn(
        widget_spec=_region_widget(6),
        sql_runs=[
            _sql_run(
                rows=rows,
                sql="SELECT region, SUM(ftd) AS ftds FROM t GROUP BY 1",
            )
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is True
    assert decision.widget_spec is not None
    assert decision.widget_spec["items"] == _region_widget(6)["items"]
    ranked_items = cast(list[dict[str, object]], decision.widget_spec["items"])
    assert ranked_items[-1] == {"label": "Benelux", "value": 382}


def test_truncated_ranked_sample_is_not_keep_eligible() -> None:
    """A prefix of the painted bars must not freeze as a five-region chart."""
    items = _region_items()
    rows = [{"region": name, "ftds": value} for name, value in items[:5]]
    turn = _Turn(
        widget_spec=_region_widget(6),
        sql_runs=[
            _sql_run(
                rows=rows,
                sql="SELECT region, SUM(ftd) AS ftds FROM t GROUP BY 1",
            )
        ],
    )
    decision = evaluate_keep_eligibility(turn)
    assert decision.eligible is False
    assert decision.reason is not None
