"""`infra/scripts/clean_start.py`: dry run by default, deletes only on `--execute`.

Runs against the hermetic test database (the root conftest isolates it).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass

import pytest
from infra.scripts import clean_start
from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboard_sharing import create_share_link, set_viewer_grant
from backend.storage.kept_answer_versions import create_version_in_session


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


@dataclass(frozen=True, slots=True)
class _Seeded:
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    connection_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID
    dashboard_id: uuid.UUID
    pin_id: uuid.UUID


async def _seed_workspace(label: str) -> _Seeded:
    ids = _Seeded(
        workspace_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        connection_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        dashboard_id=uuid.uuid4(),
        pin_id=uuid.uuid4(),
    )
    widget_spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "FTDs",
        "value": "101",
        "value_key": "ftds",
    }
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {
                "id": ids.workspace_id,
                "name": f"Clean start {label}",
                "slug": f"clean-start-{ids.workspace_id}",
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Clean Start', 'x')"
            ),
            {"id": ids.user_id, "email": f"{ids.user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')"
            ),
            {"ws": ids.workspace_id, "u": ids.user_id},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                " :ct, :nonce, 'v1')"
            ),
            {
                "id": ids.connection_id,
                "ws": ids.workspace_id,
                "ct": b"ct",
                "nonce": b"n",
            },
        )
        await session.execute(
            text(
                "INSERT INTO datasets (id, workspace_id, connection_id,"
                " schema_name, table_name, kind, semantic_layer, profiling,"
                " starter_questions, configurator_state)"
                " VALUES (:id, :ws, :conn, 'public', 'orders', 'table',"
                " CAST(:semantic AS jsonb), '{}'::jsonb, '[]'::jsonb, 'ready')"
            ),
            {
                "id": ids.dataset_id,
                "ws": ids.workspace_id,
                "conn": ids.connection_id,
                "semantic": json.dumps({"table": {"grain": "one row per order"}}),
            },
        )
        await session.execute(
            text(
                "INSERT INTO conversations (id, workspace_id, dataset_id)"
                " VALUES (:id, :ws, :ds)"
            ),
            {
                "id": ids.conversation_id,
                "ws": ids.workspace_id,
                "ds": ids.dataset_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO dashboards (id, workspace_id, dataset_id, title,"
                " created_by, authoring_conversation_id)"
                " VALUES (:id, :ws, :ds, 'Weekly review', :user, :conv)"
            ),
            {
                "id": ids.dashboard_id,
                "ws": ids.workspace_id,
                "ds": ids.dataset_id,
                "user": ids.user_id,
                "conv": ids.conversation_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO pins (id, workspace_id, dataset_id, title,"
                " original_question, sql, widget_spec, widget_catalog_version,"
                " skill_version, time_reference_mode, last_result_rows)"
                " VALUES (:id, :ws, :ds, 'FTDs', 'FTDs by squad',"
                " 'SELECT 1 AS ftds', CAST(:spec AS jsonb), 'v1', 'answer-v1',"
                " 'rolling_30d', '[]'::jsonb)"
            ),
            {
                "id": ids.pin_id,
                "ws": ids.workspace_id,
                "ds": ids.dataset_id,
                "spec": json.dumps(widget_spec),
            },
        )
        await session.execute(
            text(
                "INSERT INTO conversation_turns"
                " (id, conversation_id, sequence, role, content, state,"
                "  seeded_from_pin_id)"
                " VALUES (:id, :conv, 1, 'user', 'FTDs by squad', 'complete',"
                "  :pin)"
            ),
            {"id": uuid.uuid4(), "conv": ids.conversation_id, "pin": ids.pin_id},
        )
        await create_version_in_session(
            session,
            workspace_id=ids.workspace_id,
            pin_id=ids.pin_id,
            version=1,
            change_reason="created",
            changed_fields=[],
            created_by=None,
            sql="SELECT 1 AS ftds",
            statements=None,
            widget_spec=widget_spec,
            semantic_layer_version=None,
            widget_catalog_version="v1",
            skill_version="answer-v1",
            time_reference_mode="rolling_30d",
        )
        await session.execute(
            text(
                "INSERT INTO dashboard_operations (id, workspace_id, dashboard_id,"
                " seq, op_type, status, source, summary)"
                " VALUES (:id, :ws, :dash, 1, 'add_tile', 'applied', 'manual',"
                " 'Added a tile')"
            ),
            {"id": uuid.uuid4(), "ws": ids.workspace_id, "dash": ids.dashboard_id},
        )
        await session.execute(
            text(
                "INSERT INTO dashboard_audit (id, workspace_id, dashboard_id, event)"
                " VALUES (:id, :ws, :dash, 'dashboard.exported')"
            ),
            {"id": uuid.uuid4(), "ws": ids.workspace_id, "dash": ids.dashboard_id},
        )
        for scope_kind, report_id, conversation_id in (
            ("conversation", None, ids.conversation_id),
            ("report", ids.dashboard_id, None),
        ):
            await session.execute(
                text(
                    "INSERT INTO memory_entries (id, logical_id, workspace_id,"
                    " dataset_id, conversation_id, report_id, scope_kind, category,"
                    " key, source_kind, trust_level)"
                    " VALUES (:id, :logical, :ws, :ds, :conv, :report, :scope,"
                    " 'preference', 'time-grain', 'user_explicit', 'confirmed')"
                ),
                {
                    "id": uuid.uuid4(),
                    "logical": f"mem-{uuid.uuid4()}",
                    "ws": ids.workspace_id,
                    "ds": ids.dataset_id,
                    "conv": conversation_id,
                    "report": report_id,
                    "scope": scope_kind,
                },
            )
        await session.commit()
    await create_share_link(ids.workspace_id, ids.dashboard_id, created_by=ids.user_id)
    await set_viewer_grant(
        ids.workspace_id, ids.dashboard_id, ids.user_id, granted_by=ids.user_id
    )
    return ids


async def _count(table: str, workspace_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        result = await session.scalar(
            text(f"SELECT count(*) FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
            {"ws": workspace_id},
        )
        return int(result or 0)


async def _purge(ids: _Seeded) -> None:
    async with metadata_session() as session:
        for table in (
            "memory_entries",
            "dashboards",
            "pins",
            "conversations",
            "datasets",
            "connections",
            "workspace_members",
        ):
            await session.execute(
                text(f"DELETE FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
                {"ws": ids.workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ids.workspace_id}
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"), {"id": ids.user_id}
        )
        await session.commit()


_DELETED_TABLES = (
    "dashboards",
    "pins",
    "kept_answer_versions",
    "dashboard_operations",
    "dashboard_share_links",
    "dashboard_members",
    "dashboard_audit",
)
_KEPT_TABLES = ("connections", "datasets", "conversations", "workspace_members")


async def _snapshot(ids: _Seeded) -> dict[str, int]:
    return {
        table: await _count(table, ids.workspace_id)
        for table in (*_DELETED_TABLES, *_KEPT_TABLES, "memory_entries")
    }


def test_a_dry_run_reports_the_counts_and_deletes_nothing() -> None:
    async def scenario() -> None:
        ids = await _seed_workspace("dry")
        try:
            before = await _snapshot(ids)
            plan = await clean_start.clean_start([ids.workspace_id], execute=False)

            assert plan.executed is False
            would_delete = {item.table: item.rows for item in plan.deleted}
            for table in _DELETED_TABLES:
                assert would_delete[table] == 1, table
            # The report-scoped memory entry goes; the conversation-scoped one stays.
            assert would_delete["memory_entries"] == 1
            kept = {item.table: item.rows for item in plan.kept}
            assert kept["connections"] == 1
            assert kept["datasets"] == 1
            assert kept["conversations"] == 1
            assert kept["conversation_turns"] == 1
            assert kept["memory_entries"] == 1
            assert await _snapshot(ids) == before
        finally:
            await _purge(ids)

    run_db(scenario())


def test_execute_deletes_reports_and_saved_items_and_keeps_the_rest() -> None:
    async def scenario() -> None:
        ids = await _seed_workspace("execute")
        other = await _seed_workspace("other")
        try:
            other_before = await _snapshot(other)
            plan = await clean_start.clean_start([ids.workspace_id], execute=True)

            assert plan.executed is True
            deleted = {item.table: item.rows for item in plan.deleted}
            for table in _DELETED_TABLES:
                assert deleted[table] == 1, table
            after = await _snapshot(ids)
            for table in _DELETED_TABLES:
                assert after[table] == 0, table
            # Everything the rebuild builds on survives.
            for table in _KEPT_TABLES:
                assert after[table] == 1, table
            async with metadata_session() as session:
                turns = await session.scalar(
                    text(
                        "SELECT count(*) FROM conversation_turns"
                        " WHERE conversation_id = :conv"
                    ),
                    {"conv": ids.conversation_id},
                )
                seeded_from = list(
                    await session.scalars(
                        text(
                            "SELECT seeded_from_pin_id FROM conversation_turns"
                            " WHERE conversation_id = :conv"
                        ),
                        {"conv": ids.conversation_id},
                    )
                )
                kept_memory = await session.scalars(
                    text(
                        "SELECT scope_kind FROM memory_entries WHERE workspace_id = :ws"
                    ),
                    {"ws": ids.workspace_id},
                )
            assert turns == 1
            assert seeded_from == [None]
            assert list(kept_memory) == ["conversation"]
            # Another workspace is untouched.
            assert await _snapshot(other) == other_before
        finally:
            await _purge(ids)
            await _purge(other)

    run_db(scenario())


def test_main_is_a_dry_run_until_execute_is_passed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def scenario() -> None:
        ids = await _seed_workspace("main")
        try:
            assert await clean_start.main(["--workspace", str(ids.workspace_id)]) == 0
            printed = capsys.readouterr().out
            assert "Would delete" in printed
            assert "Dry run: nothing was deleted" in printed
            assert await _count("dashboards", ids.workspace_id) == 1

            assert (
                await clean_start.main(
                    ["--workspace", str(ids.workspace_id), "--execute"]
                )
                == 0
            )
            printed = capsys.readouterr().out
            assert "Deleted" in printed
            assert await _count("dashboards", ids.workspace_id) == 0
            assert await _count("datasets", ids.workspace_id) == 1
        finally:
            await _purge(ids)

    run_db(scenario())


def test_an_unknown_workspace_is_refused_before_anything_is_deleted() -> None:
    async def scenario() -> None:
        with pytest.raises(LookupError):
            await clean_start.clean_start([uuid.uuid4()], execute=True)

    run_db(scenario())


def test_a_target_is_required() -> None:
    with pytest.raises(SystemExit):
        asyncio.run(clean_start.main([]))
