"""Parse one reviewed snapshot under an elapsed-time and concurrency bound."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import TypeAdapter

from .files import MAX_BYTES, FileProblem, ImportTable
from .portable import PortableReport

PARSER_VERSION = 2
TIMEOUT_SECONDS = 20
MAX_ACTIVE_UPLOADS = 2
_SLOTS = asyncio.Semaphore(MAX_ACTIVE_UPLOADS)
_TABLE = TypeAdapter(ImportTable)
_FAILURE = "The reader could not process this file. Try a smaller, fresh export."
_CONVERSIONS: dict[str, Callable[[str], object]] = {
    "numeric": Decimal,
    "date": date.fromisoformat,
    "timestamp": datetime.fromisoformat,
}
_FORMATS = frozenset({"csv", "tsv", "xlsx", "pdf"})


@dataclass(frozen=True, slots=True)
class Snapshot:
    digest: str
    format: str
    table: ImportTable
    report: PortableReport | None
    v1_digest: str | None = None


def _digest(version: int, kind: str, selection: int, data: bytes) -> str:
    digest = hashlib.sha256(f"etchbi:{version}:{kind}:{selection}:".encode())
    digest.update(data)
    return digest.hexdigest()


def file_format(filename: str) -> str:
    if filename.lower().endswith(".etchbi.json"):
        return "etchbi"
    key = Path(filename).suffix[1:].lower()
    if key not in _FORMATS:
        raise FileProblem("Choose a CSV, TSV, XLSX, digital PDF or .etchbi.json file.")
    return key


def _decode(output: bytes) -> tuple[ImportTable, PortableReport | None]:
    # The parser writes only JSON. No Python objects are deserialized from the child.
    obj = json.loads(output)
    if "error" in obj:
        raise FileProblem(obj["error"], options=obj.get("options"))
    table = _TABLE.validate_python(obj["table"])
    for index, column in enumerate(table.columns):
        convert = _CONVERSIONS.get(column.data_type)
        if convert:
            for row in table.rows:
                if row[index] is not None:
                    row[index] = convert(str(row[index]))
    report = PortableReport.model_validate(obj["report"]) if obj["report"] else None
    return table, report


async def _run_parser(kind: str, selection: int | str, data: bytes) -> bytes:
    # Pass private worksheet names through stdin, never the process list.
    if isinstance(selection, str):
        data = json.dumps(selection, ensure_ascii=False).encode() + b"\n" + data
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        "-m",
        "backend.imports.worker",
        kind,
        "label" if isinstance(selection, str) else str(selection),
        cwd=Path(__file__).resolve().parents[2],
        env={"PYTHONUTF8": "1", "OPENPYXL_LXML": "False", "ETCHBI_IGNORE_DOTENV": "1"},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await process.communicate(data)
        if process.returncode or not output:
            raise FileProblem(_FAILURE)
        return output
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def parse_upload(
    filename: str, data: bytes, selection: int | str = 0
) -> Snapshot:
    kind = file_format(filename)
    if not data or len(data) > MAX_BYTES:
        raise FileProblem("Choose a nonempty file of 10 MiB or less.")
    if isinstance(selection, str):
        valid = 0 < len(selection.encode()) <= 1024 and kind in {"xlsx", "pdf"}
    else:
        valid = 0 <= selection <= 128 and (selection == 0 or kind in {"xlsx", "pdf"})
    if not valid:
        raise FileProblem("Choose an available table or worksheet.")
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS), _SLOTS:
            output = await _run_parser(kind, selection, data)
            table, report = await asyncio.to_thread(_decode, output)
    except FileProblem:
        raise
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        raise FileProblem(_FAILURE) from None
    return Snapshot(
        _digest(PARSER_VERSION, kind, table.selection, data),
        kind,
        table,
        report,
        # Only the original export can establish the headers of a v1 snapshot.
        v1_digest=_digest(1, kind, table.selection, data),
    )
