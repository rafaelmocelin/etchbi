"""Select a ruled table or the text of a digital PDF."""

from dataclasses import replace
from io import BytesIO

from pdfminer.pdfdocument import PDFEncryptionError
from pdfminer.pdfpage import PDFPage
from pdfplumber.page import Page
from pdfplumber.pdf import PDF
from pdfplumber.utils.exceptions import PdfminerException

from .files import (
    FileProblem,
    ImportColumn,
    ImportTable,
    _column_names,
    _read_table,
    _selection_index,
)

_MAX_PAGES = 50
_MAX_PAGE_OBJECTS = 50_000
_MAX_CHARACTERS = 500_000
_MAX_TABLES = 128
_MAX_EDGES = 1_000
_MAX_EDGE_PAIRS = 2_500
_PAGE_TEXT = "Page text (one row per page)"
_ENCRYPTED = "Encrypted PDFs are unsupported. Choose an unencrypted copy."
_UNREADABLE = "The PDF could not be read. Save a fresh digital copy and try again."


def _can_find_tables(page: Page) -> bool:
    # pdfplumber checks intersections between vertical and horizontal edges,
    # then searches the resulting intersections for cells.
    edges = page.edges
    vertical = sum(edge["orientation"] == "v" for edge in edges)
    horizontal = sum(edge["orientation"] == "h" for edge in edges)
    return len(edges) <= _MAX_EDGES and vertical * horizontal <= _MAX_EDGE_PAIRS


def _read_pages(pdf: PDF, selection: int | str) -> ImportTable:
    options: list[str] = []
    text_rows: list[list[object]] = []
    selected: ImportTable | None = None
    warnings: list[str] = []
    characters = 0
    skipped_tables = False
    page_number = 0
    for page_number, source_page in enumerate(PDFPage.create_pages(pdf.doc), 1):
        if page_number > _MAX_PAGES:
            raise FileProblem("PDFs can contain up to 50 pages.")
        page = Page(pdf, source_page, page_number=page_number)
        try:
            characters += len(page.chars)
            if (
                characters > _MAX_CHARACTERS
                or sum(map(len, page.objects.values())) > _MAX_PAGE_OBJECTS
            ):
                raise FileProblem(
                    "The PDF contains too much text or drawing detail to import."
                )
            page_text = page.extract_text()
            if not page_text.strip():
                continue
            text_rows.append([page_number, page_text])
            if not _can_find_tables(page):
                skipped_tables = True
                continue
            for table_number, table in enumerate(page.find_tables(), 1):
                raw_rows = table.extract()
                if len(raw_rows) < 2:
                    continue
                headers = [value or "" for value in raw_rows[0]]
                try:
                    _column_names(headers)
                except FileProblem:
                    skipped_tables = True
                    continue
                if len(options) >= _MAX_TABLES:
                    raise FileProblem("The PDF contains more than 128 tables.")
                label = f"Page {page_number}, table {table_number}"
                if selection in (len(options), label):
                    selected = _read_table(headers, raw_rows[1:])
                options.append(label)
        finally:
            page.close()
    if not page_number:
        raise FileProblem(_UNREADABLE)
    if not text_rows:
        raise FileProblem(
            "The PDF has no selectable text. Scanned PDFs are unsupported."
        )
    options.append(_PAGE_TEXT)
    selection = _selection_index(selection, options)
    if skipped_tables:
        warnings.append(
            "Table extraction was limited on some pages. Page text is available."
        )
    if selected is None:
        if len(text_rows) < page_number:
            warnings.append("Pages without selectable text were skipped.")
        text = _read_table(["page", "text"], text_rows)
        # A page consisting of a single number or date is still document text.
        selected = replace(
            text,
            columns=[text.columns[0], ImportColumn("text", "text")],
            rows=text_rows,
        )
    return replace(selected, options=options, selection=selection, warnings=warnings)


def read_pdf(data: bytes, selection: int | str) -> ImportTable:
    if not data.startswith(b"%PDF-"):
        raise FileProblem(_UNREADABLE)
    try:
        with BytesIO(data) as stream:
            pdf = PDF(stream, stream_is_external=True, strict_metadata=True)
            if pdf.doc.encryption is not None:
                raise FileProblem(_ENCRYPTED)
            return _read_pages(pdf, selection)
    except FileProblem:
        raise
    except PdfminerException as error:
        if error.args and isinstance(error.args[0], PDFEncryptionError):
            raise FileProblem(_ENCRYPTED) from None
        raise FileProblem(_UNREADABLE) from None
    except PDFEncryptionError:
        raise FileProblem(_ENCRYPTED) from None
    except Exception:
        raise FileProblem(_UNREADABLE) from None
