"""A tile drops a period caption only when the query proves it wrong."""

from __future__ import annotations

from backend.widgets.period_claim import (
    claims_a_period,
    drop_unsupported_period_claim,
    sql_filters_a_period,
)

WINDOWED = "SELECT day, SUM(clicks) FROM t WHERE day >= current_date - 30 GROUP BY day"
ALL_TIME = "SELECT day, SUM(clicks) AS clicks FROM t GROUP BY day"


def _trend(subtitle: str | None) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Daily clicks",
        "x_label": "Date",
        "y_label": "Clicks",
        "x_key": "day",
        "series": {"name": "Clicks", "value_key": "clicks", "points": []},
    }
    if subtitle is not None:
        spec["subtitle"] = subtitle
    return spec


def test_a_bounded_window_caption_survives_when_the_sql_predicate_is_absent() -> None:
    kept = drop_unsupported_period_claim(_trend("Last 30 days"), sql=ALL_TIME)

    assert kept["subtitle"] == "Last 30 days"


def test_last_n_complete_days_is_left_alone_without_a_proven_contradiction() -> None:
    kept = drop_unsupported_period_claim(_trend("Last 7 complete days"), sql=ALL_TIME)

    assert kept["subtitle"] == "Last 7 complete days"


def test_a_correct_all_time_caption_survives_when_the_sql_is_unwindowed() -> None:
    kept = drop_unsupported_period_claim(_trend("All time"), sql=ALL_TIME)

    assert kept["subtitle"] == "All time"


def test_an_all_time_caption_is_dropped_when_the_sql_clearly_filters_a_window() -> None:
    kept = drop_unsupported_period_claim(_trend("All time"), sql=WINDOWED)

    assert "subtitle" not in kept


def test_the_same_bounded_caption_survives_when_the_sql_does_filter_on_it() -> None:
    kept = drop_unsupported_period_claim(_trend("Last 30 days"), sql=WINDOWED)

    assert kept["subtitle"] == "Last 30 days"


def test_a_caption_making_no_period_claim_is_left_alone() -> None:
    """Only claims about *time* are checked. A caption describing the measure is
    not something a date predicate can confirm or deny."""
    kept = drop_unsupported_period_claim(
        _trend("Clicks per affiliate site"), sql=ALL_TIME
    )

    assert kept["subtitle"] == "Clicks per affiliate site"


def test_a_kpi_never_carries_a_subtitle_at_all() -> None:
    """`single_number` is extra=forbid, so a subtitle on one is not a false claim
    but an invalid spec — it 400s on refresh instead of painting."""
    kept = drop_unsupported_period_claim(
        {
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Last 30 days",
            "label": "Total clicks",
            "value": "128,303",
            "value_key": "clicks",
            "subtitle": "Last 30 days",
        },
        sql=WINDOWED,
    )

    assert "subtitle" not in kept


def test_the_original_spec_is_not_mutated() -> None:
    spec = _trend("Last 30 days")

    drop_unsupported_period_claim(spec, sql=ALL_TIME)

    assert spec["subtitle"] == "Last 30 days"


def test_it_recognises_the_presets_the_product_actually_offers() -> None:
    for claim in (
        "Last 7 days",
        "Last 7 complete days",
        "last 30 days",
        "Past 90 days",
        "All time",
        "all-time",
        "Year to date",
        "month-to-date",
        "This quarter",
        "Today",
        "Yesterday",
    ):
        assert claims_a_period(claim), claim


def test_a_window_is_recognised_by_the_predicate_not_the_column_alone() -> None:
    """Selecting or grouping by a date is not filtering by one — that distinction
    is the whole rule."""
    assert sql_filters_a_period(WINDOWED)
    assert sql_filters_a_period("SELECT * FROM t WHERE ordered_at BETWEEN $1 AND $2")
    assert not sql_filters_a_period(ALL_TIME)
    assert not sql_filters_a_period("SELECT date_trunc('day', created_at) FROM t")
