"""Review a bounded upload, then persist the exact selection an admin approved."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from datetime import date

import asyncpg  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from backend.agents.model_config import ModelSetup, missing_model_setup
from backend.api.middleware.auth import require_workspace_scope
from backend.imports.files import MAX_BYTES, FileProblem, ImportColumn
from backend.imports.loader import MAX_ACTIVE_UPLOADS, Snapshot, parse_upload
from backend.imports.metadata import ImportMode
from backend.imports.portable import Aggregate
from backend.imports.reports import quick_views
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.shared.errors import (
    FileDatasetNotFound,
    ImportStorageError,
    SnapshotConflict,
)
from backend.storage import file_sources
from backend.storage.file_sources import SavedImport

router = APIRouter(
    prefix="/api/workspaces/{workspace_id}/imports",
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
_MAX_REQUEST = MAX_BYTES + 32 * 1024
_ACTIVE_UPLOADS = asyncio.BoundedSemaphore(MAX_ACTIVE_UPLOADS)
_UPLOAD_TIMEOUT = 60
_TOO_LARGE = "Choose a file of 10 MiB or less."


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selection: int = Field(default=0, ge=0, le=128)


class _Preview(_Selection):
    selection_label: str | None = Field(default=None, min_length=1, max_length=1024)


class _Reviewed(_Selection):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


class _New(_Reviewed):
    name: str = Field(min_length=1, max_length=240)
    mode: ImportMode = "ready"
    aggregate: Aggregate | None = None
    x: str | None = Field(default=None, max_length=63)
    y: str | None = Field(default=None, max_length=63)
    denominator: str | None = Field(default=None, max_length=63)


class _Replacement(_Reviewed):
    previous_digest: str = Field(pattern="^[a-f0-9]{64}$")


class _ViewPreview(BaseModel):
    title: str
    type: str


class _ReportPreview(BaseModel):
    title: str
    as_of: str
    source: str | None
    grain: str | None
    summary: str | None
    definitions: dict[str, str]
    views: list[_ViewPreview]


class ImportPreview(BaseModel):
    model_setup: ModelSetup | None = Field(default=None, exclude_if=lambda v: v is None)
    format: str
    digest: str
    selection: int
    options: list[str]
    columns: list[ImportColumn]
    rows: list[list[str | int | bool | None]]
    row_count: int
    warnings: list[str]
    report: _ReportPreview | None


def _cell(value: object) -> str | int | bool | None:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and abs(value) < 2**53:
        return value
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text if len(text) <= 240 else text[:239] + "…"


async def _admit_upload() -> AsyncGenerator[None]:
    # Do not queue entire multipart bodies behind the parser. Admission and
    # acquisition run without suspension while a slot is available.
    if _ACTIVE_UPLOADS.locked():
        raise HTTPException(
            429,
            "Other files are being processed. Try again shortly.",
            headers={"Retry-After": "5"},
        )
    async with _ACTIVE_UPLOADS:
        yield


class _FormReader(MultiPartParser):
    complete = False

    def __init__(self, request: Request) -> None:
        super().__init__(
            request.headers,
            self._bounded_stream(request),
            max_files=1,
            max_fields=8,
            max_part_size=1024,
        )

    async def _bounded_stream(self, request: Request) -> AsyncGenerator[bytes]:
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > _MAX_REQUEST:
                raise HTTPException(413, _TOO_LARGE)
            yield chunk
        # Raise inside parse() so the parser closes even a partial last file.
        if not self.complete:
            raise MultiPartException("The upload ended early.")

    def on_end(self) -> None:
        self.complete = True


async def _receive[T: _Selection](
    request: Request, model: type[T]
) -> tuple[T, Snapshot]:
    headers = request.headers
    if headers.get("x-etchbi-import") != "1":
        # A cross-origin HTML form must not be able to create a Dataset.
        raise HTTPException(403, "Start this upload from EtchBI.")
    if (
        headers.get("content-type", "").partition(";")[0].lower()
        != "multipart/form-data"
    ):
        raise HTTPException(415, "Attach one file for review.")
    try:
        if int(headers.get("content-length", "0")) > _MAX_REQUEST:
            raise HTTPException(413, _TOO_LARGE)
        async with asyncio.timeout(_UPLOAD_TIMEOUT):
            form = await _FormReader(request).parse()
    except TimeoutError:
        raise HTTPException(408, "The file upload timed out. Try again.") from None
    except (MultiPartException, ValueError, LookupError):
        raise HTTPException(
            400, "The upload could not be read. Attach one file."
        ) from None
    try:
        if len(form.multi_items()) != len(form):
            raise HTTPException(400, "Send each field once in a complete upload.")
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            raise HTTPException(422, "Choose one file.")
        if file.size and file.size > MAX_BYTES:
            raise HTTPException(413, _TOO_LARGE)
        fields = {k: v for k, v in form.items() if k != "file"}
        try:
            options = model.model_validate(fields)
        except ValidationError:
            raise HTTPException(
                422, "Check the file selection, name and import options."
            ) from None
        data = await file.read(MAX_BYTES + 1)
    finally:
        await form.close()
    selection: int | str = options.selection
    if isinstance(options, _Preview) and options.selection_label is not None:
        if "selection" in options.model_fields_set:
            raise HTTPException(422, "Choose a selection by name or by index.")
        selection = options.selection_label
    snapshot = await parse_upload(file.filename, data, selection)
    if isinstance(options, _Reviewed) and options.digest != snapshot.digest:
        raise HTTPException(409, "The file or selection changed. Preview it again.")
    return options, snapshot


@contextmanager
def _safe_errors() -> Iterator[None]:
    try:
        yield
    except FileProblem as exc:
        raise HTTPException(
            422, {"message": str(exc), "options": exc.options}
        ) from None
    except FileDatasetNotFound as exc:
        raise HTTPException(404, str(exc)) from None
    except SnapshotConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ImportStorageError as exc:
        raise HTTPException(503, str(exc)) from None
    except (asyncpg.PostgresError, SQLAlchemyError, TimeoutError):
        # Database errors can contain original row values and provisioning SQL.
        raise HTTPException(
            503,
            "File storage is unavailable. Check database permissions and locks.",
        ) from None


@router.post("/preview", dependencies=[Depends(_admit_upload)])
async def preview(
    workspace_id: uuid.UUID, request: Request, response: Response
) -> ImportPreview:
    response.headers["Cache-Control"] = "no-store"
    with _safe_errors():
        _, snapshot = await _receive(request, _Preview)
    table, report = snapshot.table, snapshot.report
    return ImportPreview(
        model_setup=await missing_model_setup(workspace_id),
        format=snapshot.format,
        digest=snapshot.digest,
        selection=table.selection,
        options=table.options,
        columns=table.columns,
        row_count=len(table.rows),
        rows=[[_cell(v) for v in row] for row in table.rows[:5]],
        warnings=table.warnings,
        report=_ReportPreview.model_validate(report, from_attributes=True)
        if report
        else None,
    )


@router.post("", status_code=201, dependencies=[Depends(_admit_upload)])
async def create(workspace_id: uuid.UUID, request: Request) -> SavedImport:
    with _safe_errors():
        fields, snapshot = await _receive(request, _New)
        views = (
            quick_views(
                snapshot.table, fields.aggregate, fields.x, fields.y, fields.denominator
            )
            if fields.aggregate
            else None
        )
        return await file_sources.create(
            workspace_id,
            request.state.user_id,
            fields.name,
            snapshot,
            fields.mode,
            quick_report=views,
        )


@router.put("/{dataset_id}", dependencies=[Depends(_admit_upload)])
async def replace(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, request: Request
) -> SavedImport:
    with _safe_errors():
        fields, snapshot = await _receive(request, _Replacement)
        return await file_sources.replace(
            workspace_id,
            request.state.user_id,
            dataset_id,
            fields.previous_digest,
            snapshot,
        )


@router.delete("/{dataset_id}", status_code=204)
async def remove(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, request: Request
) -> None:
    with _safe_errors():
        await file_sources.remove(
            workspace_id,
            request.state.user_id,
            dataset_id,
            request.headers.get("x-etchbi-digest", ""),
        )
