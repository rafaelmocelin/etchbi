from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.authoring_workspace import layout_diff_operations, load_pin_tile_info
from backend.kept_answers.keep import (
    dashboard_for_conversation,
    ensure_conversation_report,
)
from backend.reports.context import load_editable_views, report_surface_block
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import OperationStateConflictError
from backend.storage.conversations import (
    AssistantTurnDraft,
    UserTurnDraft,
    append_assistant_turn,
    append_user_turn,
    create_conversation,
)
from backend.storage.dashboard_operations import list_operations, undo_operation
from backend.storage.dashboards import StoredDashboard, get_dashboard, update_dashboard
from backend.storage.pins import get_pin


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
    dataset_id: uuid.UUID,
    *,
    role: str = "admin",
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Edit API', 'edit-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Edit User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, :role)"
            ),
            {"ws": workspace_id, "u": user_id, "role": role},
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
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        if role != "admin":
            await session.execute(
                text(
                    "INSERT INTO dataset_members (workspace_id, dataset_id, user_id,"
                    " can_view, can_chat) VALUES (:ws, :ds, :u, true, :chat)"
                ),
                {
                    "ws": workspace_id,
                    "ds": dataset_id,
                    "u": user_id,
                    "chat": role != "viewer",
                },
            )
        await session.commit()


async def _add_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Other', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, :role)"
            ),
            {"ws": workspace_id, "u": user_id, "role": role},
        )
        await session.execute(
            text(
                "INSERT INTO dataset_members (workspace_id, dataset_id, user_id,"
                " can_view, can_chat) VALUES (:ws, :ds, :u, true, true)"
            ),
            {"ws": workspace_id, "ds": dataset_id, "u": user_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, *user_ids: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_operations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :ws
                )
                """
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :ws"),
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
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"), {"id": user_id}
            )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def _keep_report(
    workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID
) -> tuple[uuid.UUID, str, int]:
    conversation = run_db(create_conversation(workspace_id, dataset_id))
    run_db(
        append_user_turn(
            workspace_id, conversation.id, UserTurnDraft(content="How many orders?")
        )
    )
    rows = [{"orders": 42, "site": "London"}]
    turn = run_db(
        append_assistant_turn(
            workspace_id,
            conversation.id,
            AssistantTurnDraft(
                content="There were 42 orders.",
                sql_runs=[
                    {
                        "sql": "SELECT COUNT(*) AS orders FROM orders",
                        "designated": True,
                        "result_sample": rows,
                    }
                ],
                widget_spec={
                    "widget": "single_number",
                    "version": 1,
                    "eyebrow": "Metric",
                    "label": "Orders",
                    "value": "42",
                    "value_key": "orders",
                },
                thinking_trace=[],
                state="complete",
                semantic_layer_version="semantic-v1",
                context_policy_version="quality-v1",
            ),
        )
    )
    client = TestClient(create_app())
    kept = client.post(
        f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
        f"/turns/{turn.id}/keep",
        headers=_auth(user_id, workspace_id),
    )
    assert kept.status_code == 201, kept.text
    # Keep saves the Answer on its own (RB-5); the edit tests need it on a report,
    # so the report is made and the Kept Answer placed on it directly.
    assert kept.json()["report_id"] is None
    tile_id = kept.json()["pin_id"]
    dashboard, _created = run_db(
        ensure_conversation_report(
            workspace_id,
            conversation_id=conversation.id,
            dataset_id=dataset_id,
            created_by=user_id,
        )
    )
    run_db(_place_tile(workspace_id, dashboard.id, tile_id))
    placed = run_db(get_dashboard(workspace_id, dashboard.id))
    assert placed is not None
    return conversation.id, tile_id, placed.version


async def _place_tile(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID, tile_id: str
) -> None:
    layout = [{"i": tile_id, "x": 0, "y": 0, "w": 6, "h": 6, "user_placed": False}]
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE dashboards SET layout = CAST(:layout AS jsonb),"
                " version = version + 1 WHERE id = :id AND workspace_id = :ws"
            ),
            {"layout": json.dumps(layout), "id": dashboard_id, "ws": workspace_id},
        )
        await session.commit()


@pytest.mark.parametrize("previous", [None, "An earlier published title"])
def test_retitle_tile_records_undoable_operation(previous: str | None) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        pin = run_db(get_pin(workspace_id, uuid.UUID(tile_id)))
        original = run_db(dashboard_for_conversation(workspace_id, conversation_id))
        assert pin is not None and original is not None
        if previous is not None:
            updated = run_db(
                update_dashboard(
                    workspace_id,
                    original.id,
                    layout=[{**original.layout[0], "pin_title_override": previous}],
                    expected_version=version,
                )
            )
            assert isinstance(updated, StoredDashboard)
            original = updated
            version = original.version
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "retitle_tile",
                "arguments": {"tile_id": tile_id, "title": "Net orders"},
                "expected_version": version,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "applied"
        assert body["undoable"] is True
        assert body["operation_id"]
        dashboard = run_db(
            get_dashboard(
                workspace_id,
                uuid.UUID(
                    client.get(
                        f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/canvas",
                        headers=_auth(user_id, workspace_id),
                    ).json()["report_id"]
                ),
            )
        )
        assert dashboard is not None
        assert dashboard.layout[0].get("pin_title_override") == "Net orders"
        assert body["dashboard_version"] == version + 1
        assert run_db(get_pin(workspace_id, pin.id)) == pin
        assert (
            run_db(load_pin_tile_info(workspace_id, dashboard))[tile_id].title
            == "Net orders"
        )
        assert (
            run_db(load_editable_views(workspace_id, dashboard))[tile_id].title
            == "Net orders"
        )
        assert "[0] Net orders" in run_db(report_surface_block(workspace_id, dashboard))
        undo = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "undo_last_operation",
                "expected_version": body["dashboard_version"],
            },
        )
        assert undo.status_code == 200, undo.text
        assert undo.json()["status"] == "applied"
        restored = run_db(get_dashboard(workspace_id, original.id))
        assert restored is not None
        assert restored.layout == original.layout
        assert restored.version == version + 2
        assert run_db(get_pin(workspace_id, pin.id)) == pin
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_report_title_change_uses_the_same_history_from_both_editors() -> None:
    tile = {"i": "one", "x": 5}
    original = {**tile, "pin_title_override": "April orders"}
    renamed = {**tile, "pin_title_override": "London orders"}
    for before, previous in [(tile, "Orders"), (original, "April orders")]:
        operations = layout_diff_operations([before], [renamed], {"one": "Orders"})
        assert len(operations) == 1
        op = operations[0]
        assert op.op_type == "retitle_tile"
        assert op.previous_title == previous
        assert op.new_title == "London orders"
        assert layout_diff_operations([renamed], [renamed], {"one": "Orders"}) == []


def test_a_shared_answer_can_have_two_report_titles_and_resists_stale_undo() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        other = run_db(create_conversation(workspace_id, dataset_id))
        second, _ = run_db(
            ensure_conversation_report(
                workspace_id,
                conversation_id=other.id,
                dataset_id=dataset_id,
                created_by=user_id,
            )
        )
        run_db(_place_tile(workspace_id, second.id, tile_id))
        client = TestClient(create_app())
        auth = _auth(user_id, workspace_id)
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=auth,
            json={
                "tool": "retitle_tile",
                "arguments": {"tile_id": tile_id, "title": "Team orders"},
                "expected_version": version,
            },
        )
        assert response.status_code == 200, response.text
        operation_id = uuid.UUID(response.json()["operation_id"])
        first = run_db(dashboard_for_conversation(workspace_id, conversation_id))
        untouched = run_db(get_dashboard(workspace_id, second.id))
        assert first is not None and untouched is not None
        assert (
            run_db(load_pin_tile_info(workspace_id, untouched))[tile_id].title
            != "Team orders"
        )

        # A direct Kept Answer edit only affects the Report that inherits its title.
        renamed = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{tile_id}",
            headers=auth,
            json={"title": "Orders for every site"},
        )
        assert renamed.status_code == 200, renamed.text
        assert (
            run_db(load_pin_tile_info(workspace_id, first))[tile_id].title
            == "Team orders"
        )
        assert (
            run_db(load_pin_tile_info(workspace_id, untouched))[tile_id].title
            == "Orders for every site"
        )
        history, _ = run_db(list_operations(workspace_id, first.id))
        assert [item.id for item in history if item.op_type == "retitle_tile"] == [
            operation_id
        ]
        assert (
            run_db(list_operations(workspace_id, second.id))[0][0].op_type
            == "retitle_tile"
        )

        changed = run_db(
            update_dashboard(
                workspace_id,
                first.id,
                expected_version=first.version,
                layout=[{**first.layout[0], "pin_title_override": "Later title"}],
            )
        )
        assert isinstance(changed, StoredDashboard)

        async def undo_stale() -> None:
            async with metadata_session() as session:
                with pytest.raises(OperationStateConflictError):
                    await undo_operation(
                        session, operation_id, workspace_id=workspace_id
                    )

        run_db(undo_stale())
        assert run_db(get_dashboard(workspace_id, first.id)) == changed
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_revision_conflict_does_not_mutate() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        client = TestClient(create_app())
        stale = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "retitle_tile",
                "arguments": {"tile_id": tile_id, "title": "Should not land"},
                "expected_version": 0,
            },
        )
        assert version >= 1
        assert stale.status_code == 409
        assert stale.json()["detail"]["status"] == "conflict"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_global_filter_is_one_undoable_control_op() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, _tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "upsert_filter_control",
                "arguments": {
                    "column": "site",
                    "kind": "multi_select",
                    "scope": "report",
                },
                "expected_version": version,
                "utterance": "Change the report to filter by site",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "applied"
        assert response.json()["undoable"] is True
        canvas = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/canvas",
            headers=_auth(user_id, workspace_id),
        )
        dashboard = run_db(
            get_dashboard(workspace_id, uuid.UUID(canvas.json()["report_id"]))
        )
        assert dashboard is not None
        assert dashboard.controls is not None
        filters = dashboard.controls["filters"]
        assert isinstance(filters, list)
        first = filters[0]
        assert isinstance(first, dict)
        assert first["column"] == "site"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_unclear_filter_scope_is_clarified() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, _tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "upsert_filter_control",
                "arguments": {"column": "site"},
                "expected_version": version,
                "utterance": "Filter to London",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "clarify"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_incompatible_global_filter_is_named() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, _tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "upsert_filter_control",
                "arguments": {
                    "column": "region",
                    "kind": "multi_select",
                    "scope": "report",
                },
                "expected_version": version,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "applied"
        assert any("region" in item for item in body["incompatibilities"])
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_save_layout_records_undoable_move() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, tile_id, version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        client = TestClient(create_app())
        canvas = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/canvas",
            headers=_auth(user_id, workspace_id),
        )
        dashboard = run_db(
            get_dashboard(workspace_id, uuid.UUID(canvas.json()["report_id"]))
        )
        assert dashboard is not None
        item = dict(dashboard.layout[0])
        y = item.get("y", 0)
        item["y"] = (y if isinstance(y, int) else 0) + 4
        item["user_placed"] = True
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/edits",
            headers=_auth(user_id, workspace_id),
            json={
                "tool": "save_layout",
                "arguments": {"layout": [item]},
                "expected_version": version,
                "selected_tile_id": tile_id,
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "applied"
        assert response.json()["undoable"] is True
        refreshed = run_db(get_dashboard(workspace_id, dashboard.id))
        assert refreshed is not None
        assert refreshed.layout[0]["y"] == item["y"]
        assert refreshed.layout[0]["user_placed"] is True
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_viewer_edit_cannot_reveal_or_change_an_authoring_conversation() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, dataset_id, role="admin"))
    try:
        conversation_id, tile_id, version = _keep_report(
            workspace_id, admin_id, dataset_id
        )
        run_db(_add_member(workspace_id, viewer_id, dataset_id, role="viewer"))
        client = TestClient(create_app())
        before = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/canvas",
            headers=_auth(admin_id, workspace_id),
        )
        report_id = uuid.UUID(before.json()["report_id"])
        previous = run_db(get_dashboard(workspace_id, report_id))
        pin_id = uuid.UUID(tile_id)
        previous_pin = run_db(get_pin(workspace_id, pin_id))
        assert previous is not None and previous_pin is not None

        def edit(target: uuid.UUID) -> Response:
            return client.post(
                f"/api/workspaces/{workspace_id}/conversations/{target}/edits",
                headers=_auth(viewer_id, workspace_id),
                json={
                    "tool": "retitle_tile",
                    "arguments": {"tile_id": tile_id, "title": "Hacked"},
                    "expected_version": version,
                },
            )

        # Viewers may read a publication but cannot discover its draft history.
        response = edit(conversation_id)
        missing = edit(uuid.uuid4())
        assert response.status_code == missing.status_code == 404
        assert response.json() == missing.json()
        assert run_db(get_dashboard(workspace_id, report_id)) == previous
        assert run_db(get_pin(workspace_id, pin_id)) == previous_pin
    finally:
        run_db(_cleanup(workspace_id, admin_id, viewer_id))


def _apply_as_model(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    tool: str,
    arguments: dict[str, Any],
    utterance: str = "",
    selected_tile_id: str | None = None,
) -> Any:
    """Run one edit the way a model tool call reaches it, not a click.

    The `/edits` endpoint is the manual surface, and `source="manual"` is its
    own authority — direct manipulation says what it targets by targeting it.
    These are the rules for a change the model chose, so they have to be
    exercised through the seam the model's tool call actually uses.
    """

    from backend.canvas_edit.apply import apply_edit

    async def run() -> Any:
        dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
        assert dashboard is not None
        return await apply_edit(
            workspace_id,
            dashboard,
            tool=tool,
            arguments=arguments,
            can_edit=True,
            expected_version=dashboard.version,
            selected_tile_id=selected_tile_id,
            utterance=utterance,
            conversation_id=conversation_id,
            source="ai",
        )

    return run_db(run())


def test_a_report_rename_is_never_redirected_into_the_tile_it_names() -> None:
    """Audit finding G, second reproduction — the one that shipped wrong.

    "Give the report a new title: Revenue snapshot" was not matched by the
    report-target regex, and the words uniquely matched a tile called
    Revenue, so the rename was redirected onto that tile: the report kept its
    old name and a view the user never mentioned was renamed instead. The
    kind of thing being renamed is now a typed argument, and nothing re-reads
    the sentence to overrule it — so the tile still matches by name, and that
    no longer matters.
    """

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, tile_id, _version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        before = run_db(get_pin(workspace_id, uuid.UUID(tile_id)))
        named = _apply_as_model(
            workspace_id,
            conversation_id,
            tool="retitle",
            arguments={"target": "tile", "tile_id": tile_id, "title": "Revenue"},
        )
        assert named.status == "applied"

        # Selected, named in the sentence, and the only view on the canvas —
        # every signal that used to decide this points at the tile. None of
        # them is the declared target, so none of them gets a vote.
        renamed = _apply_as_model(
            workspace_id,
            conversation_id,
            tool="retitle",
            arguments={"target": "report", "title": "Revenue snapshot"},
            utterance="Give the report a new title: Revenue snapshot",
            selected_tile_id=tile_id,
        )
        assert renamed.status == "applied", renamed.summary

        dashboard = run_db(dashboard_for_conversation(workspace_id, conversation_id))
        assert dashboard is not None
        assert dashboard.title == "Revenue snapshot"
        assert dashboard.layout[0]["pin_title_override"] == "Revenue"
        assert run_db(get_pin(workspace_id, uuid.UUID(tile_id))) == before
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_rename_that_never_says_what_it_renames_asks() -> None:
    """Silence is a question, not a default.

    Defaulting an undeclared rename to the report would put the old defect
    back with a shorter fuse: the one case the wording heuristic got wrong is
    exactly the case where the model is most likely to omit the argument.
    """

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation_id, _tile_id, _version = _keep_report(
            workspace_id, user_id, dataset_id
        )
        before = run_db(dashboard_for_conversation(workspace_id, conversation_id))
        assert before is not None

        result = _apply_as_model(
            workspace_id,
            conversation_id,
            tool="retitle",
            arguments={"title": "Something else"},
            utterance="rename it to Something else",
        )
        assert result.status == "clarify"

        after = run_db(dashboard_for_conversation(workspace_id, conversation_id))
        assert after is not None
        assert after.title == before.title
        assert after.version == before.version
    finally:
        run_db(_cleanup(workspace_id, user_id))
