from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session
from backend.storage.pins import StoredPin


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _n(value: object) -> int:
    """Grid coordinate read back out of a layout dict typed as ``object``."""
    assert isinstance(value, int), f"expected an int grid value, got {value!r}"
    return value


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    semantic_layer: str = '{"table":{"grain":"one row per order"}}',
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Authoring Tests', 'authoring-tests', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Author', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'member')"
            ),
            {"ws": workspace_id, "u": user_id},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                " :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id,
                    schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions,
                    configurator_state
                ) VALUES (
                    :id, :ws, :conn,
                    'public', 'orders', 'table',
                    CAST(:semantic_layer AS jsonb), '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "ws": workspace_id,
                "conn": connection_id,
                "semantic_layer": semantic_layer,
            },
        )
        await session.execute(
            text(
                "INSERT INTO dataset_members"
                " (dataset_id, user_id, workspace_id, can_view, can_chat)"
                " VALUES (:ds, :u, :ws, true, true)"
            ),
            {"ds": dataset_id, "u": user_id, "ws": workspace_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        for stmt in (
            "DELETE FROM dashboard_audit WHERE workspace_id = :ws",
            "DELETE FROM conversation_turns WHERE conversation_id IN"
            " (SELECT id FROM conversations WHERE workspace_id = :ws)",
            "DELETE FROM dashboards WHERE workspace_id = :ws",
            "DELETE FROM conversations WHERE workspace_id = :ws",
            "DELETE FROM pins WHERE workspace_id = :ws",
            "DELETE FROM datasets WHERE workspace_id = :ws",
            "DELETE FROM connections WHERE workspace_id = :ws",
            "DELETE FROM dataset_members WHERE workspace_id = :ws",
            "DELETE FROM workspace_members WHERE workspace_id = :ws",
            "DELETE FROM workspaces WHERE id = :ws",
        ):
            await session.execute(text(stmt), {"ws": workspace_id})
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def seed_report_response(
    path: str,
    *,
    json: Mapping[str, object],
    headers: dict[str, str],
) -> Response:
    """Seed a report for endpoint tests without the retired blank-create route."""
    from backend.api.routes.dashboards import DashboardResponse
    from backend.reports.titles import clean_dashboard_title
    from backend.storage.dashboards import DashboardDraft, create_dashboard

    parts = path.strip("/").split("/")
    assert len(parts) == 6 and parts[:2] == ["api", "workspaces"]
    assert parts[3] == "datasets" and parts[5] == "dashboards"
    workspace_id = uuid.UUID(parts[2])
    dataset_id = uuid.UUID(parts[4])
    title = json.get("title") or json.get("goal")
    assert isinstance(title, str) and title.strip()
    if "goal" in json and json.get("goal"):
        title = clean_dashboard_title(title)
    dashboard = run_db(
        create_dashboard(
            workspace_id,
            DashboardDraft(
                dataset_id=dataset_id,
                title=title,
                created_by=uuid.UUID(headers["x-user-id"]),
            ),
        )
    )
    return Response(
        201,
        json=DashboardResponse.model_validate(dashboard).model_dump(mode="json"),
    )


async def _link_authoring_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> uuid.UUID:
    """Create + link a builder conversation so the build endpoint's two-step
    gate (authoring_conversation_id must exist) is satisfied."""
    from backend.storage.conversations import create_conversation
    from backend.storage.dashboards import set_authoring_conversation

    conversation = await create_conversation(workspace_id, dataset_id)
    await set_authoring_conversation(workspace_id, dashboard_id, conversation.id)
    return conversation.id


async def _seed_source_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    question: str,
    prose: str,
    widget_spec: dict[str, Any],
    result_sample: list[dict[str, Any]],
    sql: str = "SELECT 1",
) -> tuple[uuid.UUID, uuid.UUID]:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id,
        conversation.id,
        UserTurnDraft(content=question),
    )
    assistant_turn = await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content=prose,
            sql_runs=[
                {
                    "sql": sql,
                    "purpose": "Answer seeded question",
                    "row_count": len(result_sample),
                    "duration_ms": 8,
                    "result_sample": result_sample,
                    "designated": True,
                }
            ],
            widget_spec=widget_spec,
            thinking_trace=[],
            state="complete",
            semantic_layer_version="test-semantic-v1",
            context_policy_version="quality-v1",
        ),
    )
    return conversation.id, assistant_turn.id


async def _seed_unusable_source_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    question: str,
    prose: str,
) -> uuid.UUID:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id,
        conversation.id,
        UserTurnDraft(content=question),
    )
    await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content=prose,
            sql_runs=[],
            widget_spec=None,
            thinking_trace=[],
            state="complete",
        ),
    )
    return conversation.id


def _sse_frames(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for chunk in body.strip().split("\n\n"):
        lines = chunk.splitlines()
        if not lines:
            continue
        frames.append((lines[0].removeprefix("event: "), json.loads(lines[1][6:])))
    return frames


def _fake_stored_pin(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> StoredPin:
    return StoredPin(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title="Fake tile",
        original_question="Fake question",
        sql="SELECT 1",
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Revenue",
            "title": "Total Revenue",
            "value": "1",
            "value_key": "revenue",
            "unit": "",
        },
        prose=None,
        widget_catalog_version="v1",
        skill_version="v1",
        time_reference_mode="as_written",
        last_refreshed_at=None,
        last_refresh_started_at=None,
        last_result_rows=None,
        last_refresh_error=None,
        consecutive_failures=0,
        refresh_paused=False,
        soft_deleted_at=None,
        created_at=datetime.now(tz=UTC),
        created_by=None,
        dashboard_count=0,
    )


def _pin_draft(
    dataset_id: uuid.UUID,
    *,
    title: str,
    widget_spec: dict[str, Any],
    rows: list[dict[str, Any]] | None = None,
):
    from backend.storage.pins import PinDraft

    return PinDraft(
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title=title,
        original_question=title,
        sql="SELECT * FROM t",
        widget_spec=widget_spec,
        prose=title,
        widget_catalog_version="v1",
        skill_version="analytics-viz/v2",
        time_reference_mode="as_written",
        created_by=None,
    )


async def _seed_dashboard_with_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    title: str,
    widget_spec: dict[str, Any],
    rows: list[dict[str, Any]] | None = None,
) -> tuple[Any, Any]:
    from backend.storage.dashboards import (
        DashboardDraft,
        append_pin_to_layout,
        create_dashboard,
    )
    from backend.storage.pins import create_pin, update_pin

    dashboard = await create_dashboard(
        workspace_id,
        DashboardDraft(
            dataset_id=dataset_id,
            title=title,
            created_by=user_id,
        ),
    )
    pin = await create_pin(
        workspace_id,
        _pin_draft(
            dataset_id,
            title=f"{title} tile",
            widget_spec=widget_spec,
        ),
    )
    if rows is not None:
        updated_pin = await update_pin(
            workspace_id,
            pin.id,
            last_result_rows=rows,
        )
        assert updated_pin is not None
        pin = updated_pin
    updated = await append_pin_to_layout(
        workspace_id,
        dashboard.id,
        pin_id=pin.id,
        w=12,
        h=10,
    )
    assert updated is not None and updated != "version_conflict"
    return dashboard, pin


class _RetitleRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="retitle-1",
                    name="retitle",
                    input={"title": "Executive revenue overview"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _RemoveTileRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="remove-1",
                    name="remove_tile",
                    input={"tile_index": 0},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _SwapWidgetRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="swap-1",
                    name="swap_widget",
                    input={"tile_index": 0, "target_widget": "ranked_breakdown"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _ControlRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="control-add",
                    name="upsert_filter_control",
                    input={"column": "region", "kind": "multi_select"},
                ),
                ToolCall(
                    tool_use_id="control-edit",
                    name="upsert_filter_control",
                    input={"column": "region", "kind": "required_single"},
                ),
                ToolCall(
                    tool_use_id="control-remove",
                    name="remove_filter_control",
                    input={"column": "region"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _UnknownFilterRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="control-add",
                    name="upsert_filter_control",
                    input={"column": "dimension", "kind": "required_single"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _GroupingParameterRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="group-1",
                    name="upsert_grouping_parameter",
                    input={"tile_index": 0},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _MixedPartialFailureRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="retitle-1",
                    name="retitle",
                    input={"title": "Executive revenue overview"},
                ),
                ToolCall(
                    tool_use_id="remove-1",
                    name="remove_tile",
                    input={"tile_index": 0},
                ),
                ToolCall(
                    tool_use_id="heading-1",
                    name="add_heading",
                    input={"text": "What changed", "eyebrow": "Summary"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _ControlRebuildRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="control-add",
                    name="upsert_filter_control",
                    input={"column": "region", "kind": "multi_select"},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _AddTileRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="add-tile-1",
                    name="add_tile",
                    input={
                        "question": "How has revenue trended over time?",
                        "widget_type": "time_trend",
                    },
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _EditTileRefinementClient:
    """Drives the edit_tile tool against index 0 (story A)."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="edit-tile-1",
                    name="edit_tile",
                    input={
                        "tile_index": 0,
                        "instruction": "show revenue by month instead",
                    },
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _RemoveTileNoIntentRefinementClient:
    """Model mis-maps an edit onto remove_tile (story B). The prompt used with
    this client must express NO removal intent so the loop refuses to delete."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="remove-nointent-1",
                    name="remove_tile",
                    input={"tile_index": 0},
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _NoOpRefinementClient:
    """Calls only finish_refinement — the turn maps to no change (zero-op)."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _AddHeadingRefinementClient:
    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="add-heading-1",
                    name="add_heading",
                    input={
                        "text": "Revenue performance",
                        "eyebrow": "Executive summary",
                    },
                ),
                ToolCall(
                    tool_use_id="finish-1",
                    name="finish_refinement",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _FilterAndParameterAuthoringClient:
    """Fake authoring client that proposes a date preset, a cascading
    multi-select filter pair, and a parameter control — exercising the full
    controls-persistence path through the two-step gate."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="control-date",
                    name="propose_control",
                    input={
                        "control_type": "date_preset",
                        "label": "Reporting period",
                        "preset": "month_to_date",
                        "rationale": "Default to MTD.",
                    },
                ),
                ToolCall(
                    tool_use_id="control-filter-parent",
                    name="propose_control",
                    input={
                        "control_type": "filter",
                        "label": "Site tag",
                        "column": "site_tag",
                        "kind": "multi_select",
                        "rationale": "Top-level filter.",
                    },
                ),
                ToolCall(
                    tool_use_id="control-filter-child",
                    name="propose_control",
                    input={
                        "control_type": "filter",
                        "label": "Site name",
                        "column": "site_name",
                        "kind": "multi_select",
                        "depends_on": "site_tag",
                        "rationale": "Cascades from site tag.",
                    },
                ),
                ToolCall(
                    tool_use_id="control-param",
                    name="propose_control",
                    input={
                        "control_type": "parameter",
                        "label": "Position metric",
                        "param_name": "position_metric",
                        "target_alias": "position_metric",
                        "options": [
                            {"label": "Most recent", "expression_sql": "MAX(position)"},
                            {"label": "Average", "expression_sql": "AVG(position)"},
                        ],
                        "default": "Most recent",
                        "rationale": "Toggle how position is computed.",
                    },
                ),
                ToolCall(
                    tool_use_id="tile-1",
                    name="propose_tile",
                    input={
                        "question": "What is total revenue?",
                        "widget_type": "single_number",
                        "rationale": "KPI.",
                    },
                ),
                ToolCall(
                    tool_use_id="finalize-1",
                    name="finalize_plan",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


class _CycleAuthoringClient:
    """Fake authoring client that proposes a cascading dependency cycle (A→B,
    B→A) plus one tile. Control persistence must fail without aborting tiles."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="control-a",
                    name="propose_control",
                    input={
                        "control_type": "filter",
                        "label": "Filter A",
                        "column": "col_a",
                        "kind": "multi_select",
                        "depends_on": "col_b",
                        "rationale": "Cycle part 1.",
                    },
                ),
                ToolCall(
                    tool_use_id="control-b",
                    name="propose_control",
                    input={
                        "control_type": "filter",
                        "label": "Filter B",
                        "column": "col_b",
                        "kind": "multi_select",
                        "depends_on": "col_a",
                        "rationale": "Cycle part 2.",
                    },
                ),
                ToolCall(
                    tool_use_id="tile-1",
                    name="propose_tile",
                    input={
                        "question": "What is revenue?",
                        "widget_type": "single_number",
                        "rationale": "KPI.",
                    },
                ),
                ToolCall(
                    tool_use_id="finalize-1",
                    name="finalize_plan",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


def _fake_build_one_tile_factory(dataset_id: uuid.UUID, *, tile_sql: str | None = None):
    async def fake_build_one_tile(
        *,
        workspace_id: uuid.UUID,
        dataset: Any,
        dashboard_id: uuid.UUID,
        question: str,
        preferred_widget: str | None = None,
        layout_slot: Any,
        created_by: uuid.UUID | None,
        event_sink: Any = None,
        origin: str = "generated",
        conversation_id: uuid.UUID | None = None,
        turn_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> StoredPin:
        del dataset, question, preferred_widget, created_by, event_sink, origin
        del conversation_id, turn_id
        from backend.storage.dashboards import append_pin_to_layout

        # tile_sql lets a test produce a pin whose SQL exposes a parameter's
        # target_alias so the C2 zero-tile downgrade does not strip it.
        pin = (
            _fake_stored_pin_with_sql(workspace_id, dataset_id, sql=tile_sql)
            if tile_sql is not None
            else _fake_stored_pin(workspace_id, dataset_id)
        )
        await append_pin_to_layout(
            workspace_id,
            dashboard_id,
            pin_id=pin.id,
            x=getattr(layout_slot, "x", None),
            y=getattr(layout_slot, "y", None),
            w=layout_slot.w,
            h=layout_slot.h,
        )
        return pin

    return fake_build_one_tile


async def _append_diagnostic_sql_run(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> None:
    """Mimic real Insight turns that finish with a diagnostic query."""
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT ct.sql_runs "
                "FROM conversation_turns ct "
                "JOIN conversations c ON c.id = ct.conversation_id "
                "WHERE c.workspace_id = :workspace_id AND ct.id = :turn_id"
            ),
            {"workspace_id": workspace_id, "turn_id": turn_id},
        )
        sql_runs = list(row.scalar_one())
        sql_runs.append(
            {
                "sql": "SELECT max(month) AS latest_month FROM monthly_revenue",
                "purpose": "Diagnostic check",
                "row_count": 1,
                "duration_ms": 3,
                "result_sample": [{"latest_month": "2026-02"}],
            }
        )
        await session.execute(
            text(
                "UPDATE conversation_turns ct "
                "SET sql_runs = CAST(:sql_runs AS jsonb) "
                "FROM conversations c "
                "WHERE c.id = ct.conversation_id "
                "AND c.workspace_id = :workspace_id "
                "AND ct.id = :turn_id"
            ),
            {
                "workspace_id": workspace_id,
                "turn_id": turn_id,
                "sql_runs": json.dumps(sql_runs),
            },
        )
        await session.commit()


async def _set_semantic_columns(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    columns: list[dict[str, str]],
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET semantic_layer = CAST(:semantic_layer AS jsonb)
                WHERE workspace_id = :workspace_id AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "semantic_layer": json.dumps({"version": 1, "columns": columns}),
            },
        )
        await session.commit()


class _AssumptionAuthoringClient:
    """Fake authoring client that proposes assumptions + a diagnostics tile
    linked to an assumption, so the build can test toggling off excludes it."""

    def __init__(self, workspace_id: uuid.UUID) -> None:
        self._workspace_id = workspace_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        del system, messages, purpose, conversation_id
        from backend.agents.model_client import ToolCall, TurnResponse

        return TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    tool_use_id="asm-1",
                    name="propose_assumption",
                    input={
                        "key": "diagnostics",
                        "label": "Diagnostics",
                        "description": "Include diagnostic tiles.",
                        "kind": "toggle",
                        "rationale": "Optional diagnostics.",
                        "selected_value": "on",
                    },
                ),
                ToolCall(
                    tool_use_id="tile-1",
                    name="propose_tile",
                    input={
                        "question": "What is total revenue?",
                        "widget_type": "single_number",
                        "rationale": "KPI.",
                    },
                ),
                ToolCall(
                    tool_use_id="tile-2",
                    name="propose_tile",
                    input={
                        "question": "How many records are null?",
                        "widget_type": "single_number",
                        "rationale": "Diagnostic.",
                        "assumption_key": "diagnostics",
                    },
                ),
                ToolCall(
                    tool_use_id="finalize-1",
                    name="finalize_plan",
                    input={},
                ),
            ],
            stop_reason="tool_use",
        )


# ---------------------------------------------------------------------------
# Slice 20: never-blank partial build guarantee
# ---------------------------------------------------------------------------


def _fake_stored_pin_with_sql(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, *, sql: str
) -> StoredPin:
    import dataclasses

    pin = _fake_stored_pin(workspace_id, dataset_id)
    return dataclasses.replace(pin, sql=sql)


def _build_with_position_sort_parameter(
    *,
    monkeypatch: Any,
    tile_sql: str,
) -> tuple[dict[str, Any] | None, list[tuple[str, dict[str, Any]]]]:
    """Drive an authoring build with one tile + a 'Position sort' parameter.

    The fake-built pin carries ``tile_sql`` so the C2 zero-tile downgrade can be
    exercised: an alias absent from ``tile_sql`` means the parameter binds to no
    tile.  Returns ``(stored_controls, sse_frames)``.
    """
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        get_dashboard,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _configure_semantic_layer() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    """
                    UPDATE datasets
                    SET semantic_layer = CAST(:semantic_layer AS jsonb)
                    WHERE workspace_id = :workspace_id AND id = :dataset_id
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "dataset_id": dataset_id,
                    "semantic_layer": json.dumps(
                        {
                            "version": 1,
                            "columns": [
                                {"name": "site_tag", "description": "Site tag"},
                            ],
                        }
                    ),
                },
            )
            await session.commit()

    run_db(_configure_semantic_layer())

    try:
        import backend.api.routes.dashboards as dashboard_route

        async def fake_build_one_tile(**_kwargs: Any) -> StoredPin:
            return _fake_stored_pin_with_sql(workspace_id, dataset_id, sql=tile_sql)

        monkeypatch.setattr(
            dashboard_route, "build_one_tile", fake_build_one_tile, raising=False
        )

        class _StubPool:
            async def execute(self, *args: Any, **kwargs: Any) -> Any:
                return type("QR", (), {"rows": []})()

        monkeypatch.setattr(
            dashboard_route, "build_customer_pool", lambda: _StubPool(), raising=False
        )

        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Position sort",
                    created_by=user_id,
                ),
            )
        )
        run_db(_link_authoring_conversation(workspace_id, dataset_id, dashboard.id))

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        with client.stream(
            "POST",
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/authoring/build",
            json={
                "tiles": [
                    {
                        "index": 0,
                        "question": "Conversion by site",
                        "widget_type": "ranked_breakdown",
                        "rationale": "Breakdown",
                    }
                ],
                "controls": [
                    {
                        "index": 0,
                        "control_type": "parameter",
                        "label": "Position sort",
                        "rationale": "Sort by position metric",
                        "param_name": "position_sort",
                        "target_alias": "sort_metric",
                        "options": [
                            {
                                "label": "Average",
                                "expression_sql": "AVG(operator_position)",
                            },
                            {
                                "label": "Best",
                                "expression_sql": "MIN(operator_position)",
                            },
                        ],
                        "default": "Average",
                    }
                ],
            },
            headers=headers,
        ) as response:
            body = "".join(response.iter_text())
        assert response.status_code == 200, body

        frames = _sse_frames(body)
        stored = run_db(get_dashboard(workspace_id, dashboard.id))
        controls = stored.controls if stored is not None else None
        return controls, frames
    finally:
        run_db(_cleanup(workspace_id, user_id))
