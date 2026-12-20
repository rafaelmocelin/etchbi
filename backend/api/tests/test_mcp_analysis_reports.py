"""Private drafts use ordinary Report visibility, layout, controls and refresh."""

import asyncio
from datetime import date
from uuid import UUID

import pytest
import sqlalchemy as sa

from backend.api.tests.test_datasets_api import _seed_dataset_grant
from backend.api.tests.test_imports_api import _client
from backend.api.tests.test_mcp_analysis import (
    DISPATCH,
    LATE,
    PARCELS,
    PREVIOUS,
    RATE,
    WEEKEND,
    _allow,
)
from backend.api.tests.test_mcp_analysis import pool as pool
from backend.api.tests.test_mcp_refresh import (
    SourcePool,
    _llm_calls,
    _published_report,
    _token,
    world,
)
from backend.imports.loader import parse_upload
from backend.imports.reports import check_replacement_views, quick_views
from backend.mcp_server import analysis
from backend.models.schema import (
    dashboard_members_table,
    dashboard_share_links_table,
    dashboards_table,
    dataset_members_table,
    datasets_table,
    pins_table,
    report_versions_table,
    workspace_members_table,
)
from backend.pin_refresh.engine import execute_pin_recipe, refresh_pin
from backend.query.period_slots import FixedPeriod, resolve_window
from backend.query.pool import CustomerPool
from backend.query.tests.test_starrocks import _target
from backend.query.tests.test_starrocks import local_starrocks as local_starrocks
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import (
    connections,
    dashboard_sharing,
    dashboards,
    datasets,
    file_sources,
    kept_answer_versions,
    mcp_discovery,
    pins,
    report_versions,
)
from backend.storage.mcp_access import McpAccessDenied
from backend.storage.tests.test_file_sources import Account
from backend.storage.tests.test_file_sources import install as install

pytestmark = pytest.mark.asyncio
TOOL = "create_private_report"
VIEWS = [
    {"title": "Parcels", "measures": [PARCELS]},
    {"title": "Late rate by station", "measures": [RATE], "group_by": ["station"]},
    {"title": "Daily parcels", "measures": [PARCELS], "group_by": ["date"]},
    {"title": "Stations", "measures": [PARCELS, LATE, RATE], "group_by": ["station"]},
]


async def _count(workspace: UUID, table: sa.Table) -> int:
    async with metadata_session() as session:
        return int(
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(table)
                .where(table.c.workspace_id == workspace)
            )
            or 0
        )


async def test_table_headers_keep_real_fields_even_when_sql_aliases_are_short() -> None:
    from backend.mcp_server.analysis_query import Fields
    from backend.mcp_server.analysis_report import View, _widget

    view = View.model_validate(
        {
            "title": "SLA follow-up",
            "measures": [
                {"op": "sum", "column": "USD_per_ticket"},
                {
                    "op": "ratio",
                    "numerator": "SLA_misses_across_all_support_queues",
                    "denominator": "tickets_across_all_support_queues",
                },
            ],
        }
    )
    result = _widget(
        view,
        Fields({}, None),
        [{"USD_per_ticket": 10, "ratio_2": 0.25}],
    )
    assert result["title"] == view.title
    columns = result["columns"]
    assert isinstance(columns, list)
    assert [(column["key"], column["label"]) for column in columns] == [
        ("USD_per_ticket", "USD per ticket"),
        (
            "ratio_2",
            "SLA misses across all support queues / tickets across all support queues",
        ),
    ]


async def test_real_private_file_draft_concurrent_retries_controls_and_refresh(
    install: tuple[Account, Account],
    pool: CustomerPool,
    monkeypatch: pytest.MonkeyPatch,
):
    admin, other = install
    workspace, _ = admin
    member = workspace, other[1]
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.insert(workspace_members_table).values(
                workspace_id=workspace, user_id=member[1], role="member"
            )
        )
    snapshot = await parse_upload("dispatch.csv", DISPATCH)
    original_views = quick_views(snapshot.table, "sum", "station", "parcels")
    saved = await file_sources.create(
        *admin, "Dispatch", snapshot, quick_report=original_views
    )
    assert saved.report_id
    await _seed_dataset_grant(
        workspace, saved.dataset_id, member[1], can_view=True, can_chat=True
    )
    accepted = await dashboards.update_dashboard(
        workspace, saved.report_id, title="Dispatch", accept_title=True
    )
    assert isinstance(accepted, dashboards.StoredDashboard)
    await report_versions.publish_report(
        workspace,
        saved.report_id,
        expected_dashboard_version=accepted.version,
        published_by=admin[1],
    )
    await dashboard_sharing.set_viewer_grant(
        workspace,
        saved.report_id,
        member[1],
        granted_by=admin[1],
    )
    original = await dashboards.get_dashboard(workspace, saved.report_id)
    assert original and original.published_version_id
    who = await _token(*admin)
    args = {
        "dataset_id": str(saved.dataset_id),
        "title": "Weekend dispatch",
        "date_range": WEEKEND,
        "views": VIEWS,
    }
    base = "https://reports.example.test/app"
    monkeypatch.setattr(get_settings(), "etchbi_public_app_url", base)
    monkeypatch.setattr(
        "backend.api.routes.dashboards.build_customer_pool", lambda: pool
    )

    async def save(**changes):
        return await analysis.dispatch(who, TOOL, {**args, **changes}, authorize=_allow)

    with pytest.raises(analysis.AnalysisError, match="No rows"):
        await save(date_range=PREVIOUS)
    first, second = await asyncio.gather(save(), save(filters=[]))
    assert first["id"] == second["id"] and first["created"] != second["created"]
    report_id = UUID(first["id"])
    assert (
        first["link"]
        == f"{base}/datasets/{saved.dataset_id}/reports/{report_id}?view=draft"
    )
    assert first["visibility"] == "private" and first["status"] == "draft"
    report = await dashboards.get_dashboard(workspace, report_id)
    assert (
        report and report.created_by == who.user_id and report.visibility == "private"
    )
    assert report.published_version_id is None and report.controls
    # Three station rows fit without using the full long-list defaults.
    assert [tile["h"] for tile in report.layout] == [7, 10, 12, 8]
    assert [tile["y"] for tile in report.layout] == [0, 7, 17, 29]
    assert report.controls["period"] == {
        "kind": "fixed",
        "start": "2026-08-01",
        "end": "2026-08-03",
    }
    assert report.controls["filters"] == [{"column": "station", "kind": "multi_select"}]
    assert await dashboards.get_dashboard(workspace, saved.report_id) == original
    assert await _count(workspace, dashboards_table) == 2
    assert await _count(workspace, pins_table) == len(original_views) + len(VIEWS)
    assert await _count(workspace, dataset_members_table) == 1
    assert await _count(workspace, dashboard_members_table) == 1
    assert await _count(workspace, report_versions_table) == 1
    assert await _count(workspace, dashboard_share_links_table) == 0
    path = f"dashboards/{report_id}"
    async with _client(member) as client:
        assert (await client.get(f"dashboards/{saved.report_id}")).status_code == 200
        assert (await client.get(path)).status_code == 403
        assert (await client.get(f"pins/{report.layout[0]['i']}")).status_code == 404
    async with _client(admin) as client:
        response = await client.get(path)
        assert response.status_code == 200
        number, bar, line, table = [t["widget_spec"] for t in response.json()["layout"]]
        assert number["value"] == "650"
        assert bar["value_format"] == "percent"
        assert bar["items"][0] == {"label": "Cedar", "value": pytest.approx(12 / 222)}
        assert [p["y"] for p in line["series"]["points"]] == [332, 318]
        assert table["columns"][-1]["format"] == "percent"
        assert table["columns"][-1]["label"] == "Late / parcels"
        assert len(table["rows"]) == 3
        filtered = await client.get(
            f"{path}/tiles/{report.layout[0]['i']}/data",
            params={"filters": "station:Cedar", "date_range": "2026-08-01:2026-08-01"},
        )
        assert filtered.status_code == 200
        assert filtered.json()["widget_spec"]["value"] == "112"
    items = []
    for tile in report.layout:
        pin = await pins.get_pin(workspace, UUID(str(tile["i"])))
        assert (
            pin and pin.report_view and pin.period_default == report.controls["period"]
        )
        assert pin.current_version_id == pin.last_result_version_id
        (version,) = await kept_answer_versions.list_versions(workspace, pin.id)
        assert version.version == 1 and version.sql == pin.sql
        assert version.semantic_layer_version and version.widget_catalog_version
        assert version.skill_version == "mcp-report/v1"
        async with metadata_session() as session:
            with pytest.raises(McpAccessDenied):
                await mcp_discovery.resolve_item(session, who, "pin", pin.id)
        items.append(pin)
    day = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 8, 2))
    saturday = await execute_pin_recipe(
        workspace, items[0], pool=pool, window=resolve_window(day, day.end)
    )
    assert saturday.widget_spec["value"] == "332"
    replacement = await parse_upload(
        "dispatch.csv",
        DISPATCH.replace(b"112,7", b"132,7") + b"2026-08-03,Cedar,1000,8\n",
    )
    await file_sources.replace(*admin, saved.dataset_id, snapshot.digest, replacement)
    for item in items:
        refreshed = await refresh_pin(workspace, item.id, pool=pool)
        assert refreshed.status == "refreshed" and refreshed.execution
        if item == items[-1]:
            columns = refreshed.execution.widget_spec["columns"]
            assert isinstance(columns, list)
            assert columns[-1]["label"] == "Late / parcels"
        if item == items[0]:
            assert refreshed.execution.widget_spec["value"] == "670"
        if item == items[1]:
            bars = refreshed.execution.widget_spec["items"]
            assert isinstance(bars, list) and bars[0]["value"] == pytest.approx(
                12 / 242
            )
    current = await dashboards.get_dashboard(workspace, report_id)
    assert current and current.layout == report.layout
    renamed = await dashboards.update_dashboard(workspace, report_id, title="Edited")
    retry = await save()
    assert not retry["created"] and retry["title"] == "Edited"
    assert await dashboards.get_dashboard(workspace, report_id) == renamed
    # Named grants and links left by older versions can coexist with
    # private visibility. A retry must not reuse a previously shared draft.
    await dashboard_sharing.set_viewer_grant(
        workspace, report_id, member[1], granted_by=admin[1]
    )
    with pytest.raises(analysis.AnalysisError, match="new title"):
        await save()
    await dashboard_sharing.revoke_viewer_grant(workspace, report_id, member[1])
    link = await dashboard_sharing.create_share_link(
        workspace, report_id, created_by=admin[1]
    )
    with pytest.raises(analysis.AnalysisError, match="new title"):
        await save()
    await dashboard_sharing.revoke_share_link(workspace, report_id, link.id)
    assert (await save())["id"] == first["id"]
    assert await _count(workspace, dashboards_table) == 2
    archived = await dashboards.set_dashboard_archived(
        workspace, report_id, archived=True
    )
    with pytest.raises(analysis.AnalysisError, match="new title"):
        await save()
    assert await dashboards.get_dashboard(workspace, report_id) == archived
    member_draft = await analysis.dispatch(
        await _token(*member), TOOL, args, authorize=_allow
    )
    assert member_draft["created"] and member_draft["id"] != first["id"]
    assert await _llm_calls(workspace) == 0


@pytest.mark.parametrize(
    ("count", "heights"), [(2, [8, 8]), (12, [18, 14]), (26, [14, 14])]
)
async def test_draft_uses_result_size_and_retains_full_lists(
    install: tuple[Account, Account], count: int, heights: list[int]
):
    admin, _ = install
    snapshot = await parse_upload(
        "dispatch.csv",
        b"date,station,parcels,late\n"
        + b"".join(
            f"2026-08-01,Site-{index},222,12\n".encode() for index in range(count)
        ),
    )
    saved = await file_sources.create(*admin, "Dispatch", snapshot)
    result = await analysis.dispatch(
        await _token(*admin),
        TOOL,
        {
            "dataset_id": str(saved.dataset_id),
            "title": "Weekend stations",
            "date_range": WEEKEND,
            "views": [VIEWS[1], VIEWS[3]],
        },
        authorize=_allow,
    )
    report = await dashboards.get_dashboard(admin[0], UUID(result["id"]))
    assert report and [tile["h"] for tile in report.layout] == heights
    for tile in report.layout:
        pin = await pins.get_pin(admin[0], UUID(str(tile["i"])))
        assert pin
        data = pin.widget_spec.get("items", pin.widget_spec.get("rows"))
        assert isinstance(data, list) and len(data) == count


@pytest.mark.parametrize("race", ["preview", "save"])
async def test_replaced_file_cannot_mix_revisions_and_fixed_filters_survive_refresh(
    install: tuple[Account, Account],
    pool: CustomerPool,
    monkeypatch: pytest.MonkeyPatch,
    race: str,
):
    admin, _ = install
    workspace, _ = admin
    source = await parse_upload("dispatch.csv", DISPATCH)
    replacement = await parse_upload(
        "dispatch.csv", DISPATCH.replace(b"80,0", b"0,0").replace(b"56,3", b"0,0")
    )
    saved = await file_sources.create(*admin, "Dispatch", source)
    who = await _token(*admin)
    args = {
        "dataset_id": str(saved.dataset_id),
        "title": "Hill",
        "date_range": WEEKEND,
        "filters": [{"column": "station", "values": ["Hill"]}],
        "views": [VIEWS[0], {"title": "Late rate", "measures": [RATE]}],
    }
    execute = pool.execute

    async def change_during_preview(*args, **kwargs):
        result = await execute(*args, **kwargs)
        if result.rows and "parcels" in result.rows[0]:
            await file_sources.replace(
                *admin, saved.dataset_id, source.digest, replacement
            )
        return result

    # For the save race, let a real file replacement take the Dataset lock
    # just before the draft asks for it. Commit only once the draft is waiting.
    draft_pid = asyncio.get_running_loop().create_future()
    locked = asyncio.Event()

    async def authorize(session, principal, dataset_id, *, draft=False):
        if session.in_transaction() and not draft_pid.done():
            draft_pid.set_result(
                await session.scalar(sa.select(sa.func.pg_backend_pid()))
            )
            await locked.wait()
        await _allow(session, principal, dataset_id, draft=draft)

    async def replace_before_save():
        await draft_pid
        await file_sources.replace(*admin, saved.dataset_id, source.digest, replacement)

    async def wait_for_save(session, *args):
        locked.set()
        blocked = sa.text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
        while not await session.scalar(blocked, {"pid": draft_pid.result()}):
            await asyncio.sleep(0.01)
        await check_replacement_views(session, *args)

    with monkeypatch.context() as patch:
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            if race == "save":
                patch.setattr(file_sources, "check_replacement_views", wait_for_save)
                tasks.create_task(replace_before_save())
            else:
                patch.setattr(pool, "execute", change_during_preview)
            with pytest.raises(analysis.AnalysisError, match="Dataset changed"):
                await analysis.dispatch(
                    who, TOOL, args, authorize=authorize if race == "save" else _allow
                )
    assert await _count(workspace, dashboards_table) == 0
    assert await _count(workspace, pins_table) == 0
    result = await analysis.dispatch(who, TOOL, args, authorize=_allow)
    report = await dashboards.get_dashboard(workspace, UUID(result["id"]))
    assert report and report.controls and not report.controls.get("filters")
    parcels, rate = (UUID(str(tile["i"])) for tile in report.layout)
    amount = await pins.get_pin(workspace, parcels)
    fraction = await pins.get_pin(workspace, rate)
    assert amount and amount.widget_spec["value"] == "0"
    assert fraction and fraction.widget_spec["value"] == "Missing"
    await file_sources.replace(*admin, saved.dataset_id, replacement.digest, source)
    refreshed = await refresh_pin(workspace, parcels, pool=pool)
    assert refreshed.execution and refreshed.execution.widget_spec["value"] == "136"


async def test_draft_permission_is_required_before_reads_and_in_the_write_transaction(
    monkeypatch: pytest.MonkeyPatch,
):
    reader = SourcePool()
    monkeypatch.setattr(analysis, "shared_customer_pool", lambda: reader)
    async with world() as w:
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.update(datasets_table)
                .where(
                    datasets_table.c.workspace_id == w.workspace_id,
                    datasets_table.c.id == w.dataset_id,
                )
                .values(
                    table_name=w.source,
                    semantic_layer={"columns": [{"name": "amount"}]},
                )
            )
        old_id, _ = await _published_report(w, [w.total_sql()])
        old = await dashboards.get_dashboard(w.workspace_id, old_id)
        assert old and old.published_version_id
        args = {
            "dataset_id": str(w.dataset_id),
            "title": old.title,
            "views": [
                {"title": "Amount", "measures": [{"op": "sum", "column": "amount"}]}
            ],
        }

        async def no_drafts(session, principal, dataset_id, *, draft=False):
            if draft:
                raise McpAccessDenied()

        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(w.admin, TOOL, args, authorize=no_drafts)
        assert not reader.statements

        async def revoked(session, principal, dataset_id, *, draft=False):
            await _allow(session, principal, dataset_id, draft=draft)
            if draft and await session.scalar(
                sa.select(dashboards_table.c.id).where(
                    dashboards_table.c.workspace_id == principal.workspace_id,
                    dashboards_table.c.id != old_id,
                )
            ):
                raise McpAccessDenied()

        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(w.admin, TOOL, args, authorize=revoked)
        assert await _count(w.workspace_id, dashboards_table) == 1
        assert await _count(w.workspace_id, pins_table) == 1
        result = await analysis.dispatch(w.admin, TOOL, args, authorize=_allow)
        assert result["created"] and result["id"] != str(old_id)
        assert await dashboards.get_dashboard(w.workspace_id, old_id) == old
        assert await _count(w.workspace_id, report_versions_table) == 1
        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(w.admin, TOOL, args, authorize=no_drafts)


async def test_missing_component_stays_missing_in_a_refreshed_draft(
    install: tuple[Account, Account], pool: CustomerPool
) -> None:
    admin, _ = install
    workspace, _ = admin
    snapshot = await parse_upload("dispatch.csv", DISPATCH)
    saved = await file_sources.create(*admin, "Dispatch", snapshot)
    result = await analysis.dispatch(
        await _token(*admin),
        TOOL,
        {
            "dataset_id": str(saved.dataset_id),
            "title": "Weekend",
            "date_range": WEEKEND,
            "views": [{"title": "Totals", "measures": [PARCELS, RATE]}],
        },
        authorize=_allow,
    )
    report = await dashboards.get_dashboard(workspace, UUID(result["id"]))
    assert report
    pin_id = UUID(str(report.layout[0]["i"]))
    replacement = await parse_upload(
        "dispatch.csv", DISPATCH.replace(b"112,7", b"112,")
    )
    await file_sources.replace(*admin, saved.dataset_id, snapshot.digest, replacement)
    refreshed = await refresh_pin(workspace, pin_id, pool=pool)
    assert refreshed.status == "refreshed" and refreshed.execution
    (row,) = refreshed.execution.rows
    assert float(str(row["parcels"])) == 650 and row["late_per_parcels"] is None
    assert set(row) == {"parcels", "late_per_parcels"}
    assert await _llm_calls(workspace) == 0


async def test_starrocks_native_analysis_and_draft_refresh(
    local_starrocks: None, install: tuple[Account, Account], pool: CustomerPool
):
    """Opt in with the same disposable server as the native reader tests."""
    admin, _ = install
    workspace, _ = admin
    who = await _token(*admin)
    target = _target("live_read")
    conn = await connections.create(
        workspace,
        connections.ConnectionDraft(
            "Reports",
            target.host,
            target.port,
            target.database_name,
            target.username,
            target.password,
            engine="starrocks",
            tls=False,
        ),
    )
    ds = await datasets.create(
        workspace,
        datasets.DatasetDraft(conn.id, target.database_name, "live_view", "view"),
    )
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.update(datasets_table)
            .where(
                datasets_table.c.workspace_id == workspace, datasets_table.c.id == ds.id
            )
            .values(
                configurator_state="ready",
                semantic_layer={
                    "columns": [{"name": k} for k in ("day", "site", "amount", "id")]
                },
            )
        )
    args = {"dataset_id": str(ds.id)}
    info = await analysis.dispatch(who, "describe_dataset", args, authorize=_allow)
    assert info["date_range"] == {"start": "2026-11-02", "end": "2026-11-03"}
    selection = {
        **args,
        "date_range": info["date_range"],
        "filters": [{"column": "site", "values": ["first"]}],
    }
    query = {"group_by": ["day"], "measures": [{"op": "sum", "column": "amount"}]}
    data = await analysis.dispatch(
        who, "analyze_dataset", {**selection, **query}, authorize=_allow
    )
    (row,) = data["rows"]
    assert row["day"] == "2026-11-02" and float(row["amount"]) == 12.25
    rates = await analysis.dispatch(
        who,
        "analyze_dataset",
        {
            **selection,
            "measures": [{"op": "ratio", "numerator": "id", "denominator": "amount"}],
            "group_by": ["site", "day"],
        },
        authorize=_allow,
    )
    (comparison,) = rates["rates"]
    day = comparison["splits"][0]
    assert day["split"] == "2026-11-02"
    assert day["highest_rate"] == ["first"]
    assert day["numerator"] == 1 and float(day["denominator"]) == 12.25
    assert day["percent"] == "8.16%"
    # This native BIGINT / DECIMAL result has six decimal places. Rankings
    # and percentages above use the two sums before that rounding.
    assert float(rates["rows"][0]["id_per_amount"]) == round(1 / 12.25, 6)
    result = await analysis.dispatch(
        who,
        TOOL,
        {**selection, "title": "Sales", "views": [{"title": "By day", **query}]},
        authorize=_allow,
    )
    report = await dashboards.get_dashboard(workspace, UUID(result["id"]))
    assert report and report.visibility == "private"
    refreshed = await refresh_pin(
        workspace, UUID(str(report.layout[0]["i"])), pool=pool
    )
    assert refreshed.execution
    series = refreshed.execution.widget_spec["series"]
    assert isinstance(series, dict)
    assert series["points"] == [{"x": "2026-11-02", "y": 12.25}]
    assert await _llm_calls(workspace) == 0


async def test_read_only_rate_from_the_current_published_detail_rows(
    install: tuple[Account, Account],
    pool: CustomerPool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.mcp_server import tools
    from backend.storage import mcp_refresh

    monkeypatch.setattr(mcp_refresh, "shared_customer_pool", lambda: pool)
    admin, other = install
    workspace, actor = admin
    snapshot = await parse_upload("dispatch.csv", DISPATCH)
    saved = await file_sources.create(
        *admin,
        "Dispatch",
        snapshot,
        quick_report=quick_views(snapshot.table, "sum", "station", "parcels"),
    )
    assert saved.report_id
    accepted = await dashboards.update_dashboard(
        workspace, saved.report_id, title="Dispatch", accept_title=True
    )
    assert isinstance(accepted, dashboards.StoredDashboard)
    await report_versions.publish_report(
        workspace,
        saved.report_id,
        expected_dashboard_version=accepted.version,
        published_by=actor,
    )
    reader = await _token(*admin)
    assert reader.access == "read"
    item = {"id": str(saved.report_id)}
    report = await tools.dispatch(reader, "fetch_report", item)
    assert "rates" not in report
    (detail,) = [v for v in report["visuals"] if v.get("detail_coverage")]
    assert detail["detail_coverage"] == "complete"
    assert detail["date_range"] == WEEKEND
    rate = {
        "numerator": "late",
        "denominator": "parcels",
        "group_by": "station",
        "split_by": "date",
    }
    args = {**item, "rate": rate}
    observed = await tools.dispatch(reader, "fetch_report", args)
    (calculation,) = observed["rates"]
    assert calculation["source_rows"] == 6
    assert calculation["visual_id"] == detail["visual_id"]
    assert calculation["date_range"] == WEEKEND
    assert calculation["overall"]["percent"] == "3.85%"
    assert calculation["overall"]["highest_rate"] == ["Cedar"]
    saturday, sunday = calculation["splits"]
    assert saturday["highest_rate"] == ["Cedar"]
    assert sunday["highest_rate"] == ["Hill"]
    assert sunday["highest_numerator"] == ["Cedar"]
    assert sunday["groups"][-1] == {
        "group": "Hill",
        "numerator": 3,
        "denominator": 56,
        "percent": "5.36%",
    }
    with pytest.raises(McpAccessDenied):
        await tools.dispatch(await _token(*other), "fetch_report", args)
    incomplete = await parse_upload(
        "dispatch.csv", DISPATCH + DISPATCH.splitlines(True)[1] * 200
    )
    await file_sources.replace(*admin, saved.dataset_id, snapshot.digest, incomplete)
    preview = await tools.dispatch(reader, "fetch_report", item)
    assert any(v.get("detail_coverage") == "preview" for v in preview["visuals"])
    with pytest.raises(tools.InvalidToolArguments, match="complete"):
        await tools.dispatch(reader, "fetch_report", args)
    assert await _llm_calls(workspace) == 0


async def test_headline_comparison_and_editorial_rows(
    install: tuple[Account, Account], pool: CustomerPool
):
    admin, _ = install
    snapshot = await parse_upload(
        "dispatch.csv", DISPATCH + b"2026-07-31,Cedar,500,10\n"
    )
    saved = await file_sources.create(*admin, "Dispatch", snapshot)
    who = await _token(*admin)
    views = [
        VIEWS[3],
        {**VIEWS[1], "limit": 1},
        {**VIEWS[0], "compare_previous": True},
        VIEWS[1],
        VIEWS[0],
    ]
    args = {
        "dataset_id": str(saved.dataset_id),
        "title": "Operations",
        "date_range": WEEKEND,
        "views": views,
    }

    async def save(**extra):
        result = await analysis.dispatch(who, TOOL, {**args, **extra}, authorize=_allow)
        report = await dashboards.get_dashboard(admin[0], UUID(result["id"]))
        assert report
        return report.layout

    layout = await save()
    assert [(t["x"], t["y"], t["w"], t["h"]) for t in layout] == [
        (0, 0, 6, 7),
        (6, 0, 6, 7),
        (0, 7, 6, 10),
        (6, 7, 6, 10),
        (0, 17, 12, 8),
    ]
    pin = await pins.get_pin(admin[0], UUID(str(layout[0]["i"])))
    assert pin
    comparison = pin.widget_spec["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["baseline_key"] == "previous"
    assert comparison["delta"] == "+30%"

    def row(*pairs):
        return {"tiles": [{"index": i, "span": w} for i, w in pairs]}

    custom = await save(layout=[row((3, 7), (2, 5)), row((0, 12)), row((4, 4), (1, 8))])
    assert [(t["x"], t["y"], t["w"], t["h"]) for t in custom] == [
        (0, 0, 7, 10),
        (7, 0, 5, 10),
        (0, 10, 12, 8),
        (0, 18, 4, 7),
        (4, 18, 8, 7),
    ]
    for first in [
        row((0, 12)),
        row((0, 6), (0, 6)),
        row((0, 4), (1, 8)),
        row((0, 7), (1, 7)),
        row((0, 6), (9, 6)),
    ]:
        with pytest.raises(analysis.AnalysisError):
            await save(layout=[first, row((2, 4), (3, 4), (4, 4))])


async def test_currency_bindings_for_columns_and_approved_metrics():
    from dataclasses import replace

    from backend.mcp_server.analysis_query import available_fields
    from backend.mcp_server.analysis_report import View, _widget
    from backend.query.tests.test_mcp_analysis_query import CATALOG, SOURCE

    source = replace(
        SOURCE,
        semantic_layer={
            "columns": [
                {**c, "currency": "USD"} if c["name"] == "clicks" else c
                for c in CATALOG
            ],
            "metrics": [
                {
                    "name": "revenue",
                    "expression_sql": "SUM(clicks)",
                    "unit": "USD",
                    "format": "integer",
                }
            ],
        },
    )
    fields = available_fields(source, CATALOG)
    metric = {"op": "metric", "name": "revenue"}
    amount = {"op": "sum", "column": "clicks"}

    def widget(groups, measures, rows):
        return _widget(
            View.model_validate(
                {"title": "Revenue", "group_by": groups, "measures": measures}
            ),
            fields,
            rows,
        )

    kpi = widget([], [metric], [{"revenue": 431313.77}])
    assert kpi["format"] == "currency" and kpi["value"] == "$431,313.77"
    trend = widget(
        ["day"],
        [amount],
        [{"day": "2026-08-01", "clicks": 10}, {"day": "2026-08-02", "clicks": 20}],
    )
    assert trend["y_format"] == "currency"
    bars = widget(["squad"], [metric], [{"squad": "A", "revenue": 10}])
    assert bars["value_format"] == "currency"
    table = widget([], [metric, amount], [{"revenue": 10, "clicks": 10}])
    assert [c["format"] for c in table["columns"]] == ["currency", "currency"]
