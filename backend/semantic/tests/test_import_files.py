"""Synthetic inputs for the in-memory file readers."""

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook  # type: ignore[import-untyped]

from backend.imports.files import (
    MAX_BYTES,
    FileProblem,
    ImportColumn,
    read_file,
    read_rows,
)


def test_delimited_file_preserves_text_and_infers_lossless_types() -> None:
    data = (
        "\ufeffPostal Code,Count,Amount,Enabled,Day,Logged At,Notes\r\n"
        '00123,42,0.10000000000000000001,TRUE,2026-03-12,2026-03-12T04:05:06,"A, B\r\n'
        'on another line"\r\n'
        "45678,-5,2,false,2026-03-13,2026-03-13 04:05:06,\r\n"
    ).encode()
    table = read_file("sample.CSV", data)
    assert table.columns == [
        ImportColumn("postal_code", "text"),
        ImportColumn("count", "bigint"),
        ImportColumn("amount", "numeric"),
        ImportColumn("enabled", "boolean"),
        ImportColumn("day", "date"),
        ImportColumn("logged_at", "timestamp"),
        ImportColumn("notes", "text"),
    ]
    assert table.rows == [
        [
            "00123",
            42,
            Decimal("0.10000000000000000001"),
            True,
            date(2026, 3, 12),
            datetime(2026, 3, 12, 4, 5, 6),
            "A, B\r\non another line",
        ],
        [
            "45678",
            -5,
            Decimal("2"),
            False,
            date(2026, 3, 13),
            datetime(2026, 3, 13, 4, 5, 6),
            None,
        ],
    ]
    assert isinstance(table.rows[1][2], Decimal)


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("table.csv", '\ufeffProduct, label;Units\n"One; two";3\n'),
        ("table.tsv", '\ufeffProduct, label\tUnits\n"One; two"\t3\n'),
    ],
)
def test_delimiters_handle_quoted_punctuation(filename: str, data: str) -> None:
    table = read_file(filename, data.encode())
    assert table.columns == [
        ImportColumn("product_label", "text"),
        ImportColumn("units", "bigint"),
    ]
    assert table.rows == [["One; two", 3]]


def test_normalized_names_are_unique_after_truncation_and_reserved_word_handling() -> (
    None
):
    names = [
        "Résumé",
        "Resume",
        "Resume_2",
        "123 Qté",
        "select",
        "ctid",
        "产品",
        "a" * 90,
    ]
    names.append("a" * 89 + "z")
    table = read_rows(names, [[None] * len(names)])
    assert [column.name for column in table.columns] == [
        "resume",
        "resume_2",
        "resume_2_2",
        "col_123_qte",
        "col_select",
        "col_ctid",
        "column_7",
        "a" * 63,
        "a" * 61 + "_2",
    ]
    assert [column.data_type for column in table.columns] == ["text"] * len(names)


def test_read_rows_preserves_ambiguous_and_unrepresentable_values() -> None:
    headers = [
        "Integer",
        "Overflow",
        "ID",
        "Timestamp",
        "Invalid date",
        "Mixed",
        "Blank",
    ]
    table = read_rows(
        headers,
        [
            [
                -(2**63),
                "9223372036854775808",
                "007",
                "2026-03-12T04:05:06Z",
                "2026-02-29",
                1,
                "",
            ],
            [2**63 - 1, 1.25, "7", datetime(2026, 3, 12, tzinfo=UTC), None, " 1", None],
        ],
    )
    assert [column.data_type for column in table.columns] == [
        "bigint",
        "numeric",
        "text",
        "text",
        "text",
        "text",
        "text",
    ]
    assert table.rows == [
        [
            -(2**63),
            Decimal("9223372036854775808"),
            "007",
            "2026-03-12T04:05:06Z",
            "2026-02-29",
            "1",
            None,
        ],
        [
            2**63 - 1,
            Decimal("1.25"),
            "7",
            "2026-03-12T00:00:00+00:00",
            None,
            " 1",
            None,
        ],
    ]
    assert read_rows(["Number"], [["1e-8"]]).rows == [[Decimal("1e-8")]]
    assert read_rows(["ID"], [["00.1"], ["1e9999"], ["-0"]]).rows == [
        ["00.1"],
        ["1e9999"],
        ["-0"],
    ]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"Target,Other\n\xff,1", "UTF-8"),
        (b'Target,Other\n"confidential\n', "invalid quoting"),
        (b'Target,Other\n"confidential"bad,2\n', "invalid quoting"),
        (b"Target,Other\nconfidential\n", "same number of cells"),
        (b"Target,Other\nconfidential,2,3\n", "same number of cells"),
        (b"Target, \nconfidential,2\n", "header row"),
        (b"Target,Other\n\n", "data row"),
        (b"Target\nconfidential\x00\n", "invalid text"),
    ],
)
def test_delimited_errors_are_safe(data: bytes, message: str) -> None:
    with pytest.raises(FileProblem, match=message) as error:
        read_file("private-filename.csv", data)
    assert "confidential" not in str(error.value)
    assert "private-filename" not in str(error.value)


def test_resource_limits() -> None:
    with pytest.raises(FileProblem, match="10 MiB"):
        read_file("table.csv", b"a" * (MAX_BYTES + 1))
    with pytest.raises(FileProblem, match="128 columns"):
        read_file("table.csv", b"a," * 128 + b"b\n")
    with pytest.raises(FileProblem, match="50,000 rows"):
        read_file("table.csv", b"Header\n" + b"1\n" * 50_001)
    with pytest.raises(FileProblem, match="500,000 cells"):
        read_rows(["Col"] * 128, [[None] * 128] * 3_907)
    with pytest.raises(FileProblem, match="32 KiB"):
        read_rows(["Col"], [["á" * 16_385]])
    with pytest.raises(FileProblem, match="10 MiB of cell text"):
        read_rows(["Col"], [["á" * 16_384]] * 321)


def test_unsupported_file_and_invalid_selection() -> None:
    with pytest.raises(FileProblem, match="CSV, TSV, XLSX or PDF"):
        read_file("old.xls", b"data")
    for selection in (-1, 1, True):
        with pytest.raises(FileProblem, match="available table"):
            read_file("one.csv", b"a\n1", selection)


def _workbook() -> bytes:
    workbook = Workbook()
    first = workbook.active
    first.title = "First sheet"
    first.append(["Name", "Value"])
    first.append(["First", 12])
    second = workbook.create_sheet("Other sheet")
    second.append(["Code", "Date", "Updated", "Check", "Calculated", "Note"])
    second.append(
        [7, date(2026, 3, 12), datetime(2026, 3, 12, 10), True, "=1+2", "spare"]
    )
    second.append([8, date(2026, 3, 13), None, False])
    second["A2"].number_format = "0000"
    second["A3"].number_format = "0000"
    with BytesIO() as result:
        workbook.save(result)
        workbook.close()
        return result.getvalue()


def test_workbook_selects_one_sheet_and_leaves_formulas_empty() -> None:
    data = _workbook()
    default = read_file("workbook.xlsx", data)
    assert default.rows == [["First", 12]]
    assert default.warnings == []
    selected = read_file("workbook.xlsx", data, 1)
    assert selected.options == ["First sheet", "Other sheet"]
    assert selected.selection == 1
    assert [column.data_type for column in selected.columns] == [
        "text",
        "date",
        "timestamp",
        "boolean",
        "text",
        "text",
    ]
    assert selected.rows == [
        ["0007", date(2026, 3, 12), datetime(2026, 3, 12, 10), True, None, "spare"],
        ["0008", date(2026, 3, 13), None, False, None, None],
    ]
    assert any("Formula cells" in warning for warning in selected.warnings)


def _rewrite_sheet(data: bytes, before: bytes, after: bytes) -> bytes:
    with BytesIO() as result, ZipFile(BytesIO(data)) as source:
        with ZipFile(result, "w", ZIP_DEFLATED) as archive:
            for name in source.namelist():
                contents = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    assert before in contents
                    contents = contents.replace(before, after, 1)
                archive.writestr(name, contents)
        return result.getvalue()


def test_workbook_ignores_incorrect_used_cell_dimensions() -> None:
    data = _rewrite_sheet(_workbook(), b'ref="A1:B2"', b'ref="A1:A1"')
    table = read_file("workbook.xlsx", data)
    assert table.rows == [["First", 12]]


def test_workbook_rejects_unsafe_xml_and_archive_expansion() -> None:
    data = _rewrite_sheet(
        _workbook(),
        b"<worksheet",
        b'<!DOCTYPE worksheet [<!ENTITY private "confidential">]><worksheet',
    )
    with pytest.raises(FileProblem, match="could not be read") as error:
        read_file("workbook.xlsx", data)
    assert "confidential" not in str(error.value)
    with BytesIO() as result:
        with ZipFile(result, "w", ZIP_DEFLATED) as archive:
            with archive.open("xl/worksheets/sheet1.xml", "w") as part:
                for _ in range(41):
                    part.write(b" " * (1024 * 1024))
        data = result.getvalue()
    assert len(data) < MAX_BYTES
    with pytest.raises(FileProblem, match="after decompression"):
        read_file("workbook.xlsx", data)


def _pdf(*pages: bytes, encryption: bool = False) -> bytes:
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [".encode()
        + b" ".join(f"{4 + 2 * i} 0 R".encode() for i in range(len(pages)))
        + b"] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for content in pages:
        stream_id = len(objects) + 2
        objects.extend(
            [
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300]"
                b" /Resources << /Font << /F1 3 0 R >> >>"
                + f" /Contents {stream_id} 0 R >>".encode(),
                f"<< /Length {len(content)} >>\nstream\n".encode()
                + content
                + b"\nendstream",
            ]
        )
    trailer = b""
    if encryption:
        objects.append(b"<< /Filter /FixtureEncryption >>")
        trailer = f" /Encrypt {len(objects)} 0 R".encode()
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    startxref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R".encode()
        + trailer
        + f" >>\nstartxref\n{startxref}\n%%EOF\n".encode(),
    )
    return bytes(pdf)


def _text(value: str, x: int = 20, y: int = 260) -> bytes:
    return f"BT /F1 12 Tf {x} {y} Td ({value}) Tj ET\n".encode()


def _ruled_table(label: str, value: int) -> bytes:
    return (
        b"10 240 m 210 240 l S\n10 210 m 210 210 l S\n10 180 m 210 180 l S\n"
        b"10 180 m 10 240 l S\n110 180 m 110 240 l S\n210 180 m 210 240 l S\n"
        + _text("Item", 20, 220)
        + _text("Units", 120, 220)
        + _text(label, 20, 190)
        + _text(str(value), 120, 190)
    )


def test_pdf_exposes_selectable_tables_and_page_text() -> None:
    data = _pdf(_ruled_table("Apples", 3), _ruled_table("Pears", 8))
    table = read_file("table.pdf", data, 1)
    assert table.options == [
        "Page 1, table 1",
        "Page 2, table 1",
        "Page text (one row per page)",
    ]
    assert table.selection == 1
    assert table.columns == [
        ImportColumn("item", "text"),
        ImportColumn("units", "bigint"),
    ]
    assert table.rows == [["Pears", 8]]
    assert read_file("table.pdf", data).rows == [["Apples", 3]]
    text = read_file("table.pdf", data, 2)
    assert text.columns == [
        ImportColumn("page", "bigint"),
        ImportColumn("text", "text"),
    ]
    assert text.rows == [[1, "Item Units\nApples 3"], [2, "Item Units\nPears 8"]]


def test_pdf_falls_back_to_text_and_preserves_page_numbers() -> None:
    data = _pdf(b"", _text("00123"), _text("Digital document"))
    table = read_file("document.pdf", data)
    assert table.options == ["Page text (one row per page)"]
    assert table.rows == [[2, "00123"], [3, "Digital document"]]
    assert table.warnings == ["Pages without selectable text were skipped."]
    number = read_file("document.pdf", _pdf(_text("123")))
    assert number.columns[-1] == ImportColumn("text", "text")
    assert number.rows == [[1, "123"]]


def test_pdf_uses_text_when_table_detection_would_exceed_its_budget() -> None:
    drawings = b"".join(
        (
            f"{position} 10 m {position} 210 l S\n10 {position} m 210 {position} l S\n"
        ).encode()
        for position in range(10, 211, 4)
    )
    table = read_file("dense.pdf", _pdf(drawings + _text("Digital document")))
    assert table.rows == [[1, "Digital document"]]
    assert any("Table extraction was limited" in warning for warning in table.warnings)


def test_pdf_reports_unsupported_and_oversized_inputs() -> None:
    with pytest.raises(FileProblem, match="Scanned PDFs"):
        read_file("scan.pdf", _pdf(b"10 10 40 40 re f"))
    with pytest.raises(FileProblem, match="Encrypted PDFs"):
        read_file("encrypted.pdf", _pdf(_text("Secret"), encryption=True))
    with pytest.raises(FileProblem, match="could not be read") as error:
        read_file("private-filename.pdf", b"%PDF-1.4\nconfidential")
    assert "private-filename" not in str(error.value)
    assert "confidential" not in str(error.value)
    with pytest.raises(FileProblem, match="up to 50 pages"):
        read_file("long.pdf", _pdf(*([b""] * 51)))


def test_workbook_cached_formula_result_is_read_without_evaluation() -> None:
    data = _rewrite_sheet(_workbook(), b"<v>12</v>", b"<f>1+2</f><v>9</v>")
    selected = read_file("saved.xlsx", data)
    assert selected.rows == [["First", 9]]
    assert "last saved results" in selected.warnings[0]


def test_empty_cover_sheet_does_not_block_other_visible_sheets() -> None:
    workbook = Workbook()
    workbook.active.title = "Cover"
    workbook.create_sheet("Private").sheet_state = "hidden"
    data = workbook.create_sheet("Items")
    data.append(["Product", "Units"])
    data.append(["Apples", 3])
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    with pytest.raises(FileProblem) as problem:
        read_file("book.xlsx", output.getvalue())
    assert problem.value.options == ["Cover", "Items"]
    selected = read_file("book.xlsx", output.getvalue(), 1)
    assert selected.rows == [["Apples", 3]]
    assert selected.options == ["Cover", "Items"]


@pytest.mark.parametrize("reverse", [False, True])
def test_replacement_resolves_same_schema_sheets_by_exact_name(reverse: bool) -> None:
    book = Workbook()
    book.remove(book.active)
    sheets = [("Archive", 1045), ("0", 70)]
    if reverse:
        sheets.reverse()
    for title, units in sheets:
        tab = book.create_sheet(title)
        tab.append(["Units"])
        tab.append([units])
    book.create_sheet("Private").sheet_state = "hidden"
    stream = BytesIO()
    book.save(stream)
    book.close()

    data = stream.getvalue()
    selected = read_file("report.xlsx", data, "0")
    assert selected.rows == [[70]]
    assert selected.options[selected.selection] == "0"
    assert read_file("report.xlsx", data, 0).rows == [[sheets[0][1]]]
    for missing in ("Private", "Gone", "archive"):
        with pytest.raises(FileProblem, match="Choose") as error:
            read_file("report.xlsx", data, missing)
        assert error.value.options == [title for title, _ in sheets]


def test_replacement_finds_pdf_text_after_table_order_changes() -> None:
    first = _pdf(_ruled_table("Apples", 3), _ruled_table("Pears", 8))
    second = _pdf(_ruled_table("Grapes", 5))
    ordered = read_file("report.pdf", first, 1)
    label = ordered.options[1]
    assert read_file("report.pdf", first, label) == ordered
    pages = read_file("report.pdf", second, ordered.options[-1])
    assert pages.selection == 1
    assert "Grapes" in str(pages.rows[0][1])
    with pytest.raises(FileProblem, match="Choose") as error:
        read_file("report.pdf", second, label)
    assert error.value.options == pages.options
