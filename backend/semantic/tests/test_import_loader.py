"""Black-box tests of the upload worker, including the shared viewer example."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from backend.imports import loader
from backend.imports.files import MAX_BYTES, FileProblem
from backend.imports.metadata import compatible_replacement, provenance, semantic_layer
from backend.imports.portable import read_portable
from backend.semantic.tests.test_import_files import _pdf, _ruled_table, _workbook

EXAMPLE = (
    Path(__file__).resolve().parents[3] / "shared/portable-report/example.etchbi.json"
)


@pytest.mark.asyncio
async def test_viewer_example_reads_the_same_as_the_native_table() -> None:
    snapshot = await loader.parse_upload(EXAMPLE.name, EXAMPLE.read_bytes())
    assert snapshot.report is not None
    assert snapshot.report.grain == "One row per site per day"
    assert snapshot.report.as_of == "2026-11-30"
    assert len(snapshot.report.views) == 6
    rows = snapshot.table.rows
    assert len(rows) == 56
    assert rows[0][0] == date(2026, 11, 16)
    assert sum(int(str(r[3])) for r in rows) == 20932
    assert sum(int(str(r[3])) for r in rows if r[1] == "Cedar") == 8644


@pytest.mark.asyncio
async def test_typed_transport_and_preview_binding() -> None:
    data = (
        b"Amount,ID,Time,Approved\n112.34567890123456789,0002,2026-02-03 12:00:00,true"
    )
    preview = await loader.parse_upload("amount.csv", data)
    assert preview.table.rows == [
        [Decimal("112.34567890123456789"), "0002", datetime(2026, 2, 3, 12), True]
    ]
    assert preview.digest == (await loader.parse_upload("renamed.CSV", data)).digest
    assert preview.digest != (await loader.parse_upload("a.csv", data + b"\n")).digest
    assert preview.digest != (await loader.parse_upload("a.tsv", data)).digest
    workbook = _workbook()
    first, second = await asyncio.gather(
        loader.parse_upload("book.xlsx", workbook, 0),
        loader.parse_upload("book.xlsx", workbook, 1),
    )
    assert first.digest != second.digest
    assert first.table.rows == [["First", 12]]
    assert second.table.options == ["First sheet", "Other sheet"]
    assert second.table.rows[0][0] == "0007"
    assert second.table.rows[0][2] == datetime(2026, 3, 12, 10)
    assert second.table.warnings
    pdf = _pdf(_ruled_table("Apples", 3), _ruled_table("Pears", 8))
    assert (await loader.parse_upload("table.pdf", pdf, 1)).table.rows == [["Pears", 8]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("amount", "rate"),
    [
        ("Revenue $", "Revenue %"),
        ("売上額", "成長率"),
        ("order", "col_order"),
        ("a" * 63 + " USD", "a" * 63 + " EUR"),
    ],
)
async def test_replacement_distinguishes_reordered_headers(
    amount: str, rate: str
) -> None:
    now = datetime(2026, 12, 15, tzinfo=UTC)
    original = await loader.parse_upload(
        "sales.csv", f"{amount},{rate}\n100,25".encode()
    )
    swapped = await loader.parse_upload(
        "sales.csv", f"{rate},{amount}\n25,100".encode()
    )
    old = provenance("Sales", original, now)
    new = provenance("Sales", swapped, now)
    assert old["columns"] == new["columns"]
    assert not compatible_replacement(old, swapped)


@pytest.mark.asyncio
async def test_replacement_checks_label_boundaries_and_types() -> None:
    original = await loader.parse_upload("sales.csv", b"Sales$,%Tax\n100,25")
    source = provenance("Sales", original, datetime(2026, 12, 15, tzinfo=UTC))
    updated = await loader.parse_upload("new.csv", b"Sales$,%Tax\n200,50")
    changed = await loader.parse_upload("new.csv", b"Sales,$%Tax\n200,50")
    text = await loader.parse_upload("new.csv", b"Sales$,%Tax\n200,unknown")
    assert compatible_replacement(source, updated)
    assert not compatible_replacement(source, changed)
    assert not compatible_replacement(source, text)


@pytest.mark.asyncio
async def test_legacy_headers_can_only_be_recovered_from_the_same_export() -> None:
    # Captured from parser v1 for these exact CSV bytes.
    legacy = {
        "version": 1,
        "parser_version": 1,
        "format": "csv",
        # Captured from parser v1 (etchbi domain separator) for these exact CSV bytes.
        "digest": "033e9f9fe1135bd2ae2637481ecabaaa9b522194f82d166808a9a6f3c192c116",
        "columns": [
            {"name": "revenue", "data_type": "bigint"},
            {"name": "revenue_2", "data_type": "bigint"},
        ],
    }
    data = b"Revenue $,Revenue %\n100,25"
    original = await loader.parse_upload("sales.csv", data)
    other_format = await loader.parse_upload("sales.tsv", data)
    updated = await loader.parse_upload("sales.csv", b"Revenue $,Revenue %\n300,20")
    swapped = await loader.parse_upload("sales.csv", b"Revenue %,Revenue $\n25,100")
    assert original.digest != legacy["digest"]
    assert compatible_replacement(legacy, original)
    assert not compatible_replacement(legacy, other_format)
    assert not compatible_replacement(legacy, updated)
    assert not compatible_replacement(legacy, swapped)
    upgraded = {**legacy, "header_digest": original.table.header_digest}
    assert compatible_replacement(upgraded, updated)
    assert not compatible_replacement(upgraded, swapped)


@pytest.mark.asyncio
async def test_reader_does_not_inherit_env_or_forward_errors(monkeypatch) -> None:
    original = asyncio.create_subprocess_exec
    monkeypatch.setenv("ETCHBI_EXAMPLE_SECRET", "should-never-be-forwarded")

    async def start(*args, **kwargs):
        assert "ETCHBI_EXAMPLE_SECRET" not in kwargs["env"]
        assert "DATABASE_URL" not in kwargs["env"]
        assert kwargs["env"]["ETCHBI_IGNORE_DOTENV"] == "1"
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    with pytest.raises(FileProblem, match="complete version 1") as caught:
        await loader.parse_upload("file.etchbi.json", b'{"never-include-in-message":')
    assert "never-include" not in str(caught.value)
    with pytest.raises(FileProblem) as choice:
        await loader.parse_upload("book.xlsx", _workbook(), 4)
    assert choice.value.options == ["First sheet", "Other sheet"]
    with pytest.raises(FileProblem, match="Choose a CSV"):
        await loader.parse_upload("file.etchbi", b"anything")
    with pytest.raises(FileProblem, match="10 MiB"):
        await loader.parse_upload("file.csv", b"x" * (MAX_BYTES + 1))


@pytest.mark.asyncio
async def test_parser_timeout_reaps_the_subprocess(monkeypatch) -> None:
    original = asyncio.create_subprocess_exec
    processes = []

    async def start(*args, **kwargs):
        child = await original(args[0], "-c", "import time; time.sleep(10)", **kwargs)
        processes.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(loader, "TIMEOUT_SECONDS", 0.25)
    with pytest.raises(FileProblem, match="smaller"):
        await loader.parse_upload("tiny.csv", b"data\n1")
    assert len(processes) == 1 and processes[0].returncode is not None


@pytest.mark.parametrize(
    "change",
    [
        {"sql": "unsupported"},
        {"version": True},
        {"columns": ["amount", "amount"]},
        {"as_of": "2025-02-29"},
        {"rows": [[1, {"x": "bad"}]]},
        {"definitions": {"anything": 4}},
        {"definition_keys": {"clicks": "site"}},
        {"views": [{"title": "Value", "type": "number", "y": "missing"}]},
        {"views": [{"title": "Bad", "type": "bar", "y": "clicks"}]},
        {"views": [{"title": "Bad", "type": "number", "y": "site"}]},
        {"views": [{"title": "Bad", "type": "number", "y": "clicks", "sql": "x"}]},
        {"rows": [[2**53, "site", 0, 0, 0]]},
    ],
)
def test_data_only_input(change: dict[str, object]) -> None:
    value = json.loads(EXAMPLE.read_text())
    value.update(change)
    with pytest.raises(FileProblem):
        read_portable(json.dumps(value).encode())


def test_chat_exports_keep_quoted_text_and_explain_broken_json() -> None:
    data = json.loads(EXAMPLE.read_text())
    data["title"] = "Shop “West”"
    raw = json.dumps(data, ensure_ascii=False)
    assert read_portable(raw.encode())[1].title == data["title"]
    broken = raw.replace('"title"', "“title”")
    with pytest.raises(FileProblem, match="straight quotes") as caught:
        read_portable(broken.encode())
    assert data["title"] not in str(caught.value)
    with pytest.raises(FileProblem, match="complete version 1"):
        read_portable(f"```json\n{raw}\n```".encode())


def test_portable_preserves_string_ids_and_maps_reserved_names() -> None:
    value = json.loads(EXAMPLE.read_text())
    value.update(
        columns=["order", "amount"],
        rows=[["10", 1.23], ["", 2.34], [None, 0]],
        definitions={"order": "String key"},
        views=[{"title": "Sales", "type": "bar", "x": "order", "y": "amount"}],
    )
    table, report = read_portable(json.dumps(value).encode())
    assert [r[0] for r in table.rows] == ["10", "", None]
    assert table.columns[0].data_type == "text"
    assert report.views[0].x == "col_order"
    assert report.definitions == {"order": "String key"}
    assert table.columns[0].source_name == "order"
    assert table.rows[1][1] == Decimal("2.34")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "definitions",
    [
        {"order": "Order ID", "col_order": "Shipping sequence"},
        {"col_order": "Shipping sequence", "order": "Order ID"},
        {"col_order": "Shipping sequence"},
    ],
    ids=["column-first", "term-first", "term-only"],
)
async def test_portable_column_alias_does_not_overwrite_a_business_term(
    definitions: dict[str, str],
) -> None:
    data = {
        "version": 1,
        "title": "Orders",
        "as_of": "2026-12-15",
        "columns": ["order"],
        "definitions": definitions,
        "rows": [["001"]],
        "views": [{"title": "Orders", "type": "table"}],
    }
    snapshot = await loader.parse_upload(
        "orders.etchbi.json", json.dumps(data).encode()
    )
    assert snapshot.report is not None
    assert snapshot.report.definitions == definitions
    layer = semantic_layer("Orders", snapshot)
    assert layer["glossary"] == definitions
    assert layer["columns"] == [
        {"name": "col_order", "type": "text", "description": definitions.get("order")}
    ]


@pytest.mark.asyncio
async def test_portable_aliases_can_also_be_column_names() -> None:
    definitions = {
        "order": "Order ID",
        "col_order": "Shipping sequence",
        "col_order_2": "Packing sequence",
    }
    data = {
        "version": 1,
        "title": "Orders",
        "as_of": "2026-12-15",
        "columns": ["order", "col_order"],
        "definitions": definitions,
        "rows": [["001", 3]],
        "views": [{"title": "Orders", "type": "bar", "x": "order", "y": "col_order"}],
    }
    snapshot = await loader.parse_upload(
        "orders.etchbi.json", json.dumps(data).encode()
    )
    assert snapshot.report is not None
    view = snapshot.report.views[0]
    assert (view.x, view.y) == ("col_order", "col_order_2")
    layer = semantic_layer("Orders", snapshot)
    assert layer["glossary"] == definitions
    assert layer["columns"] == [
        {"name": "col_order", "type": "text", "description": "Order ID"},
        {"name": "col_order_2", "type": "bigint", "description": "Shipping sequence"},
    ]


@pytest.mark.parametrize(
    "patch",
    [
        {"denominator": None},
        {"denominator": "missing"},
        {"denominator": "site"},
        {"aggregate": "sum"},
        {"type": "table"},
        {"y": "site"},
        {"denominator": "visits) FROM other_data"},
    ],
)
def test_ratios_bind_two_numeric_columns_only(patch: dict[str, object]) -> None:
    data = json.loads(EXAMPLE.with_name("rates.etchbi.json").read_bytes())
    data["views"][0].update(patch)
    with pytest.raises(FileProblem):
        read_portable(json.dumps(data).encode())


def test_rate_binds_normalized_headings_and_all_missing_inputs() -> None:
    data = json.loads(EXAMPLE.with_name("rates.etchbi.json").read_bytes())
    data["views"][0].update(y="visits", denominator="order")
    data["rows"] = [["Unknown", None, None]]
    table, report = read_portable(json.dumps(data).encode())
    assert report.views[0].denominator == "col_order"
    assert report.views[1].y == "col_order"
    assert [c.data_type for c in table.columns] == ["text", "numeric", "numeric"]


@pytest.mark.asyncio
async def test_named_preview_uses_the_reviewed_index_and_keeps_labels_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = asyncio.create_subprocess_exec
    starts = []

    async def start(*args, **kwargs):
        starts.append(args)
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    data = _workbook()
    named = await loader.parse_upload("review.xlsx", data, "Other sheet")
    assert len(starts) == 1 and "Other sheet" not in str(starts)
    assert named.table.selection == 1
    indexed = await loader.parse_upload("review.xlsx", data, 1)
    assert named == indexed
    assert named.digest != (await loader.parse_upload("review.xlsx", data)).digest
    with pytest.raises(FileProblem, match="Choose") as missing:
        await loader.parse_upload("review.xlsx", data, "Gone")
    assert missing.value.options == ["First sheet", "Other sheet"]
    with pytest.raises(FileProblem, match="Choose"):
        await loader.parse_upload("totals.csv", b"units\n70\n", "Other sheet")
