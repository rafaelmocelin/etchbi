"""The versioned, data-only handoff shared with the offline Report viewer."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .files import FileProblem, ImportColumn, ImportTable, _text_size, read_rows

type Aggregate = Literal["sum", "avg", "min", "max", "count", "ratio"]


class View(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=1, max_length=240)
    type: Literal["number", "bar", "line", "table"]
    x: str | None = None
    y: str | None = None
    denominator: str | None = None
    aggregate: Aggregate = "sum"
    format: Literal["number", "percent", "currency"] = "number"
    reading: str | None = None


class PortableReport(BaseModel):
    """The file's presentation and semantic metadata. Rows are kept only once."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Literal[1]
    title: str = Field(min_length=1, max_length=240)
    as_of: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    source: str | None = None
    summary: str | None = None
    grain: str | None = None
    definitions: dict[str, str] = Field(default_factory=dict, max_length=256)
    columns: list[str] = Field(min_length=1, max_length=128)
    views: list[View] = Field(min_length=1, max_length=12)


def _read_json(data: bytes) -> tuple[PortableReport, list[list[object]]]:
    try:
        obj = json.loads(data.decode("utf-8-sig"), parse_float=Decimal)
        if not isinstance(obj, dict) or type(obj.get("version")) is not int:
            raise ValueError
        rows = obj.pop("rows", None)
        if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
            raise FileProblem("Provide one array of cells per row.")
        if (
            not isinstance(obj.get("views"), list)
            or any(
                not isinstance(view, dict) or None in view.values()
                for view in obj["views"]
            )
            or None in obj.values()
        ):
            raise ValueError
        report = PortableReport.model_validate(obj)
        date.fromisoformat(report.as_of)
    except FileProblem:
        raise
    except json.JSONDecodeError:
        raise FileProblem(
            "The file contains invalid JSON. Ask for a complete version 1 .etchbi.json "
            "download with straight quotes around keys and strings. "
            "Keep explanatory text and code fences out of the file."
        ) from None
    except (ValueError, ValidationError, UnicodeError, RecursionError):
        raise FileProblem(
            "Choose a complete version 1 EtchBI Report with a title, snapshot date, "
            "columns, rows and 1 to 12 views. Use only supported fields."
        ) from None
    return report, rows


def check_view(view: View, columns: list[ImportColumn]) -> None:
    types = {column.name: column.data_type for column in columns}
    if not view.title.strip():
        raise FileProblem("Give every view a title.")
    _text_size(view.title)
    if view.reading is not None:
        _text_size(view.reading)
    if any(
        name is not None and name not in types
        for name in (view.x, view.y, view.denominator)
    ):
        raise FileProblem("A view refers to a column outside this table.")
    if view.type in {"bar", "line"} and view.x is None:
        raise FileProblem("Choose a grouping column for each chart.")
    if view.aggregate == "ratio":
        if (
            view.type == "table"
            or not view.denominator
            or types[view.denominator] not in {"bigint", "numeric"}
        ):
            raise FileProblem(
                "A ratio needs a numeric denominator and a number or chart view."
            )
    elif view.denominator is not None:
        raise FileProblem("Only a ratio uses a denominator.")
    if view.type != "table" and view.aggregate != "count":
        if view.y is None or types[view.y] not in {"bigint", "numeric"}:
            raise FileProblem("Use a numeric measure column or count rows.")


def read_portable(data: bytes) -> tuple[ImportTable, PortableReport]:
    report, rows = _read_json(data)
    if not report.title.strip():
        raise FileProblem("Give the Report a title.")
    for text in (report.title, report.summary, report.source, report.grain):
        if text is not None:
            _text_size(text)
    for key, definition in report.definitions.items():
        if not key.strip() or len(key) > 128:
            raise FileProblem("Use short, nonempty names for definitions.")
        _text_size(key)
        _text_size(definition)
    names = report.columns
    if len(set(names)) != len(names) or any(
        not re.fullmatch(r"[a-z][a-z0-9_]{0,54}", name) for name in names
    ):
        raise FileProblem("Use distinct lowercase column names, up to 55 characters.")
    for row in rows:
        for cell in row:
            if cell is None or isinstance(cell, (bool, str)):
                continue
            if (
                not isinstance(cell, (int, Decimal))
                or not -(2**53 - 1) <= cell <= 2**53 - 1
            ):
                raise FileProblem(
                    "Use safe JSON numbers. Quote long identifiers as text."
                )
    table = read_rows(names, rows)
    # A quoted ID is a string, even when all its characters are digits.
    # Preserve empty strings and distinguish them from JSON null.
    measures = {
        name
        for view in report.views
        if view.type != "table" and view.aggregate != "count"
        for name in (view.y, view.denominator)
        if name is not None
    }
    for index, column in enumerate(table.columns):
        kinds = {type(row[index]) for row in rows if row[index] is not None}
        if not kinds and names[index] in measures:
            # With no non-null cells the view supplies the only available type.
            table.columns[index] = replace(column, data_type="numeric")
        if not kinds or kinds <= {int, Decimal}:
            continue
        if len(kinds) > 1:
            raise FileProblem("Keep the same JSON data type throughout each column.")
        if kinds == {str} and (
            column.data_type not in {"date", "timestamp"}
            or any(row[index] == "" for row in rows)
        ):
            table.columns[index] = replace(column, data_type="text")
            for result, raw in zip(table.rows, rows, strict=True):
                result[index] = raw[index]
    # Check against the original names before normalizing reserved words.
    mapping = {key: col.name for key, col in zip(names, table.columns, strict=True)}
    for view in report.views:
        for attr in ("x", "y", "denominator"):
            key = getattr(view, attr)
            if key is not None:
                if key not in mapping:
                    raise FileProblem("A view refers to a column outside this table.")
                setattr(view, attr, mapping[key])
        check_view(view, table.columns)
    report.columns = list(mapping.values())
    # Keep glossary keys as written. A normalized SQL identifier can already
    # mean something else in the glossary (e.g. "order" and "col_order").
    return table, report
