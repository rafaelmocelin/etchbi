"""Real PostgreSQL grants, transactions and two-workspace import lifecycle."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from backend.api.tests.test_datasets_api import (
    _cleanup_workspace_member,
    _seed_workspace_member,
)
from backend.imports.loader import Snapshot, parse_upload
from backend.imports.tables import Table
from backend.models.schema import (
    audit_log_entries_table,
    dashboards_table,
    datasets_table,
    file_sources_table,
    jobs_table,
    llm_calls_table,
    pins_table,
    workspaces_table,
)
from backend.query.pool import CustomerPool
from backend.shared.db import metadata_session
from backend.shared.errors import (
    CustomerDBQueryError,
    FileDatasetNotFound,
    PermissionDenied,
    SnapshotConflict,
)
from backend.storage import connections, datasets, file_sources

type Account = tuple[uuid.UUID, uuid.UUID]


@pytest_asyncio.fixture
async def install() -> AsyncIterator[tuple[Account, Account]]:
    accounts = [(uuid.uuid4(), uuid.uuid4()) for _ in range(2)]
    for workspace, actor in accounts:
        await _seed_workspace_member(workspace, actor, role="admin")
    try:
        yield accounts[0], accounts[1]
    finally:
        for workspace, actor in accounts:
            async with metadata_session() as session, session.begin():
                await session.execute(
                    sa.delete(jobs_table).where(
                        jobs_table.c.payload["workspace_id"].astext == str(workspace)
                    )
                )
                for table in (pins_table, dashboards_table):
                    await session.execute(
                        sa.delete(table).where(table.c.workspace_id == workspace)
                    )
            for ds in await datasets.list_for_workspace(workspace):
                if ds.file_source:
                    await file_sources.remove(
                        workspace, actor, ds.id, str(ds.file_source["digest"])
                    )
            await _cleanup_workspace_member(workspace, actor)


async def _orders(day: int = 1, value: int = 5) -> Snapshot:
    return await parse_upload(
        "orders.csv", f"Day,Site,Units\n2026-11-{day:02},Cedar,{value}".encode()
    )


async def _import(account: Account, snapshot: Snapshot) -> datasets.StoredDataset:
    result = await file_sources.create(*account, "Sales", snapshot)
    ds = await datasets.get(account[0], result.dataset_id)
    assert ds and ds.file_source and ds.engine == "file"
    assert ds.file_source["digest"] == snapshot.digest
    return ds


@pytest.mark.asyncio
async def test_reader_isolation_and_managed_connection_restrictions(
    install: tuple[Account, Account],
) -> None:
    account, other = install
    workspace, actor = account
    snapshot = await _orders()
    first = await _import(account, snapshot)
    second = await _import(account, snapshot)
    remote = await _import(other, snapshot)
    assert await datasets.get(other[0], first.id) is None
    with pytest.raises(PermissionDenied):
        await file_sources.create(workspace, other[1], "No", snapshot)
    with pytest.raises(FileDatasetNotFound):
        await file_sources.remove(*other, first.id, snapshot.digest)
    with pytest.raises(ValueError, match="Connection not found"):
        await datasets.create(
            workspace,
            datasets.DatasetDraft(
                first.connection_id, first.schema_name, "another", "table"
            ),
        )
    with pytest.raises(PermissionDenied):
        await connections.update_credentials(
            workspace,
            first.connection_id,
            connections.ConnectionCredentialUpdate(host="another"),
        )
    assert not await connections.delete(workspace, first.connection_id)
    pool = CustomerPool()
    target = Table(first.id, first.table_name)
    try:
        result = await pool.execute(
            workspace,
            first.connection_id,
            f"SELECT units FROM {target.relation}",
            purpose="file_check",
        )
        assert result.rows == [{"units": 5}]
        with pytest.raises(CustomerDBQueryError):
            await pool.execute(
                other[0], first.connection_id, "SELECT 1", purpose="file_check"
            )
        secret = await connections.get(workspace, first.connection_id)
        assert secret and secret.engine == "file"
        db = await asyncpg.connect(
            host=secret.host,
            port=secret.port,
            user=secret.username,
            database=secret.database_name,
            password=secret.password,
        )
        try:
            assert await db.fetchval("SHOW transaction_read_only") == "on"
            for relation in (
                "public.connections",
                Table(second.id, second.table_name).relation,
                Table(remote.id, remote.table_name).relation,
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await db.fetch(f"SELECT * FROM {relation}")
            assert not await db.fetchval(
                "SELECT has_table_privilege(current_user, $1, 'INSERT,UPDATE,DELETE')",
                target.relation,
            )
        finally:
            await db.close()

        with pytest.raises(IntegrityError):
            async with metadata_session() as session, session.begin():
                await session.execute(
                    sa.delete(workspaces_table).where(
                        workspaces_table.c.id == workspace
                    )
                )
        await file_sources.remove(workspace, actor, first.id, snapshot.digest)
        with pytest.raises(CustomerDBQueryError):
            await pool.execute(
                workspace, first.connection_id, "SELECT 1", purpose="file_check"
            )
        async with metadata_session() as session:
            assert (
                await session.scalar(
                    sa.text("SELECT to_regrole(:role)"), {"role": target.role}
                )
                is None
            )
            assert (
                await session.scalar(
                    sa.text("SELECT to_regnamespace(:schema)"),
                    {"schema": target.schema},
                )
                is None
            )
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_conflicting_replacements_keep_edits_and_only_one_wins(
    install: tuple[Account, Account],
) -> None:
    account, _ = install
    original = await _orders()
    first = await _import(account, original)
    workspace, actor = account
    layer = {**first.semantic_layer, "glossary": {"units": "Items sold"}}
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.update(datasets_table)
            .where(datasets_table.c.id == first.id)
            .values(semantic_layer=layer)
        )
    incompatible = await parse_upload("names.csv", b"Names\nAda")
    with pytest.raises(SnapshotConflict, match="Column"):
        await file_sources.replace(*account, first.id, original.digest, incompatible)
    options = [await _orders(2, 9), await _orders(3, 10)]
    attempts = await asyncio.gather(
        *(
            file_sources.replace(*account, first.id, original.digest, snapshot)
            for snapshot in options
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(a, SnapshotConflict) for a in attempts) == 1
    winner = options[
        next(
            i for i, a in enumerate(attempts) if isinstance(a, file_sources.SavedImport)
        )
    ]
    current = await datasets.get(workspace, first.id)
    assert current and current.file_source and current.latest_data_date
    assert current.file_source["digest"] == winner.digest
    assert current.semantic_layer["glossary"] == {"units": "Items sold"}
    assert current.latest_data_date.date() == winner.table.rows[0][0]
    assert current.connection_id == first.connection_id
    with pytest.raises(SnapshotConflict):
        await file_sources.remove(workspace, actor, first.id, original.digest)
    async with metadata_session() as session:
        assert (
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(llm_calls_table)
                .where(llm_calls_table.c.workspace_id == workspace)
            )
            == 0
        )
        records = (
            await session.scalars(
                sa.select(audit_log_entries_table.c.payload).where(
                    audit_log_entries_table.c.workspace_id == workspace
                )
            )
        ).all()
        assert len(records) == 2 and "Cedar" not in str(records)


@pytest.mark.asyncio
async def test_rollback_drops_unregistered_readers_and_preserves_original_rows(
    install: tuple[Account, Account],
    monkeypatch,
) -> None:
    account, _ = install
    first = await _orders()
    ds = await _import(account, first)
    assert ds.latest_data_date and ds.latest_data_date.date() == date(2026, 11, 1)
    failed = []

    async def fail_copy(self, db, table):
        failed.append(self)
        raise TimeoutError("simulated COPY interruption")

    monkeypatch.setattr(Table, "load", fail_copy)
    with pytest.raises(TimeoutError):
        await file_sources.create(*account, "Failed", first)
    with pytest.raises(TimeoutError):
        await file_sources.replace(*account, ds.id, first.digest, await _orders(2, 99))
    async with metadata_session() as session:
        assert (
            await session.scalar(
                sa.text("SELECT to_regrole(:role)"), {"role": failed[0].role}
            )
            is None
        )
        assert (
            await session.scalar(sa.text(f"SELECT units FROM {failed[1].relation}"))
            == 5
        )
        assert (
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(file_sources_table)
                .where(file_sources_table.c.workspace_id == account[0])
            )
            == 1
        )


@pytest.mark.asyncio
async def test_column_description_uses_the_authored_heading_in_storage(
    install: tuple[Account, Account],
) -> None:
    import json

    from backend.imports.reports import quick_views
    from backend.storage import dashboards, pins

    account, _ = install
    definitions = {"order": "Order ID", "col_order": "Shipping sequence"}
    data = {
        "version": 1,
        "title": "Orders",
        "as_of": "2026-12-15",
        "columns": ["order"],
        "definitions": definitions,
        "rows": [["001"]],
        "views": [{"title": "Orders", "type": "table"}],
    }
    ds = await _import(
        account, await parse_upload("orders.etchbi.json", json.dumps(data).encode())
    )
    assert ds.semantic_layer["glossary"] == definitions
    assert ds.semantic_layer["columns"] == [
        {"name": "col_order", "type": "text", "description": "Order ID"}
    ]
    snapshot = await parse_upload(
        "Sales.csv", "Revenue $,Revenue %,売上額,成長率\n200,1,1000,5".encode()
    )
    views = quick_views(snapshot.table, "sum", "column_3", "revenue_2")
    assert views[1].title == "Total Revenue % by 売上額"
    result = await file_sources.create(*account, "Sales", snapshot, quick_report=views)
    assert result.report_id
    report = await dashboards.get_dashboard(account[0], result.report_id)
    assert report
    table = await pins.get_pin(account[0], uuid.UUID(str(report.layout[-1]["i"])))
    assert table and table.widget_spec
    columns = table.widget_spec["columns"]
    assert isinstance(columns, list)
    assert [c["label"] for c in columns] == [
        "Revenue $",
        "Revenue %",
        "売上額",
        "成長率",
    ]


@pytest.mark.asyncio
async def test_portable_report_filters_publish_and_refresh_without_model(
    install: tuple[Account, Account],
) -> None:
    import json

    from backend.pin_refresh.engine import execute_pin_recipe
    from backend.query.predicate_injector import Predicate
    from backend.reports.view_run import run_view
    from backend.semantic.tests.test_import_loader import EXAMPLE
    from backend.storage import dashboards, pins, report_versions

    account, _ = install
    workspace, actor = account
    snapshot = await parse_upload(EXAMPLE.name, EXAMPLE.read_bytes())
    saved = await file_sources.create(*account, "Organic search", snapshot)
    assert saved.report_id
    dataset = await datasets.get(workspace, saved.dataset_id)
    assert dataset and dataset.latest_data_date
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report and report.visibility == "private"
    assert report.controls and report.controls["filters"] == [
        {"column": "site", "kind": "multi_select"}
    ]
    assert len(report.layout) == 6
    clicks = await pins.get_pin(workspace, uuid.UUID(str(report.layout[1]["i"])))
    assert clicks and clicks.title == "Search clicks"
    assert (
        clicks.last_result_rows
        and int(str(clicks.last_result_rows[0]["clicks"])) == 20932
    )
    pool = CustomerPool()
    try:
        result = await run_view(
            clicks,
            workspace_id=workspace,
            connection_id=dataset.connection_id,
            dataset_id=dataset.id,
            pool=pool,
            anchor=dataset.latest_data_date.date(),
            purpose="file_check",
            table_name=dataset.table_name,
            filter_predicates=[Predicate("site", "=", value="Cedar")],
        )
        assert result.applied_columns == ("site",)
        assert result.rows == [{"clicks": 8644}]
        edited = await dashboards.update_dashboard(
            workspace,
            report.id,
            title=report.title,
            accept_title=True,
            expected_version=report.version,
        )
        assert isinstance(edited, dashboards.StoredDashboard)
        await report_versions.publish_report(
            workspace,
            report.id,
            expected_dashboard_version=edited.version,
            published_by=actor,
        )
        with pytest.raises(SnapshotConflict):
            await file_sources.remove(*account, dataset.id, snapshot.digest)
        new = json.loads(EXAMPLE.read_bytes())
        new["rows"][0][3] += 100
        changed = await parse_upload(EXAMPLE.name, json.dumps(new).encode())
        update = await file_sources.replace(
            *account, dataset.id, snapshot.digest, changed
        )
        assert update.refresh_queued == 6
        refreshed = await execute_pin_recipe(workspace, clicks, pool=pool)
        assert int(str(refreshed.rows[0]["clicks"])) == 21032
        publication = await report_versions.refresh_published_report(
            workspace, report.id, pool=pool, requested_by=actor
        )
        assert publication.status == "refreshed", publication.error
        assert len(publication.executions) == 6
        assert any(
            execution.rows == refreshed.rows
            for execution in publication.executions.values()
        )
        async with metadata_session() as session:
            assert (
                await session.scalar(
                    sa.select(sa.func.count())
                    .select_from(llm_calls_table)
                    .where(llm_calls_table.c.workspace_id == workspace)
                )
                == 0
            )
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_quick_views_and_invalid_grouping_are_atomic(
    install: tuple[Account, Account],
) -> None:
    from backend.imports.files import FileProblem
    from backend.imports.reports import quick_views
    from backend.storage import dashboards

    account, _ = install
    snapshot = await _orders()
    views = quick_views(snapshot.table, "sum", "day", "units")
    assert [view.type for view in views] == ["number", "line", "table"]
    with pytest.raises(FileProblem):
        quick_views(snapshot.table, "sum", "site", "day")
    with pytest.raises(FileProblem):
        quick_views(snapshot.table, "sum", "units", "units")
    many = await parse_upload(
        "many.csv",
        ("Site,Units\n" + "".join(f"S{i},1\n" for i in range(1001))).encode(),
    )
    with pytest.raises(FileProblem, match="1,000"):
        await file_sources.create(
            *account,
            "Too many",
            many,
            quick_report=quick_views(many.table, "sum", "site", "units"),
        )
    assert await datasets.list_for_workspace(account[0]) == []
    saved = await file_sources.create(*account, "Units", snapshot, quick_report=views)
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    assert report and len(report.layout) == 3


@pytest.mark.asyncio
async def test_every_managed_checkout_rechecks_grants(
    install: tuple[Account, Account],
) -> None:
    from backend.shared.errors import ReadOnlyRoleRequired

    account, _ = install
    ds = await _import(account, await _orders())
    target = Table(ds.id, ds.table_name)
    pool = CustomerPool()

    async def read() -> None:
        result = await pool.execute(
            account[0],
            ds.connection_id,
            f"SELECT units FROM {target.relation}",
            purpose="file_check",
        )
        assert result.rows == [{"units": 5}]

    async def grant_change(sql: str) -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(sa.text(sql))

    try:
        await read()
        for grant in (
            "SELECT ON TABLE public.workspaces",
            f"INSERT ON TABLE {target.relation}",
            f"DELETE ON TABLE {target.relation}",
        ):
            await grant_change(f"GRANT {grant} TO {target.role}")
            try:
                with pytest.raises(ReadOnlyRoleRequired, match="grants"):
                    await read()
            finally:
                await grant_change(f"REVOKE {grant} FROM {target.role}")
            await read()
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_shared_precision_fixture_matches_the_offline_report(
    install: tuple[Account, Account],
) -> None:
    from decimal import Decimal

    from backend.semantic.tests.test_import_loader import EXAMPLE
    from backend.storage import dashboards, pins

    account, _ = install
    path = EXAMPLE.with_name("precision.etchbi.json")
    snapshot = await parse_upload(path.name, path.read_bytes())
    saved = await file_sources.create(*account, "Precision", snapshot)
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    assert report and len(report.layout) == 2
    actual = []
    for tile, measure in zip(report.layout, ("units", "amount"), strict=True):
        pin = await pins.get_pin(account[0], uuid.UUID(str(tile["i"])))
        assert pin and pin.last_result_rows
        actual.append(Decimal(str(pin.last_result_rows[0][measure])))
    assert actual == [2, 0]


@pytest.mark.asyncio
async def test_deleted_report_only_prevents_removal_during_restore_period(
    install: tuple[Account, Account],
) -> None:
    from backend.imports.reports import quick_views
    from backend.shared.retention import RESTORE_WINDOW
    from backend.storage import dashboards, pins

    account, _ = install
    workspace, _ = account
    snapshot = await _orders()
    old = datetime.now(UTC) - RESTORE_WINDOW - timedelta(days=1)
    saved = await file_sources.create(
        *account,
        "Units",
        snapshot,
        quick_report=quick_views(snapshot.table, "count", None, None),
    )
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report
    # A member deletes the Report once. Generated views have no independent
    # entry in the library that they could trash separately.
    pin_id = uuid.UUID(str(report.layout[0]["i"]))
    dataset = await datasets.get(workspace, saved.dataset_id)
    assert dataset

    async def refreshable() -> bool:
        return pin_id in await pins.list_refreshable_pin_ids(
            workspace, dataset.connection_id
        )

    assert await refreshable()
    assert await dashboards.set_dashboard_archived(workspace, report.id, archived=True)
    assert not await refreshable()
    assert await dashboards.set_dashboard_archived(workspace, report.id, archived=False)
    # Earlier imports only have the file recipe stamp.
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.update(pins_table)
            .where(pins_table.c.workspace_id == workspace, pins_table.c.id == pin_id)
            .values(origin="manual")
        )
    assert await refreshable()
    assert await dashboards.soft_delete_dashboard(workspace, report.id)
    assert not await refreshable()
    due = await pins.get_pins_due_for_refresh(
        refresh_before=datetime.now(UTC) + timedelta(days=1), limit=None
    )
    assert pin_id not in {pin.id for pin in due}
    changed = await _orders(day=2)
    refreshed = await file_sources.replace(
        *account, saved.dataset_id, snapshot.digest, changed
    )
    assert refreshed.refresh_queued == 0
    snapshot = changed
    with pytest.raises(SnapshotConflict, match="30-day"):
        await file_sources.remove(*account, saved.dataset_id, snapshot.digest)
    assert await dashboards.restore_dashboard(workspace, report.id) == "restored"
    assert await refreshable()
    assert await dashboards.soft_delete_dashboard(workspace, report.id, deleted_at=old)
    assert await dashboards.restore_dashboard(workspace, report.id) == "expired"
    # An independently kept Answer still protects its Dataset.
    view = await pins.get_pin(workspace, pin_id)
    assert view
    kept = await pins.create_pin(
        workspace,
        pins.PinDraft(
            dataset_id=dataset.id,
            conversation_id=None,
            turn_id=None,
            title="My saved Answer",
            original_question=view.original_question,
            sql=view.sql,
            widget_spec=view.widget_spec,
            prose=None,
            widget_catalog_version=view.widget_catalog_version,
            skill_version="analytics-viz/v2",
            created_by=account[1],
        ),
    )
    with pytest.raises(SnapshotConflict, match="30-day"):
        await file_sources.remove(*account, saved.dataset_id, snapshot.digest)
    assert await pins.soft_delete_pin(workspace, kept.id, deleted_at=old)
    await file_sources.remove(*account, saved.dataset_id, snapshot.digest)
    assert await datasets.get(workspace, saved.dataset_id) is None
    assert (
        await dashboards.get_dashboard(workspace, report.id, include_deleted=True)
        is None
    )
    target = Table(saved.dataset_id, "units")
    async with metadata_session() as session:
        assert (
            await session.scalar(
                sa.text("SELECT to_regrole(:name)"), {"name": target.role}
            )
            is None
        )
        assert (
            await session.scalar(
                sa.text("SELECT to_regnamespace(:name)"), {"name": target.schema}
            )
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("stalled", ["success", "failure", "publication"])
async def test_replacement_discards_old_refresh_even_if_recipe_is_unchanged(
    install: tuple[Account, Account],
    stalled: str,
) -> None:
    from typing import Any

    from backend.imports.reports import quick_views
    from backend.pin_refresh.engine import REFRESH_SUPERSEDED_ERROR, refresh_pin
    from backend.query.pool import QueryResult
    from backend.storage import dashboards, pins, report_versions

    account, _ = install
    workspace, actor = account
    first, second = await _orders(), await _orders(value=42)
    saved = await file_sources.create(
        *account,
        "Units",
        first,
        quick_report=quick_views(first.table, "sum", "site", "units"),
    )
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report
    pin_id = uuid.UUID(str(report.layout[0]["i"]))
    before = await pins.get_pin(workspace, pin_id)
    assert before and before.file_revision
    pool = CustomerPool()
    fetched, resume = asyncio.Event(), asyncio.Event()

    class DelayedRead:
        async def execute(self, *args: Any, **kwargs: Any) -> QueryResult:
            result = await pool.execute(*args, **kwargs)
            if not fetched.is_set():
                fetched.set()
                await resume.wait()
                if stalled == "failure":
                    raise CustomerDBQueryError("Earlier read timed out")
            return result

    async def earlier_read() -> tuple[str, str | None]:
        if stalled == "publication":
            publication = await report_versions.refresh_published_report(
                workspace, report.id, pool=DelayedRead(), requested_by=actor
            )
            return publication.status, publication.error
        refresh = await refresh_pin(workspace, pin_id, pool=DelayedRead())
        return refresh.status, refresh.error

    try:
        if stalled == "publication":
            accepted = await dashboards.update_dashboard(
                workspace,
                report.id,
                title=report.title,
                accept_title=True,
                expected_version=report.version,
            )
            assert isinstance(accepted, dashboards.StoredDashboard)
            await report_versions.publish_report(
                workspace,
                report.id,
                expected_dashboard_version=accepted.version,
                published_by=actor,
            )
        async with asyncio.TaskGroup() as group:
            old = group.create_task(earlier_read())
            try:
                await asyncio.wait_for(fetched.wait(), 5)
                await file_sources.replace(
                    *account, saved.dataset_id, first.digest, second
                )
                fresh = await refresh_pin(workspace, pin_id, pool=pool)
                assert fresh.status == "refreshed", fresh.error
            finally:
                resume.set()
        status, error = old.result()
        if stalled == "publication":
            assert status == "superseded", error
        else:
            assert (status, error) == ("failed", REFRESH_SUPERSEDED_ERROR)
        after = await pins.get_pin(workspace, pin_id)
        assert after and after.file_revision != before.file_revision
        assert after.current_version_id == before.current_version_id
        assert (
            after.last_result_rows
            and int(str(after.last_result_rows[0]["units"])) == 42
        )
        assert after.consecutive_failures == 0 and after.last_refresh_error is None
    finally:
        await pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("custom", [False, True])
async def test_generated_period_follows_replacement_until_author_changes_it(
    install: tuple[Account, Account], custom: bool
) -> None:
    from backend.imports.reports import quick_views
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage import dashboards, pins

    account, _ = install
    workspace, _ = account
    jan = await parse_upload("sales.csv", b"Day,Site,Units\n2026-01-04,Cedar,7")
    feb = await parse_upload(
        "sales.csv", b"Day,Site,Units\n2026-02-01,Cedar,22\n2026-02-03,Pine,20"
    )
    saved = await file_sources.create(
        *account,
        "Units",
        jan,
        quick_report=quick_views(jan.table, "sum", "site", "units"),
    )
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report and report.controls
    pin_id = uuid.UUID(str(report.layout[0]["i"]))
    before = await pins.get_pin(workspace, pin_id)
    assert before and before.period_default == report.controls["period"]
    expected = {
        "kind": "fixed",
        "start": "2026-02-01",
        "end": "2026-02-02" if custom else "2026-02-04",
    }
    if custom:
        edited = await dashboards.set_controls(
            workspace,
            report.id,
            {**report.controls, "period": expected},
            expected_version=report.version,
        )
        assert isinstance(edited, dashboards.StoredDashboard)
    await file_sources.replace(*account, saved.dataset_id, jan.digest, feb)
    draft = await dashboards.get_dashboard(workspace, report.id)
    assert draft and draft.controls == {**report.controls, "period": expected}
    assert draft.version == report.version + 1
    pool = CustomerPool()
    try:
        result = await refresh_pin(workspace, pin_id, pool=pool)
        assert result.status == "refreshed", result.error
        after = result.pin
        assert after and after.period_default == expected
        assert after.reading_label == before.reading_label
        assert after.last_result_rows and int(
            str(after.last_result_rows[0]["units"])
        ) == (22 if custom else 42)
        await file_sources.replace(*account, saved.dataset_id, feb.digest, jan)
        third = await dashboards.get_dashboard(workspace, report.id)
        assert third and third.controls == (
            draft.controls if custom else report.controls
        )
    finally:
        await pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("paused", [False, True])
async def test_replaced_rows_cannot_be_published_until_the_new_refresh_succeeds(
    install: tuple[Account, Account], paused: bool
) -> None:
    from backend.api.dashboard_hydration import hydrate_dashboard
    from backend.imports.reports import quick_views
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage import dashboards, pins, report_versions

    account, _ = install
    workspace, actor = account
    jan = await parse_upload("sales.csv", b"Day,Units\n2026-01-04,7")
    feb = await parse_upload("sales.csv", b"Day,Units\n2026-02-01,22")
    saved = await file_sources.create(
        *account,
        "Units",
        jan,
        quick_report=quick_views(jan.table, "sum", None, "units")[:1],
    )
    assert saved.report_id
    initial = await dashboards.get_dashboard(workspace, saved.report_id)
    assert initial
    report = await dashboards.update_dashboard(
        workspace,
        initial.id,
        title="Units",
        accept_title=True,
        expected_version=initial.version,
    )
    assert isinstance(report, dashboards.StoredDashboard)
    pin_id = uuid.UUID(str(report.layout[0]["i"]))
    if paused:
        await pins.update_pin(workspace, pin_id, refresh_paused=True)
    readiness = await report_versions.evaluate_publish_readiness(workspace, report.id)
    assert readiness and readiness.can_publish

    updated = await file_sources.replace(*account, saved.dataset_id, jan.digest, feb)
    assert updated.refresh_queued == int(not paused)
    draft = await dashboards.get_dashboard(workspace, report.id)
    assert draft and draft.controls
    period = draft.controls["period"]
    assert isinstance(period, dict) and period["start"] == "2026-02-01"

    class FailedRead:
        async def execute(self, *_args: object, **_kwargs: object) -> None:
            raise CustomerDBQueryError("Reader offline")

    for fail in (False, True):
        if fail:
            failed = await refresh_pin(workspace, pin_id, pool=FailedRead())
            assert failed.status == "failed"
        readiness = await report_versions.evaluate_publish_readiness(
            workspace, report.id
        )
        assert readiness and not readiness.can_publish
        assert [item.code for item in readiness.blockers] == ["result_not_current"]
        with pytest.raises(report_versions.ReportPublishRefused) as exc:
            await report_versions.publish_report(
                workspace,
                report.id,
                expected_dashboard_version=draft.version,
                published_by=actor,
                acknowledge_source_outage=True,
            )
        assert exc.value.code == "result_not_current"
        (tile,) = await hydrate_dashboard(workspace, saved.dataset_id, draft.layout)
        assert tile.widget_spec is None
        pin = await pins.get_pin(workspace, pin_id)
        assert (
            pin and pin.last_result_rows is None and pin.last_result_version_id is None
        )
        assert pin.refresh_paused == paused
    pool = CustomerPool()
    try:
        result = await refresh_pin(workspace, pin_id, pool=pool)
        assert result.status == "refreshed", result.error
        published = await report_versions.publish_report(
            workspace,
            report.id,
            expected_dashboard_version=draft.version,
            published_by=actor,
        )
        rows = published.results[str(pin_id)].result_rows
        assert rows and int(str(rows[0]["units"])) == 22
    finally:
        await pool.close()


async def _minutes(day: str, site: str) -> Snapshot:
    import json
    from typing import Any

    payload: dict[str, Any] = {
        "version": 1,
        "title": "Minutes by site",
        "as_of": day,
        "source": "Fieldwork summary",
        "summary": "Two entries.",
        "columns": ["day", "site", "order_id", "row_role", "avg_minutes", "units"],
        "rows": [
            [day, site, "001", "detail", 0.35, 10],
            [day, site, "1", "total", 0.35, 20],
        ],
        "views": [
            {"title": "Average minutes", "type": "number", "reading": "0.35 minutes."},
            {"title": "Minutes by site", "type": "bar", "x": "site"},
            {"title": "Minutes over time", "type": "line", "x": "day"},
            {"title": "Detail", "type": "table"},
        ],
    }
    for view in payload["views"][:-1]:
        view.update(y="avg_minutes", aggregate="avg", format="number")
    return await parse_upload("minutes.etchbi.json", json.dumps(payload).encode())


@pytest.mark.asyncio
async def test_approved_file_projections_follow_rows_and_declared_units(
    install: tuple[Account, Account],
) -> None:
    from backend.api.dashboard_hydration import hydrate_dashboard
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage import dashboards

    account, _ = install
    workspace, _ = account
    initial = await _minutes("2026-01-04", "North")
    saved = await file_sources.create(*account, "Minutes", initial)
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report
    pool = CustomerPool()
    try:
        for site, day in [("North", "2026-01-04"), ("South", "2026-02-01")]:
            if site == "South":
                replacement = await _minutes(day, site)
                await file_sources.replace(
                    *account, saved.dataset_id, initial.digest, replacement
                )
                for item in report.layout:
                    result = await refresh_pin(
                        workspace, uuid.UUID(str(item["i"])), pool=pool
                    )
                    assert result.status == "refreshed", result.error
            tiles = await hydrate_dashboard(workspace, saved.dataset_id, report.layout)
            specs = {
                t.widget_spec["widget"]: t.widget_spec for t in tiles if t.widget_spec
            }
            kpi = specs["single_number"]
            assert (kpi["format"], kpi["value"]) == ("number", "0.35")
            bar = specs["ranked_breakdown"]
            assert bar["value_format"] == "number"
            assert bar["items"] == [{"label": site, "value": 0.35}]
            trend = specs["time_trend"]
            assert trend["y_format"] == "number"
            series = trend["series"]
            assert isinstance(series, dict)
            assert series["points"] == [{"x": day, "y": 0.35}]
            table = specs["tabular"]
            rows = table["rows"]
            assert isinstance(rows, list)
            assert [
                (row["order_id"], row["row_role"], row["units"]) for row in rows
            ] == [
                ("001", "detail", 10),
                ("1", "total", 20),
            ]
    finally:
        await pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [("Revenue $", "Revenue %"), ("売上額", "成長率")])
async def test_replacement_cannot_swap_metrics_with_the_same_sql_names(
    install: tuple[Account, Account], headers: tuple[str, str]
) -> None:
    account, _ = install
    first, second = headers
    original = await parse_upload("metrics.csv", f"{first},{second}\n200,1".encode())
    swapped = await parse_upload("metrics.csv", f"{second},{first}\n1,200".encode())
    assert original.table.columns == swapped.table.columns
    dataset = await _import(account, original)
    with pytest.raises(SnapshotConflict, match="Column"):
        await file_sources.replace(*account, dataset.id, original.digest, swapped)
    current = await datasets.get(account[0], dataset.id)
    assert current and current.file_source == dataset.file_source
    pool = CustomerPool()
    try:
        target = Table(dataset.id, dataset.table_name)
        result = await pool.execute(
            account[0],
            dataset.connection_id,
            f"SELECT * FROM {target.relation}",
            purpose="file_check",
            dataset_id=dataset.id,
        )
        assert list(result.rows[0].values()) == [200, 1]
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_verifying_legacy_headers_preserves_the_existing_dataset_and_report(
    install: tuple[Account, Account],
) -> None:
    from backend.imports.reports import quick_views
    from backend.storage import dashboards, pins

    account, _ = install
    workspace, _ = account
    original = await _orders()
    newer = await _orders(3, 11)
    saved = await file_sources.create(
        *account,
        "Sales",
        original,
        quick_report=quick_views(
            original.table,
            "sum",
            "site",
            "units",
        ),
    )
    assert saved.report_id and original.v1_digest
    ds = await datasets.get(workspace, saved.dataset_id)
    assert ds and ds.file_source
    legacy = {**ds.file_source, "parser_version": 1, "digest": original.v1_digest}
    legacy.pop("header_digest")
    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.update(file_sources_table)
            .where(
                file_sources_table.c.dataset_id == ds.id,
                file_sources_table.c.workspace_id == workspace,
            )
            .values(source=legacy)
        )
    before = await dashboards.get_dashboard(workspace, saved.report_id)
    assert before
    pin_id = uuid.UUID(str(before.layout[0]["i"]))
    pin = await pins.get_pin(workspace, pin_id)
    assert pin and pin.last_result_rows
    with pytest.raises(SnapshotConflict, match="original file"):
        await file_sources.replace(*account, ds.id, original.v1_digest, newer)
    verified = await file_sources.replace(*account, ds.id, original.v1_digest, original)
    assert not verified.refresh_queued
    current = await datasets.get(workspace, ds.id)
    assert current and current.file_source == ds.file_source
    assert current.semantic_layer == ds.semantic_layer
    assert await dashboards.get_dashboard(workspace, before.id) == before
    assert await pins.get_pin(workspace, pin_id) == pin
    with pytest.raises(SnapshotConflict, match="changed"):
        await file_sources.replace(*account, ds.id, original.v1_digest, newer)
    updated = await file_sources.replace(*account, ds.id, original.digest, newer)
    assert updated.refresh_queued == len(before.layout)


@pytest.mark.asyncio
@pytest.mark.parametrize("wide", [True, False], ids=["cells", "bytes"])
async def test_detail_preview_has_the_same_budget_on_create_filter_and_refresh(
    install: tuple[Account, Account], wide: bool
) -> None:
    import json

    from backend.imports.reports import quick_views
    from backend.pin_refresh.engine import refresh_pin
    from backend.query.predicate_injector import Predicate
    from backend.reports.view_run import run_view
    from backend.storage import dashboards, pins, report_versions

    account, _ = install
    workspace, actor = account

    async def snapshot_for(value: int) -> Snapshot:
        if wide:
            header = ["site", *[f"c{i}" for i in range(100)]]
            row = ["East", *([str(value)] * 100)]
        else:
            header = ["site", "c0", "details", "day"]
            row = ["East", str(value), "X" * (10_000 * value), "2026-01-01"]
        content = ",".join(header) + "\n" + (",".join(row) + "\n") * 200
        return await parse_upload("wide.csv", content.encode())

    original = await snapshot_for(1)
    saved = await file_sources.create(
        *account,
        "Wide",
        original,
        quick_report=quick_views(original.table, "sum", None, "c0"),
    )
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    ds = await datasets.get(workspace, saved.dataset_id)
    assert ds and report
    number_id, detail_id = [uuid.UUID(str(item["i"])) for item in report.layout]
    initial = await pins.get_pin(workspace, detail_id)
    assert initial and initial.last_result_rows
    pool = CustomerPool()
    try:
        changed = await snapshot_for(2)
        await file_sources.replace(*account, ds.id, original.digest, changed)
        result = await refresh_pin(workspace, detail_id, pool=pool)
        assert result.status == "refreshed", result.error
        refreshed = await pins.get_pin(workspace, detail_id)
        assert refreshed and refreshed.last_result_rows
        for pin, n in [(initial, 1), (refreshed, 2)]:
            rows = pin.last_result_rows
            assert rows and len(rows) == (198 if wide else (99 if n == 1 else 49))
            assert sum(map(len, rows)) <= 20_000
            assert len(json.dumps(rows, separators=(",", ":")).encode()) <= 1_000_000
            assert all(row["c0"] == n for row in rows)
            assert pin.widget_spec["rows"] == rows
        filtered = await run_view(
            refreshed,
            workspace_id=workspace,
            dataset_id=ds.id,
            connection_id=ds.connection_id,
            anchor=None,
            table_name=ds.table_name,
            pool=pool,
            purpose="file_check",
            filter_predicates=[Predicate("site", "=", value="East")],
        )
        assert len(filtered.rows) == len(refreshed.last_result_rows)
        total = await refresh_pin(workspace, number_id, pool=pool)
        assert total.pin and total.pin.last_result_rows
        assert int(str(total.pin.last_result_rows[0]["c0"])) == 400
        accepted = await dashboards.update_dashboard(
            workspace,
            report.id,
            title=report.title,
            accept_title=True,
            expected_version=report.version,
        )
        assert isinstance(accepted, dashboards.StoredDashboard)
        published = await report_versions.publish_report(
            workspace,
            report.id,
            expected_dashboard_version=accepted.version,
            published_by=actor,
        )
        assert (
            published.results[str(detail_id)].result_rows == refreshed.last_result_rows
        )
        updated = await report_versions.refresh_published_report(
            workspace, report.id, pool=pool, requested_by=actor
        )
        assert updated.status == "refreshed", updated.error
    finally:
        await pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("initially_empty", [True, False])
async def test_snapshot_missing_measures_can_empty_and_recover_without_type_drift(
    install: tuple[Account, Account],
    initially_empty: bool,
) -> None:
    import json

    from backend.api.dashboard_hydration import hydrate_dashboard
    from backend.pin_refresh.engine import refresh_pin
    from backend.semantic.tests.test_import_loader import EXAMPLE
    from backend.storage import dashboards

    account, _ = install
    workspace = account[0]
    fixture = EXAMPLE.with_name("gaps.etchbi.json")
    values = await parse_upload(fixture.name, fixture.read_bytes())
    raw = json.loads(fixture.read_bytes())
    raw["rows"] = [[day, site, None] for day, site, _ in raw["rows"]]
    empty = await parse_upload(fixture.name, json.dumps(raw).encode())
    first, second = (empty, values) if initially_empty else (values, empty)
    saved = await file_sources.create(*account, "Log", first)
    assert saved.report_id
    dashboard = await dashboards.get_dashboard(workspace, saved.report_id)
    assert dashboard
    pool = CustomerPool()
    try:
        previous = first
        for snapshot in [first, second, first]:
            if snapshot is not previous:
                await file_sources.replace(
                    *account, saved.dataset_id, previous.digest, snapshot
                )
                for tile in dashboard.layout:
                    result = await refresh_pin(
                        workspace, uuid.UUID(str(tile["i"])), pool=pool
                    )
                    assert result.status == "refreshed", result.error
            dataset = await datasets.get(workspace, saved.dataset_id)
            assert dataset and dataset.file_source
            declared = first.table.columns[2].data_type
            for source in (dataset.file_source, dataset.profiling):
                columns = source["columns"]
                assert isinstance(columns, list)
                assert columns[2]["data_type"] == declared
            tiles = await hydrate_dashboard(
                workspace, saved.dataset_id, dashboard.layout
            )
            number, bar, line = [t.widget_spec for t in tiles]
            assert number and bar and line
            assert number["value"] == ("Missing" if snapshot is empty else "4")
            expected = [None, None, None] if snapshot is empty else [0, None, 4]
            items = bar["items"]
            assert isinstance(items, list)
            assert {item["label"]: item["value"] for item in items} == dict(
                zip(["South", "North", "Missing"], expected, strict=True)
            )
            series = line["series"]
            assert isinstance(series, dict)
            assert [p["y"] for p in series["points"]] == expected
            previous = snapshot
    finally:
        await pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["detail", "group_count", "group_bytes"])
async def test_replacement_that_cannot_refresh_a_file_view_keeps_the_old_snapshot(
    install: tuple[Account, Account], case: str
) -> None:
    from backend.imports.files import FileProblem
    from backend.imports.reports import quick_views
    from backend.pin_refresh.engine import refresh_pin
    from backend.storage import dashboards, pins

    account, _ = install
    extra = 34 if case == "detail" else 0
    header = ",".join(["Site", "Units", *[f"note{i}" for i in range(extra)]])
    row = ",".join(["West", "5", *(["short"] * extra)])
    original = await parse_upload("sales.csv", f"{header}\n{row}".encode())
    saved = await file_sources.create(
        *account,
        "Sales",
        original,
        quick_report=quick_views(original.table, "sum", "site", "units"),
    )
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    assert report
    first = uuid.UUID(str(report.layout[0]["i"]))
    before = await pins.get_pin(account[0], first)
    assert before and before.last_result_rows
    if case == "detail":
        # The first 200 records fit. A filter can still select just the oversized row.
        content = (row + "\n") * 200 + ",".join(
            ["East", "1", *(["X" * 30_000] * extra)]
        )
    elif case == "group_count":
        content = "".join(f"S{i},1\n" for i in range(1000)) + ",1"
    else:
        content = "".join(f"S{i}{'X' * 30_000},1\n" for i in range(34))
    changed = await parse_upload("sales.csv", f"{header}\n{content}".encode())
    match = "1,000" if case == "group_count" else "1 MB"
    with pytest.raises(FileProblem, match=f"previous file is unchanged.*{match}"):
        await file_sources.replace(*account, saved.dataset_id, original.digest, changed)
    current = await datasets.get(account[0], saved.dataset_id)
    assert (
        current
        and current.file_source
        and current.file_source["digest"] == original.digest
    )
    number = await pins.get_pin(account[0], first)
    assert number and number.last_result_rows == before.last_result_rows
    assert number.last_refreshed_at == before.last_refreshed_at
    # Confirm that the physical table rolled back with the cache.

    pool = CustomerPool()
    try:
        reread = await refresh_pin(account[0], first, pool=pool)
        assert reread.pin and reread.pin.last_result_rows == before.last_result_rows
    finally:
        await pool.close()

    with pytest.raises(FileProblem, match=match):
        await file_sources.create(
            *account,
            "Oversized",
            changed,
            quick_report=quick_views(changed.table, "sum", "site", "units"),
        )
    if case == "group_count":
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.update(pins_table)
                .where(
                    pins_table.c.workspace_id == account[0],
                    pins_table.c.id == uuid.UUID(str(report.layout[1]["i"])),
                )
                .values(refresh_paused=True)
            )
        await file_sources.replace(*account, saved.dataset_id, original.digest, changed)

    # The same source remains a valid Dataset without a generated Report.
    plain = await _import(account, original)
    await file_sources.replace(*account, plain.id, original.digest, changed)


@pytest.mark.asyncio
async def test_portable_rates_use_filtered_totals_after_replacement(
    install: tuple[Account, Account],
) -> None:
    from decimal import Decimal

    from backend.pin_refresh.engine import execute_pin_recipe
    from backend.query.predicate_injector import Predicate
    from backend.reports.view_run import run_view
    from backend.semantic.tests.test_import_loader import EXAMPLE
    from backend.storage import dashboards, pins

    account, _ = install
    workspace, _ = account
    path = EXAMPLE.with_name("rates.etchbi.json")
    original = path.read_bytes()
    snapshot = await parse_upload(path.name, original)
    saved = await file_sources.create(*account, "Rates", snapshot)
    assert saved.report_id
    dataset = await datasets.get(workspace, saved.dataset_id)
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert dataset and report
    total, grouped = [
        await pins.get_pin(workspace, uuid.UUID(str(tile["i"])))
        for tile in report.layout
    ]
    assert total and total.last_result_rows
    assert Decimal(str(total.last_result_rows[0]["ratio"])) == Decimal("0.10")
    assert grouped and grouped.last_result_rows
    by_site = {row["site"]: row["ratio"] for row in grouped.last_result_rows}
    assert Decimal(str(by_site["Small"])) == Decimal("0.5")
    assert float(str(by_site["Large"])) == pytest.approx(9 / 98)
    assert by_site["Closed"] is by_site["Unknown"] is None
    pool = CustomerPool()
    try:
        result = await run_view(
            total,
            workspace_id=workspace,
            connection_id=dataset.connection_id,
            dataset_id=dataset.id,
            pool=pool,
            anchor=date(2026, 11, 30),
            purpose="file_check",
            table_name=dataset.table_name,
            filter_predicates=[Predicate("site", "=", value="Small")],
        )
        assert result.applied_columns == ("site",)
        assert Decimal(str(result.rows[0]["ratio"])) == Decimal("0.50")
        update = await parse_upload(path.name, original.replace(b"9, 98", b"19, 98"))
        await file_sources.replace(*account, dataset.id, snapshot.digest, update)
        refreshed = await execute_pin_recipe(workspace, total, pool=pool)
        assert Decimal(str(refreshed.rows[0]["ratio"])) == Decimal("0.20")
    finally:
        await pool.close()
