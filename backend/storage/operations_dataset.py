from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    connections_table,
    dashboards_table,
    datasets_table,
    pins_table,
    workspaces_table,
)
from backend.semantic.fixtures.ops_datasets import OPERATIONS_DATASET_FIXTURES
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage.credentials import CredentialVault
from backend.storage.kept_answer_versions import create_version_in_session
from backend.storage.pins import revise_pin_recipe_in_session
from backend.widgets.registry import CATALOG_VERSION

DEFAULT_BOOTSTRAP_WORKSPACE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
DEFAULT_OPERATIONS_CONNECTION_ID = uuid.UUID("33333333-3333-3333-3333-333333333333")
OPERATIONS_CONNECTION_NAME = "EtchBI Operations"
OPS_SCHEMA_NAME = "etchbi_ops"
OPS_READER_USERNAME = "etchbi_ops_reader"
DEFAULT_DATASET_IDS = {
    "v_agent_cache_hit": uuid.UUID("44444444-4444-4444-4444-444444444440"),
    "v_chat_turn_stats": uuid.UUID("44444444-4444-4444-4444-444444444441"),
    "v_configurator_completion": uuid.UUID("44444444-4444-4444-4444-444444444442"),
    "v_cost_daily": uuid.UUID("44444444-4444-4444-4444-444444444443"),
    "v_drift_events": uuid.UUID("44444444-4444-4444-4444-444444444444"),
    "v_quality_by_dataset": uuid.UUID("44444444-4444-4444-4444-444444444445"),
}
DATASET_ID_ENV_NAMES = {
    "v_agent_cache_hit": "ETCHBI_OPS_AGENT_CACHE_HIT_DATASET_ID",
    "v_chat_turn_stats": "ETCHBI_OPS_CHAT_TURN_STATS_DATASET_ID",
    "v_configurator_completion": "ETCHBI_OPS_CONFIGURATOR_COMPLETION_DATASET_ID",
    "v_cost_daily": "ETCHBI_OPS_COST_DATASET_ID",
    "v_drift_events": "ETCHBI_OPS_DRIFT_EVENTS_DATASET_ID",
    "v_quality_by_dataset": "ETCHBI_OPS_QUALITY_BY_DATASET_ID",
}

# Operations dashboard — story-79 quality metrics
OPS_DASHBOARD_PIN_COUNT = 8
OPS_DASHBOARD_TITLE = "EtchBI Operations"
DEFAULT_OPS_DASHBOARD_ID = uuid.UUID("55555555-5555-5555-5555-555555555550")
_OPS_DASHBOARD_ANCHOR_VIEW = "v_cost_daily"
_OPS_DASHBOARD_ID_ENV = "ETCHBI_OPS_DASHBOARD_ID"


@dataclass(frozen=True, slots=True)
class _PinSeed:
    pin_id: uuid.UUID
    title: str
    original_question: str
    sql: str
    widget_spec: dict[str, object]
    # The seeded specs declare their result bindings, so they are current-catalog
    # shaped and the stamp says so. (This read "v1" while they were unbound.)
    widget_catalog_version: str = field(default=CATALOG_VERSION)
    skill_version: str = field(default="ops/v1")
    time_reference_mode: str = field(default="auto")


# All 8 pins are anchored to v_cost_daily; their SQL freely references any
# etchbi_ops view because all ops datasets share the same Postgres connection.
_OPS_PIN_SEEDS: list[_PinSeed] = [
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555551"),
        title="Cost over time",
        original_question="What is the daily estimated cost over time?",
        sql=(
            "SELECT day::text AS x,"
            " SUM(cost_usd_estimated)::float AS y"
            " FROM etchbi_ops.v_cost_daily"
            " GROUP BY day ORDER BY day"
        ),
        widget_spec={
            "widget": "time_trend",
            "version": 1,
            "eyebrow": "COST",
            "title": "Cost over time",
            "x_label": "Day",
            "y_label": "Cost (USD)",
            "x_key": "x",
            "series": {
                "name": "Estimated cost (USD)",
                "value_key": "y",
                "points": [{"x": "—", "y": 0}],
            },
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555552"),
        title="Thumbs-down rate by dataset",
        original_question="Which datasets have the highest thumbs-down rate?",
        sql=(
            "SELECT table_name AS label,"
            " thumbs_down_rate::float AS value"
            " FROM etchbi_ops.v_quality_by_dataset"
            " ORDER BY thumbs_down_rate DESC"
        ),
        widget_spec={
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "QUALITY",
            "title": "Thumbs-down rate by dataset",
            "x_label": "Rate",
            "label_key": "label",
            "value_key": "value",
            "items": [{"label": "—", "value": 0}],
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555553"),
        title="Cache-hit ratio by agent role",
        original_question="What is the cache-hit ratio for each agent role?",
        sql=(
            "SELECT skill_role AS label,"
            " cache_hit_ratio::float AS value"
            " FROM etchbi_ops.v_agent_cache_hit"
            " ORDER BY cache_hit_ratio DESC"
        ),
        widget_spec={
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "EFFICIENCY",
            "title": "Cache-hit ratio by agent role",
            "x_label": "Hit ratio",
            "label_key": "label",
            "value_key": "value",
            "items": [{"label": "—", "value": 0}],
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555554"),
        title="Avg queries per chat turn",
        original_question="What is the average number of SQL queries per chat turn?",
        sql=(
            "SELECT ROUND(COALESCE(AVG(query_count), 0)::numeric, 2)::text AS value"
            " FROM etchbi_ops.v_chat_turn_stats"
        ),
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "CHAT EFFICIENCY",
            "label": "Avg queries / turn",
            "value": "—",
            "value_key": "value",
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555555"),
        title="Avg time-to-first-token",
        original_question="What is the average time-to-first-token across chat turns?",
        sql=(
            "SELECT ROUND(COALESCE(AVG(ttft_seconds), 0)::numeric, 2)::text AS value"
            " FROM etchbi_ops.v_chat_turn_stats"
        ),
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "LATENCY",
            "label": "Avg TTFT (s)",
            "value": "—",
            "value_key": "value",
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555556"),
        title="Avg time-to-final-answer",
        original_question="What is the average time-to-final-answer across chat turns?",
        sql=(
            "SELECT ROUND(COALESCE(AVG(ttfa_seconds), 0)::numeric, 2)::text AS value"
            " FROM etchbi_ops.v_chat_turn_stats"
        ),
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "LATENCY",
            "label": "Avg TTFA (s)",
            "value": "—",
            "value_key": "value",
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555557"),
        title="Schema drift count",
        original_question="How many datasets have schema drift events?",
        sql="SELECT COUNT(*)::text AS value FROM etchbi_ops.v_drift_events",
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "SCHEMA HEALTH",
            "label": "Drift events",
            "value": "—",
            "value_key": "value",
        },
    ),
    _PinSeed(
        pin_id=uuid.UUID("55555555-5555-5555-5555-555555555558"),
        title="Configurator completion rate",
        original_question="What fraction of datasets have completed configuration?",
        sql=(
            "SELECT ROUND(COALESCE(MAX(completion_rate), 0)::numeric * 100, 1)::text"
            " || '%' AS value"
            " FROM etchbi_ops.v_configurator_completion"
        ),
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "CONFIGURATOR",
            "label": "Completion rate",
            "value": "—",
            "value_key": "value",
        },
    ),
]

assert len(_OPS_PIN_SEEDS) == OPS_DASHBOARD_PIN_COUNT


def _ops_dashboard_layout() -> list[dict[str, object]]:
    p = [str(seed.pin_id) for seed in _OPS_PIN_SEEDS]
    return [
        {"i": p[0], "x": 0, "y": 0, "w": 12, "h": 4},  # cost over time
        {"i": p[1], "x": 0, "y": 4, "w": 6, "h": 4},  # thumbs-down by dataset
        {"i": p[2], "x": 6, "y": 4, "w": 6, "h": 4},  # cache-hit by role
        {"i": p[3], "x": 0, "y": 8, "w": 3, "h": 2},  # avg queries / turn
        {"i": p[4], "x": 3, "y": 8, "w": 3, "h": 2},  # avg TTFT
        {"i": p[5], "x": 6, "y": 8, "w": 3, "h": 2},  # avg TTFA
        {"i": p[6], "x": 9, "y": 8, "w": 3, "h": 2},  # drift count
        {"i": p[7], "x": 0, "y": 10, "w": 3, "h": 2},  # completion rate
    ]


async def provision_operations_dataset(
    *,
    vault: CredentialVault | None = None,
) -> None:
    settings = get_settings()
    workspace_id = (
        settings.etchbi_bootstrap_workspace_id or DEFAULT_BOOTSTRAP_WORKSPACE_ID
    )
    connection_id = _operations_uuid(
        "ETCHBI_OPS_CONNECTION_ID",
        default=DEFAULT_OPERATIONS_CONNECTION_ID,
    )
    metadata_url = make_url(settings.database_url)
    if metadata_url.host is None or metadata_url.database is None:
        raise ValueError(
            "DATABASE_URL must include host and database for ops provisioning."
        )

    encrypted = (vault or CredentialVault()).encrypt(
        workspace_id,
        settings.etchbi_ops_reader_password.encode("utf-8"),
    )

    async with metadata_session() as session:
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": 120167},
        )
        workspace_exists = await session.execute(
            sa.select(workspaces_table.c.id).where(
                workspaces_table.c.id == workspace_id
            )
        )
        if workspace_exists.scalar_one_or_none() is None:
            raise ValueError(
                "Bootstrap workspace must exist before provisioning ops dataset."
            )

        await session.execute(
            sa.update(workspaces_table)
            .where(workspaces_table.c.id == workspace_id)
            .values(tagging="internal")
        )
        connection_values = {
            "id": connection_id,
            "workspace_id": workspace_id,
            "name": OPERATIONS_CONNECTION_NAME,
            "host": metadata_url.host,
            "port": metadata_url.port or 5432,
            "database_name": metadata_url.database,
            "username": OPS_READER_USERNAME,
            "password_ciphertext": encrypted.ciphertext,
            "password_nonce": encrypted.nonce,
            "password_key_version": encrypted.key_version,
        }
        connection_insert = pg_insert(connections_table).values(**connection_values)
        await session.execute(
            connection_insert.on_conflict_do_update(
                index_elements=[connections_table.c.id],
                set_={
                    key: getattr(connection_insert.excluded, key)
                    for key in connection_values
                    if key != "id"
                },
            )
        )
        for table_name in sorted(OPERATIONS_DATASET_FIXTURES):
            fixture = OPERATIONS_DATASET_FIXTURES[table_name]
            dataset_id = _operations_uuid(
                DATASET_ID_ENV_NAMES[table_name],
                default=DEFAULT_DATASET_IDS[table_name],
            )
            dataset_values = {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "schema_name": OPS_SCHEMA_NAME,
                "table_name": fixture.table_name,
                "kind": "view",
                "admin_only": True,
                "semantic_layer": fixture.semantic_layer,
                "quality_score": fixture.quality_score,
                "starter_questions": fixture.starter_questions,
                "configurator_state": "ready",
                "soft_deleted_at": None,
            }
            dataset_insert = pg_insert(datasets_table).values(**dataset_values)
            await session.execute(
                dataset_insert.on_conflict_do_update(
                    index_elements=[datasets_table.c.id],
                    set_={
                        key: getattr(dataset_insert.excluded, key)
                        for key in dataset_values
                        if key != "id"
                    },
                )
            )

        anchor_dataset_id = _operations_uuid(
            DATASET_ID_ENV_NAMES[_OPS_DASHBOARD_ANCHOR_VIEW],
            default=DEFAULT_DATASET_IDS[_OPS_DASHBOARD_ANCHOR_VIEW],
        )
        dashboard_id = _operations_uuid(
            _OPS_DASHBOARD_ID_ENV,
            default=DEFAULT_OPS_DASHBOARD_ID,
        )
        await _seed_ops_pins_and_dashboard(
            session, workspace_id, anchor_dataset_id, dashboard_id
        )

        await session.commit()


async def _seed_ops_pins_and_dashboard(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> None:
    for seed in _OPS_PIN_SEEDS:
        pin_values = {
            "id": seed.pin_id,
            "workspace_id": workspace_id,
            "dataset_id": dataset_id,
            "conversation_id": None,
            "turn_id": None,
            "title": seed.title,
            "original_question": seed.original_question,
            "sql": seed.sql,
            "widget_spec": seed.widget_spec,
            "prose": None,
            "widget_catalog_version": seed.widget_catalog_version,
            "skill_version": seed.skill_version,
            "time_reference_mode": seed.time_reference_mode,
            "soft_deleted_at": None,
            "created_by": None,
        }
        pin_insert = (
            pg_insert(pins_table)
            .values(**pin_values)
            .on_conflict_do_nothing(index_elements=[pins_table.c.id])
            .returning(pins_table.c.id)
        )
        inserted_id = (await session.execute(pin_insert)).scalar_one_or_none()
        if inserted_id is not None:
            version_id = await create_version_in_session(
                session,
                workspace_id=workspace_id,
                pin_id=seed.pin_id,
                version=1,
                change_reason="created",
                changed_fields=(),
                created_by=None,
                sql=seed.sql,
                statements=None,
                widget_spec=seed.widget_spec,
                semantic_layer_version=None,
                widget_catalog_version=seed.widget_catalog_version,
                skill_version=seed.skill_version,
                time_reference_mode=seed.time_reference_mode,
            )
            await session.execute(
                sa.update(pins_table)
                .where(pins_table.c.id == seed.pin_id)
                .values(current_version_id=version_id)
            )
        else:
            # Provisioning is repeatable, but a changed seed is still a recipe
            # revision: never overwrite SQL in place and strand the old meaning.
            await session.execute(
                sa.update(pins_table)
                .where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id == seed.pin_id,
                )
                .values(soft_deleted_at=None, archived_at=None)
            )
            revised = await revise_pin_recipe_in_session(
                session,
                workspace_id,
                seed.pin_id,
                change_reason="edited",
                changed_by=None,
                sql=seed.sql,
                statements=None,
                widget_spec=seed.widget_spec,
                semantic_layer_version=None,
                widget_catalog_version=seed.widget_catalog_version,
                skill_version=seed.skill_version,
                title=seed.title,
                prose=None,
            )
            if revised is None:
                raise RuntimeError(f"Could not revise operations Pin {seed.pin_id}")
            await session.execute(
                sa.update(pins_table)
                .where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id == seed.pin_id,
                )
                .values(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    original_question=seed.original_question,
                    time_reference_mode=seed.time_reference_mode,
                    created_by=None,
                )
            )

    dashboard_values = {
        "id": dashboard_id,
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "title": OPS_DASHBOARD_TITLE,
        "visibility": "workspace",
        "layout": _ops_dashboard_layout(),
        "soft_deleted_at": None,
        "created_by": None,
    }
    dashboard_insert = pg_insert(dashboards_table).values(**dashboard_values)
    await session.execute(
        dashboard_insert.on_conflict_do_update(
            index_elements=[dashboards_table.c.id],
            set_={
                key: getattr(dashboard_insert.excluded, key)
                for key in dashboard_values
                if key != "id"
            },
        )
    )


def _operations_uuid(env_name: str, *, default: uuid.UUID) -> uuid.UUID:
    raw = os.getenv(env_name)
    if raw is None:
        return default
    return uuid.UUID(raw)
