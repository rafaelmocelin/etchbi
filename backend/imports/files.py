"""Bounded, in-memory file readers for the import subprocess."""

from __future__ import annotations

import csv
import hashlib
import re
import unicodedata
from collections.abc import Generator, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import StringIO
from itertools import islice
from pathlib import PurePath

from pglast.keywords import RESERVED_KEYWORDS

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 128
MAX_CELLS = 500_000
MAX_CELL_BYTES = 32_768
_NAME_LENGTH = 63
_SYSTEM_COLUMNS = {"tableoid", "xmin", "cmin", "xmax", "cmax", "ctid", "oid"}
_MISSING_HEADER = "The table needs a header row with a label for each column."
_TEXT_BUDGET = "The table contains more than 10 MiB of cell text."
_BIGINT_MIN = -(2**63)
_BIGINT_MAX = 2**63 - 1
_MAX_NUMERIC_DIGITS = 1_000
_MAX_NATIVE_INTEGER = 10**_MAX_NUMERIC_DIGITS - 1
_INTEGER = re.compile(r"0|-?[1-9][0-9]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,4})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
)

type _Cell = str | int | Decimal | bool | date | datetime | None


class FileProblem(ValueError):
    """An import problem whose message can be shown to the user."""

    def __init__(self, message: str, *, options: list[str] | None = None) -> None:
        super().__init__(message)
        self.options = options or []


@dataclass(frozen=True)
class ImportColumn:
    name: str
    data_type: str
    # Display and definition lookup only. SQL always uses the normalized name.
    source_name: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ImportTable:
    columns: list[ImportColumn]
    rows: list[list[object]]
    options: list[str]
    selection: int
    warnings: list[str]
    header_digest: str


def read_file(filename: str, data: bytes, selection: int | str = 0) -> ImportTable:
    """Use a zero-based index or the exact saved label during replacement preview."""
    if len(data) > MAX_BYTES:
        raise FileProblem("Files must be 10 MiB or smaller.")
    if not data:
        raise FileProblem("The file is empty.")
    suffix = PurePath(filename).suffix.lower()
    if suffix in {".csv", ".tsv"}:
        _check_selection(selection, 1)
        return _read_delimited(data, "\t" if suffix == ".tsv" else ",")
    if suffix == ".xlsx":
        from ._xlsx import read_xlsx

        return read_xlsx(data, selection)
    if suffix == ".pdf":
        from ._pdf import read_pdf

        return read_pdf(data, selection)
    raise FileProblem("Choose a CSV, TSV, XLSX or PDF file.")


def read_rows(headers: list[str], rows: list[list[object]]) -> ImportTable:
    """Normalize another reader's rectangular table with the same limits and types."""
    return _read_table(headers, rows)


def _selection_index(selection: int | str, options: list[str]) -> int:
    if isinstance(selection, str):
        if options.count(selection) != 1:
            raise FileProblem(
                "Saved selection unavailable. Choose a worksheet or PDF section.",
                options=options,
            )
        return options.index(selection)
    _check_selection(selection, len(options))
    return selection


def _check_selection(selection: int | str, count: int) -> None:
    if type(selection) is not int or not 0 <= selection < count:
        raise FileProblem("Choose an available table or worksheet.")


def _records(source: str, delimiter: str) -> Generator[list[str], None, None]:
    with StringIO(source, newline="") as stream:
        yield from (
            row for row in csv.reader(stream, delimiter=delimiter, strict=True) if row
        )


def _delimiter(source: str, preferred: str) -> str:
    candidates = [preferred, *(item for item in (",", ";", "\t") if item != preferred)]
    first_multi_column = None
    for candidate in candidates:
        with closing(_records(source, candidate)) as records:
            try:
                width = len(next(records, []))
                if width > 1:
                    first_multi_column = first_multi_column or candidate
                    if all(len(row) == width for row in islice(records, 8)):
                        return candidate
            except csv.Error:
                continue
    return first_multi_column or preferred


def _read_delimited(data: bytes, preferred: str) -> ImportTable:
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FileProblem("Save delimited files as UTF-8 text.") from None
    try:
        with closing(_records(source, _delimiter(source, preferred))) as records:
            headers = next(records, [])
            return _read_table(headers, records)
    except csv.Error:
        raise FileProblem(
            "The delimited file has invalid quoting or an oversized field."
        ) from None


def _text_size(value: str) -> int:
    if len(value) > MAX_CELL_BYTES:
        raise FileProblem("A cell exceeds the 32 KiB text limit.")
    if "\x00" in value:
        raise FileProblem("The file contains invalid text characters.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise FileProblem("The file contains invalid text characters.") from None
    if size > MAX_CELL_BYTES:
        raise FileProblem("A cell exceeds the 32 KiB text limit.")
    return size


def _check_width(width: int) -> None:
    if width > MAX_COLUMNS:
        raise FileProblem("Tables can contain up to 128 columns.")


def _column_names(headers: list[str]) -> list[str]:
    _check_width(len(headers))
    if not headers:
        raise FileProblem(_MISSING_HEADER)
    names = []
    used = set()
    for position, header in enumerate(headers, 1):
        if not isinstance(header, str) or not any(char.isalnum() for char in header):
            raise FileProblem(_MISSING_HEADER)
        _text_size(header)
        ascii_header = unicodedata.normalize("NFKD", header.casefold())
        ascii_header = ascii_header.encode("ascii", "ignore").decode("ascii")
        base = re.sub(r"[^a-z0-9]+", "_", ascii_header).strip("_")
        base = base or f"column_{position}"
        if base[0].isdigit() or base in RESERVED_KEYWORDS or base in _SYSTEM_COLUMNS:
            base = f"col_{base}"
        name = base[:_NAME_LENGTH]
        suffix = 2
        while name in used:
            ending = f"_{suffix}"
            name = f"{base[: _NAME_LENGTH - len(ending)]}{ending}"
            suffix += 1
        used.add(name)
        names.append(name)
    return names


def _check_row_count(count: int, width: int) -> None:
    if count > MAX_ROWS:
        raise FileProblem("Tables can contain up to 50,000 rows.")
    if count * width > MAX_CELLS:
        raise FileProblem("Tables can contain up to 500,000 cells.")


def _source_value(value: object) -> _Cell:
    if isinstance(value, str):
        return None if value == "" else value
    if isinstance(value, int) and abs(value) > _MAX_NATIVE_INTEGER:
        raise FileProblem("A numeric value is too large to import.")
    if value is None or isinstance(value, (bool, int, Decimal, date)):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, (time, timedelta)):
        return str(value)
    raise FileProblem("The table contains an unsupported cell value.")


def _as_text(value: _Cell) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    return None if value is None else str(value)


def _decimal_type(value: Decimal) -> tuple[str, _Cell]:
    if value.is_finite():
        parts = value.as_tuple()
        if (
            not (value.is_signed() and value.is_zero())
            and len(parts.digits) <= _MAX_NUMERIC_DIGITS
            and abs(int(parts.exponent)) <= _MAX_NUMERIC_DIGITS
        ):
            return "numeric", value
    return "text", str(value)


def _infer(value: _Cell) -> tuple[str, _Cell]:
    if isinstance(value, bool):
        return "boolean", value
    if isinstance(value, int):
        if _BIGINT_MIN <= value <= _BIGINT_MAX:
            return "bigint", value
        return "numeric", Decimal(value)
    if isinstance(value, Decimal):
        return _decimal_type(value)
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            return "timestamp", value
        return "text", value.isoformat()
    if isinstance(value, date):
        return "date", value
    if value is None:
        return "text", None
    if len(value) in {4, 5}:
        folded = value.lower()
        if folded in {"true", "false"}:
            return "boolean", folded == "true"
    if len(value) <= _MAX_NUMERIC_DIGITS and _NUMBER.fullmatch(value):
        if _INTEGER.fullmatch(value):
            number = int(value)
            if _BIGINT_MIN <= number <= _BIGINT_MAX:
                return "bigint", number
        return _decimal_type(Decimal(value))
    try:
        if _DATE.fullmatch(value):
            return "date", date.fromisoformat(value)
        if _TIMESTAMP.fullmatch(value):
            return "timestamp", datetime.fromisoformat(value)
    except ValueError:
        pass
    return "text", value


def _read_table(headers: list[str], rows: Iterable[Iterable[object]]) -> ImportTable:
    names = _column_names(headers)
    # Hash the original labels in order. _column_names rejects embedded NULs,
    # so a separator cannot be confused with part of a label.
    header_digest = hashlib.sha256("\0".join(headers).encode()).hexdigest()
    width = len(names)
    source: list[list[_Cell]] = []
    text_bytes = 0
    for count, row in enumerate(rows, 1):
        _check_row_count(count, width)
        values = list(row)
        if len(values) != width:
            raise FileProblem(
                "Every data row must have the same number of cells as the header."
            )
        cells = [_source_value(value) for value in values]
        for cell in cells:
            if isinstance(cell, (str, Decimal)):
                text_bytes += _text_size(str(cell))
        if text_bytes > MAX_BYTES:
            raise FileProblem(_TEXT_BUDGET)
        source.append(cells)
    if not source:
        raise FileProblem("The table needs at least one data row under the header.")

    columns = []
    output_text_bytes = 0
    result: list[list[object]] = [[None] * width for _ in source]
    for index, name in enumerate(names):
        inferred = [_infer(row[index]) for row in source]
        types = {kind for kind, value in inferred if value is not None}
        if types == {"bigint", "numeric"}:
            data_type = "numeric"
        else:
            data_type = next(iter(types)) if len(types) == 1 else "text"
        original = headers[index] if headers[index] != name else None
        columns.append(ImportColumn(name, data_type, original))
        for position, (kind, value) in enumerate(inferred):
            if data_type == "text":
                value = _as_text(source[position][index])
                if value is not None:
                    output_text_bytes += _text_size(value)
                    if output_text_bytes > MAX_BYTES:
                        raise FileProblem(_TEXT_BUDGET)
            elif data_type == "numeric" and kind == "bigint" and isinstance(value, int):
                value = Decimal(value)
            result[position][index] = value
    return ImportTable(columns, result, [], 0, [], header_digest)
