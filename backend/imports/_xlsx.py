"""Read one worksheet without evaluating formulas or loading external links."""

from collections.abc import Iterator
from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import datetime, time
from io import BytesIO
from warnings import catch_warnings, simplefilter
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from openpyxl import load_workbook  # type: ignore[import-untyped]
from openpyxl.cell.read_only import ReadOnlyCell  # type: ignore[import-untyped]
from openpyxl.styles.numbers import is_datetime  # type: ignore[import-untyped]
from openpyxl.xml import DEFUSEDXML  # type: ignore[import-untyped]

from .files import (
    MAX_ROWS,
    FileProblem,
    ImportTable,
    _check_width,
    _read_table,
    _selection_index,
    _text_size,
)

_MAX_ZIP_BYTES = 40 * 1024 * 1024
_MAX_ZIP_MEMBERS = 512
_MAX_WORKSHEETS = 64
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FORMULA_WARNING = (
    "Formula cells use the last saved results. Missing results stay blank. "
    "Recalculate and save the workbook to update them."
)


def _check_archive(data: bytes) -> None:
    if data.startswith(_OLE_SIGNATURE):
        raise FileProblem("Choose an unencrypted XLSX workbook.")
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > _MAX_ZIP_MEMBERS
            or sum(entry.file_size for entry in entries) > _MAX_ZIP_BYTES
        ):
            raise FileProblem("The XLSX archive is too large after decompression.")
        if any(entry.flag_bits & 1 for entry in entries):
            raise FileProblem("Encrypted XLSX workbooks are unsupported.")
        if len({entry.filename for entry in entries}) != len(entries) or any(
            entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED} for entry in entries
        ):
            raise FileProblem("The XLSX archive has an unsupported structure.")


def _cell_value(cell: ReadOnlyCell) -> object:
    value = cell.value
    if isinstance(value, datetime) and value.time() == time(0):
        if is_datetime(cell.number_format) == "date":
            return value.date()
    if type(value) is int:
        pattern = cell.number_format
        if 2 <= len(pattern) <= 32 and set(pattern) == {"0"}:
            digits = str(abs(value)).zfill(len(pattern))
            return f"-{digits}" if value < 0 else digits
    return value


def _worksheet_rows(
    sheet: Iterator[tuple[ReadOnlyCell, ...]],
    data: bytes,
    title: str,
    warnings: list[str],
    stack: ExitStack,
) -> Iterator[list[ReadOnlyCell]]:
    # Only open a second stream when formulas exist. Align rows by their
    # physical position, including blank rows, without storing the worksheet.
    cached: Iterator[tuple[ReadOnlyCell, ...]] | None = None
    cached_position = 0
    for position, row in enumerate(sheet, 1):
        if position > MAX_ROWS + 1:
            raise FileProblem("The worksheet spans more than 50,000 data rows.")
        end = next(
            (
                index
                for index in range(len(row), 0, -1)
                if row[index - 1].value is not None
            ),
            0,
        )
        if end:
            _check_width(end)
            cells = list(row[:end])
            if any(cell.data_type == "f" for cell in cells):
                if cached is None:
                    warnings.append(_FORMULA_WARNING)
                    book = stack.enter_context(
                        closing(
                            load_workbook(
                                BytesIO(data),
                                read_only=True,
                                data_only=True,
                                keep_links=False,
                            )
                        )
                    )
                    book[title].reset_dimensions()
                    cached = iter(book[title].iter_rows())
                while cached_position < position:
                    values = next(cached)
                    cached_position += 1
                for index, cell in enumerate(cells):
                    if cell.data_type == "f":
                        cells[index] = values[index]
            yield cells


def _data_rows(
    rows: Iterator[list[ReadOnlyCell]], width: int
) -> Iterator[list[object]]:
    for row in rows:
        if len(row) > width:
            raise FileProblem("The worksheet has data in a column without a header.")
        values = [_cell_value(cell) for cell in row]
        yield values + [None] * (width - len(values))


def read_xlsx(data: bytes, selection: int | str) -> ImportTable:
    if not DEFUSEDXML:
        raise FileProblem(
            "The XLSX reader is unavailable because XML protection is disabled."
        )
    options: list[str] = []
    try:
        _check_archive(data)
        # openpyxl can include raw cell values in warnings about malformed workbooks.
        with catch_warnings():
            simplefilter("ignore", UserWarning)
            workbook = load_workbook(
                BytesIO(data), read_only=True, data_only=False, keep_links=False
            )
            with ExitStack() as stack:
                stack.callback(workbook.close)
                sheets = [s for s in workbook.worksheets if s.sheet_state == "visible"]
                if len(sheets) > _MAX_WORKSHEETS:
                    raise FileProblem("Workbooks can contain up to 64 worksheets.")
                if not sheets:
                    raise FileProblem("The workbook has no worksheets.")
                options = [sheet.title for sheet in sheets]
                for title in options:
                    _text_size(title)
                selection = _selection_index(selection, options)
                sheet = sheets[selection]
                # The stored dimensions can underreport the actual used cells.
                sheet.reset_dimensions()
                warnings: list[str] = []
                rows = _worksheet_rows(
                    iter(sheet.iter_rows()), data, sheet.title, warnings, stack
                )
                headers = [
                    str(value) if (value := _cell_value(cell)) is not None else ""
                    for cell in next(rows, [])
                ]
                table = _read_table(headers, _data_rows(rows, len(headers)))
                return replace(
                    table, options=options, selection=selection, warnings=warnings
                )
    except FileProblem as exc:
        raise FileProblem(str(exc), options=options) from None
    except Exception:
        raise FileProblem(
            "The XLSX workbook could not be read. Save a fresh copy and try again."
        ) from None
