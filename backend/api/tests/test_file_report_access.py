"""Generated views inherit Report access, even on earlier file imports."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from backend.api.routes.chat import (
    AddToReportRef,
    MessageRequest,
    _add_to_report_current_request,
)
from backend.api.tests.test_datasets_api import _seed_dataset_grant
from backend.api.tests.test_imports_api import _client
from backend.imports.loader import parse_upload
from backend.models.schema import (
    DashboardVisibility,
    conversations_table,
    pins_table,
    workspace_members_table,
)
from backend.semantic.tests.test_import_loader import EXAMPLE
from backend.shared.db import metadata_session
from backend.storage import (
    conversations,
    dashboard_sharing,
    dashboards,
    dataset_members,
    datasets,
    file_sources,
    mcp_discovery,
    mcp_refresh,
    pins,
    report_versions,
)
from backend.storage.mcp_access import McpAccessDenied, McpPrincipal, create_token
from backend.storage.tests.test_file_sources import Account
from backend.storage.tests.test_file_sources import install as install

pytestmark = pytest.mark.asyncio


async def _private_report(
    install: tuple[Account, Account],
) -> tuple[Account, dashboards.StoredDashboard, uuid.UUID]:
    admin, other = install
    workspace, member = admin[0], other[1]
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.insert(workspace_members_table).values(
                workspace_id=workspace, user_id=member, role="member"
            )
        )
    snapshot = await parse_upload(EXAMPLE.name, EXAMPLE.read_bytes())
    saved = await file_sources.create(*admin, "Private analysis", snapshot)
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report
    await _seed_dataset_grant(
        workspace, saved.dataset_id, member, can_view=True, can_chat=True
    )
    tile_id = uuid.UUID(str(report.layout[0]["i"]))
    # Earlier file imports used the default origin. Both must be private.
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.update(pins_table)
            .where(pins_table.c.workspace_id == workspace, pins_table.c.id == tile_id)
            .values(origin="manual")
        )
        # A generated view from the conversational builder has no file stamp.
        second = uuid.UUID(str(report.layout[1]["i"]))
        assert (
            await session.scalar(
                sa.update(pins_table)
                .where(
                    pins_table.c.workspace_id == workspace, pins_table.c.id == second
                )
                .values(skill_version="analytics-viz/v2")
                .returning(pins_table.c.origin)
            )
            == "generated"
        )
    return (workspace, member), report, tile_id


async def test_file_views_stay_out_of_standalone_saved_answers(
    install: tuple[Account, Account],
) -> None:
    member, report, tile_id = await _private_report(install)
    async with _client(member) as client:
        assert (await client.get(f"dashboards/{report.id}")).status_code == 403
        for path in (
            "export.pdf",
            f"tiles/{tile_id}/data",
            f"tiles/{tile_id}/export.csv",
        ):
            denied = await client.get(f"dashboards/{report.id}/{path}")
            assert denied.status_code == 403, denied.text
        response = await client.get(f"datasets/{report.dataset_id}/pins")
        assert response.status_code == 200
        assert response.json() == []
        library = await client.get(
            "kept-answers", params={"dataset_id": str(report.dataset_id)}
        )
        assert library.status_code == 200
        assert library.json()["items"] == [] and library.json()["total_count"] == 0
        for suffix in ("", "/versions", "/dependencies"):
            assert (await client.get(f"pins/{tile_id}{suffix}")).status_code == 404
        assert (await client.post(f"pins/{tile_id}/refresh")).status_code == 404
        other = report.layout[1]["i"]
        assert (await client.get(f"pins/{other}")).status_code == 404
        renamed = await client.patch(f"pins/{other}", json={"title": "Changed"})
        assert renamed.status_code == 404
    async with _client(install[0]) as owner:
        detail = await owner.get(f"dashboards/{report.id}")
        assert detail.status_code == 200 and detail.json()["layout"][0]["widget_spec"]
        assert (await owner.get(f"pins/{tile_id}")).status_code == 200


async def test_mcp_cannot_fetch_a_draft_view_as_a_kept_answer(
    install: tuple[Account, Account],
) -> None:
    (workspace, member), report, tile_id = await _private_report(install)
    async with metadata_session() as session, session.begin():
        token_id, _ = await create_token(session, member, workspace)
    principal = McpPrincipal(member, workspace, token_id)
    async with metadata_session() as session:
        results, _ = await mcp_discovery.search(
            session,
            principal,
            query="",
            dataset_id=report.dataset_id,
            kinds=("pin", "report"),
            limit=20,
            offset=0,
        )
        assert results == []
        with pytest.raises(McpAccessDenied):
            await mcp_discovery.resolve_item(session, principal, "pin", tile_id)
    with pytest.raises(McpAccessDenied):
        await mcp_refresh.fetch_answer(principal, "pin", tile_id)


async def test_cannot_attach_another_reports_views_by_layout_or_chat(
    install: tuple[Account, Account],
) -> None:
    member, report, tile_id = await _private_report(install)
    workspace, user = member
    target = await dashboards.create_dashboard(
        workspace, dashboards.DashboardDraft(report.dataset_id, "My Report", user)
    )
    async with _client(member) as client:
        for kind in ("pin", "decoration"):
            response = await client.put(
                f"dashboards/{target.id}",
                json={"layout": [{**report.layout[0], "item_type": kind}]},
            )
            assert response.status_code == 404, response.text
        unchanged = await dashboards.get_dashboard(workspace, target.id)
        assert (
            unchanged and unchanged.layout == [] and unchanged.version == target.version
        )
    dataset = await datasets.get(workspace, report.dataset_id)
    assert dataset
    with pytest.raises(HTTPException) as denied:
        await _add_to_report_current_request(
            workspace,
            user,
            dataset=dataset,
            prior_turns=[],
            payload=MessageRequest(
                content="Add to Report", add_to_report=AddToReportRef(pin_id=tile_id)
            ),
        )
    assert denied.value.status_code == 404
    async with _client(install[0]) as owner:
        moved = await owner.put(
            f"dashboards/{report.id}", json={"layout": list(reversed(report.layout))}
        )
        assert moved.status_code == 200 and len(moved.json()["layout"]) == len(
            report.layout
        )
    async with _client(install[1]) as outsider:
        assert (await outsider.get(f"pins/{tile_id}")).status_code == 404


async def test_only_report_editors_see_its_conversation_and_activity(
    install: tuple[Account, Account],
) -> None:
    member, report, tile_id = await _private_report(install)
    workspace, user = member
    linked = await dashboards.ensure_authoring_conversation(workspace, report.id)
    assert linked
    path = f"conversations/{linked}"

    async def check(
        account: Account, visible: bool, *, awaiting_publish: bool = False
    ) -> None:
        async with _client(account) as client:
            response = await client.get(f"datasets/{report.dataset_id}/conversations")
            assert response.status_code == 200
            assert [c["id"] for c in response.json()] == (
                [str(linked)] if visible else []
            )
            for suffix in ("", "/canvas"):
                detail = await client.get(path + suffix)
                assert detail.status_code == (200 if visible else 404)
                assert ("private instructions" in detail.text) == (
                    visible and suffix == ""
                )
            if not visible:
                edit = await client.post(
                    path + "/edits",
                    json={
                        "tool": "retitle",
                        "arguments": {"title": "Changed"},
                        "expected_version": report.version,
                    },
                )
                assert edit.status_code == 404
            report_view = await client.get(f"dashboards/{report.id}")
            assert report_view.status_code == (
                200 if visible else 404 if awaiting_publish else 403
            )
            pin = await client.get(f"pins/{tile_id}")
            assert pin.status_code == (200 if visible else 404)
            listing = await client.get("datasets")
            assert listing.status_code == 200
            stats = next(
                item for item in listing.json() if item["id"] == str(report.dataset_id)
            )
            assert stats["dashboard_count"] == int(visible)
            assert stats["pin_count"] == 0
            assert (stats["last_opened_at"] is not None) == visible

    try:
        await conversations.append_user_turn(
            workspace, linked, conversations.UserTurnDraft("private instructions")
        )
        await check(member, False)
        await check(install[0], True)
        await dashboard_sharing.set_viewer_grant(
            workspace, report.id, user, granted_by=install[0][1]
        )
        await check(member, False, awaiting_publish=True)
        assert await dashboard_sharing.revoke_viewer_grant(workspace, report.id, user)
        await check(member, False)
        await dashboards.set_visibility(
            workspace, report.id, DashboardVisibility.DATASET
        )
        await check(member, True)
        await dashboards.set_visibility(
            workspace, report.id, DashboardVisibility.PRIVATE
        )
        await check(member, False)
    finally:
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.delete(conversations_table).where(
                    conversations_table.c.workspace_id == workspace,
                    conversations_table.c.id == linked,
                )
            )


async def _keep_copy(account: Account, view: pins.StoredPin) -> pins.StoredPin:
    return await pins.create_pin(
        account[0],
        pins.PinDraft(
            dataset_id=view.dataset_id,
            conversation_id=None,
            turn_id=None,
            title="Independently kept",
            original_question=view.original_question,
            sql=view.sql,
            widget_spec=view.widget_spec,
            prose=None,
            widget_catalog_version=view.widget_catalog_version,
            skill_version="analytics-viz/v2",
            created_by=account[1],
        ),
    )


async def test_independently_kept_answer_counts_only_reports_the_caller_can_see(
    install: tuple[Account, Account],
) -> None:
    member, report, tile_id = await _private_report(install)
    workspace = member[0]
    view = await pins.get_pin(workspace, tile_id)
    assert view
    answer = await _keep_copy(install[0], view)
    async with _client(install[0]) as owner:
        placed = await owner.put(
            f"dashboards/{report.id}",
            json={
                "layout": [*report.layout, {**report.layout[0], "i": str(answer.id)}]
            },
        )
        assert placed.status_code == 200, placed.text

    async def check(
        account: Account, visible: int, *, title: str = report.title
    ) -> None:
        async with _client(account) as client:
            listing = await client.get(f"datasets/{report.dataset_id}/pins")
            assert listing.status_code == 200 and len(listing.json()) == 1
            assert listing.json()[0]["id"] == str(answer.id)
            assert listing.json()[0]["dashboard_count"] == visible
            library = await client.get(
                "kept-answers", params={"dataset_id": str(report.dataset_id)}
            )
            assert library.status_code == 200 and library.json()["total_count"] == 1
            assert library.json()["items"][0]["pin"]["dashboard_count"] == visible
            links = await client.get(f"pins/{answer.id}/dependencies")
            assert links.status_code == 200 and len(links.json()) == visible
            if visible:
                assert links.json()[0]["title"] == title

    await check(member, 0)
    async with _client(member) as client:
        denied = await client.post(f"pins/{answer.id}/archive")
        assert denied.status_code == 409 and "1 report" not in denied.text
    await check(install[0], 1)
    await dashboards.set_visibility(workspace, report.id, DashboardVisibility.DATASET)
    await check(member, 1)
    await dashboards.set_visibility(workspace, report.id, DashboardVisibility.PRIVATE)
    await dashboard_sharing.set_viewer_grant(
        workspace, report.id, member[1], granted_by=install[0][1]
    )
    await check(member, 0)
    await pins.update_pin(
        workspace,
        answer.id,
        last_result_rows=view.last_result_rows,
        last_refreshed_at=view.last_refreshed_at,
    )
    accepted = await dashboards.update_dashboard(
        workspace, report.id, title=report.title, accept_title=True
    )
    assert isinstance(accepted, dashboards.StoredDashboard)
    await report_versions.publish_report(
        workspace,
        report.id,
        expected_dashboard_version=accepted.version,
        published_by=install[0][1],
    )
    await dashboards.update_dashboard(
        workspace, report.id, title="Private working title"
    )
    await check(member, 1)
    await check(install[0], 1, title="Private working title")
    await dashboards.update_dashboard(workspace, report.id, layout=report.layout)
    await check(member, 1)
    await check(install[0], 0)


async def test_editor_can_remove_a_named_grant_while_dataset_access_is_suspended(
    install: tuple[Account, Account],
) -> None:
    member, report, _ = await _private_report(install)
    workspace, user = member
    owner = install[0]
    path = f"dashboards/{report.id}"
    shares = path + "/shares"
    grant = f"{shares}/viewers/{user}"
    accepted = await dashboards.update_dashboard(
        workspace, report.id, title="Dispatch", accept_title=True
    )
    assert isinstance(accepted, dashboards.StoredDashboard)
    await report_versions.publish_report(
        workspace,
        report.id,
        expected_dashboard_version=accepted.version,
        published_by=owner[1],
    )
    async with _client(owner) as editor, _client(member) as reader:
        assert (await editor.put(grant)).status_code == 200
        assert (await reader.get(path)).status_code == 200
        assert await dataset_members.revoke_grant(workspace, report.dataset_id, user)
        assert (await reader.get(path)).status_code == 403
        assert (await reader.get(shares)).status_code == 403
        assert (await editor.put(grant)).status_code == 403
        people = (await editor.get(shares)).json()["viewers"]
        assert len(people) == 1
        assert people[0]["id"] == str(user)
        assert people[0]["has_viewer_grant"] is True
        assert people[0]["has_dataset_access"] is False
        assert (await editor.delete(grant)).status_code == 204
        assert (await editor.get(shares)).json()["viewers"] == []
        await _seed_dataset_grant(
            workspace, report.dataset_id, user, can_view=True, can_chat=False
        )
        assert (await reader.get(path)).status_code == 403
        person = (await editor.get(shares)).json()["viewers"][0]
        assert person["has_dataset_access"] and not person["has_viewer_grant"]
        assert (await editor.put(grant)).status_code == 200
        assert (await reader.get(path)).status_code == 200


async def test_named_member_with_dataset_chat_can_only_read_the_publication(
    install: tuple[Account, Account],
) -> None:
    member, report, tile_id = await _private_report(install)
    workspace, user = member
    actor = install[0][1]
    path = f"dashboards/{report.id}"
    await dashboard_sharing.set_viewer_grant(
        workspace, report.id, user, granted_by=actor
    )
    async with _client(member) as client:
        for suffix in ("", f"/tiles/{tile_id}/data", "/filter-values?column=site"):
            response = await client.get(path + suffix)
            assert response.status_code == 404, (suffix, response.text)
        assert (
            await client.get(f"datasets/{report.dataset_id}/dashboards")
        ).json() == []

        accepted = await dashboards.update_dashboard(
            workspace, report.id, title="Published title", accept_title=True
        )
        assert isinstance(accepted, dashboards.StoredDashboard)
        await report_versions.publish_report(
            workspace,
            report.id,
            expected_dashboard_version=accepted.version,
            published_by=actor,
        )
        # Distinguish the live draft from the frozen publication.
        changed = await dashboards.update_dashboard(
            workspace, report.id, title="Draft only"
        )
        assert isinstance(changed, dashboards.StoredDashboard)
        current = await client.get(path, params={"source": "draft"})
        assert (
            current.status_code == 200 and current.json()["title"] == "Published title"
        )
        assert not current.json()["can_edit"] and not current.json()["is_draft"]
        assert current.json()["authoring_conversation_id"] is None
        listing = await client.get("datasets")
        assert listing.json()[0]["dashboard_count"] == 1
        reports = await client.get(f"datasets/{report.dataset_id}/dashboards")
        assert [row["title"] for row in reports.json()] == ["Published title"]
        assert (await client.get(f"pins/{tile_id}")).status_code == 404
        for suffix in ("/operations", "/versions", f"/tiles/{tile_id}/swap-options"):
            assert (await client.get(path + suffix)).status_code == 403, suffix
        for method, suffix, body in (
            ("PUT", "", {"title": "Edited"}),
            ("PUT", "/controls", {"version": 1}),
            ("POST", "/conversation", {}),
            ("POST", "/publish", {"expected_version": changed.version}),
            ("POST", "/archive", {}),
            ("POST", f"/operations/{uuid.uuid4()}/undo", {}),
            ("POST", "/restore", {}),
            ("DELETE", "", None),
        ):
            result = await client.request(method, path + suffix, json=body)
            assert result.status_code == 403, (suffix, result.text)
        assert await dashboards.get_dashboard(workspace, report.id) == changed
        assert await dashboard_sharing.revoke_viewer_grant(workspace, report.id, user)
        assert (await client.get(path)).status_code == 403
        assert (await client.get("datasets")).json()[0]["dashboard_count"] == 0


async def test_archiving_counts_every_active_report_using_the_answer(
    install: tuple[Account, Account],
) -> None:
    _, first, tile_id = await _private_report(install)
    workspace, actor = install[0]
    view = await pins.get_pin(workspace, tile_id)
    assert view
    kept = await _keep_copy(install[0], view)
    second = await dashboards.create_dashboard(
        workspace, dashboards.DashboardDraft(first.dataset_id, "Second", actor)
    )
    for report in (first, second):
        updated = await dashboards.update_dashboard(
            workspace, report.id, layout=[{**first.layout[0], "i": str(kept.id)}]
        )
        assert isinstance(updated, dashboards.StoredDashboard)

    for report, remaining in ((first, 2), (second, 1)):
        state, _, count = await pins.archive_pin_if_unreferenced(workspace, kept.id)
        assert (state, count) == ("in_use", remaining)
        assert await dashboards.soft_delete_dashboard(workspace, report.id)
    state, _, count = await pins.archive_pin_if_unreferenced(workspace, kept.id)
    assert (state, count) == ("archived", 0)


async def test_archived_answer_cannot_be_attached_by_a_racing_layout_update(
    install: tuple[Account, Account], monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api.routes import dashboards as api

    _, report, tile_id = await _private_report(install)
    workspace = install[0][0]
    view = await pins.get_pin(workspace, tile_id)
    assert view
    kept = await _keep_copy(install[0], view)

    async def archive_then_write(*args, **kwargs):
        state, _, _ = await pins.archive_pin_if_unreferenced(workspace, kept.id)
        assert state == "archived"
        return await dashboards.update_dashboard(*args, **kwargs)

    # A committed archive between the API read and the actual storage write
    # must not leave an archived Answer newly attached to the Report.
    monkeypatch.setattr(api, "update_dashboard", archive_then_write)
    async with _client(install[0]) as owner:
        response = await owner.put(
            f"dashboards/{report.id}",
            json={"layout": [{**report.layout[0], "i": str(kept.id)}]},
        )
        assert response.status_code == 404
    assert await dashboards.get_dashboard(workspace, report.id) == report
