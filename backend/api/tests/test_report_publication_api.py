from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.routes import dashboards as dashboard_routes
from backend.reports.persist import LayoutHint, persist_pin_to_dashboard
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboard_audit import latest_event_payload
from backend.storage.dashboard_sharing import create_share_link
from backend.storage.dashboards import (
    DashboardDraft,
    create_dashboard,
    get_dashboard,
    set_controls,
    set_pending_sections,
    update_dashboard,
)
from backend.storage.pins import PinDraft, permanently_erase_pin, soft_delete_pin


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


async def _seed(
    workspace_id: uuid.UUID,
    editor_id: uuid.UUID,
    viewer_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Publication API', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"publication-{workspace_id.hex[:8]}"},
        )
        for user_id, role in ((editor_id, "admin"), (viewer_id, "viewer")):
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'Report user', 'x')"
                ),
                {"id": user_id, "email": f"{user_id}@example.com"},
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
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :workspace_id, 'Warehouse', 'db', 5432, 'etchbi',"
                " 'reader', :ciphertext, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ct",
                "nonce": b"n",
            },
        )
        await session.execute(
            text(
                "INSERT INTO datasets "
                "(id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :workspace_id, :connection_id, 'public', 'orders',"
                " 'table')"
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO dataset_members "
                "(dataset_id, user_id, workspace_id, can_view, can_chat)"
                " VALUES (:dataset_id, :user_id, :workspace_id, true, false)"
            ),
            {
                "dataset_id": dataset_id,
                "user_id": viewer_id,
                "workspace_id": workspace_id,
            },
        )
        await session.commit()


async def _create_report(
    workspace_id: uuid.UUID,
    editor_id: uuid.UUID,
    dataset_id: uuid.UUID,
):
    dashboard = await create_dashboard(
        workspace_id,
        DashboardDraft(
            dataset_id=dataset_id,
            title="Published title",
            created_by=editor_id,
        ),
    )
    # This fixture's reports are meant to be publish-ready by default —
    # publishing requires editor title acceptance (REP-012 / UX 8.1), which
    # tests focused on other publish/refresh/export behavior should not have
    # to think about. Mirrors what the editor PATCH endpoint would do.
    accepted = await update_dashboard(
        workspace_id,
        dashboard.id,
        title=dashboard.title,
        expected_version=dashboard.version,
        accept_title=True,
    )
    assert accepted is not None and accepted != "version_conflict"
    dashboard = accepted
    pin = await persist_pin_to_dashboard(
        workspace_id,
        dashboard.id,
        PinDraft(
            dataset_id=dataset_id,
            conversation_id=None,
            turn_id=None,
            title="Orders",
            original_question="How many orders?",
            sql="SELECT 42 AS orders",
            widget_spec={
                "widget": "single_number",
                "version": 1,
                "eyebrow": "Metric",
                "label": "Orders",
                "value": "42",
                "value_key": "orders",
            },
            prose="There were 42 orders.",
            widget_catalog_version="v1",
            skill_version="analytics-viz/v2",
            created_by=editor_id,
        ),
        result_rows=[{"orders": 42}],
        layout_hint=LayoutHint(x=0, y=0, w=6, h=6),
    )
    current = await get_dashboard(workspace_id, dashboard.id)
    assert current is not None
    return current, pin


class _RefreshPool:
    async def execute(self, *args, **kwargs):
        del args, kwargs

        class Result:
            rows = [{"orders": 84}]

        return Result()


async def _cleanup(
    workspace_id: uuid.UUID,
    editor_id: uuid.UUID,
    viewer_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM jobs WHERE payload->>'workspace_id' = :workspace_id"),
            {"workspace_id": str(workspace_id)},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id IN (:editor_id, :viewer_id)"),
            {"editor_id": editor_id, "viewer_id": viewer_id},
        )
        await session.commit()


def test_private_author_needs_dataset_access_before_and_after_publication() -> None:
    workspace_id, admin_id, author_id, dataset_id = (uuid.uuid4() for _ in range(4))
    run_db(_seed(workspace_id, admin_id, author_id, dataset_id))
    try:
        client = TestClient(create_app())
        admin = _auth(admin_id, workspace_id)
        author = _auth(author_id, workspace_id)
        workspace = f"/api/workspaces/{workspace_id}"
        access = f"{workspace}/datasets/{dataset_id}/access/{author_id}"
        assert (
            client.patch(
                f"{workspace}/members/{author_id}",
                headers=admin,
                json={"role": "member"},
            ).status_code
            == 200
        )
        dashboard, pin = run_db(_create_report(workspace_id, author_id, dataset_id))
        base = f"{workspace}/dashboards/{dashboard.id}"
        private = client.put(
            f"{base}/visibility", headers=author, json={"visibility": "private"}
        )
        assert private.status_code == 200 and private.json()["can_edit"]

        for published in (False, True):
            if published:
                assert (
                    client.post(
                        f"{base}/publish",
                        headers=author,
                        json={"expected_version": private.json()["version"]},
                    ).status_code
                    == 201
                )

            assert client.delete(access, headers=admin).status_code == 204
            paths = (
                "",
                "/shares",
                f"/tiles/{pin.id}/data",
                f"/tiles/{pin.id}/export.csv",
            )
            assert {
                path: client.get(base + path, headers=author).status_code
                for path in paths
            } == dict.fromkeys(paths, 403)
            shared = client.get(f"{workspace}/dashboards/shared", headers=author)
            assert shared.status_code == 200 and shared.json() == []
            assert client.get(base, headers=admin).json()["created_by"] == str(
                author_id
            )

            restored = client.put(
                access, headers=admin, json={"can_view": True, "can_chat": False}
            )
            assert restored.status_code == 200
            assert client.get(base, headers=author).json()["can_edit"]
    finally:
        run_db(_cleanup(workspace_id, admin_id, author_id))


def test_viewer_stays_on_published_snapshot_while_editor_changes_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"

        before_publish = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert before_publish.status_code == 404

        publish = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert publish.status_code == 201, publish.text
        assert publish.json()["version"] == 1
        assert publish.json()["is_current"] is True

        monkeypatch.setattr(dashboard_routes, "build_customer_pool", _RefreshPool)
        refresh = client.post(
            f"{base}/published/refresh",
            headers=_auth(editor_id, workspace_id),
        )
        assert refresh.status_code == 200, refresh.text
        assert refresh.json()["status"] == "refreshed"
        assert refresh.json()["report"]["last_refresh_error"] is None

        published_editor_view = client.get(base, headers=_auth(editor_id, workspace_id))
        assert published_editor_view.status_code == 200
        current_draft_version = published_editor_view.json()["version"]

        edit = client.put(
            base,
            headers=_auth(editor_id, workspace_id),
            json={
                "title": "Unpublished draft title",
                "layout": [],
                "expected_version": current_draft_version,
            },
        )
        assert edit.status_code == 200, edit.text
        assert edit.json()["title"] == "Unpublished draft title"
        assert edit.json()["is_draft"] is True

        async def _change_draft_pin() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE pins SET sql = :sql, "
                        "last_result_rows = CAST(:rows AS jsonb) "
                        "WHERE id = :pin_id"
                    ),
                    {
                        "pin_id": pin.id,
                        "sql": "SELECT 999 AS orders",
                        "rows": '[{"orders":999}]',
                    },
                )
                await session.commit()

        run_db(_change_draft_pin())
        authoring = client.post(
            f"{base}/conversation", headers=_auth(editor_id, workspace_id)
        )
        assert authoring.status_code == 200, authoring.text
        run_db(
            set_pending_sections(workspace_id, dashboard.id, [{"title": "Draft only"}])
        )

        viewer = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert viewer.status_code == 200, viewer.text
        viewer_body = viewer.json()
        assert viewer_body["title"] == "Published title"
        assert viewer_body["is_draft"] is False
        assert viewer_body["published_version"] == 1
        assert viewer_body["layout"][0]["i"] == str(pin.id)
        assert viewer_body["layout"][0]["widget_spec"]["value"] == "84"

        list_url = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"
        viewer_list = client.get(list_url, headers=_auth(viewer_id, workspace_id))
        assert viewer_list.status_code == 200, viewer_list.text
        assert len(viewer_list.json()) == 1
        assert viewer_list.json()[0]["title"] == "Published title"
        assert viewer_list.json()[0]["layout"][0]["i"] == str(pin.id)
        assert viewer_list.json()[0]["tile_previews"][0]["title"] == "Orders"
        assert viewer_list.json()[0]["authoring_conversation_id"] is None
        assert viewer_list.json()[0]["needs_attention"] is False

        editor_list = client.get(list_url, headers=_auth(editor_id, workspace_id))
        assert editor_list.status_code == 200, editor_list.text
        assert editor_list.json()[0]["title"] == "Unpublished draft title"
        assert editor_list.json()[0]["layout"] == []
        assert (
            editor_list.json()[0]["authoring_conversation_id"]
            == authoring.json()["conversation_id"]
        )
        assert editor_list.json()[0]["needs_attention"] is True

        tile_data = client.get(
            f"{base}/tiles/{pin.id}/data",
            headers=_auth(viewer_id, workspace_id),
        )
        assert tile_data.status_code == 200, tile_data.text
        assert tile_data.json()["widget_spec"]["value"] == "84"

        class FreshPublishedPool:
            calls = 0

            async def execute(self, workspace_id, connection_id, sql, **kwargs):
                self.calls += 1
                assert "SELECT 42 AS orders" in sql
                assert "SELECT 999 AS orders" not in sql
                assert kwargs["purpose"] == "dashboard_tile_data"

                class Result:
                    rows = [{"orders": 123}]

                return Result()

        fresh_pool = FreshPublishedPool()
        monkeypatch.setattr(dashboard_routes, "build_customer_pool", lambda: fresh_pool)
        fresh_tile_data = client.get(
            f"{base}/tiles/{pin.id}/data?force_refresh=true",
            headers=_auth(viewer_id, workspace_id),
        )
        assert fresh_tile_data.status_code == 200, fresh_tile_data.text
        assert fresh_tile_data.json()["widget_spec"]["value"] == "123"
        assert fresh_pool.calls == 1

        cached_published = client.get(
            f"{base}/tiles/{pin.id}/data",
            headers=_auth(viewer_id, workspace_id),
        )
        assert cached_published.status_code == 200, cached_published.text
        assert cached_published.json()["widget_spec"]["value"] == "84"
        assert fresh_pool.calls == 1

        denied = client.post(
            f"{base}/publish",
            headers=_auth(viewer_id, workspace_id),
            json={"expected_version": edit.json()["version"]},
        )
        assert denied.status_code == 403

        versions = client.get(
            f"{base}/versions", headers=_auth(editor_id, workspace_id)
        )
        assert versions.status_code == 200
        assert [(item["version"], item["is_current"]) for item in versions.json()] == [
            (1, True)
        ]

        restore = client.post(
            f"{base}/versions/1/restore",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": edit.json()["version"]},
        )
        assert restore.status_code == 200, restore.text
        assert restore.json()["title"] == "Published title"
        assert restore.json()["is_draft"] is True

        viewer_after_restore = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert viewer_after_restore.status_code == 200
        assert viewer_after_restore.json()["published_version"] == 1
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_editor_can_read_the_published_report_as_readers_see_it() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        editor = _auth(editor_id, workspace_id)

        unpublished = client.get(f"{base}?source=published", headers=editor)
        assert unpublished.status_code == 404

        publish = client.post(
            f"{base}/publish",
            headers=editor,
            json={"expected_version": dashboard.version},
        )
        assert publish.status_code == 201, publish.text
        draft_version = client.get(base, headers=editor).json()["version"]
        edit = client.put(
            base,
            headers=editor,
            json={
                "title": "Unpublished draft title",
                "layout": [],
                "expected_version": draft_version,
            },
        )
        assert edit.status_code == 200, edit.text

        draft = client.get(base, headers=editor)
        assert draft.json()["title"] == "Unpublished draft title"
        assert draft.json()["can_edit"] is True

        published = client.get(f"{base}?source=published", headers=editor)
        assert published.status_code == 200, published.text
        body = published.json()
        reader = client.get(base, headers=_auth(viewer_id, workspace_id)).json()
        assert body["title"] == reader["title"] == "Published title"
        assert body["can_edit"] is False
        assert body["is_draft"] is False
        assert body["published_version"] == 1
        assert body["layout"] == reader["layout"]

        tile = client.get(
            f"{base}/tiles/{pin.id}/data?source=published", headers=editor
        )
        assert tile.status_code == 200, tile.text
        reader_tile = client.get(
            f"{base}/tiles/{pin.id}/data", headers=_auth(viewer_id, workspace_id)
        )
        assert tile.json()["widget_spec"] == reader_tile.json()["widget_spec"]
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_a_member_opens_a_published_report_through_its_share_link() -> None:
    """ADR 0011 (amended 2026-10-01): the link opens only for a signed-in member."""
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    other_editor_id = uuid.uuid4()
    other_viewer_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    run_db(_seed(other_workspace_id, other_editor_id, other_viewer_id, uuid.uuid4()))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        editor = _auth(editor_id, workspace_id)
        published = client.post(
            f"{base}/publish",
            headers=editor,
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        created = client.post(f"{base}/shares/links", headers=editor)
        assert created.status_code == 201, created.text
        link = created.json()
        token = link["share_url"].split("share_token=", 1)[1]
        listed = client.get(f"{base}/shares", headers=editor)
        assert [item["id"] for item in listed.json()["links"]] == [link["id"]]

        public_base = f"/api/public/dashboards/{token}"
        member = _auth(viewer_id, workspace_id)
        for url in (public_base, f"{base}?share_token={token}"):
            opened = client.get(url, headers=member)
            assert opened.status_code == 200, opened.text
            body = opened.json()
            assert body["title"] == "Published title"
            assert body["is_draft"] is False
            assert body["published_version"] == 1
            assert body["can_edit"] is False
            assert body["layout"][0]["i"] == str(pin.id)
        tile = client.get(f"{public_base}/tiles/{pin.id}/data", headers=member)
        assert tile.status_code == 200, tile.text
        assert tile.json()["widget_spec"]["value"] == "42"

        # Anonymous: sign in first. Signed in elsewhere: the same 404 as a bad token.
        assert client.get(public_base).status_code == 401
        assert client.get(f"{base}?share_token={token}").status_code == 401
        outsider = _auth(other_editor_id, other_workspace_id)
        for url in (public_base, f"{base}?share_token={token}"):
            denied = client.get(url, headers=outsider)
            assert denied.status_code == 404
            assert denied.json() == {"detail": "Dashboard not found"}

        revoked = client.delete(f"{base}/shares/links/{link['id']}", headers=editor)
        assert revoked.status_code == 204
        for url in (public_base, f"{base}?share_token={token}"):
            assert client.get(url, headers=member).status_code == 404
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))
        run_db(_cleanup(other_workspace_id, other_editor_id, other_viewer_id))


def test_share_link_viewer_without_dataset_access_can_export_published_only() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    other_editor_id = uuid.uuid4()
    other_viewer_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    run_db(
        _seed(
            other_workspace_id,
            other_editor_id,
            other_viewer_id,
            other_dataset_id,
        )
    )
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        editor = _auth(editor_id, workspace_id)
        viewer = _auth(viewer_id, workspace_id)

        published = client.post(
            f"{base}/publish",
            headers=editor,
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text
        report_grant = client.put(
            f"{base}/shares/viewers/{viewer_id}",
            headers=editor,
        )
        assert report_grant.status_code == 200, report_grant.text
        link = client.post(f"{base}/shares/links", headers=editor)
        assert link.status_code == 201, link.text
        token = link.json()["share_url"].split("share_token=", 1)[1]

        async def _make_draft_distinct_and_revoke_dataset() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE pins SET widget_spec = "
                        "jsonb_set(widget_spec, '{value}', '\"999\"'), "
                        "last_result_rows = '[{\"orders\": 999}]'::jsonb "
                        "WHERE id = :pin_id"
                    ),
                    {"pin_id": pin.id},
                )
                await session.execute(
                    text(
                        "DELETE FROM dataset_members "
                        "WHERE workspace_id = :workspace_id "
                        "AND dataset_id = :dataset_id AND user_id = :user_id"
                    ),
                    {
                        "workspace_id": workspace_id,
                        "dataset_id": dataset_id,
                        "user_id": viewer_id,
                    },
                )
                await session.commit()

        run_db(_make_draft_distinct_and_revoke_dataset())

        # The link is now the viewer's only access path. A direct export stays
        # denied, while token-scoped exports must use the frozen publication.
        assert (
            client.get(
                f"{base}/tiles/{pin.id}/export.csv",
                headers=viewer,
            ).status_code
            == 403
        )
        csv_export = client.get(
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}&timezone=UTC",
            headers=viewer,
        )
        assert csv_export.status_code == 200, csv_export.text
        assert csv_export.text == "orders\r\n42\r\n"

        pdf_export = client.get(
            f"{base}/export.pdf?share_token={token}&date_range=2026-07-01%3A2026-07-31",
            headers=viewer,
        )
        assert pdf_export.status_code == 200, pdf_export.text
        assert pdf_export.content.startswith(b"%PDF-1.4")
        assert b"Published title" in pdf_export.content
        assert b"Published version 1" in pdf_export.content
        assert b"42" in pdf_export.content
        assert b"999" not in pdf_export.content
        assert b"Date range: 2026-07-01:2026-07-31" in pdf_export.content
        assert csv_export.headers["cache-control"] == "no-store"
        assert csv_export.headers["referrer-policy"] == "no-referrer"
        assert pdf_export.headers["cache-control"] == "no-store"
        assert pdf_export.headers["referrer-policy"] == "no-referrer"

        # A share token cannot opt into the live draft, even for its creator.
        draft_attempt = client.get(
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}&source=draft",
            headers=editor,
        )
        assert draft_attempt.status_code == 404
        pdf_draft_attempt = client.get(
            f"{base}/export.pdf?share_token={token}&source=draft",
            headers=editor,
        )
        assert pdf_draft_attempt.status_code == 404

        async def _export_events() -> list[dict[str, object]]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT payload FROM dashboard_audit "
                        "WHERE workspace_id = :workspace_id "
                        "AND dashboard_id = :dashboard_id "
                        "AND event = 'dashboard.exported' "
                        "ORDER BY created_at"
                    ),
                    {"workspace_id": workspace_id, "dashboard_id": dashboard.id},
                )
                return [dict(row.payload) for row in rows]

        events = run_db(_export_events())
        assert [event["format"] for event in events] == ["csv", "pdf"]
        assert [event["source"] for event in events] == ["published", "published"]
        assert all(event["dataset_view"] is False for event in events)
        assert events[0]["workspace_role"] == "viewer"
        pdf_controls = events[1]["controls"]
        assert isinstance(pdf_controls, dict)
        assert pdf_controls["date_range"] == "2026-07-01:2026-07-31"

        # The token never becomes a fallback to the direct caller's Admin
        # rights: every supplied token must resolve to this Report and be live.
        for path in (
            f"{base}/tiles/{pin.id}/export.csv?share_token=not-a-token",
            f"{base}/export.pdf?share_token=not-a-token",
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}&source=draft",
            f"{base}/export.pdf?share_token={token}&source=draft",
        ):
            response = client.get(path, headers=editor)
            if "source=draft" in path:
                assert response.status_code == 404
            else:
                assert response.status_code == 404, response.text
                assert response.json() == {"detail": "Dashboard not found"}

        mismatch = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{uuid.uuid4()}/export.pdf"
            f"?share_token={token}",
            headers=editor,
        )
        assert mismatch.status_code == 404
        assert mismatch.json() == {"detail": "Dashboard not found"}

        empty_token = client.get(
            f"{base}/tiles/{pin.id}/export.csv?share_token=",
            headers=viewer,
        )
        assert empty_token.status_code == 404
        empty_token_admin = client.get(
            f"{base}/tiles/{pin.id}/export.csv?share_token=",
            headers=editor,
        )
        assert empty_token_admin.status_code == 404

        for path in (
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}",
            f"{base}/export.pdf?share_token={token}",
        ):
            anonymous = client.get(path)
            assert anonymous.status_code == 401
            assert anonymous.headers["cache-control"] == "no-store"
            assert anonymous.headers["referrer-policy"] == "no-referrer"

        for path in (
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}",
            f"{base}/export.pdf?share_token={token}",
        ):
            foreign = client.get(
                path,
                headers=_auth(other_editor_id, other_workspace_id),
            )
            assert foreign.status_code == 404
            assert foreign.json() == {"detail": "Dashboard not found"}
            assert foreign.headers["cache-control"] == "no-store"

        revoked = client.delete(
            f"{base}/shares/links/{link.json()['id']}",
            headers=editor,
        )
        assert revoked.status_code == 204
        for path in (
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}",
            f"{base}/export.pdf?share_token={token}",
        ):
            denied = client.get(path, headers=viewer)
            assert denied.status_code == 404
            assert denied.json() == {"detail": "Dashboard not found"}
            assert denied.headers["cache-control"] == "no-store"
            assert denied.headers["referrer-policy"] == "no-referrer"

        # The same token after revoke cannot fall back to the owner/editor's
        # direct permissions. Explicit empty tokens are denied above as well.
        revoked_editor = client.get(
            f"{base}/export.pdf?share_token={token}",
            headers=editor,
        )
        assert revoked_editor.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))
        run_db(
            _cleanup(
                other_workspace_id,
                other_editor_id,
                other_viewer_id,
            )
        )


def test_unpublished_report_cannot_issue_a_link_or_open_an_older_one() -> None:
    workspace_id, editor_id, viewer_id, dataset_id = (uuid.uuid4() for _ in range(4))
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        editor = _auth(editor_id, workspace_id)
        viewer = _auth(viewer_id, workspace_id)
        refused = client.post(f"{base}/shares/links", headers=editor)
        assert refused.status_code == 409
        assert "publish" in refused.json()["detail"].lower()
        assert client.get(f"{base}/shares", headers=editor).json()["links"] == []

        # A prior release could issue a link before publication. It must
        # neither reveal the draft nor silently activate on first publish.
        legacy = run_db(
            create_share_link(workspace_id, dashboard.id, created_by=editor_id)
        )
        token = legacy.share_token
        public = f"/api/public/dashboards/{token}"
        for path in ("", f"/tiles/{pin.id}/data", "/filter-values?column=orders"):
            sep = "&" if "?" in path else "?"
            for url in (public + path, f"{base}{path}{sep}share_token={token}"):
                for headers in (viewer, editor):
                    assert client.get(url, headers=headers).status_code == 404
        for path in (
            f"{base}/tiles/{pin.id}/export.csv?share_token={token}",
            f"{base}/export.pdf?share_token={token}",
        ):
            response = client.get(path, headers=editor)
            assert response.status_code == 404
            assert response.headers["cache-control"] == "no-store"

        draft = client.get(base, headers=editor)
        assert draft.status_code == 200 and draft.json()["is_draft"]
        published = client.post(
            f"{base}/publish",
            json={"expected_version": draft.json()["version"]},
            headers=editor,
        )
        assert published.status_code == 201, published.text
        assert client.get(public, headers=viewer).status_code == 404
        assert client.get(f"{base}/shares", headers=editor).json()["links"] == []
        assert run_db(
            latest_event_payload(
                workspace_id, dashboard.id, "dashboard.share_link_revoked"
            )
        ) == {"link_id": str(legacy.id)}

        current = client.post(f"{base}/shares/links", headers=editor)
        assert current.status_code == 201
        live = current.json()["share_url"].split("share_token=", 1)[1]
        updated = client.get(base, headers=editor).json()
        again = client.post(
            f"{base}/publish",
            json={"expected_version": updated["version"]},
            headers=editor,
        )
        assert again.status_code == 201
        assert client.get(public, headers=viewer).status_code == 404
        view = client.get(f"/api/public/dashboards/{live}", headers=viewer)
        assert view.status_code == 200 and view.json()["is_draft"] is False
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_exports_use_published_data_audit_scope_and_recheck_access() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        configured = run_db(
            set_controls(
                workspace_id,
                dashboard.id,
                {
                    "version": 1,
                    "period": {
                        "kind": "fixed",
                        "start": "2026-08-01",
                        "end": "2026-09-01",
                    },
                    "filters": [{"column": "squad", "kind": "multi_select"}],
                },
                expected_version=dashboard.version,
            )
        )
        assert configured is not None and configured != "version_conflict"
        dashboard = configured
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        # A newer mutable draft period must not replace the published header.
        draft = run_db(get_dashboard(workspace_id, dashboard.id))
        assert draft is not None
        draft_update = run_db(
            set_controls(
                workspace_id,
                dashboard.id,
                {
                    "version": 1,
                    "period": {
                        "kind": "fixed",
                        "start": "2026-09-01",
                        "end": "2026-10-01",
                    },
                    "filters": [{"column": "squad", "kind": "multi_select"}],
                },
                expected_version=draft.version,
            )
        )
        assert draft_update is not None and draft_update != "version_conflict"

        csv_export = client.get(
            f"{base}/tiles/{pin.id}/export.csv?timezone=America%2FNew_York",
            headers=_auth(viewer_id, workspace_id),
        )
        assert csv_export.status_code == 200, csv_export.text
        assert csv_export.headers["content-type"].startswith("text/csv")
        assert csv_export.headers["x-etchbi-timezone"] == "America/New_York"
        assert csv_export.headers["cache-control"] == "no-store"
        assert csv_export.text == "orders\r\n42\r\n"

        pdf_export = client.get(
            f"{base}/export.pdf?timezone=UTC",
            headers=_auth(viewer_id, workspace_id),
        )
        # The fixture tile is slotless; PDF metadata must come from the
        # published Report control, not an arbitrary tile's resolved window.
        assert pdf_export.status_code == 200, pdf_export.text
        assert pdf_export.headers["content-type"] == "application/pdf"
        assert pdf_export.headers["cache-control"] == "no-store"
        assert pdf_export.content.startswith(b"%PDF-1.4")
        assert b"Published title" in pdf_export.content
        assert b"Date range: 2026-08-01:2026-08-31" in pdf_export.content

        overridden_pdf = client.get(
            f"{base}/export.pdf?date_range=2026-07-01%3A2026-07-31&timezone=UTC",
            headers=_auth(viewer_id, workspace_id),
        )
        assert overridden_pdf.status_code == 200, overridden_pdf.text
        assert b"Date range: 2026-07-01:2026-07-31" in overridden_pdf.content
        assert b"Date range: 2026-08-01:2026-08-31" not in overridden_pdf.content

        async def _export_events() -> list[dict[str, object]]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT payload FROM dashboard_audit "
                        "WHERE workspace_id = :workspace_id "
                        "AND dashboard_id = :dashboard_id "
                        "AND event = 'dashboard.exported' ORDER BY created_at"
                    ),
                    {"workspace_id": workspace_id, "dashboard_id": dashboard.id},
                )
                return [dict(row.payload) for row in rows]

        events = run_db(_export_events())
        assert [event["format"] for event in events] == ["csv", "pdf", "pdf"]
        assert all(event["dataset_view"] is True for event in events)
        assert all(event["workspace_role"] == "viewer" for event in events)
        assert events[0]["tile_id"] == str(pin.id)
        assert events[1]["report_version"] == 1
        assert events[1]["controls"] == {
            "filters": [],
            "date_range": None,
            "date_preset": None,
        }
        assert events[2]["controls"] == {
            "filters": [],
            "date_range": "2026-07-01:2026-07-31",
            "date_preset": None,
        }

        async def _revoke_dataset_access() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "DELETE FROM dataset_members "
                        "WHERE workspace_id = :workspace_id "
                        "AND dataset_id = :dataset_id AND user_id = :user_id"
                    ),
                    {
                        "workspace_id": workspace_id,
                        "dataset_id": dataset_id,
                        "user_id": viewer_id,
                    },
                )
                await session.commit()

        run_db(_revoke_dataset_access())
        assert (
            client.get(
                f"{base}/tiles/{pin.id}/export.csv",
                headers=_auth(viewer_id, workspace_id),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"{base}/export.pdf",
                headers=_auth(viewer_id, workspace_id),
            ).status_code
            == 403
        )
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_viewer_refresh_failure_hides_driver_details() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        secret = f"Tile {pin.id}: p9-outage.invalid:5432 refused the connection"

        async def _mark_failure() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE report_versions SET last_refresh_error = :error "
                        "WHERE dashboard_id = :dashboard_id"
                    ),
                    {"error": secret, "dashboard_id": dashboard.id},
                )
                await session.execute(
                    text(
                        "UPDATE report_version_results SET refresh_error = :error "
                        "WHERE tile_id = :tile_id"
                    ),
                    {"error": secret, "tile_id": str(pin.id)},
                )
                await session.commit()

        run_db(_mark_failure())
        viewer = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert viewer.status_code == 200, viewer.text
        assert viewer.json()["published_refresh_error"]
        assert viewer.json()["layout"][0]["last_refresh_error"]
        assert "p9-outage.invalid" not in viewer.text
        assert str(pin.id) not in viewer.json()["published_refresh_error"]
        editor = client.get(base, headers=_auth(editor_id, workspace_id))
        assert editor.status_code == 200, editor.text
        assert editor.json()["published_refresh_error"] == secret
        for path in (f"{base}/tiles/{pin.id}/export.csv", f"{base}/export.pdf"):
            response = client.get(path, headers=_auth(viewer_id, workspace_id))
            assert response.status_code == 200, response.text
            assert b"p9-outage.invalid" not in response.content
            assert "p9-outage.invalid" not in str(response.headers)
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_permanent_answer_erasure_revokes_the_current_publication() -> None:
    """UX 10.2: "Permanent erasure shows dependencies. Affected publications
    become unavailable until the artifact is replaced or removed and the
    report is republished." An earlier version of this fix silently rewrote
    the publication's layout to drop the tile, which left a viewer reading
    an "immutable" report that had quietly changed. The corrected behavior
    un-publishes outright — the viewer gets the ordinary pre-first-publish
    denial until an editor republishes — and history stays truthful: the
    version's `layout` still names the old tile slot, but its snapshot is a
    bare tombstone with no title/prose/SQL/value left to leak."""
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text
        assert run_db(soft_delete_pin(workspace_id, pin.id)) is True
        assert run_db(permanently_erase_pin(workspace_id, pin.id)) == "erased"

        # This was the pin's only tile and the dashboard's CURRENT
        # publication, so the pointer is cleared outright.
        viewer = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert viewer.status_code == 404, viewer.text
        assert (
            client.get(
                f"{base}/tiles/{pin.id}/export.csv",
                headers=_auth(viewer_id, workspace_id),
            ).status_code
            != 200
        )

        versions = client.get(
            f"{base}/versions", headers=_auth(editor_id, workspace_id)
        )
        assert versions.status_code == 200, versions.text
        body = versions.json()
        assert len(body) == 1
        # Layout is left untouched — history stays truthful about what the
        # version once contained.
        assert body[0]["layout"][0]["i"] == str(pin.id)
        # But the snapshot is a bare tombstone: no title, prose, SQL, or
        # value survives the erasure.
        assert body[0]["tile_snapshots"][str(pin.id)] == {"item_type": "erased"}
        assert "Orders" not in versions.text
        assert "How many orders" not in versions.text

        async def _revoked_audit_rows() -> list[dict[str, object]]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT payload FROM dashboard_audit "
                        "WHERE workspace_id = :workspace_id "
                        "AND dashboard_id = :dashboard_id "
                        "AND event = 'dashboard.publication_revoked'"
                    ),
                    {"workspace_id": workspace_id, "dashboard_id": dashboard.id},
                )
                return [dict(row.payload) for row in rows]

        revoked_events = run_db(_revoked_audit_rows())
        assert len(revoked_events) == 1
        assert revoked_events[0]["pin_id"] == str(pin.id)
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_restore_drops_a_tombstoned_tile_instead_of_reviving_a_dangling_id() -> None:
    """A version published BEFORE the erasure still names the tile in its
    `layout`; restoring that version must not put the now-erased pin id back
    into the mutable draft."""
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        headers = _auth(editor_id, workspace_id)
        published_v1 = client.post(
            f"{base}/publish",
            headers=headers,
            json={"expected_version": dashboard.version},
        )
        assert published_v1.status_code == 201, published_v1.text

        # A second tile takes the first pin's place on the draft BEFORE v2 is
        # published, so v2's own publication never references the pin that
        # is about to be erased — only v1 (history) does. That is what makes
        # this a "restore an old version with a tombstoned tile" scenario
        # rather than a repeat of the current-publication-revoked one above.
        second_pin = run_db(
            persist_pin_to_dashboard(
                workspace_id,
                dashboard.id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Signups",
                    original_question="How many signups?",
                    sql="SELECT 7 AS signups",
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Signups",
                        "value": "7",
                        "value_key": "signups",
                    },
                    prose="There were 7 signups.",
                    widget_catalog_version="v1",
                    skill_version="analytics-viz/v2",
                    created_by=editor_id,
                ),
                result_rows=[{"signups": 7}],
                layout_hint=LayoutHint(x=0, y=6, w=6, h=6),
            )
        )
        with_second_tile = run_db(get_dashboard(workspace_id, dashboard.id))
        assert with_second_tile is not None
        only_second_tile_layout = [
            item
            for item in with_second_tile.layout
            if str(item.get("i")) == str(second_pin.id)
        ]
        assert len(only_second_tile_layout) == 1
        without_first_tile = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                layout=only_second_tile_layout,
                expected_version=with_second_tile.version,
            )
        )
        assert without_first_tile is not None
        assert without_first_tile != "version_conflict"
        published_v2 = client.post(
            f"{base}/publish",
            headers=headers,
            json={"expected_version": without_first_tile.version},
        )
        assert published_v2.status_code == 201, published_v2.text

        assert run_db(soft_delete_pin(workspace_id, pin.id)) is True
        assert run_db(permanently_erase_pin(workspace_id, pin.id)) == "erased"

        # v2 is still the current publication: it never showed the erased
        # pin's tile, so only v1 (history) is tombstoned and nothing is
        # revoked.
        viewer = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert viewer.status_code == 200, viewer.text
        assert [item["i"] for item in viewer.json()["layout"]] == [str(second_pin.id)]

        current_draft = run_db(get_dashboard(workspace_id, dashboard.id))
        assert current_draft is not None
        restore = client.post(
            f"{base}/versions/1/restore",
            headers=headers,
            json={"expected_version": current_draft.version},
        )
        assert restore.status_code == 200, restore.text
        restored_layout = restore.json()["layout"]
        # v1 only ever had the now-erased pin — the tombstoned tile is
        # dropped, not revived with a dangling id, so the restored draft
        # has no tile at all.
        assert restored_layout == []

        async def _restore_audit_payload() -> dict[str, object]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT payload FROM dashboard_audit "
                        "WHERE workspace_id = :workspace_id "
                        "AND dashboard_id = :dashboard_id "
                        "AND event = 'dashboard.version_restored' "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"workspace_id": workspace_id, "dashboard_id": dashboard.id},
                )
                row = rows.mappings().one()
                return dict(row["payload"])

        payload = run_db(_restore_audit_payload())
        assert payload["dropped_erased_tile_ids"] == [str(pin.id)]
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_expired_open_queues_one_background_refresh_and_policy_is_configurable() -> (
    None
):  # noqa: E501
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, _pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        policy = client.put(
            f"{base}/refresh-policy",
            headers=_auth(editor_id, workspace_id),
            json={"freshness_policy_seconds": 300, "refresh_schedule": "daily"},
        )
        assert policy.status_code == 200, policy.text
        assert policy.json()["freshness_policy_seconds"] == 300
        assert policy.json()["refresh_schedule"] == "daily"

        async def _expire_and_read_jobs() -> list[dict[str, object]]:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE report_versions SET last_refreshed_at = "
                        "CURRENT_TIMESTAMP - INTERVAL '1 hour' "
                        "WHERE dashboard_id = :dashboard_id"
                    ),
                    {"dashboard_id": dashboard.id},
                )
                await session.commit()
                return []

        run_db(_expire_and_read_jobs())
        first = client.get(base, headers=_auth(viewer_id, workspace_id))
        second = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json()["published_is_stale"] is True
        assert first.json()["freshness_policy_seconds"] == 300

        async def _queued_jobs() -> list[dict[str, object]]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT kind, payload FROM jobs "
                        "WHERE payload->>'workspace_id' = :workspace_id "
                        "AND kind = 'refresh_published_report'"
                    ),
                    {"workspace_id": str(workspace_id)},
                )
                return [dict(row._mapping) for row in rows]

        jobs = run_db(_queued_jobs())
        assert len(jobs) == 1
        payload = cast("dict[str, Any]", jobs[0]["payload"])
        assert payload["dashboard_id"] == str(dashboard.id)
        assert payload["requested_by"] == str(viewer_id)
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_open_refresh_ignores_an_abandoned_marker_but_respects_a_live_one() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, _pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        policy = client.put(
            f"{base}/refresh-policy",
            headers=_auth(editor_id, workspace_id),
            json={"freshness_policy_seconds": 300, "refresh_schedule": "daily"},
        )
        assert policy.status_code == 200, policy.text

        async def _queued_job_count() -> int:
            async with metadata_session() as session:
                result = await session.execute(
                    text(
                        "SELECT COUNT(*) FROM jobs "
                        "WHERE payload->>'workspace_id' = :workspace_id "
                        "AND kind = 'refresh_published_report'"
                    ),
                    {"workspace_id": str(workspace_id)},
                )
                return result.scalar_one()

        async def _mark(refresh_started_ago: str) -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE report_versions SET"
                        " last_refreshed_at = CURRENT_TIMESTAMP - INTERVAL '1 hour',"
                        " refresh_started_at = CURRENT_TIMESTAMP"
                        f" - INTERVAL '{refresh_started_ago}'"
                        " WHERE dashboard_id = :dashboard_id"
                    ),
                    {"dashboard_id": dashboard.id},
                )
                await session.commit()

        # A marker left by an interrupted refresh well past the abandoned
        # bound (15 minutes) must not block the open-time refresh.
        run_db(_mark("1 hour"))
        opened = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert opened.status_code == 200, opened.text
        assert run_db(_queued_job_count()) == 1

        async def _clear_jobs() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "DELETE FROM jobs"
                        " WHERE payload->>'workspace_id' = :workspace_id"
                    ),
                    {"workspace_id": str(workspace_id)},
                )
                await session.commit()

        run_db(_clear_jobs())

        # A genuinely live marker (well inside the abandoned bound) must
        # still suppress the open-time refresh.
        run_db(_mark("1 minute"))
        opened_again = client.get(base, headers=_auth(viewer_id, workspace_id))
        assert opened_again.status_code == 200, opened_again.text
        assert run_db(_queued_job_count()) == 0
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_csv_export_source_param_selects_draft_or_published_data() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"
        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        async def _bump_draft_value() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE pins SET widget_spec = "
                        "jsonb_set(widget_spec, '{value}', '\"84\"'), "
                        "last_result_rows = '[{\"orders\": 84}]'::jsonb"
                        " WHERE id = :pin_id"
                    ),
                    {"pin_id": pin.id},
                )
                await session.commit()

        run_db(_bump_draft_value())

        # Editor default is the live draft.
        draft_default = client.get(
            f"{base}/tiles/{pin.id}/export.csv",
            headers=_auth(editor_id, workspace_id),
        )
        assert draft_default.status_code == 200, draft_default.text
        assert draft_default.text == "orders\r\n84\r\n"

        # Editor can explicitly ask for the frozen publication instead.
        explicit_published = client.get(
            f"{base}/tiles/{pin.id}/export.csv?source=published",
            headers=_auth(editor_id, workspace_id),
        )
        assert explicit_published.status_code == 200, explicit_published.text
        assert explicit_published.text == "orders\r\n42\r\n"

        # A non-editor asking for the draft is denied like any other
        # unauthorized draft access.
        denied_draft = client.get(
            f"{base}/tiles/{pin.id}/export.csv?source=draft",
            headers=_auth(viewer_id, workspace_id),
        )
        assert denied_draft.status_code == 404

        # A non-editor's default (no source param) is always the publication.
        viewer_default = client.get(
            f"{base}/tiles/{pin.id}/export.csv",
            headers=_auth(viewer_id, workspace_id),
        )
        assert viewer_default.status_code == 200, viewer_default.text
        assert viewer_default.text == "orders\r\n42\r\n"

        async def _export_sources() -> list[str]:
            async with metadata_session() as session:
                rows = await session.execute(
                    text(
                        "SELECT payload->>'source' AS source FROM dashboard_audit "
                        "WHERE workspace_id = :workspace_id "
                        "AND dashboard_id = :dashboard_id "
                        "AND event = 'dashboard.exported' ORDER BY created_at"
                    ),
                    {"workspace_id": workspace_id, "dashboard_id": dashboard.id},
                )
                return [row.source for row in rows]

        assert run_db(_export_sources()) == ["draft", "published", "published"]
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_publish_readiness_endpoint_matches_publish_gating() -> None:
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, _pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"

        readiness = client.get(
            f"{base}/publish-readiness", headers=_auth(editor_id, workspace_id)
        )
        assert readiness.status_code == 200, readiness.text
        body = readiness.json()
        assert body["can_publish"] is True
        assert body["blockers"] == []
        assert body["has_unpublished_changes"] is True
        assert body["published_version"] is None
        assert body["title"] == "Published title"
        assert body["title_accepted"] is True
        assert body["title_status"] == "accepted"

        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version},
        )
        assert published.status_code == 201, published.text

        after_publish = client.get(
            f"{base}/publish-readiness", headers=_auth(editor_id, workspace_id)
        )
        assert after_publish.status_code == 200, after_publish.text
        after_body = after_publish.json()
        assert after_body["has_unpublished_changes"] is False
        assert after_body["published_version"] == 1

        denied = client.get(
            f"{base}/publish-readiness", headers=_auth(viewer_id, workspace_id)
        )
        assert denied.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_editor_patch_accepts_title_and_clears_publish_blocker() -> None:
    """Live-browser defect REP-012 / UX 8.1: Keep's default "Untitled
    report" title must not publish silently. Only the editor PATCH endpoint
    (`PUT /dashboards/{id}`) may accept a title into publishability."""
    workspace_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, editor_id, viewer_id, dataset_id))
    try:
        dashboard, _pin = run_db(_create_report(workspace_id, editor_id, dataset_id))
        # Simulate Keep's unaccepted placeholder title landing on this
        # report — a plain storage write, exactly like `keep_turn` does.
        run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Untitled report",
                expected_version=dashboard.version,
            )
        )
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"

        blocked = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": dashboard.version + 1},
        )
        assert blocked.status_code == 422, blocked.text
        assert blocked.json()["detail"]["code"] == "title_required"
        unnamed = client.get(
            f"{base}/publish-readiness", headers=_auth(editor_id, workspace_id)
        )
        assert unnamed.json()["title_status"] == "needs_name"

        suggested = run_db(
            update_dashboard(
                workspace_id,
                dashboard.id,
                title="Q1 orders",
                expected_version=dashboard.version + 1,
            )
        )
        assert suggested is not None and suggested != "version_conflict"
        unconfirmed = client.get(
            f"{base}/publish-readiness", headers=_auth(editor_id, workspace_id)
        )
        assert unconfirmed.json()["title_status"] == "needs_confirmation"

        patched = client.put(
            base,
            headers=_auth(editor_id, workspace_id),
            json={"title": "Q1 orders", "expected_version": suggested.version},
        )
        assert patched.status_code == 200, patched.text
        patched_body = patched.json()
        assert patched_body["title"] == "Q1 orders"
        assert patched_body["title_accepted"] is True

        readiness = client.get(
            f"{base}/publish-readiness", headers=_auth(editor_id, workspace_id)
        )
        assert readiness.status_code == 200, readiness.text
        readiness_body = readiness.json()
        assert readiness_body["can_publish"] is True
        assert readiness_body["blockers"] == []
        assert readiness_body["title_status"] == "accepted"

        published = client.post(
            f"{base}/publish",
            headers=_auth(editor_id, workspace_id),
            json={"expected_version": patched_body["version"]},
        )
        assert published.status_code == 201, published.text
        assert published.json()["title"] == "Q1 orders"
    finally:
        run_db(_cleanup(workspace_id, editor_id, viewer_id))


def test_editor_endpoints_deny_a_member_without_dataset_view_access() -> None:
    """A Member with DASHBOARD_EDIT but no per-Dataset grant must be denied on
    every P9 editor endpoint even though workspace visibility alone would let
    them view the (never-published) Dashboard."""
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    async def _seed_gated() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO workspaces (id, name, slug, tagging)"
                    " VALUES (:id, 'Gate', :slug, 'internal')"
                ),
                {"id": workspace_id, "slug": f"gate-{workspace_id.hex[:8]}"},
            )
            for user_id, role in ((admin_id, "admin"), (member_id, "member")):
                await session.execute(
                    text(
                        "INSERT INTO users (id, email, display_name, hashed_password)"
                        " VALUES (:id, :email, 'Gate user', 'x')"
                    ),
                    {"id": user_id, "email": f"{user_id}@example.com"},
                )
                await session.execute(
                    text(
                        "INSERT INTO workspace_members (workspace_id, user_id, role)"
                        " VALUES (:workspace_id, :user_id, :role)"
                    ),
                    {"workspace_id": workspace_id, "user_id": user_id, "role": role},
                )
            await session.execute(
                text(
                    "INSERT INTO connections "
                    "(id, workspace_id, name, host, port, database_name, username,"
                    " password_ciphertext, password_nonce, password_key_version)"
                    " VALUES (:id, :workspace_id, 'Warehouse', 'db', 5432, 'etchbi',"
                    " 'reader', :ciphertext, :nonce, 'v1')"
                ),
                {
                    "id": connection_id,
                    "workspace_id": workspace_id,
                    "ciphertext": b"ct",
                    "nonce": b"n",
                },
            )
            await session.execute(
                text(
                    "INSERT INTO datasets "
                    "(id, workspace_id, connection_id, schema_name, table_name, kind)"
                    " VALUES (:id, :workspace_id, :connection_id, 'public', 'orders',"
                    " 'table')"
                ),
                {
                    "id": dataset_id,
                    "workspace_id": workspace_id,
                    "connection_id": connection_id,
                },
            )
            # No dataset_members row for member_id — no grant at all.
            await session.commit()

    run_db(_seed_gated())
    try:
        dashboard, _pin = run_db(_create_report(workspace_id, member_id, dataset_id))
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}/dashboards/{dashboard.id}"

        made_shared = client.put(
            f"{base}/visibility",
            headers=_auth(admin_id, workspace_id),
            json={"visibility": "workspace"},
        )
        assert made_shared.status_code == 200, made_shared.text

        member_headers = _auth(member_id, workspace_id)
        # Sanity: workspace visibility alone lets the member view the draft.
        viewable = client.get(base, headers=member_headers)
        assert viewable.status_code == 200, viewable.text

        cases = [
            ("POST", f"{base}/publish", {"expected_version": dashboard.version}),
            ("POST", f"{base}/published/refresh", None),
            (
                "POST",
                f"{base}/versions/1/restore",
                {"expected_version": dashboard.version},
            ),
            (
                "PUT",
                f"{base}/refresh-policy",
                {"freshness_policy_seconds": 300, "refresh_schedule": "off"},
            ),
            ("GET", f"{base}/versions", None),
            ("GET", f"{base}/publish-readiness", None),
        ]
        for method, path, json_body in cases:
            response = client.request(
                method, path, headers=member_headers, json=json_body
            )
            assert response.status_code == 404, f"{method} {path}: {response.text}"
    finally:
        run_db(_cleanup(workspace_id, admin_id, member_id))
