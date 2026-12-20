"""Opt-in single-Dataset tools. The caller supplies live authorization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import sqlalchemy as sa
from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy.ext.asyncio import AsyncSession

from backend.mcp_server.analysis_query import AnalysisError as AnalysisError
from backend.mcp_server.analysis_query import (
    Analyze,
    Describe,
    Fields,
    Recipe,
    Source,
    aggregate,
    available_fields,
    date_bounds,
    measure_keys,
)
from backend.mcp_server.analysis_report import CreateReport, existing_draft, save_draft
from backend.mcp_server.rates import Rate, RateUnavailable, summarize
from backend.models.schema import Dataset, datasets_table
from backend.query.display_values import with_display
from backend.query.period_slots import slots_in
from backend.query.pool import shared_customer_pool
from backend.reports.result_cache import (
    MAX_CACHED_ROWS,
    PinRefreshResultTooLargeError,
    bounded_rows,
)
from backend.reports.view_run import run_view
from backend.shared.db import metadata_session
from backend.shared.errors import (
    RowLimitExceeded,
    SampleDatasetRestriction,
    StatementTimeout,
)
from backend.storage.mcp_access import McpAccessDenied, McpPrincipal

_MAX_ROWS = 200
_DEFINITIONS: dict[str, tuple[type[Describe], str]] = {
    "describe_dataset": (
        Describe,
        "Discover approved Dataset columns and metrics before computing "
        "new values. Use a dataset_id from list_datasets. Returns number, category "
        "and date columns, the reporting_date column and its actual first and last "
        "dates, when available. Bounds do not imply every day has data.",
    ),
    "analyze_dataset": (
        Analyze,
        "Compute totals, rates or grouped values directly from one Dataset. Use "
        'describe_dataset for names, units and dates. Use {"op":"metric","name":"…"} '
        "for approved metrics and limit for ranked groups. Examples include "
        '[{"op":"sum","column":"orders"},{"op":"ratio","numerator":"returns",'
        '"denominator":"orders"}] with group_by ["region"]. Omit group_by for '
        "overall values. Each ratio also returns rates with its two sums, weighted "
        "percent and separate highest_numerator and highest_rate. Group by a date "
        "and a category for daily comparisons. At most 200 groups. Empty means "
        "there were no matching rows.",
    ),
    "create_private_report": (
        CreateReport,
        "Save a new refreshable private draft Report in EtchBI. Use the same "
        "date_range and filters for all views. Give each view a title and the "
        "measures and optional group_by from analyze_dataset. One measure makes "
        'a number, bars by category or a daily line. Use op "metric" for approved '
        "metrics, compare_previous: true for headline KPIs and limit for ranked bars. "
        "Automatic layout puts KPIs first, pairs bars and ends with tables. Optional "
        "layout rows contain tiles with zero-based view index and span (12 per row). "
        "Multiple measures, two "
        "groups or many categories make a table. Returns a link to the draft. "
        "Identical requests reuse it. Never publishes, shares or edits existing work.",
    ),
}
TOOLS: list[dict[str, Any]] = [
    {
        "name": name,
        "description": description,
        "inputSchema": model.model_json_schema(),
        "annotations": {
            "title": name.replace("_", " ").capitalize(),
            "readOnlyHint": model is not CreateReport,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }
    for name, (model, description) in _DEFINITIONS.items()
]


class Authorize(Protocol):
    async def __call__(
        self,
        session: AsyncSession,
        principal: McpPrincipal,
        dataset_id: UUID,
        *,
        draft: bool = False,
    ) -> None: ...


@dataclass(frozen=True)
class _Request:
    principal: McpPrincipal
    dataset_id: UUID
    authorize: Authorize
    draft: bool = False

    async def check(self, session: AsyncSession) -> None:
        await self.authorize(session, self.principal, self.dataset_id, draft=self.draft)

    async def source(self, session: AsyncSession, *, lock: bool = False) -> Source:
        await self.check(session)
        d = datasets_table.c
        scope = (
            d.workspace_id == self.principal.workspace_id,
            d.id == self.dataset_id,
            d.soft_deleted_at.is_(None),
        )
        if lock:
            # A concurrent file replacement may be holding the Dataset lock.
            # Its revision lives in another table. Read that in a new statement
            # after acquiring the lock, with a fresh READ COMMITTED snapshot.
            locked = sa.select(d.id).where(*scope).with_for_update(read=True)
            if await session.scalar(locked) is None:
                raise McpAccessDenied()
        statement = sa.select(
            d.connection_id,
            Dataset.engine.label("engine"),
            d.schema_name,
            d.table_name,
            d.schema_version,
            d.semantic_layer,
            d.drift_summary,
            Dataset.file_source["revision"].astext.label("file_revision"),
        ).where(*scope)
        row = (await session.execute(statement)).mappings().one_or_none()
        if row is None or row["engine"] is None:
            raise McpAccessDenied()
        return Source(**row)

    async def read(
        self, source: Source, recipe: Recipe, *, limit: int | None = _MAX_ROWS
    ) -> list[dict[str, object]]:
        # Release any authorization locks before waiting on the customer database.
        async with metadata_session() as session:
            await self.check(session)
        ran = await run_view(
            recipe,
            workspace_id=self.principal.workspace_id,
            connection_id=source.connection_id,
            dataset_id=self.dataset_id,
            dialect=source.dialect,
            pool=shared_customer_pool(),
            anchor=None,
            purpose="mcp_analysis",
            # Fetch one extra group to detect overflow. Never save a truncated recipe.
            transform=(lambda sql: f"{sql} LIMIT {limit + 1}")
            if limit and not recipe.limited
            else None,
        )
        async with metadata_session() as session:
            if await self.source(session) != source:
                raise AnalysisError("The Dataset changed. Call describe_dataset again.")
        if limit and len(ran.rows) > limit:
            raise AnalysisError(
                f"Choose a narrower selection with at most {limit} groups."
            )
        return bounded_rows(ran.rows)

    async def fields(self, source: Source) -> Fields:
        if slots_in(source.relation):
            raise AnalysisError("Ask an admin to review the Dataset name.")
        sql = source.dialect.adapter.columns_sql(source.schema_name, source.table_name)
        return available_fields(
            source, await self.read(source, Recipe(sql), limit=None)
        )


def _comparisons(
    args: Analyze, recipe: Recipe, rows: list[dict[str, object]], fields: Fields
) -> list[dict[str, Any]]:
    if not recipe.rate_columns or not rows:
        return []
    groups = args.group_by.copy()
    split = None
    if len(groups) == 2:
        split = next((k for k in groups if fields.kinds[k] == "date"), groups[0])
        groups.remove(split)
    components = [
        {
            **{key: row[key] for key in args.group_by},
            **{name: row.pop(alias) for name, alias in recipe.rate_columns},
        }
        for row in rows
    ]
    results = []
    for measure in args.measures:
        if measure.op != "ratio":
            continue
        rate = Rate(
            numerator=measure.numerator,
            denominator=measure.denominator,
            group_by=groups[0] if groups else None,
            split_by=split,
        )
        try:
            results.append(summarize(components, rate))
        except RateUnavailable as exc:
            # The requested SQL rows stay available even at numeric extremes.
            results.append({**rate.model_dump(exclude_none=True), "reason": str(exc)})
    return results


async def _dispatch(request: _Request, args: Describe) -> dict[str, Any]:
    async with metadata_session() as session:
        source = await request.source(session)
        if isinstance(args, CreateReport):
            prior = await existing_draft(session, request.principal, args)
            if prior is not None:
                await request.check(session)
                return prior
    fields = await request.fields(source)
    if isinstance(args, CreateReport):
        results = []
        for view in args.views:
            recipe = aggregate(source, fields, args, view)
            rows = await request.read(source, recipe, limit=MAX_CACHED_ROWS)
            if not rows:
                raise AnalysisError(
                    "No rows to save. Check the date range and filters."
                )
            results.append((recipe, rows))
        async with metadata_session() as session, session.begin():
            if await request.source(session, lock=True) != source:
                raise AnalysisError("The Dataset changed. Call describe_dataset again.")
            result = await save_draft(
                session, request.principal, args, source, fields, results
            )
            await request.check(session)
            return result
    if isinstance(args, Analyze):
        recipe = aggregate(source, fields, args, args)
        rows = await request.read(source, recipe)
        rates = _comparisons(args, recipe, rows, fields)
        formats = measure_keys(args, fields)
        units = {}
        for key, measure in zip(formats, args.measures, strict=True):
            if measure.op == "metric":
                units[key] = fields.metrics[key].units
            elif measure.op == "sum":
                units[key] = fields.units[key]
            else:
                units[key] = {"format": formats[key]}
        return {
            **({"rates": rates} if rates else {}),
            **args.model_dump(mode="json"),
            "status": "current" if rows else "empty",
            "units": units,
            "rows": with_display(
                rows,
                {
                    k: "count" if v == "integer" else v
                    for k, v in formats.items()
                    if v != "number"
                },
            ),
        }
    bounds = None
    if fields.reporting_date:
        dates = await request.read(source, date_bounds(source, fields.reporting_date))
        if dates and dates[0]["first_day"] is not None:
            bounds = {"start": dates[0]["first_day"], "end": dates[0]["last_day"]}
    return {
        "dataset_id": str(request.dataset_id),
        "columns": [{"name": k, "type": v} for k, v in fields.kinds.items()],
        "units": fields.units,
        "metrics": [
            {
                "name": name,
                "description": m.description,
                "aggregation": m.aggregation,
                **m.units,
            }
            for name, m in fields.metrics.items()
        ],
        "reporting_date": fields.reporting_date,
        "date_range": bounds,
    }


async def dispatch(
    principal: McpPrincipal,
    name: str,
    arguments: dict[str, Any] | None,
    *,
    authorize: Authorize,
) -> dict[str, Any]:
    if name not in _DEFINITIONS:
        raise AnalysisError("Unknown tool.")
    model, _ = _DEFINITIONS[name]
    try:
        args = model.model_validate(arguments)
    except ValidationError:
        # Even the key of an unexpected argument may contain sensitive data.
        raise AnalysisError(
            "Check the tool fields, dates and measure options."
        ) from None
    try:
        request = _Request(
            principal, args.dataset_id, authorize, isinstance(args, CreateReport)
        )
        response: dict[str, Any] = to_jsonable_python(await _dispatch(request, args))
        return response
    except (McpAccessDenied, AnalysisError):
        raise
    except (RowLimitExceeded, PinRefreshResultTooLargeError, StatementTimeout):
        raise AnalysisError("Narrow the date range or filter by category.") from None
    except SampleDatasetRestriction:
        raise AnalysisError("Choose a Dataset that supports saved Reports.") from None
    except Exception:
        # Database, driver and ORM details must never reach the assistant.
        raise AnalysisError(
            "Could not complete this request. Check Dataset availability and retry."
        ) from None
