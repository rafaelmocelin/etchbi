"""Tests for the deterministic report export encoders (no DB, no model)."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from backend.report_exports import (
    artifact_rows,
    encode_csv,
    encode_text_pdf,
    report_pdf_lines,
    widget_rows,
)


def test_encode_csv_defuses_formula_leading_characters_in_string_cells() -> None:
    rows = [
        {"Note": "=SUM(A1:A9)", "Amount": -5},
        {"Note": "+cmd|calc", "Amount": 12},
        {"Note": "-2+3", "Amount": 0},
        {"Note": "@import", "Amount": 1},
        {"Note": "\tHidden", "Amount": 2},
        {"Note": "\rHidden", "Amount": 3},
        {"Note": "ordinary text", "Amount": 4},
    ]
    parsed = list(csv.reader(io.StringIO(encode_csv(rows))))
    assert parsed[0] == ["Note", "Amount"]
    assert parsed[1] == ["'=SUM(A1:A9)", "-5"]
    assert parsed[2] == ["'+cmd|calc", "12"]
    assert parsed[3] == ["'-2+3", "0"]
    assert parsed[4] == ["'@import", "1"]
    assert parsed[5] == ["'\tHidden", "2"]
    assert parsed[6] == ["'\rHidden", "3"]
    assert parsed[7] == ["ordinary text", "4"]


def test_encode_csv_never_mangles_a_genuine_negative_number() -> None:
    csv_text = encode_csv([{"Delta": -12.5}])
    assert csv_text == "Delta\r\n-12.5\r\n"


def test_csv_text_is_guarded_across_locales_and_after_leading_whitespace() -> None:
    values = ["\nNorth", "＝5", "＋1", "－4", "＠rate", "  =3", "  \tsales"]
    rows = [{"note": value} for value in values] + [{"note": "  ordinary text"}]
    result = list(csv.reader(io.StringIO(encode_csv(rows))))
    assert [row[0] for row in result[1:-1]] == ["'" + v for v in values]
    assert result[-1] == ["  ordinary text"]


def test_encode_csv_defuses_a_formula_leading_header_name() -> None:
    csv_text = encode_csv([{"=cmd": 1}])
    lines = csv_text.splitlines()
    assert lines[0] == "'=cmd"
    assert lines[1] == "1"


def test_widget_rows_single_number_round_trips_through_encode_csv() -> None:
    rows = widget_rows(
        {
            "widget": "single_number",
            "version": 1,
            "label": "Orders",
            "value": "42",
        }
    )
    assert encode_csv(rows) == "Orders\r\n42\r\n"


def test_csv_artifact_rows_keep_raw_values_and_hide_helper_columns() -> None:
    kpi = {
        "widget": "single_number",
        "value": "$4.94M",
        "value_key": "revenue",
    }
    assert artifact_rows(
        [{"revenue": 4_942_150.43, "secret_helper": "internal"}], kpi
    ) == [{"revenue": 4_942_150.43}]

    table = {
        "widget": "tabular",
        "columns": [{"key": "day"}, {"key": "orders"}],
        "rows": [{"day": "2026-09-01", "orders": 42}],
    }
    assert artifact_rows(
        [{"day": "2026-09-01", "orders": 42, "secret_helper": "internal"}],
        table,
    ) == [{"day": "2026-09-01", "orders": 42}]


def test_report_pdf_uses_local_time_plain_controls_and_bounded_tile_rows() -> None:
    generated_at = datetime(2026, 9, 23, 2, 2, tzinfo=UTC)
    rows = [{"day": f"2026-09-{day:02d}", "orders": day} for day in range(1, 31)]
    tiles: list[tuple[str, dict[str, object]]] = [
        ("Orders", {"widget": "tabular", "rows": rows}),
        (
            "Revenue",
            {
                "widget": "single_number",
                "value": "$4.94M",
                "comparison": {"label": "vs. prior period", "delta": "+$1.11M"},
            },
        ),
    ]
    lines = report_pdf_lines(
        title="Monthly review",
        version=3,
        generated_at=generated_at,
        freshness=generated_at,
        timezone=ZoneInfo("America/Araguaina"),
        controls={"filters": ["Region: North"], "date_range": "August 2026"},
        tiles=tiles,
    )
    assert "Generated: 22 Sep 2026, 23:02 (America/Araguaina)" in lines
    assert "Filters: Region: North" in lines
    assert "Date range: August 2026" in lines
    assert "$4.94M" in lines
    assert "vs. prior period: +$1.11M" in lines
    assert "5 more rows not shown" in lines
    assert all('{"' not in line for line in lines)
    assert encode_text_pdf(lines).startswith(b"%PDF-1.4")


def test_report_pdf_uses_saved_fixed_period_when_no_viewer_override() -> None:
    lines = report_pdf_lines(
        title="Monthly review",
        version=3,
        generated_at=datetime(2026, 9, 23, 2, 2, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        controls={"filters": [], "date_range": None, "date_preset": None},
        report_period={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
        tiles=[("Revenue", {"widget": "single_number", "value": "$4.9M"})],
    )

    assert "Date range: 2026-08-01:2026-08-31" in lines


def test_report_pdf_uses_saved_preset_only_without_explicit_date_override() -> None:
    default_lines = report_pdf_lines(
        title="Monthly review",
        version=3,
        generated_at=datetime(2026, 9, 23, 2, 2, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        report_period={"kind": "preset", "preset": "last_month"},
        # A slotless tile has no resolved view window to borrow as report metadata.
        tiles=[
            ("Section", {"widget": "section_heading"}),
            ("Revenue", {"widget": "single_number", "value": "$4.9M"}),
        ],
        controls={"filters": [], "date_range": None, "date_preset": None},
    )
    override_lines = report_pdf_lines(
        title="Monthly review",
        version=3,
        generated_at=datetime(2026, 9, 23, 2, 2, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        report_period={"kind": "preset", "preset": "last_month"},
        tiles=[
            ("Section", {"widget": "section_heading"}),
            ("Revenue", {"widget": "single_number", "value": "$4.9M"}),
        ],
        controls={
            "filters": [],
            "date_range": "2026-07-01:2026-07-31",
            "date_preset": None,
        },
    )

    assert "Date preset: last_month" in default_lines
    assert "Date range: 2026-07-01:2026-07-31" in override_lines
    assert "Date preset: last_month" not in override_lines


def test_report_pdf_without_report_period_keeps_no_date_metadata() -> None:
    lines = report_pdf_lines(
        title="Untimed report",
        version=1,
        generated_at=datetime(2026, 9, 23, 2, 2, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        controls={"filters": [], "date_range": None, "date_preset": None},
        tiles=[("Value", {"widget": "single_number", "value": 1})],
    )

    assert not any(line.startswith(("Date range:", "Date preset:")) for line in lines)


def test_report_pdf_can_span_pages_and_escape_pdf_delimiters() -> None:
    lines = ["Header (north) \\ south", *[f"Row {index}" for index in range(150)]]
    pdf = encode_text_pdf(lines)
    assert pdf.count(b"/Type /Page /Parent") == 3
    assert b"Header \\(north\\) \\\\ south" in pdf


def test_report_pdf_preserves_common_report_punctuation() -> None:
    pdf = encode_text_pdf(["Total revenue — August 2026"])
    assert b"/Encoding /WinAnsiEncoding" in pdf
    assert b"Total revenue \x97 August 2026" in pdf


def test_grouped_bars_include_every_measure_in_csv_and_readable_pdf_rows() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "label_key": "squad",
        "items": [
            {
                "label": "North Hub",
                "series": [
                    {"name": "Signups", "value_key": "signups", "value": 4091},
                    {"name": "FTDs", "value_key": "ftds", "value": 2712},
                ],
            },
        ],
    }
    raw = {"squad": "North Hub", "signups": 4091, "ftds": 2712}
    assert artifact_rows([{**raw, "helper": "hidden"}], spec) == [raw]
    visible = [{"label": "North Hub", "Signups": 4091, "FTDs": 2712}]
    assert artifact_rows(None, spec) == visible
    assert artifact_rows([{"squad": "North Hub", "signups": 4091}], spec) == visible


def test_bar_text_detail_uses_its_original_column_and_survives_snapshot_export() -> (
    None
):
    note = "3,053 signups · 2,113 FTDs"
    row = {"squad": "Core Growth", "s2d": 0.6921, "counts": note}
    spec = {
        "widget": "ranked_breakdown",
        "label_key": "squad",
        "value_key": "s2d",
        "detail_key": "counts",
        "items": [{"label": "Core Growth", "value": 0.6921, "detail_text": note}],
    }
    assert artifact_rows([{**row, "unshown": "private"}], spec) == [row]
    assert artifact_rows(None, spec) == [
        {"label": "Core Growth", "value": 0.6921, "detail": note}
    ]


def test_bar_comparisons_and_detail_are_flattened_without_binding_metadata() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "label_key": "operator",
        "value_key": "orders",
        "comparison": {"label": "June", "baseline_key": "prior"},
        "detail_key": "buyers",
        "items": [
            {
                "label": "Apex Play",
                "value": 1158,
                "baseline": 847,
                "detail": 72,
                "delta": {"direction": "up", "text": "+37%"},
            }
        ],
    }
    raw = {"operator": "Apex Play", "orders": 1158, "prior": 847, "buyers": 72}
    assert artifact_rows([{**raw, "internal": 4}], spec) == [raw]
    assert widget_rows(spec) == [
        {
            "label": "Apex Play",
            "value": 1158,
            "baseline": 847,
            "detail": 72,
            "delta": "+37%",
        }
    ]


def test_strip_exports_all_cards_and_comparisons_in_one_row_and_pdf() -> None:
    spec: dict[str, object] = {
        "widget": "single_number",
        "label": "Sales",
        "value_key": "sales",
        "value": "$4.1K",
        "comparison": {
            "baseline_key": "prev_sales",
            "baseline": 3040,
            "label": "June",
            "delta": "+35%",
        },
        "cards": [
            {
                "label": "Units",
                "value_key": "units",
                "value": "2.7K",
                "comparison": {
                    "baseline_key": "prev_units",
                    "baseline": 2200,
                    "label": "June",
                    "delta": "+23%",
                },
            },
        ],
    }
    raw = {"sales": 4091, "prev_sales": 3040, "units": 2712, "prev_units": 2200}
    assert artifact_rows([{**raw, "private": 0}], spec) == [raw]
    assert widget_rows(spec) == [
        {"Sales": "$4.1K", "Sales (June)": 3040, "Units": "2.7K", "Units (June)": 2200}
    ]
    lines = report_pdf_lines(
        title="Review",
        version=1,
        generated_at=datetime(2026, 9, 23, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        controls={},
        tiles=[("Totals", spec)],
    )
    assert "Sales: $4.1K" in lines and "Units: 2.7K" in lines
    assert "June: 3040 (+35%)" in lines and "June: 2200 (+23%)" in lines


def test_card_reads_the_addressed_rows_only_even_when_both_periods_share_a_key() -> (
    None
):
    spec = {
        "widget": "single_number",
        "label": "Orders",
        "value": "1.2K",
        "value_key": "orders",
        "row_key": "month",
        "row_value": "July",
        "comparison": {
            "baseline_key": "orders",
            "baseline_row_value": "June",
            "label": "June",
        },
    }
    rows = [
        {"month": month, "orders": value}
        for month, value in [("May", 234), ("June", 847), ("July", 1158)]
    ]
    assert artifact_rows(rows, spec) == [{"orders": 1158, "orders (June)": 847}]


def test_pivoted_trend_keeps_the_raw_group_and_measure_columns() -> None:
    spec = {
        "widget": "time_trend",
        "x_key": "week",
        "pivot": {"group_key": "squad", "value_key": "orders"},
        "series": [{"name": "North", "points": [{"x": "Week 1", "y": 14}]}],
    }
    raw = {"week": 1, "squad": "North", "orders": 14}
    assert artifact_rows([{**raw, "hidden": 9}], spec) == [raw]


def test_trend_comparison_uses_its_own_dates_if_it_has_a_separate_result() -> None:
    spec = {
        "widget": "time_trend",
        "x_key": "day",
        "series": {
            "name": "Orders",
            "value_key": "orders",
            "points": [{"x": "July 1", "y": 14}],
        },
        "comparison": {
            "name": "Prior",
            "baseline_key": "prior",
            "points": [{"x": "June 1", "y": 12}],
        },
    }
    raw = {"day": "2026-07-01", "orders": 14, "prior": 12}
    assert artifact_rows([{**raw, "hidden": 9}], spec) == [raw]
    assert artifact_rows([raw], spec, separate_comparison=True) == [
        {"series": "Orders", "x": "July 1", "y": 14},
        {"series": "Prior", "x": "June 1", "y": 12},
    ]


def test_an_empty_selection_never_falls_back_to_saved_values() -> None:
    specs: list[dict[str, object]] = [
        {"widget": "single_number", "value": "42"},
        {"widget": "tabular", "rows": [{"old": 42}]},
        {
            "widget": "time_trend",
            "series": {"name": "Old", "points": [{"x": "A", "y": 42}]},
        },
    ]
    for spec in specs:
        assert artifact_rows([], spec) == []


def test_separate_comparison_never_reads_a_namesake_in_the_primary_result() -> None:
    spec = {
        "widget": "single_number",
        "value_key": "orders",
        "value": "1.2K",
        "comparison": {"baseline_key": "prior", "baseline": 847, "label": "June"},
    }
    assert artifact_rows(
        [{"orders": 1158, "prior": 99}], spec, separate_comparison=True
    ) == [{"orders": 1158, "orders (June)": 847}]


def test_duplicate_visible_names_cannot_overwrite_the_group_or_other_values() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "items": [
            {
                "label": "=North",
                "series": [
                    {"name": "label", "value": 3},
                    {"name": "label", "value": 7},
                ],
            }
        ],
    }
    assert encode_csv(artifact_rows([{"hidden": "raw"}], spec)) == (
        "label,label (2),label (3)\r\n'=North,3,7\r\n"
    )


def test_table_exports_use_display_order_even_when_stored_keys_are_reordered() -> None:
    table: dict[str, object] = {
        "widget": "tabular",
        "columns": [{"key": "day"}, {"key": "impressions"}, {"key": "clicks"}],
        "rows": [
            {"clicks": 4, "day": "Monday", "impressions": 100, "helper": 1},
            {"clicks": 2, "day": "Tuesday"},
        ],
    }
    assert encode_csv(artifact_rows(None, table)) == (
        "day,impressions,clicks\r\nMonday,100,4\r\nTuesday,,2\r\n"
    )
    lines = report_pdf_lines(
        title="Report",
        version=1,
        generated_at=datetime(2026, 9, 23, tzinfo=UTC),
        freshness=None,
        timezone=ZoneInfo("UTC"),
        controls={},
        tiles=[("Weekly totals", table)],
    )
    assert "day  |  impressions  |  clicks" in lines
    assert "Monday  |  100  |  4" in lines
    assert "Tuesday  |    |  2" in lines
    assert not any("helper" in line for line in lines)
    legacy = {"widget": "tabular", "rows": [{"day": "Monday", "clicks": 4}]}
    assert encode_csv(artifact_rows(None, legacy)) == "day,clicks\r\nMonday,4\r\n"
