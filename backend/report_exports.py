"""Deterministic report export encoders with no model or browser dependency."""

from __future__ import annotations

import csv
import io
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PresetPeriod,
    parse_period_spec,
)

type _Record = Mapping[str, object]


def _records(value: object) -> list[_Record]:
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, Mapping)]
    return []


def _cell(row: dict[str, object], name: str, value: object) -> None:
    # Two visible cards or series can have the same display name.
    key = name
    index = 1
    while key in row:
        index += 1
        key = f"{name} ({index})"
    row[key] = value


def _number_row(
    spec: _Record, rows: Sequence[_Record] = (), *, separate_comparison: bool = False
) -> dict[str, object]:
    """Only read the addressed card row. A baseline may use a different row."""
    row_key = spec.get("row_key")

    def addressed(address: object) -> _Record:
        if not isinstance(row_key, str) or not isinstance(address, str):
            return {}
        matches = [
            row for row in rows if row_key in row and str(row[row_key]) == address
        ]
        return matches[0] if len(matches) == 1 else {}

    primary = rows[0] if len(rows) == 1 else addressed(spec.get("row_value"))
    result: dict[str, object] = {}
    for card in [spec, *_records(spec.get("cards"))]:
        key = card.get("value_key")
        name = str(card.get("label") or card.get("title") or "Value")
        if isinstance(key, str) and key in primary:
            name = key
            _cell(result, name, primary[key])
        else:
            _cell(result, name, card.get("value"))
        comparison = card.get("comparison")
        if not isinstance(comparison, Mapping):
            continue
        baseline_key = comparison.get("baseline_key")
        baseline = comparison.get("baseline")
        source = primary
        if card is spec and separate_comparison:
            source = {}
        elif comparison.get("baseline_row_value") is not None:
            source = addressed(comparison["baseline_row_value"])
        elif baseline_key == key:
            # Repeated column names can refer to different periods.
            source = {}
        label = comparison.get("label") or "Comparison"
        header = f"{name} ({label})"
        if isinstance(baseline_key, str) and baseline_key in source:
            baseline = source[baseline_key]
            if baseline_key not in result:
                header = baseline_key
        if baseline is not None:
            _cell(result, header, baseline)
        elif comparison.get("delta") is not None:
            _cell(result, f"{header} change", comparison["delta"])
    return result


def _bar_row(item: _Record) -> dict[str, object]:
    row = {"label": item.get("label")}
    series = _records(item.get("series"))
    if series:
        for measure in series:
            _cell(row, str(measure.get("name") or "Value"), measure.get("value"))
    else:
        row["value"] = item.get("value")
    for key in ("baseline", "detail"):
        if item.get(key) is not None:
            _cell(row, key, item[key])
    if item.get("detail_text") is not None:
        _cell(row, "detail", item["detail_text"])
    delta = item.get("delta")
    if isinstance(delta, Mapping) and delta.get("text") is not None:
        _cell(row, "delta", delta["text"])
    return row


def widget_rows(widget_spec: _Record | None) -> list[dict[str, object]]:
    """Return the data visibly represented by a versioned widget spec."""
    if not widget_spec:
        return []
    widget = widget_spec.get("widget")
    rows = widget_spec.get("rows")
    if isinstance(rows, list):
        return [dict(row) for row in rows if isinstance(row, Mapping)]
    if widget == "single_number":
        return [_number_row(widget_spec)]
    if widget == "ranked_breakdown":
        return [_bar_row(item) for item in _records(widget_spec.get("items"))]

    for key in ("items", "points"):
        if isinstance(widget_spec.get(key), list):
            return [dict(row) for row in _records(widget_spec[key])]

    series = _records(widget_spec.get("series"))
    if widget == "time_trend":
        series.extend(_records(widget_spec.get("comparison")))
    return [
        {"series": line.get("name") or line.get("label"), **point}
        for line in series
        for point in _records(line.get("points") or line.get("items"))
    ]


def _chart_keys(spec: _Record) -> list[object]:
    """Return every displayed dimension and measure, including missing bindings."""
    keys: list[object]
    items: list[_Record] = []
    if spec.get("widget") == "time_trend":
        pivot = spec.get("pivot")
        if isinstance(pivot, Mapping):
            return [spec.get("x_key"), pivot.get("group_key"), pivot.get("value_key")]
        keys = [spec.get("x_key")]
        series = _records(spec.get("series"))
    elif spec.get("widget") == "ranked_breakdown":
        keys = [spec.get("label_key")]
        items = _records(spec.get("items"))
        # The catalog binds every group to the same ordered series.
        series = _records(items[0].get("series")) if items else []
    else:
        return []
    keys.extend(item.get("value_key") for item in series or [spec])
    comparison = spec.get("comparison")
    if isinstance(comparison, Mapping):
        keys.append(comparison.get("baseline_key"))
    if spec.get("widget") == "ranked_breakdown" and (
        spec.get("detail_key") is not None
        or any(
            item.get("detail") is not None or item.get("detail_text") is not None
            for item in items
        )
    ):
        keys.append(spec.get("detail_key"))
    return keys


def artifact_rows(
    result_rows: Sequence[Mapping[str, object]] | None,
    widget_spec: Mapping[str, object] | None,
    *,
    separate_comparison: bool = False,
) -> list[dict[str, object]]:
    """Export the artifact's visible data columns with unformatted values."""
    if widget_spec is None or (result_rows is not None and not result_rows):
        return []
    kind = widget_spec.get("widget")
    if kind in ("tabular", "pivot_table"):
        # JSON objects can come back from storage in any key order. The
        # declared columns preserve the order the reader sees on screen.
        columns = [
            key
            for col in _records(widget_spec.get("columns"))
            if isinstance(key := col.get("key"), str)
        ]
        if kind == "tabular":
            rows = widget_rows(widget_spec)
            if not columns:
                return rows
            return [{key: row.get(key) for key in columns} for row in rows]
        group_label = str(widget_spec.get("group_label") or "Group")
        visible: list[dict[str, object]] = []
        for row in widget_rows(widget_spec):
            cells = row.get("cells")
            if not isinstance(cells, Mapping):
                continue
            visible.append(
                {
                    group_label: row.get("group"),
                    **{key: cells.get(key) for key in columns},
                }
            )
        return visible

    if result_rows is None:
        return widget_rows(widget_spec)
    if kind == "single_number":
        return [
            _number_row(
                widget_spec, result_rows, separate_comparison=separate_comparison
            )
        ]
    if separate_comparison and widget_spec.get("comparison"):
        # A second result may have its own dates and any number of points.
        return widget_rows(widget_spec)

    keys: list[str] = []
    for binding in _chart_keys(widget_spec):
        if not isinstance(binding, str) or any(
            binding not in row for row in result_rows
        ):
            return widget_rows(widget_spec)
        if binding not in keys:
            keys.append(binding)
    if not keys:
        return widget_rows(widget_spec)
    return [{key: row[key] for key in keys} for row in result_rows]


# OWASP CSV-injection guidance: a string cell opening with any of these
# characters can be interpreted as a formula by a spreadsheet importer.
# Prefixing a single quote defuses it while leaving the visible text intact.
# Only strings are touched — a genuine negative number (an int/float/Decimal)
# is written as-is, never mangled into text.
_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def spreadsheet_cell(value: object) -> object:
    if isinstance(value, str) and value.lstrip(" ").startswith(_FORMULA_TRIGGER_CHARS):
        return "'" + value
    return value


def encode_csv(rows: Sequence[Mapping[str, object]]) -> str:
    columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(str(key))
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    if columns:
        writer.writerow([spreadsheet_cell(column) for column in columns])
        for row in rows:
            writer.writerow([spreadsheet_cell(row.get(column)) for column in columns])
    return output.getvalue()


def report_pdf_lines(
    *,
    title: str,
    version: int,
    generated_at: datetime,
    freshness: datetime | None,
    timezone: ZoneInfo,
    controls: Mapping[str, object],
    report_period: Mapping[str, object] | None = None,
    tiles: Sequence[tuple[str, Mapping[str, object] | None]],
) -> list[str]:
    """Readable, bounded report copy from the exact published tile displays."""

    # The Viewer UI omits a date override until the user selects one. The
    # published Report Period still governs views in that state, so render it
    # in the PDF header without changing the request controls used for audit.
    display_controls = dict(controls)
    if (
        not display_controls.get("date_range")
        and not display_controls.get("date_preset")
        and report_period is not None
    ):
        try:
            parsed_period = parse_period_spec(report_period)
        except PeriodSlotError:
            parsed_period = None
        if isinstance(parsed_period, FixedPeriod):
            display_controls["date_range"] = (
                f"{parsed_period.start.isoformat()}:"
                f"{(parsed_period.end - timedelta(days=1)).isoformat()}"
            )
        elif isinstance(parsed_period, PresetPeriod):
            display_controls["date_preset"] = parsed_period.preset.value

    def timestamp(value: datetime | None) -> str:
        if value is None:
            return "unknown"
        formatted = value.astimezone(timezone).strftime("%d %b %Y, %H:%M")
        return f"{formatted} ({timezone.key})"

    lines = [
        title,
        f"Published version {version}",
        f"Generated: {timestamp(generated_at)}",
        f"Freshness: {timestamp(freshness)}",
    ]
    filters = display_controls.get("filters")
    filter_labels = (
        ", ".join(map(str, filters))
        if isinstance(filters, list) and filters
        else "none"
    )
    lines.append(f"Filters: {filter_labels}")
    for key, label in (
        ("date_range", "Date range"),
        ("date_preset", "Date preset"),
    ):
        value = display_controls.get(key)
        if isinstance(value, list):
            if value:
                lines.append(f"{label}: {', '.join(map(str, value))}")
        elif value:
            lines.append(f"{label}: {value}")
    lines.append("")

    for tile_title, spec in tiles:
        lines.append(tile_title)
        if spec is None:
            lines.extend(["Data unavailable", ""])
            continue
        if spec.get("widget") == "section_heading":
            lines.append("")
            continue
        if spec.get("widget") == "single_number":
            cards = [spec, *_records(spec.get("cards"))]
            for card in cards:
                value = str(card.get("value", ""))
                lines.append(
                    f"{card.get('label')}: {value}" if len(cards) > 1 else value
                )
                comparison = card.get("comparison")
                if isinstance(comparison, Mapping):
                    delta = comparison.get("delta")
                    baseline = comparison.get("baseline")
                    if baseline is not None:
                        delta = f"{baseline} ({delta})" if delta else str(baseline)
                    if delta is not None:
                        lines.append(
                            f"{comparison.get('label') or 'Comparison'}: {delta}"
                        )
        else:
            rows = artifact_rows(None, spec)
            columns = list(dict.fromkeys(str(key) for row in rows for key in row))
            if columns:
                lines.append("  |  ".join(columns))
                for row in rows[:25]:
                    lines.append(
                        "  |  ".join(
                            "" if row.get(key) is None else str(row[key])
                            for key in columns
                        )
                    )
                if len(rows) > 25:
                    lines.append(f"{len(rows) - 25} more rows not shown")
            else:
                lines.append("No rows")
        lines.append("")
    return lines


def _pdf_escape(value: str) -> str:
    return (
        value.encode("cp1252", "replace")
        .decode("cp1252")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def _page_stream(lines: Sequence[str]) -> bytes:
    commands = ["BT", "/F1 9 Tf", "48 790 Td", "12 TL"]
    for line in lines:
        commands.append(f"({_pdf_escape(line)}) Tj")
        commands.append("T*")
    commands.append("ET")
    return "\n".join(commands).encode("cp1252")


def encode_text_pdf(lines: Iterable[str]) -> bytes:
    """Encode a small, valid, multipage PDF using the built-in Helvetica font."""
    wrapped: list[str] = []
    for line in lines:
        pieces = textwrap.wrap(str(line), width=100) or [""]
        wrapped.extend(pieces)
    pages = [wrapped[index : index + 58] for index in range(0, len(wrapped), 58)]
    if not pages:
        pages = [[""]]

    font_id = 3
    page_ids = [4 + index * 2 for index in range(len(pages))]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{' '.join(f'{item} 0 R' for item in page_ids)}] "
            f"/Count {len(page_ids)} >>"
        ).encode(),
        font_id: (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"
        ),
    }
    for index, page_lines in enumerate(pages):
        page_id = page_ids[index]
        content_id = page_id + 1
        stream = _page_stream(page_lines)
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode()
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )

    result = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0] * (max(objects) + 1)
    for object_id in sorted(objects):
        offsets[object_id] = len(result)
        result.extend(f"{object_id} 0 obj\n".encode())
        result.extend(objects[object_id])
        result.extend(b"\nendobj\n")
    xref_offset = len(result)
    result.extend(f"xref\n0 {len(offsets)}\n".encode())
    result.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        result.extend(f"{offset:010d} 00000 n \n".encode())
    result.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode()
    )
    return bytes(result)
