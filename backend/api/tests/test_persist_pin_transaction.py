"""PRD completion-gap milestone P4: the pin-persistence transaction seam.

`persist_pin_to_dashboard` used to be the only way to publish a pin, and it
opened and committed its own session — so nothing else could join its
transaction. `persist_pin_in_session` is the session-taking core extracted
from it: the construction worker's `ItemCommit.publish` (backend/construction/
completion.py) uses it to commit a build item's result in the same
transaction as the pin and its placement. These tests guard the extraction
directly, against the real database, rather than trusting the split by
inspection.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
from sqlalchemy import text

from backend.reports import persist as dc
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import DashboardDraft, create_dashboard, get_dashboard
from backend.storage.kept_answer_versions import list_versions
from backend.storage.pins import PinDraft, get_pin


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Persist Pin', 'persist-pin', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Tile Owner', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO connections"
                " (id, workspace_id, name, host, port, database_name, username,"
                "  password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                "  :ct, :nonce, 'v1')"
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
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"), {"ws": workspace_id}
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
        await session.commit()


def _draft(dataset_id: uuid.UUID, user_id: uuid.UUID, title: str) -> PinDraft:
    return PinDraft(
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title=title,
        original_question="How many orders?",
        sql="SELECT 1 AS orders",
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "title": title,
            "value": 1,
            "format": "integer",
        },
        prose=None,
        widget_catalog_version="v1",
        skill_version="v3",
        created_by=user_id,
    )


async def _pin_count(workspace_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        return int(
            await session.scalar(
                text("SELECT count(*) FROM pins WHERE workspace_id = :ws"),
                {"ws": workspace_id},
            )
            or 0
        )


def test_persist_pin_in_session_rollback_leaves_no_pin_or_layout_entry() -> None:
    """The invariant the whole completion-transaction milestone rests on.

    A caller that flushes a pin through the session core and then rolls back
    its own transaction — exactly what happens when a build item's completion
    write fails after the pin has been flushed — must be left with nothing
    durable: not the pin row, not a layout entry pointing at it.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            dashboard = await create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Orders", created_by=user_id
                ),
            )

            async with metadata_session() as session:
                pin = await dc.persist_pin_in_session(
                    session,
                    workspace_id,
                    dashboard.id,
                    _draft(dataset_id, user_id, "Orders"),
                    result_rows=[{"orders": 1}],
                    layout_hint=dc.LayoutHint(w=6, h=6),
                )
                pin_id = pin.id
                await session.rollback()

            assert await get_pin(workspace_id, pin_id) is None
            assert await _pin_count(workspace_id) == 0
            stored_dashboard = await get_dashboard(workspace_id, dashboard.id)
            assert stored_dashboard is not None
            assert stored_dashboard.layout == []
            assert stored_dashboard.version == dashboard.version
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_persist_pin_to_dashboard_commits_pin_and_placement_together() -> None:
    """Guards the extraction: the committing wrapper must behave as before.

    `persist_pin_to_dashboard` is now `persist_pin_in_session` plus commit +
    refresh. This proves that split kept both halves of the original
    behaviour — a successful call publishes the pin and its layout entry
    together, and a stale `expected_version` still raises without writing
    anything.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            dashboard = await create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Orders", created_by=user_id
                ),
            )
            starting_version = dashboard.version

            stored_pin = await dc.persist_pin_to_dashboard(
                workspace_id,
                dashboard.id,
                _draft(dataset_id, user_id, "Orders"),
                result_rows=[{"orders": 1}],
                layout_hint=dc.LayoutHint(x=0, y=0, w=6, h=6),
                expected_version=starting_version,
            )

            reloaded_pin = await get_pin(workspace_id, stored_pin.id)
            assert reloaded_pin is not None
            after_first = await get_dashboard(workspace_id, dashboard.id)
            assert after_first is not None
            assert after_first.layout == [
                {"i": str(stored_pin.id), "x": 0, "y": 0, "w": 6, "h": 6}
            ]
            assert after_first.version == starting_version + 1

            # `starting_version` is now stale: the placement above bumped it.
            with pytest.raises(dc.PinPersistError, match="version conflict"):
                await dc.persist_pin_to_dashboard(
                    workspace_id,
                    dashboard.id,
                    _draft(dataset_id, user_id, "Orders (conflict)"),
                    result_rows=[{"orders": 2}],
                    layout_hint=dc.LayoutHint(x=0, y=8, w=6, h=6),
                    expected_version=starting_version,
                )

            after_conflict = await get_dashboard(workspace_id, dashboard.id)
            assert after_conflict is not None
            assert after_conflict.layout == after_first.layout
            assert after_conflict.version == after_first.version
            assert await _pin_count(workspace_id) == 1
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_persist_pin_in_session_writes_the_kept_answers_first_version() -> None:
    """Every built view is a Kept Answer, so it owes a version 1.

    This is the path every constructed tile and every Keep takes — it builds
    its `Pin` directly so it can join the caller's transaction rather than
    calling `create_pin`. Without this, the common creation path would leave
    a Kept Answer with no record of what it originally meant, and the version
    chain would be true only of the paths nobody uses.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            dashboard = await create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Orders", created_by=user_id
                ),
            )
            stored_pin = await dc.persist_pin_to_dashboard(
                workspace_id,
                dashboard.id,
                _draft(dataset_id, user_id, "Orders"),
                result_rows=[{"orders": 1}],
                layout_hint=dc.LayoutHint(x=0, y=0, w=6, h=6),
            )

            versions = await list_versions(workspace_id, stored_pin.id)
            assert len(versions) == 1
            version = versions[0]
            assert version.version == 1
            assert version.change_reason == "created"
            assert version.changed_fields == []
            assert version.sql == "SELECT 1 AS orders"

            reloaded = await get_pin(workspace_id, stored_pin.id)
            assert reloaded is not None
            assert reloaded.current_version_id == version.id
            # The cached rows were produced by this version, and are stamped
            # with it, so a later revision can be told from a stale result.
            assert reloaded.last_result_version_id == version.id
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_a_rolled_back_publish_leaves_no_version_behind() -> None:
    """The version joins the transaction; it does not outlive a failed one."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            dashboard = await create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Orders", created_by=user_id
                ),
            )
            async with metadata_session() as session:
                pin = await dc.persist_pin_in_session(
                    session,
                    workspace_id,
                    dashboard.id,
                    _draft(dataset_id, user_id, "Orders"),
                    result_rows=[{"orders": 1}],
                    layout_hint=dc.LayoutHint(w=6, h=6),
                )
                pin_id = pin.id
                await session.rollback()

            assert await list_versions(workspace_id, pin_id) == ()
            async with metadata_session() as session:
                remaining = await session.scalar(
                    text(
                        "SELECT count(*) FROM kept_answer_versions"
                        " WHERE workspace_id = :ws"
                    ),
                    {"ws": workspace_id},
                )
            assert int(remaining or 0) == 0
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())
