"""A hand-authored sample Report, with ordinary versioned refresh recipes.

No model is called and no model Reading is invented. The initial retained results
come from the installed sample table; all subsequent reads use the usual Pin path.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from backend.evaluation.model_check.data import TABLE, quoted_relation
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.models.schema import Dashboard, dashboards_table, datasets_table
from backend.query.period_slots import FixedPeriod, fill_slots, resolve_window
from backend.reports.persist import LayoutHint, persist_pin_in_session
from backend.shared.errors import SampleDataError
from backend.storage.pins import PinDraft
from backend.widgets.from_result import widget_from_result
from backend.widgets.registry import CATALOG_VERSION

_NAMESPACE = uuid.UUID("3a1c41ce-fc71-4cde-8f2c-6c9d7e424db6")
_LOCK_KEY = 120171
SAMPLE_REPORT_TITLE = "Sample performance report"
SAMPLE_PERIOD = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
_RELATION = quoted_relation(MODEL_CHECK_SCHEMA)
SAMPLE_REVENUE_SQL = "cpa + rs + sls + adj"


def sample_report_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, str(workspace_id))


def _views() -> list[tuple[str, str, dict[str, object], LayoutHint]]:
    current = "date >= {{period_start}} AND date < {{period_end}}"
    previous = "date >= {{previous_start}} AND date < {{previous_end}}"
    return [
        (
            "Revenue (USD)",
            f"SELECT SUM({SAMPLE_REVENUE_SQL}) FILTER (WHERE {current}) AS revenue, "
            f"SUM({SAMPLE_REVENUE_SQL}) FILTER (WHERE {previous}) AS previous "
            f"FROM {_RELATION}",
            {
                "type": "number",
                "y": ["revenue"],
                "compare": "previous",
                "y_format": "currency",
            },
            LayoutHint(w=6, h=6, x=0, y=0),
        ),
        (
            "First-time deposits",
            f"SELECT SUM(ftd) FILTER (WHERE {current}) AS deposits, "
            f"SUM(ftd) FILTER (WHERE {previous}) AS previous FROM {_RELATION}",
            {"type": "number", "y": ["deposits"], "compare": "previous"},
            LayoutHint(w=6, h=6, x=6, y=0),
        ),
        (
            "Daily revenue (USD)",
            f"SELECT date, SUM({SAMPLE_REVENUE_SQL}) AS revenue FROM {_RELATION} "
            f"WHERE {current} GROUP BY date ORDER BY date",
            {"type": "line", "x": "date", "y": ["revenue"], "y_format": "currency"},
            LayoutHint(w=12, h=10, x=0, y=6),
        ),
        (
            "First-time deposits by operator",
            f"SELECT operator, SUM(ftd) AS deposits FROM {_RELATION} "
            f"WHERE {current} GROUP BY operator ORDER BY deposits DESC, operator",
            {"type": "bar", "x": "operator", "y": ["deposits"]},
            LayoutHint(w=12, h=10, x=0, y=16),
        ),
    ]


async def provision_sample_report(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, *, database_url: str
) -> uuid.UUID | None:
    """Seed once; never replace an edited, archived or deleted sample Report.

    The explicit URL matches the provisioning caller, including CLI overrides.
    A single transaction serializes seeders and writes all Pins and versions.
    """
    report_id = sample_report_id(workspace_id)
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(
                sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY}
            )
            existing = await session.scalar(
                sa.select(dashboards_table.c.id).where(
                    dashboards_table.c.workspace_id == workspace_id,
                    dashboards_table.c.id == report_id,
                )
            )
            if existing is not None:
                return report_id
            dataset = (
                await session.execute(
                    sa.select(datasets_table).where(
                        datasets_table.c.workspace_id == workspace_id,
                        datasets_table.c.id == dataset_id,
                        datasets_table.c.soft_deleted_at.is_(None),
                        datasets_table.c.schema_name == MODEL_CHECK_SCHEMA,
                        datasets_table.c.table_name == TABLE,
                    )
                )
            ).first()
            if dataset is None:
                return None
            period_json = SAMPLE_PERIOD.model_dump(mode="json")
            window = resolve_window(SAMPLE_PERIOD, SAMPLE_PERIOD.end)
            dashboard = Dashboard(
                id=report_id,
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                title=SAMPLE_REPORT_TITLE,
                created_by=None,
                controls={"version": 1, "period": period_json},
            )
            session.add(dashboard)
            await session.flush()
            for title, sql, chart, layout in _views():
                result = await session.execute(sa.text(fill_slots(sql, window)))
                rows = [dict(row) for row in result.mappings()]
                spec = widget_from_result(rows, chart, title)
                if spec is None:
                    raise SampleDataError(f"Sample view {title!r} has no data.")
                pin = await persist_pin_in_session(
                    session,
                    workspace_id,
                    report_id,
                    PinDraft(
                        dataset_id=dataset_id,
                        conversation_id=None,
                        turn_id=None,
                        title=title,
                        original_question="Prebuilt sample Report",
                        sql=sql,
                        widget_spec=spec,
                        prose=None,
                        widget_catalog_version=CATALOG_VERSION,
                        skill_version="sample-report/v1",
                        created_by=None,
                        semantic_layer_version=dataset.schema_version,
                        period_default=period_json,
                    ),
                    result_rows=rows,
                    layout_hint=layout,
                )
                pin.last_refreshed_at = datetime.now(UTC)
            return report_id
    finally:
        await engine.dispose()
