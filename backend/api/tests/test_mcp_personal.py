"""Use one mounted server, different personal credentials and a real file Dataset."""

from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa

from backend.api.app import create_app
from backend.api.tests.test_datasets_api import _seed_dataset_grant
from backend.api.tests.test_mcp_analysis import DISPATCH, PARCELS, PREVIOUS, WEEKEND
from backend.api.tests.test_mcp_analysis import pool as pool
from backend.api.tests.test_mcp_analysis_reports import VIEWS
from backend.api.tests.test_mcp_refresh import _llm_calls
from backend.api.tests.test_mcp_transport import ACCEPT, INIT, MODERN, inline_args
from backend.imports.loader import parse_upload
from backend.mcp_server import tools
from backend.models.schema import dataset_members_table, workspace_members_table
from backend.shared.db import metadata_session
from backend.storage import dashboards, file_sources, mcp_access
from backend.storage.tests.test_file_sources import install as install


@pytest.mark.asyncio
@pytest.mark.parametrize("modern", [False, True])
async def test_one_server_separates_tools_and_rechecks_the_live_member(
    install, pool, modern
):
    (workspace, admin), (external, member) = install
    saved = await file_sources.create(
        workspace, admin, "Dispatch", await parse_upload("dispatch.csv", DISPATCH)
    )
    dataset = {"dataset_id": str(saved.dataset_id)}
    request = {**dataset, "date_range": WEEKEND, "measures": [PARCELS]}
    save = {**dataset, "title": "Weekend review", "date_range": WEEKEND, "views": VIEWS}
    create = "create_private_report"
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.insert(workspace_members_table).values(
                workspace_id=workspace, user_id=member, role="member"
            )
        )
        read_id, read = await mcp_access.create_token(session, member, workspace)
        _, analyze = await mcp_access.create_token(
            session, member, workspace, access="analyze"
        )
        draft_id, draft = await mcp_access.create_token(
            session, member, workspace, access="draft"
        )
        _, other = await mcp_access.create_token(
            session, member, external, access="draft"
        )

    await _seed_dataset_grant(
        workspace, saved.dataset_id, member, can_view=True, can_chat=True
    )
    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):

        async def post(token, method, params=None):
            headers = {}
            if modern:
                params, headers = inline_args(method, params)
            return await client.post(
                "/mcp",
                headers={**ACCEPT, "Authorization": "Bearer " + token, **headers},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": params or {},
                },
            )

        async def catalog(token):
            reply = await post(token, "tools/list")
            listing = reply.json()["result"]["tools"]
            return {t["name"]: t for t in listing}

        async def invoke(token, name, args):
            r = await post(token, "tools/call", {"name": name, "arguments": args})
            assert r.status_code == 200
            return r.json()["result"]

        if modern:
            hello = (await post(read, "server/discover")).json()["result"]
            assert MODERN in hello["supportedVersions"]
        else:
            hello = (await post(read, "initialize", INIT)).json()["result"]
            assert hello["protocolVersion"] == INIT["protocolVersion"]
        assert "switching connections" in hello["instructions"]

        basic = await catalog(read)
        analytics = await catalog(analyze)
        author = await catalog(draft)
        assert set(basic) == {tool["name"] for tool in tools.TOOLS}
        assert "only read saved work" in basic["list_datasets"]["description"]
        assert set(analytics) == set(basic) | {"describe_dataset", "analyze_dataset"}
        assert set(author) == set(analytics) | {create}
        for name, tool in author.items():
            assert tool["annotations"]["readOnlyHint"] is (name != create)

        # The SDK caches schemas across all callers. Repeat calls both ways.
        for token in (read, analyze):
            assert (await invoke(token, create, save))["isError"]
        assert (await invoke(read, "analyze_dataset", request))["isError"]
        assert await catalog(read) == basic
        assert (await invoke(other, create, save))["content"][0]["text"] == "Not found"
        description = await invoke(analyze, "describe_dataset", dataset)
        assert description["structuredContent"]["date_range"] == WEEKEND
        bad = await invoke(
            analyze, "analyze_dataset", {**dataset, "measures": [PARCELS]}
        )
        assert bad["isError"] and "date_range" in bad["content"][0]["text"]
        empty = await invoke(
            analyze, "analyze_dataset", {**request, "date_range": PREVIOUS}
        )
        assert empty["structuredContent"]["status"] == "empty"
        result = await invoke(analyze, "analyze_dataset", request)
        assert result["structuredContent"]["rows"][0]["parcels"] == "650"
        saved_once = (await invoke(draft, create, save))["structuredContent"]
        assert saved_once["created"] and saved_once["link"].endswith("?view=draft")
        retry = (await invoke(draft, create, save))["structuredContent"]
        assert not retry["created"] and retry["id"] == saved_once["id"]
        row = await dashboards.get_dashboard(workspace, UUID(saved_once["id"]))
        assert row and row.created_by == member and row.visibility == "private"
        assert row.published_version_id is None
        assert not (await invoke(read, "search_library", {}))["structuredContent"][
            "items"
        ]

        async with metadata_session() as session, session.begin():
            await session.execute(
                dataset_members_table.update()
                .where(dataset_members_table.c.dataset_id == saved.dataset_id)
                .values(can_chat=False)
            )
        assert (await invoke(draft, create, save))["isError"]
        assert (await invoke(analyze, "describe_dataset", dataset))["isError"]
        assert (await invoke(read, "list_datasets", {}))["structuredContent"][
            "datasets"
        ]

        async with metadata_session() as session, session.begin():
            await session.execute(
                workspace_members_table.update()
                .where(
                    workspace_members_table.c.workspace_id == workspace,
                    workspace_members_table.c.user_id == member,
                )
                .values(role="viewer")
            )
        assert await catalog(draft) == basic
        assert (await invoke(draft, create, save))["isError"]
        async with metadata_session() as session, session.begin():
            assert await mcp_access.revoke_token(session, member, workspace, draft_id)
        assert (await post(draft, "tools/list")).status_code == 401
        assert await catalog(read) == basic

    assert await _llm_calls(workspace) == 0
    async with metadata_session() as session:
        forged = mcp_access.McpPrincipal(member, workspace, read_id, "draft")
        with pytest.raises(mcp_access.McpAccessDenied):
            await tools.dispatch(forged, create, save)
