"""One prebuilt Conversation using the installed synthetic Daily KPIs rows."""

from __future__ import annotations

import uuid
from decimal import Decimal
from time import monotonic

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.evaluation.model_check.data import TABLE, quoted_relation
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.models.schema import (
    conversation_turns_table,
    conversations_table,
    datasets_table,
)
from backend.shared.config import get_settings
from backend.shared.errors import SampleDataError
from backend.shared.jsonable import json_safe
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.sample_ids import daily_kpis_dataset_id
from backend.storage.sample_report import SAMPLE_REVENUE_SQL
from backend.widgets.from_result import widget_from_result

_TITLE = "August 2026 revenue by operator (sample)"
_QUESTION = (
    "How did August 2026 revenue compare to July, and which operator led in August?"
)
_VISUAL_TITLE = "August 2026 revenue by operator (USD)"
_CHART = {"type": "bar", "x": "operator", "y": ["august"], "y_format": "currency"}
_SQL = f"""SELECT operator,
    SUM({SAMPLE_REVENUE_SQL}) FILTER (WHERE date >= DATE '2026-08-01') AS august,
    SUM({SAMPLE_REVENUE_SQL}) FILTER (WHERE date < DATE '2026-08-01') AS july
FROM {quoted_relation(MODEL_CHECK_SCHEMA)}
WHERE date >= DATE '2026-07-01' AND date < DATE '2026-09-01'
GROUP BY operator ORDER BY august DESC NULLS LAST, operator"""


def _answer(rows: list[dict[str, object]]) -> str:
    if not rows or rows[0].get("august") is None:
        raise SampleDataError("Sample revenue by operator has no data.")
    august = sum(Decimal(str(row["august"] or 0)) for row in rows)
    july = sum(Decimal(str(row["july"] or 0)) for row in rows)
    leader_august = Decimal(str(rows[0]["august"]))
    return (
        f"Revenue totaled **${august:,.2f}** in August 2026 compared with "
        f"**${july:,.2f}** in July. **{rows[0]['operator']}** led August "
        f"with **${leader_august:,.2f}**.\n\n"
        "[[visual:answer]]\n\n"
        "_Prebuilt sample Answer using synthetic Daily KPIs data._"
    )


async def provision_sample_conversation(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, *, database_url: str | None = None
) -> uuid.UUID | None:
    """Write both turns atomically and preserve edits and deletion."""
    if dataset_id != daily_kpis_dataset_id(workspace_id):
        return None
    conversation_id = uuid.uuid5(dataset_id, "sample-conversation")
    engine = create_async_engine(
        database_url or get_settings().database_url, poolclass=NullPool
    )
    try:
        async with engine.begin() as conn:
            dataset = (
                await conn.execute(
                    sa.select(
                        datasets_table.c.schema_version, datasets_table.c.semantic_layer
                    ).where(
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
            created = await conn.scalar(
                insert(conversations_table)
                .values(
                    id=conversation_id,
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    title=_TITLE,
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(conversations_table.c.id)
            )
            if created is None:
                return conversation_id

            start = monotonic()
            # nosemgrep: avoid-sqlalchemy-text -- fixed sample query, no input
            result = await conn.execute(sa.text(_SQL))
            duration_ms = round((monotonic() - start) * 1000)
            rows = [dict(row) for row in result.mappings()]
            content = _answer(rows)
            spec = widget_from_result(rows, _CHART, _VISUAL_TITLE)
            if spec is None:
                raise SampleDataError("Sample revenue chart could not be drawn.")
            query = {"query_id": str(uuid.uuid5(conversation_id, "query")), "sql": _SQL}
            run = {
                **query,
                "purpose": _VISUAL_TITLE,
                "duration_ms": duration_ms,
                "row_count": len(rows),
                "result_sample": rows,
                "result_rows": rows,
            }
            visual = {
                **query,
                "id": "answer",
                "title": _VISUAL_TITLE,
                "chart": _CHART,
                "widget_spec": spec,
            }
            turn = conversation_turns_table.insert().values(
                conversation_id=conversation_id, state="complete"
            )
            await conn.execute(
                turn.values(
                    id=uuid.uuid5(conversation_id, "user"),
                    sequence=0,
                    role="user",
                    content=_QUESTION,
                )
            )
            await conn.execute(
                turn.values(
                    id=uuid.uuid5(conversation_id, "assistant"),
                    sequence=1,
                    role="assistant",
                    content=content,
                    semantic_layer_version=build_semantic_layer_etag(
                        schema_version=dataset.schema_version,
                        semantic_layer=dataset.semantic_layer,
                    ),
                    sql_runs=json_safe([run]),
                    widget_spec=json_safe(spec),
                    visuals=json_safe([visual]),
                )
            )
            return conversation_id
    finally:
        await engine.dispose()
