"""Current values for the MCP tool layer (M2-3).

The customer database is stood in for by a real table in the disposable test
database, queried with the stored SQL as-is, so a changed source row is a real
change a refresh must reflect. No model is faked or called: `llm_calls` for the
workspace is compared before and after every scenario.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import text

from backend.reports.persist import LayoutHint, persist_pin_to_dashboard
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import (
    DashboardDraft,
    create_dashboard,
    get_dashboard,
    update_dashboard,
)
from backend.storage.kept_answer_groups import (
    KeptAnswerGroupItemDraft,
    archive_kept_answer_group,
    create_kept_answer_group,
)
from backend.storage.mcp_access import (
    McpAccessDenied,
    McpPrincipal,
    create_token,
    revoke_token,
)
from backend.storage.mcp_refresh import fetch_answer, fetch_report
from backend.storage.pins import (
    PinDraft,
    archive_pin,
    create_pin,
    get_pin,
    update_pin,
)
from backend.storage.report_versions import (
    _snapshot_json,
    publish_report,
)


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


# ---------------------------------------------------------------- the world


@dataclass
class World:
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    connection_id: uuid.UUID
    admin_id: uuid.UUID
    member_id: uuid.UUID  # viewer with a Dataset grant
    outsider_id: uuid.UUID  # viewer without one
    source: str  # the table the stored SQL reads
    member: McpPrincipal
    outsider: McpPrincipal
    admin: McpPrincipal
    other_workspace_id: uuid.UUID
    other_member: McpPrincipal
    users: list[uuid.UUID] = field(default_factory=list)

    def total_sql(self, where: str = "true") -> str:
        return f"SELECT sum(amount) AS total FROM {self.source} WHERE {where}"


class SourcePool:
    """Customer pool whose statements run against the disposable source table."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.before: Callable[[str], Awaitable[None]] | None = None
        self.after: Callable[[str], Awaitable[None]] | None = None
        self.fail_on: str | None = None

    async def execute(
        self, workspace_id: uuid.UUID, connection_id: uuid.UUID, sql: str, **_: Any
    ) -> Any:
        self.statements.append(sql)
        if self.before is not None:
            await self.before(sql)
        if self.fail_on is not None and self.fail_on in sql:
            raise RuntimeError("driver detail: password=hunter2 host=10.0.0.9")
        async with metadata_session() as session:
            rows = [dict(r) for r in (await session.execute(text(sql))).mappings()]
        if self.after is not None:
            await self.after(sql)

        class Result:
            pass

        result = Result()
        result.rows = rows  # type: ignore[attr-defined]
        return result


async def _llm_calls(workspace_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        return int(
            await session.scalar(
                text("SELECT count(*) FROM llm_calls WHERE workspace_id = :ws"),
                {"ws": workspace_id},
            )
            or 0
        )


async def _token(workspace_id: uuid.UUID, user_id: uuid.UUID) -> McpPrincipal:
    async with metadata_session() as session:
        token_id, _secret = await create_token(session, user_id, workspace_id)
        await session.commit()
    return McpPrincipal(user_id, workspace_id, token_id)


async def _seed_workspace(
    workspace_id: uuid.UUID, members: list[tuple[uuid.UUID, str]], name: str
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {"id": workspace_id, "name": name, "slug": f"m23-{workspace_id.hex[:10]}"},
        )
        for user_id, role in members:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'M2-3', 'x')"
                ),
                {"id": user_id, "email": f"{user_id}@example.com"},
            )
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:ws, :user, :role)"
                ),
                {"ws": workspace_id, "user": user_id, "role": role},
            )
        await session.commit()


@contextlib.asynccontextmanager
async def world() -> AsyncIterator[World]:
    workspace_id, other_id = uuid.uuid4(), uuid.uuid4()
    dataset_id, connection_id = uuid.uuid4(), uuid.uuid4()
    admin_id, member_id, outsider_id, other_user = (uuid.uuid4() for _ in range(4))
    source = f"m23_source_{workspace_id.hex[:10]}"
    await _seed_workspace(
        workspace_id,
        [(admin_id, "admin"), (member_id, "viewer"), (outsider_id, "viewer")],
        "M2-3 refresh",
    )
    await _seed_workspace(other_id, [(other_user, "admin")], "M2-3 other")
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO connections (id, workspace_id, name, host, port,"
                " database_name, username, password_ciphertext, password_nonce,"
                " password_key_version) VALUES (:id, :ws, 'Warehouse', 'db', 5432,"
                " 'etchbi', 'reader', :ct, :n, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "n": b"n"},
        )
        await session.execute(
            text(
                "INSERT INTO datasets (id, workspace_id, connection_id, schema_name,"
                " table_name, kind) VALUES (:id, :ws, :conn, 'public', 'orders',"
                " 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.execute(
            text(
                "INSERT INTO dataset_members (dataset_id, user_id, workspace_id,"
                " can_view, can_chat) VALUES (:d, :u, :ws, true, false)"
            ),
            {"d": dataset_id, "u": member_id, "ws": workspace_id},
        )
        await session.execute(
            text(f"CREATE TABLE {source} (id int PRIMARY KEY, amount int NOT NULL)")
        )
        await session.execute(text(f"INSERT INTO {source} VALUES (1, 40), (2, 60)"))
        await session.commit()
    w = World(
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        connection_id=connection_id,
        admin_id=admin_id,
        member_id=member_id,
        outsider_id=outsider_id,
        source=source,
        member=await _token(workspace_id, member_id),
        outsider=await _token(workspace_id, outsider_id),
        admin=await _token(workspace_id, admin_id),
        other_workspace_id=other_id,
        other_member=await _token(other_id, other_user),
        users=[admin_id, member_id, outsider_id, other_user],
    )
    try:
        yield w
    finally:
        async with metadata_session() as session:
            await session.execute(text(f"DROP TABLE IF EXISTS {source}"))
            for ws in (workspace_id, other_id):
                for table in (
                    "jobs",
                    "dashboard_audit",
                    "dashboards",
                    "pins",
                    "datasets",
                    "connections",
                    "workspace_members",
                ):
                    clause = (
                        "payload->>'workspace_id' = :s"
                        if table == "jobs"
                        else "workspace_id = :ws"
                    )
                    with contextlib.suppress(Exception):
                        async with session.begin_nested():
                            await session.execute(
                                text(f"DELETE FROM {table} WHERE {clause}"),
                                {"ws": ws, "s": str(ws)},
                            )
                await session.execute(
                    text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws}
                )
            for user_id in w.users:
                await session.execute(
                    text("DELETE FROM users WHERE id = :id"), {"id": user_id}
                )
            await session.commit()


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> SourcePool:
    source_pool = SourcePool()
    monkeypatch.setattr(
        "backend.storage.mcp_refresh.shared_customer_pool", lambda: source_pool
    )
    return source_pool


def _spec(label: str = "Total") -> dict[str, object]:
    return {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": label,
        "value": "stale-cached-value",
        "value_key": "total",
    }


def _draft(
    w: World,
    sql: str,
    *,
    title: str = "Total",
    origin: str = "manual",
    visual_id: str | None = None,
    statements: list[dict[str, object]] | None = None,
) -> PinDraft:
    return PinDraft(
        dataset_id=w.dataset_id,
        conversation_id=None,
        turn_id=None,
        title=title,
        original_question=f"What is the {title.lower()}?",
        sql=sql,
        widget_spec=_spec(title),
        prose="Frozen prose",
        widget_catalog_version="v1",
        skill_version="answer/v1",
        created_by=w.admin_id,
        origin=origin,
        visual_id=visual_id,
        statements=statements,
    )


async def _pin(w: World, sql: str, **kwargs: Any):
    pin = await create_pin(w.workspace_id, _draft(w, sql, **kwargs))
    # An older cached value that no refresh produced.
    await update_pin(
        w.workspace_id,
        pin.id,
        last_result_rows=[{"total": -1}],
        last_refresh_error=None,
    )
    return pin


async def _group(w: World, sqls: dict[str, str]) -> tuple[uuid.UUID, list[uuid.UUID]]:
    pins = []
    for visual_id, sql in sqls.items():
        pins.append(
            await _pin(
                w,
                sql,
                title=f"Visual {visual_id}",
                origin="kept_answer_group",
                visual_id=visual_id,
            )
        )
    group = await create_kept_answer_group(
        workspace_id=w.workspace_id,
        dataset_id=w.dataset_id,
        conversation_id=None,
        turn_id=None,
        title="Grouped answer",
        original_question="How are we doing?",
        original_markdown="Fine.",
        source_provenance={"visual_ids": list(sqls)},
        created_by=w.admin_id,
        group_id=uuid.uuid4(),
        items=[
            KeptAnswerGroupItemDraft(
                visual_id=visual_id,
                ordinal=index,
                pin_id=pin.id,
                saved_pin_version_id=pin.current_version_id,
            )
            for index, (visual_id, pin) in enumerate(zip(sqls, pins, strict=True))
        ],
    )
    return group.id, [pin.id for pin in pins]


async def _published_report(
    w: World, sqls: list[str]
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    dashboard = await create_dashboard(
        w.workspace_id,
        DashboardDraft(
            dataset_id=w.dataset_id, title="Published title", created_by=w.admin_id
        ),
    )
    accepted = await update_dashboard(
        w.workspace_id,
        dashboard.id,
        title=dashboard.title,
        expected_version=dashboard.version,
        accept_title=True,
    )
    assert accepted is not None and accepted != "version_conflict"
    tiles = []
    for index, sql in enumerate(sqls):
        tiles.append(
            await persist_pin_to_dashboard(
                w.workspace_id,
                dashboard.id,
                _draft(w, sql, title=f"Tile {index}"),
                result_rows=[{"total": -1}],
                layout_hint=LayoutHint(x=0, y=index * 6, w=6, h=6),
            )
        )
    current = await get_dashboard(w.workspace_id, dashboard.id)
    assert current is not None
    await publish_report(
        w.workspace_id,
        dashboard.id,
        expected_dashboard_version=current.version,
        published_by=w.admin_id,
    )
    return dashboard.id, [tile.id for tile in tiles]


async def _set_source(w: World, amount_for_id_1: int) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(f"UPDATE {w.source} SET amount = :a WHERE id = 1"),
            {"a": amount_for_id_1},
        )
        await session.commit()


async def _denied(awaitable: Awaitable[object]) -> str:
    with pytest.raises(McpAccessDenied) as caught:
        await awaitable
    return str(caught.value)


def _by_visual(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {v["visual_id"]: v for v in result["visuals"]}


# ------------------------------------------------------------ single answers


def test_single_answer_returns_this_refresh_and_follows_the_source(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            calls_before = await _llm_calls(w.workspace_id)
            stored = await _pin(w, w.total_sql())

            first = await fetch_answer(w.member, "pin", stored.id)
            assert first["kind"] == "pin" and first["dataset_id"] == str(w.dataset_id)
            assert first["title"] == "Total"
            (visual,) = first["visuals"]
            assert visual["status"] == "current"
            assert visual["rows"] == [{"total": 100}]
            assert visual["pin_id"] == str(stored.id)
            assert visual["visual_id"] == "answer"
            assert visual["refreshed_at"] is not None
            assert "stale-cached-value" not in json.dumps(visual["widget_spec"])
            assert "100" in json.dumps(visual["widget_spec"])

            await _set_source(w, 90)
            second = await fetch_answer(w.member, "pin", stored.id)
            assert second["visuals"][0]["rows"] == [{"total": 150}]
            assert second["visuals"][0]["status"] == "current"

            # The stored recipe is untouched; only the cache moved.
            after = await get_pin(w.workspace_id, stored.id)
            assert after is not None
            assert after.sql == stored.sql
            assert after.current_version_id == stored.current_version_id
            assert after.last_result_rows == [{"total": 150}]
            assert pool.statements == [w.total_sql(), w.total_sql()]
            assert await _llm_calls(w.workspace_id) == calls_before

    run_db(scenario())


def test_failed_refresh_never_offers_the_older_cached_value(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            stored = await _pin(w, w.total_sql())
            pool.fail_on = w.source

            result = await fetch_answer(w.member, "pin", stored.id)
            (visual,) = result["visuals"]
            assert visual["status"] == "failed"
            assert visual["rows"] is None and visual["widget_spec"] is None
            assert visual["refreshed_at"] is None
            # Driver details stay in EtchBI.
            assert "hunter2" not in json.dumps(result)
            # The old last-good cache is still on the Pin for EtchBI's own surfaces.
            after = await get_pin(w.workspace_id, stored.id)
            assert after is not None and after.last_result_rows == [{"total": -1}]
            assert after.consecutive_failures == 1

    run_db(scenario())


def test_empty_result_is_empty_not_the_saved_picture(pool: SourcePool) -> None:
    async def scenario() -> None:
        async with world() as w:
            stored = await _pin(
                w, f"SELECT amount AS total FROM {w.source} WHERE amount < 0"
            )
            result = await fetch_answer(w.member, "pin", stored.id)
            (visual,) = result["visuals"]
            assert visual["status"] == "empty"
            assert visual["rows"] == []
            assert visual["widget_spec"] is None  # the saved picture has old numbers
            assert visual["refreshed_at"] is not None

    run_db(scenario())


# ------------------------------------------------------------ grouped answers


def test_grouped_answer_reports_each_visual_and_survives_a_partial_failure(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            calls_before = await _llm_calls(w.workspace_id)
            group_id, pin_ids = await _group(
                w,
                {
                    "revenue": w.total_sql(),
                    "broken": w.total_sql("amount > 0 AND id <> 99"),
                    "last": w.total_sql("id = 2"),
                },
            )
            pool.fail_on = "id <> 99"

            result = await fetch_answer(w.member, "group", group_id)
            assert result["kind"] == "group"
            assert result["title"] == "Grouped answer"
            assert result["original_question"] == "How are we doing?"
            visuals = _by_visual(result)
            assert list(visuals) == ["revenue", "broken", "last"]  # saved order
            assert visuals["revenue"]["status"] == "current"
            assert visuals["revenue"]["rows"] == [{"total": 100}]
            assert visuals["last"]["status"] == "current"
            assert visuals["last"]["rows"] == [{"total": 60}]
            assert visuals["broken"]["status"] == "failed"
            assert visuals["broken"]["rows"] is None
            assert "hunter2" not in json.dumps(result)
            assert [v["pin_id"] for v in result["visuals"]] == [str(p) for p in pin_ids]
            assert await _llm_calls(w.workspace_id) == calls_before

            # The failing visual recovers on the next fetch; the others stay current.
            pool.fail_on = None
            again = _by_visual(await fetch_answer(w.member, "group", group_id))
            assert {v["status"] for v in again.values()} == {"current"}

    run_db(scenario())


def test_overlapping_fetches_of_one_answer_each_return_their_own_refresh(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            group_id, _ = await _group(
                w, {"a": w.total_sql(), "b": w.total_sql("id = 1")}
            )
            stored = await _pin(w, w.total_sql())
            arrivals = 0
            both_in = asyncio.Event()

            async def meet(_sql: str) -> None:
                nonlocal arrivals
                arrivals += 1
                if arrivals == 2:
                    both_in.set()
                if arrivals <= 2:
                    await asyncio.wait_for(both_in.wait(), 5)

            pool.before = meet
            single = await asyncio.gather(
                fetch_answer(w.member, "pin", stored.id),
                fetch_answer(w.admin, "pin", stored.id),
            )
            assert [r["visuals"][0]["status"] for r in single] == ["current"] * 2
            assert [r["visuals"][0]["rows"] for r in single] == [[{"total": 100}]] * 2

            pool.before = None
            grouped = await asyncio.gather(
                fetch_answer(w.member, "group", group_id),
                fetch_answer(w.admin, "group", group_id),
            )
            for result in grouped:
                visuals = _by_visual(result)
                assert visuals["a"]["rows"] == [{"total": 100}]
                assert visuals["b"]["rows"] == [{"total": 40}]
            after = await get_pin(w.workspace_id, stored.id)
            assert after is not None and after.last_result_rows == [{"total": 100}]
            assert after.consecutive_failures == 0

    run_db(scenario())


# -------------------------------------------------------------------- reports


def test_report_returns_the_published_version_not_unpublished_edits(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            calls_before = await _llm_calls(w.workspace_id)
            report_id, (tile_id,) = await _published_report(w, [w.total_sql()])

            # Unpublished edits: a new draft title, an emptied draft layout, and
            # the live Pin's SQL replaced.
            draft = await get_dashboard(w.workspace_id, report_id)
            assert draft is not None
            edited = await update_dashboard(
                w.workspace_id,
                report_id,
                title="Unpublished draft title",
                layout=[],
                expected_version=draft.version,
            )
            assert edited is not None and edited != "version_conflict"
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET sql = :sql WHERE id = :id"),
                    {"id": tile_id, "sql": f"SELECT 999 AS total FROM {w.source}"},
                )
                await session.commit()

            result = await fetch_report(w.member, report_id)
            assert result["title"] == "Published title"
            assert result["version"] == 1
            assert result["refresh_status"] == "refreshed"
            (visual,) = result["visuals"]
            assert visual["pin_id"] == str(tile_id) == visual["visual_id"]
            assert visual["title"] == "Tile 0"
            assert visual["status"] == "current"
            assert visual["rows"] == [{"total": 100}]
            assert pool.statements == [w.total_sql()]  # the published SQL only

            await _set_source(w, 10)
            assert (await fetch_report(w.member, report_id))["visuals"][0]["rows"] == [
                {"total": 70}
            ]
            assert await _llm_calls(w.workspace_id) == calls_before

    run_db(scenario())


def test_report_partial_failure_marks_each_visual_honestly(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            report_id, tiles = await _published_report(
                w,
                [w.total_sql("id = 1"), w.total_sql("id = 2"), w.total_sql("id = 3")],
            )
            order = sorted(str(t) for t in tiles)
            by_id = dict(zip((str(t) for t in tiles), range(3), strict=True))
            # Break the middle tile in refresh order.
            broken = by_id[order[1]]
            pool.fail_on = f"id = {broken + 1}"

            result = await fetch_report(w.member, report_id)
            assert result["refresh_status"] == "failed"
            visuals = _by_visual(result)
            assert visuals[order[0]]["status"] in {"current", "empty"}
            assert visuals[order[1]]["status"] == "failed"
            assert visuals[order[2]]["status"] == "not_refreshed"
            for tile in order[1:]:
                assert visuals[tile]["rows"] is None
                assert visuals[tile]["widget_spec"] is None
            assert "hunter2" not in json.dumps(result)

            # The swap is atomic, so the cache still holds the older values; none
            # of them may come back as current on a failed refresh.
            pool.fail_on = f"id = {broken + 1}"
            async with metadata_session() as session:
                cached = (
                    (
                        await session.execute(
                            text("SELECT result_rows FROM report_version_results")
                        )
                    )
                    .scalars()
                    .all()
                )
            assert [{"total": -1}] in cached

    run_db(scenario())


def test_overlapping_report_fetches_both_get_current_values(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            report_id, _ = await _published_report(w, [w.total_sql()])
            arrivals = 0
            both_in = asyncio.Event()

            async def meet(_sql: str) -> None:
                nonlocal arrivals
                arrivals += 1
                if arrivals == 2:
                    both_in.set()
                await asyncio.wait_for(both_in.wait(), 5)

            pool.before = meet
            first, second = await asyncio.gather(
                fetch_report(w.member, report_id), fetch_report(w.admin, report_id)
            )
            # Only one refresh may swap the cache; the other was superseded, yet its
            # own execution is still a value from this refresh of the stored SQL.
            assert sorted([first["refresh_status"], second["refresh_status"]]) == [
                "refreshed",
                "superseded",
            ]
            for result in (first, second):
                (visual,) = result["visuals"]
                assert visual["status"] == "current"
                assert visual["rows"] == [{"total": 100}]
            async with metadata_session() as session:
                marker = await session.scalar(
                    text(
                        "SELECT refresh_started_at FROM report_versions"
                        " WHERE dashboard_id = :id"
                    ),
                    {"id": uuid.UUID(first["id"])},
                )
            assert marker is None

    run_db(scenario())


def test_republish_during_refresh_marks_the_visuals_superseded(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            report_id, _ = await _published_report(w, [w.total_sql()])

            async def republish(_sql: str) -> None:
                pool.before = None
                current = await get_dashboard(w.workspace_id, report_id)
                assert current is not None
                await publish_report(
                    w.workspace_id,
                    report_id,
                    expected_dashboard_version=current.version,
                    published_by=w.admin_id,
                )

            pool.before = republish
            result = await fetch_report(w.member, report_id)
            assert result["refresh_status"] == "superseded"
            (visual,) = result["visuals"]
            assert visual["status"] == "superseded"
            assert visual["rows"] is None and visual["widget_spec"] is None

    run_db(scenario())


# ---------------------------------------------------------------- access


def test_frozen_snapshot_values_beat_the_live_pin_even_when_null() -> None:
    live: dict[str, object] = {"kind": "month"}
    assert _snapshot_json({"period_default": None}, "period_default", live) is None
    assert _snapshot_json({"period_default": {"a": 1}}, "period_default", live) == {
        "a": 1
    }
    # Publications that predate the key still read the live value.
    assert _snapshot_json({}, "period_default", live) == live


def test_denial_is_the_same_for_every_unreadable_object(pool: SourcePool) -> None:
    async def scenario() -> None:
        async with world() as w:
            stored = await _pin(w, w.total_sql())
            group_id, (child_id, *_) = await _group(w, {"a": w.total_sql()})
            report_id, (tile_id,) = await _published_report(w, [w.total_sql()])
            draft = await create_dashboard(
                w.workspace_id,
                DashboardDraft(
                    dataset_id=w.dataset_id,
                    title="Never published",
                    created_by=w.admin_id,
                ),
            )
            archived = await _pin(w, w.total_sql(), title="Archived")
            assert await archive_pin(w.workspace_id, archived.id) is not None
            archived_group, _ = await _group(w, {"z": w.total_sql()})
            await archive_kept_answer_group(w.workspace_id, archived_group)
            calls_before = await _llm_calls(w.workspace_id)

            unreadable: list[tuple[str, Awaitable[object]]] = [
                ("missing pin", fetch_answer(w.member, "pin", uuid.uuid4())),
                ("missing group", fetch_answer(w.member, "group", uuid.uuid4())),
                ("missing report", fetch_report(w.member, uuid.uuid4())),
                ("no grant pin", fetch_answer(w.outsider, "pin", stored.id)),
                ("no grant group", fetch_answer(w.outsider, "group", group_id)),
                ("no grant report", fetch_report(w.outsider, report_id)),
                ("other workspace pin", fetch_answer(w.other_member, "pin", stored.id)),
                (
                    "other workspace group",
                    fetch_answer(w.other_member, "group", group_id),
                ),
                ("other workspace report", fetch_report(w.other_member, report_id)),
                ("archived pin", fetch_answer(w.member, "pin", archived.id)),
                ("archived group", fetch_answer(w.member, "group", archived_group)),
                ("draft report", fetch_report(w.admin, draft.id)),
                # A group's child is not a Kept Answer of its own, nor a pin a group.
                ("group child as pin", fetch_answer(w.member, "pin", child_id)),
                ("pin as group", fetch_answer(w.member, "group", stored.id)),
                ("tile as report", fetch_report(w.member, tile_id)),
                ("group as report", fetch_report(w.member, group_id)),
            ]
            messages = {
                label: await _denied(awaitable) for label, awaitable in unreadable
            }
            assert set(messages.values()) == {"Resource not found"}, messages
            assert pool.statements == []  # no SQL before access is established
            assert await _llm_calls(w.workspace_id) == calls_before

            # An unknown kind is not a way to probe either.
            assert await _denied(fetch_answer(w.member, "dataset", stored.id)) == (  # type: ignore[arg-type]
                "Resource not found"
            )

    run_db(scenario())


def test_soft_deleted_items_are_not_found(pool: SourcePool) -> None:
    async def scenario() -> None:
        async with world() as w:
            stored = await _pin(w, w.total_sql())
            report_id, _ = await _published_report(w, [w.total_sql()])
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET soft_deleted_at = now() WHERE id = :id"),
                    {"id": stored.id},
                )
                await session.execute(
                    text(
                        "UPDATE dashboards SET soft_deleted_at = now() WHERE id = :id"
                    ),
                    {"id": report_id},
                )
                await session.commit()
            await _denied(fetch_answer(w.member, "pin", stored.id))
            await _denied(fetch_report(w.member, report_id))
            assert pool.statements == []

    run_db(scenario())


@pytest.mark.parametrize("target", ["pin", "group", "report"])
@pytest.mark.parametrize("revoke", ["grant", "token"])
@pytest.mark.parametrize("when", ["before_first_statement", "after_last_statement"])
def test_access_lost_mid_refresh_is_a_denial_and_leaves_no_failure_behind(
    pool: SourcePool, target: str, revoke: str, when: str
) -> None:
    async def scenario() -> None:
        async with world() as w:
            calls_before = await _llm_calls(w.workspace_id)
            # Two statements, so access can be lost *between* them.
            stored = await _pin(
                w,
                w.total_sql(),
                statements=[
                    {"name": "primary", "sql": w.total_sql()},
                    {"name": "comparison", "sql": w.total_sql("id = 1")},
                ],
            )
            group_id, pin_ids = await _group(
                w, {"a": w.total_sql(), "b": w.total_sql("id = 1")}
            )
            report_id, _ = await _published_report(
                w, [w.total_sql(), w.total_sql("id = 1")]
            )
            call = {
                "pin": lambda: fetch_answer(w.member, "pin", stored.id),
                "group": lambda: fetch_answer(w.member, "group", group_id),
                "report": lambda: fetch_report(w.member, report_id),
            }[target]
            total = 2

            async def lose_access(_sql: str) -> None:
                pool.before = pool.after = None
                async with metadata_session() as session:
                    if revoke == "grant":
                        await session.execute(
                            text("DELETE FROM dataset_members WHERE user_id = :u"),
                            {"u": w.member_id},
                        )
                    else:
                        assert await revoke_token(
                            session, w.member_id, w.workspace_id, w.member.token_id
                        )
                    await session.commit()

            async def after_last(sql: str) -> None:
                if len(pool.statements) == total:
                    await lose_access(sql)

            if when == "before_first_statement":
                pool.before = lose_access
            else:
                pool.after = after_last

            assert await _denied(call()) == "Resource not found"
            if when == "before_first_statement":
                # The statement that tripped the check never reached the customer
                # database, and nothing ran after it.
                assert len(pool.statements) == 1

            # Losing access is not the Answer's or the Report's failure.
            for pin_id in [stored.id, *pin_ids]:
                pin = await get_pin(w.workspace_id, pin_id)
                assert pin is not None
                assert pin.consecutive_failures == 0
                assert pin.last_refresh_error is None
            async with metadata_session() as session:
                version = (
                    await session.execute(
                        text(
                            "SELECT refresh_started_at, last_refresh_error"
                            " FROM report_versions WHERE dashboard_id = :id"
                        ),
                        {"id": report_id},
                    )
                ).one()
                failures = await session.scalar(
                    text(
                        "SELECT count(*) FROM dashboard_audit WHERE dashboard_id = :id"
                        " AND payload->>'status' = 'failed'"
                    ),
                    {"id": report_id},
                )
            assert version.refresh_started_at is None
            assert version.last_refresh_error is None
            assert failures == 0
            assert await _llm_calls(w.workspace_id) == calls_before

    run_db(scenario())
