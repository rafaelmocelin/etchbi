from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.dashboard_api_fixtures import seed_report_response
from backend.shared.db import get_engine, metadata_session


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
    *,
    role: str = "admin",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Pins API', 'pins-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Pin User', 'x')"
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
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE workspace_id = :ws"),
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
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


async def _seed_workspace_user(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
    display_name: str = "Extra Pin User",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": user_id,
                "email": f"{user_id}@example.com",
                "display_name": display_name,
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "role": role,
            },
        )
        await session.commit()


async def _cleanup_workspace_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_members WHERE user_id = :id"),
            {"id": user_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE user_id = :id"),
            {"id": user_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


async def _set_dataset_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    can_view: bool,
    can_chat: bool,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dataset_members (
                    dataset_id,
                    user_id,
                    workspace_id,
                    can_view,
                    can_chat
                ) VALUES (
                    :dataset_id,
                    :user_id,
                    :workspace_id,
                    :can_view,
                    :can_chat
                )
                ON CONFLICT (dataset_id, user_id)
                DO UPDATE SET
                    workspace_id = EXCLUDED.workspace_id,
                    can_view = EXCLUDED.can_view,
                    can_chat = EXCLUDED.can_chat
                """
            ),
            {
                "dataset_id": dataset_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
                "can_view": can_view,
                "can_chat": can_chat,
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str,
) -> None:
    async with metadata_session() as session:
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
                    'public', :table_name, 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "ws": workspace_id,
                "conn": connection_id,
                "table_name": table_name,
            },
        )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


_PIN_WIDGET_SPEC: dict[str, object] = {
    "type": "single_number",
    "value": 42000,
    "label": "Revenue",
}

_PIN_BODY = {
    "title": "Revenue last month",
    "original_question": "What was revenue last month?",
    "sql": "SELECT SUM(amount) FROM orders WHERE created_at >= '2026-04-01'",
    "widget_spec": _PIN_WIDGET_SPEC,
    "prose": "Revenue was $42,000 last month.",
    "widget_catalog_version": "v1",
    "skill_version": "v1",
    "time_reference_mode": "as_written",
}


async def _validated_pin_turn(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    prior_runs: list[dict[str, object]] | None = None,
    with_rows: bool = False,
    result_sample: list[dict[str, object]] | None = None,
    sql: str | None = None,
    widget_spec: dict[str, object] | None = None,
    designated: bool = True,
):
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    if result_sample is not None:
        row_payload: dict[str, object] = {
            "result_sample": result_sample,
            "row_count": len(result_sample),
        }
    elif with_rows:
        row_payload = {"result_sample": [{"revenue": 42000}], "row_count": 1}
    else:
        row_payload = {}
    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id,
        conversation.id,
        UserTurnDraft(content=str(_PIN_BODY["original_question"])),
    )
    turn = await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content=str(_PIN_BODY["prose"]),
            sql_runs=[
                *(prior_runs or []),
                {
                    "sql": sql or _PIN_BODY["sql"],
                    **({"designated": True} if designated else {}),
                    **row_payload,
                },
            ],
            widget_spec=widget_spec or _PIN_WIDGET_SPEC,
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="quality-v1",
        ),
    )
    return conversation, turn


async def _read_pin(workspace_id: uuid.UUID, pin_id: uuid.UUID):
    """The stored Pin, for asserting on fields the API does not return."""
    from backend.storage.pins import get_pin

    return await get_pin(workspace_id, pin_id)


def _seed_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    created_by: uuid.UUID | None = None,
    *,
    title: str = "Revenue last month",
):
    """A Pin written straight through storage, as the Keep and report-edit flows
    leave one. These tests exercise what happens to a Pin afterwards."""
    from backend.reports.persist import default_pin_skill_version
    from backend.storage.pins import PinDraft, create_pin
    from backend.widgets.registry import CATALOG_VERSION

    return run_db(
        create_pin(
            workspace_id,
            PinDraft(
                dataset_id=dataset_id,
                conversation_id=None,
                turn_id=None,
                title=title,
                original_question=str(_PIN_BODY["original_question"]),
                sql=str(_PIN_BODY["sql"]),
                widget_spec=dict(_PIN_WIDGET_SPEC),
                prose=str(_PIN_BODY["prose"]),
                widget_catalog_version=CATALOG_VERSION,
                skill_version=default_pin_skill_version(),
                created_by=created_by,
            ),
        )
    )


# ─── Route guards on the Pins routes, and the same rules on Keep ─────────────
#
# Creating a Pin over HTTP is gone: a Kept Answer comes from the Keep flow
# (`POST …/conversations/{id}/turns/{turn_id}/keep`). What the old create route
# enforced as route guards is exercised below through the list route, which
# carries the same `require_capability` / `require_dataset_access` dependencies,
# and what it enforced about the turn is exercised through Keep.


_KEEPABLE_WIDGET: dict[str, object] = {
    "widget": "single_number",
    "version": 1,
    "eyebrow": "Metric",
    "label": "Revenue",
    "value": "42000",
    "value_key": "revenue",
}


def _keep_path(
    workspace_id: uuid.UUID, conversation_id: uuid.UUID, turn_id: uuid.UUID
) -> str:
    return (
        f"/api/workspaces/{workspace_id}/conversations/{conversation_id}"
        f"/turns/{turn_id}/keep"
    )


def test_viewer_lacking_pin_create_denial_reaches_privacy_safe_route_telemetry(
    monkeypatch,
) -> None:
    """A Viewer is denied by the `require_capability` FastAPI dependency before
    the route handler ever runs — so this exercises the route-guard telemetry
    path, not `resolve_authorized_conversation`. The event name is shared across
    both paths; only `route_category` (and the derived `action`) differ.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="viewer"))

    try:
        denial_log = Mock()
        monkeypatch.setattr(
            "backend.permissions.denial_telemetry.logger.info",
            denial_log,
        )

        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 403
        denial_log.assert_called_once_with(
            "conversation_authorization_denied",
            extra={
                "authorization_action": "require_capability:pin_create",
                "required_dataset_access": None,
                "required_workspace_capability": "pin_create",
                "route_category": "route",
            },
        )
        # Non-disclosure: the categories above are safe to log precisely
        # because no entity identifier ever reaches this event. A future
        # "just add more context" change to this telemetry must not leak
        # the workspace, user, dataset, conversation, or turn id.
        serialized_log = str(denial_log.call_args)
        assert str(workspace_id) not in serialized_log
        assert str(user_id) not in serialized_log
        assert str(dataset_id) not in serialized_log
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_member_lacking_dataset_grant_denial_reaches_privacy_safe_route_telemetry(
    monkeypatch,
) -> None:
    """A Member holds PIN_CREATE (the workspace-role capability check passes),
    but has no `dataset_members` grant for this Dataset. `require_capability`
    therefore lets the request through, and `require_dataset_access` is the
    dependency that denies it — before the route handler ever runs. A
    capability-holding user denied only on dataset grant must still be visible
    to denial telemetry.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))

    try:
        denial_log = Mock()
        monkeypatch.setattr(
            "backend.permissions.denial_telemetry.logger.info",
            denial_log,
        )

        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=_auth(member_id, workspace_id),
        )

        assert response.status_code == 403
        denial_log.assert_called_once_with(
            "conversation_authorization_denied",
            extra={
                "authorization_action": "require_dataset_access:view",
                "required_dataset_access": "view",
                "required_workspace_capability": None,
                "route_category": "route",
            },
        )
        # Non-disclosure: no entity identifier reaches this event, including
        # the dataset id the caller was denied against.
        serialized_log = str(denial_log.call_args)
        assert str(workspace_id) not in serialized_log
        assert str(member_id) not in serialized_log
        assert str(dataset_id) not in serialized_log
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_keep_is_hidden_from_a_viewer() -> None:
    """A Viewer cannot keep an answer. Keep resolves the Conversation through
    `resolve_authorized_conversation`, which answers a denial with the same 404
    as a missing Conversation rather than revealing that it exists."""
    from backend.storage.pins import list_pins_for_dataset

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="viewer"))

    try:
        conversation, turn = run_db(
            _validated_pin_turn(
                workspace_id,
                dataset_id,
                with_rows=True,
                widget_spec=_KEEPABLE_WIDGET,
            )
        )
        response = TestClient(create_app()).post(
            _keep_path(workspace_id, conversation.id, turn.id),
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "Conversation not found for workspace"}
        assert run_db(list_pins_for_dataset(workspace_id, dataset_id)) == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keep_requires_dataset_chat_for_members() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        conversation, turn = run_db(
            _validated_pin_turn(
                workspace_id,
                dataset_id,
                with_rows=True,
                widget_spec=_KEEPABLE_WIDGET,
            )
        )
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)
        path = _keep_path(workspace_id, conversation.id, turn.id)

        # View-only access to the Dataset is not enough, and the refusal does
        # not reveal that the Conversation exists.
        denied = client.post(path, headers=member_headers)
        assert denied.status_code == 404, denied.text
        assert denied.json() == {"detail": "Conversation not found for workspace"}

        run_db(
            _set_dataset_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=True,
            )
        )

        allowed = client.post(path, headers=member_headers)
        assert allowed.status_code == 201, allowed.text
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_keep_hides_turn_from_another_dataset() -> None:
    from backend.storage.pins import list_pins_for_dataset

    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    allowed_dataset_id = uuid.uuid4()
    restricted_dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, allowed_dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            restricted_dataset_id,
            table_name="restricted_orders",
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            allowed_dataset_id,
            member_id,
            can_view=True,
            can_chat=True,
        )
    )

    try:
        allowed_conversation, _ = run_db(
            _validated_pin_turn(
                workspace_id,
                allowed_dataset_id,
                with_rows=True,
                widget_spec=_KEEPABLE_WIDGET,
            )
        )
        restricted_conversation, restricted_turn = run_db(
            _validated_pin_turn(
                workspace_id,
                restricted_dataset_id,
                with_rows=True,
                widget_spec=_KEEPABLE_WIDGET,
            )
        )
        client = TestClient(create_app())
        headers = _auth(member_id, workspace_id)

        # Naming the restricted conversation is refused outright...
        direct = client.post(
            _keep_path(workspace_id, restricted_conversation.id, restricted_turn.id),
            headers=headers,
        )
        assert direct.status_code == 404, direct.text
        # ...and smuggling its turn under a conversation the member may use is
        # refused because the turn does not belong to that conversation.
        smuggled = client.post(
            _keep_path(workspace_id, allowed_conversation.id, restricted_turn.id),
            headers=headers,
        )
        assert smuggled.status_code == 422, smuggled.text

        assert run_db(list_pins_for_dataset(workspace_id, allowed_dataset_id)) == []
        assert run_db(list_pins_for_dataset(workspace_id, restricted_dataset_id)) == []
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_keep_refuses_a_widget_its_own_rows_cannot_rebuild() -> None:
    """The reproducibility gate, on the path a reader actually keeps from.

    A Pin re-executes its SQL and re-projects its widget on every refresh, so a
    widget that cannot be rebuilt from the rows that SQL returned is refused at
    save time instead of failing silently on every future refresh.
    """
    from backend.storage.pins import list_pins_for_dataset

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    # A tabular widget whose only column does not exist in the result rows.
    unbuildable = {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Table",
        "title": "Revenue",
        "columns": [{"key": "not_a_real_column", "label": "Nope"}],
        "rows": [],
    }
    try:
        conversation, turn = run_db(
            _validated_pin_turn(
                workspace_id,
                dataset_id,
                with_rows=True,
                widget_spec=unbuildable,
            )
        )
        response = TestClient(create_app()).post(
            _keep_path(workspace_id, conversation.id, turn.id),
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 422, response.text
        assert run_db(list_pins_for_dataset(workspace_id, dataset_id)) == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #2: list pins ───────────────────────────────────────────────────────


def test_list_pins_excludes_soft_deleted() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        # Create two pins
        pin_a_id = str(_seed_pin(workspace_id, dataset_id, user_id, title="Pin A").id)
        _seed_pin(workspace_id, dataset_id, user_id, title="Pin B")

        # Soft-delete pin A
        client.delete(
            f"/api/workspaces/{workspace_id}/pins/{pin_a_id}",
            headers=headers,
        )

        # List should only return pin B
        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=headers,
        )
        assert resp.status_code == 200
        titles = [p["title"] for p in resp.json()]
        assert "Pin B" in titles
        assert "Pin A" not in titles
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #3: list includes dashboard counts ──────────────────────────────────


def test_list_pins_includes_dashboard_count() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        revenue_id = str(
            _seed_pin(workspace_id, dataset_id, user_id, title="Revenue").id
        )
        churn_id = str(_seed_pin(workspace_id, dataset_id, user_id, title="Churn").id)

        dash_a = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Executive"},
            headers=headers,
        )
        dash_b = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Finance"},
            headers=headers,
        )
        assert dash_a.status_code == 201
        assert dash_b.status_code == 201

        put_a = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_a.json()['id']}",
            json={
                "layout": [{"i": revenue_id, "x": 0, "y": 0, "w": 6, "h": 6}],
                "expected_version": 1,
            },
            headers=headers,
        )
        put_b = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_b.json()['id']}",
            json={
                "layout": [{"i": revenue_id, "x": 6, "y": 0, "w": 6, "h": 6}],
                "expected_version": 1,
            },
            headers=headers,
        )
        assert put_a.status_code == 200
        assert put_b.status_code == 200

        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=headers,
        )
        assert resp.status_code == 200

        pins = {pin["id"]: pin for pin in resp.json()}
        assert pins[revenue_id]["dashboard_count"] == 2
        assert pins[churn_id]["dashboard_count"] == 0
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #4: get single pin ──────────────────────────────────────────────────


def test_get_pin_returns_200_and_nonexistent_returns_404() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)

        resp = client.get(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == pin_id

        # Non-existent
        missing = client.get(
            f"/api/workspaces/{workspace_id}/pins/{uuid.uuid4()}",
            headers=headers,
        )
        assert missing.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #4: patch title ─────────────────────────────────────────────────────


def test_patch_pin_title_returns_updated_pin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)

        resp = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"title": "Updated title"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["title"] == "Updated title"
        assert resp.json()["id"] == pin_id
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_patch_pin_pauses_and_resumes_refresh() -> None:
    """The decision pinning no longer demands up front, made here instead.

    Pinning used to ask for a "time reference" — as written / rolling / fixed —
    none of which any code read. This is the control that actually does
    something, and it is available after the answer is already saved.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        assert pin.refresh_paused is False
        pin_id = str(pin.id)

        paused = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"refresh_paused": True},
            headers=headers,
        )
        assert paused.status_code == 200
        assert paused.json()["refresh_paused"] is True

        resumed = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"refresh_paused": False},
            headers=headers,
        )
        assert resumed.status_code == 200
        assert resumed.json()["refresh_paused"] is False
    finally:
        run_db(_cleanup(workspace_id, user_id))


_TABULAR_SPEC: dict[str, object] = {
    "widget": "tabular",
    "version": 1,
    "eyebrow": "Table",
    "title": "Operators",
    "columns": [
        {"key": "operator", "label": "Operator", "type": "string"},
        {"key": "ftds", "label": "FTDs", "type": "number"},
    ],
    "rows": [{"operator": "A", "ftds": 12}],
}


def test_patch_pin_column_order_permutes_table_columns() -> None:
    from backend.storage.pins import update_pin

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)
        run_db(
            update_pin(
                workspace_id,
                uuid.UUID(pin_id),
                widget_spec=_TABULAR_SPEC,
            )
        )

        resp = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"column_order": ["ftds", "operator"]},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        columns = resp.json()["widget_spec"]["columns"]
        assert [column["key"] for column in columns] == ["ftds", "operator"]
        assert columns[0]["label"] == "FTDs"
        assert resp.json()["sql"] == _PIN_BODY["sql"]

        rejected = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"column_order": ["ftds", "clicks"]},
            headers=headers,
        )
        assert rejected.status_code == 400
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_patch_pin_column_order_rejects_non_table_widgets() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)

        resp = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            json={"column_order": ["a"]},
            headers=headers,
        )
        assert resp.status_code == 400
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #5: soft delete ─────────────────────────────────────────────────────


def test_soft_delete_returns_204_and_subsequent_get_returns_404() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)

        del_resp = client.delete(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=headers,
        )
        assert del_resp.status_code == 204

        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=headers,
        )
        assert get_resp.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #6: restore ─────────────────────────────────────────────────────────


def test_restore_within_window_returns_200_and_expired_returns_410() -> None:
    from datetime import UTC, timedelta

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        # Create + delete a pin (within window)
        pin_in_id = str(
            _seed_pin(workspace_id, dataset_id, user_id, title="In window").id
        )
        client.delete(
            f"/api/workspaces/{workspace_id}/pins/{pin_in_id}",
            headers=headers,
        )

        restore_resp = client.post(
            f"/api/workspaces/{workspace_id}/pins/{pin_in_id}/restore",
            headers=headers,
        )
        assert restore_resp.status_code == 200
        assert restore_resp.json()["id"] == pin_in_id

        # Create + delete a pin that is expired (> 30 days)
        from backend.storage import pins as pins_storage

        pin_exp_id = str(
            _seed_pin(workspace_id, dataset_id, user_id, title="Expired").id
        )

        from datetime import datetime

        expired_at = datetime.now(UTC) - timedelta(days=31)
        run_db(
            pins_storage.soft_delete_pin(
                workspace_id,
                uuid.UUID(pin_exp_id),
                deleted_at=expired_at,
            )
        )

        expired_resp = client.post(
            f"/api/workspaces/{workspace_id}/pins/{pin_exp_id}/restore",
            headers=headers,
        )
        assert expired_resp.status_code == 410
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #7: refresh trigger ─────────────────────────────────────────────────


def test_refresh_trigger_returns_202_with_job_id() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        pin = _seed_pin(workspace_id, dataset_id, user_id)
        pin_id = str(pin.id)

        resp = client.post(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}/refresh",
            headers=headers,
        )
        assert resp.status_code == 202
        data = resp.json()
        assert "job_id" in data
        # Verify it's a valid UUID
        uuid.UUID(data["job_id"])

        refreshed_pin = client.get(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=headers,
        )
        assert refreshed_pin.status_code == 200
        assert refreshed_pin.json()["last_refresh_started_at"] is not None
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #8: include_deleted for non-admin ───────────────────────────────────


def test_list_pins_include_deleted_forbidden_for_non_admin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    # Seed as member (not admin)
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            user_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins"
            "?include_deleted=true",
            headers=headers,
        )
        assert resp.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_list_pins_allows_view_only_dataset_member() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)

        created = _seed_pin(workspace_id, dataset_id, admin_id)

        listed = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=member_headers,
        )
        assert listed.status_code == 200, listed.text
        assert [pin["id"] for pin in listed.json()] == [str(created.id)]
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_get_pin_resolves_parent_dataset_access() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            other_dataset_id,
            table_name="customers",
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            other_dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)

        pin_id = str(_seed_pin(workspace_id, dataset_id, admin_id).id)

        denied = client.get(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=member_headers,
        )
        assert denied.status_code == 403
        assert denied.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: view",
        }

        run_db(
            _set_dataset_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=False,
            )
        )

        allowed = client.get(
            f"/api/workspaces/{workspace_id}/pins/{pin_id}",
            headers=member_headers,
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["id"] == pin_id
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))
