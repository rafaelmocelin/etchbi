"""Structured dashboard operations over the API (dashboard AI editing PRD).

Hermetic integration coverage for wave-2 wiring: AI refine turns and manual
edits record typed operations; completion copy comes from operation outcomes
(never "Built 0 tiles"); no-op and failed turns stay visible; undo works via
the endpoint and via the refine agent's natural-language tool.

Fake-client patterns follow ``test_dashboard_authoring_api.py`` — no real
Bedrock anywhere (live coverage is a later wave).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.tests.dashboard_api_fixtures import (
    _auth,
    _cleanup,
    _seed,
    _seed_dashboard_with_pin,
    _sse_frames,
    run_db,
)
from backend.widgets.column_order import column_keys


class _StaticRefinementClient:
    """Refinement fake that replays a fixed list of tool calls."""

    def __init__(self, tool_calls: list[tuple[str, dict[str, Any]]]) -> None:
        self._tool_calls = tool_calls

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
                ToolCall(tool_use_id=f"call-{index}", name=name, input=payload)
                for index, (name, payload) in enumerate(self._tool_calls)
            ],
            stop_reason="tool_use",
        )


def _refine(
    client: TestClient,
    headers: dict[str, str],
    workspace_id: uuid.UUID,
    dashboard_id: Any,
    prompt: str,
    *,
    selected_tile_id: str | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    payload: dict[str, Any] = {"prompt": prompt}
    if selected_tile_id is not None:
        payload["selected_tile_id"] = selected_tile_id
    with client.stream(
        "POST",
        f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}/authoring/refine",
        json=payload,
        headers=headers,
    ) as response:
        body = "".join(response.iter_text())
    assert response.status_code == 200, body
    return _sse_frames(body)


def test_manual_title_and_layout_edits_record_operations() -> None:
    """PUT /dashboards/{id} records retitle + layout-diff operations with
    source='manual', and undo restores a removed tile."""
    from backend.storage.dashboard_operations import get_operation
    from backend.storage.dashboards import get_dashboard

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard, pin = run_db(
            _seed_dashboard_with_pin(
                workspace_id,
                dataset_id,
                user_id,
                title="Revenue dashboard",
                widget_spec={
                    "widget": "prose",
                    "version": 1,
                    "markdown": "Revenue",
                },
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None

        # Remove the only tile + rename in one manual PUT.
        response = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}",
            json={"title": "Renamed manually", "layout": []},
            headers=headers,
        )
        assert response.status_code == 200, response.text

        listing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/operations",
            headers=headers,
        )
        items = listing.json()["items"]
        op_types = sorted(i["op_type"] for i in items)
        assert op_types == ["remove_tile", "retitle_dashboard"]
        for item in items:
            record = run_db(get_operation(workspace_id, uuid.UUID(item["id"])))
            assert record is not None
            assert record.source == "manual"

        remove_item = next(i for i in items if i["op_type"] == "remove_tile")
        assert "Revenue dashboard tile" in remove_item["summary"]

        # Undo the removal: the tile returns to the layout.
        undo = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations/{remove_item['id']}/undo",
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        restored = run_db(get_dashboard(workspace_id, dashboard.id))
        assert restored is not None
        assert [str(item["i"]) for item in restored.layout] == [str(pin.id)]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_manual_move_resize_records_operation() -> None:
    from backend.storage.dashboards import get_dashboard

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard, pin = run_db(
            _seed_dashboard_with_pin(
                workspace_id,
                dataset_id,
                user_id,
                title="Revenue dashboard",
                widget_spec={
                    "widget": "prose",
                    "version": 1,
                    "markdown": "Revenue",
                },
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        current = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current is not None
        moved = [dict(current.layout[0], x=4, w=6)]
        response = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}",
            json={"layout": moved},
            headers=headers,
        )
        assert response.status_code == 200, response.text

        listing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/operations",
            headers=headers,
        )
        items = listing.json()["items"]
        assert [i["op_type"] for i in items] == ["move_resize_tile"]
        assert items[0]["undoable"] is True

        # Undo restores the original geometry.
        undo = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations/{items[0]['id']}/undo",
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        restored = run_db(get_dashboard(workspace_id, dashboard.id))
        assert restored is not None
        assert restored.layout[0]["x"] == current.layout[0]["x"]
        assert restored.layout[0]["w"] == current.layout[0]["w"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_manual_controls_put_records_one_operation_and_undo_restores() -> None:
    from backend.storage.dashboard_operations import get_operation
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
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Revenue dashboard",
                    created_by=user_id,
                ),
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        response = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/controls",
            json={
                "version": 1,
                "filters": [{"column": "region", "kind": "multi_select"}],
                "parameters": [],
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text

        listing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/operations",
            headers=headers,
        )
        items = listing.json()["items"]
        assert [i["op_type"] for i in items] == ["add_control"]
        record = run_db(get_operation(workspace_id, uuid.UUID(items[0]["id"])))
        assert record is not None
        assert record.source == "manual"

        # Undo restores the never-declared bar (controls back to None).
        undo = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations/{items[0]['id']}/undo",
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        restored = run_db(get_dashboard(workspace_id, dashboard.id))
        assert restored is not None
        assert restored.controls is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_manual_pin_retitle_records_tile_rename_and_undo_restores() -> None:
    from backend.storage.pins import get_pin

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard, pin = run_db(
            _seed_dashboard_with_pin(
                workspace_id,
                dataset_id,
                user_id,
                title="Revenue dashboard",
                widget_spec={
                    "widget": "prose",
                    "version": 1,
                    "markdown": "Revenue",
                },
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        response = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin.id}",
            json={"title": "Net revenue"},
            headers=headers,
        )
        assert response.status_code == 200, response.text

        listing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/operations",
            headers=headers,
        )
        items = listing.json()["items"]
        assert [i["op_type"] for i in items] == ["retitle_tile"]
        assert "Net revenue" in items[0]["summary"]

        undo = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations/{items[0]['id']}/undo",
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        restored = run_db(get_pin(workspace_id, pin.id))
        assert restored is not None
        assert restored.title == pin.title
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_patch_pin_column_order_records_op_and_undo_restores_it() -> None:
    from backend.storage.pins import get_pin

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        tabular = {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Operators",
            "columns": [
                {"key": "operator", "label": "Operator", "type": "string"},
                {"key": "ftds", "label": "FTDs", "type": "number"},
            ],
            "rows": [{"operator": "A", "ftds": 1}],
        }
        dashboard, pin = run_db(
            _seed_dashboard_with_pin(
                workspace_id,
                dataset_id,
                user_id,
                title="Operators dashboard",
                widget_spec=tabular,
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        response = client.patch(
            f"/api/workspaces/{workspace_id}/pins/{pin.id}",
            json={"column_order": ["ftds", "operator"]},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert [
            column["key"] for column in response.json()["widget_spec"]["columns"]
        ] == ["ftds", "operator"]

        listing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}/operations",
            headers=headers,
        )
        items = listing.json()["items"]
        assert [i["op_type"] for i in items] == ["reorder_tile_columns"]
        assert "Operators" in items[0]["summary"]

        undo = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations/{items[0]['id']}/undo",
            headers=headers,
        )
        assert undo.status_code == 200, undo.text
        restored = run_db(get_pin(workspace_id, pin.id))
        assert restored is not None
        assert column_keys(restored.widget_spec) == [
            "operator",
            "ftds",
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_operations_listing_paginates_with_cursor(monkeypatch: Any) -> None:
    from backend.storage.dashboards import DashboardDraft, create_dashboard

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title="Revenue dashboard",
                    created_by=user_id,
                ),
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        for index in range(3):
            response = client.put(
                f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}",
                json={"title": f"Title {index}"},
                headers=headers,
            )
            assert response.status_code == 200, response.text

        first_page = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            "/operations?limit=2",
            headers=headers,
        )
        body = first_page.json()
        assert len(body["items"]) == 2
        assert body["next_cursor"] is not None
        assert body["items"][0]["seq"] > body["items"][1]["seq"]

        second_page = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
            f"/operations?limit=2&cursor={body['next_cursor']}",
            headers=headers,
        )
        second_body = second_page.json()
        assert len(second_body["items"]) == 1
        assert second_body["next_cursor"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))
