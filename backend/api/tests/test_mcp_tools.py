"""The four read-only MCP tools (M2-1), proved from the caller's side.

Real members, grants, Kept Answers and Reports in the disposable test database; the
customer database is a real table (see `test_mcp_refresh`). No model is faked or
called: the workspace's `llm_calls` count is compared around every scenario.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Awaitable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jsonschema
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.test_mcp_refresh import (
    SourcePool,
    World,
    _group,
    _llm_calls,
    _pin,
    _published_report,
    run_db,
    world,
)
from backend.mcp_server import tools
from backend.permissions.dashboard_access import filter_dashboard_view_access
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage import mcp_access, mcp_discovery
from backend.storage.dashboards import DashboardDraft, create_dashboard, get_dashboard
from backend.storage.kept_answer_groups import archive_kept_answer_group
from backend.storage.mcp_access import McpAccessDenied, McpPrincipal
from backend.storage.pins import archive_pin

BASE = "https://etchbi.example.test"
ACCEPT = {"Accept": "application/json, text/event-stream"}
INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "probe", "version": "1"},
}
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> SourcePool:
    source_pool = SourcePool()
    monkeypatch.setattr(
        "backend.storage.mcp_refresh.shared_customer_pool", lambda: source_pool
    )
    return source_pool


@pytest.fixture(autouse=True)
def public_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ETCHBI_PUBLIC_APP_URL", BASE + "/")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def call(principal: McpPrincipal, name: str, **arguments: Any) -> dict[str, Any]:
    return await tools.dispatch(principal, name, arguments)


async def denied(awaitable: Awaitable[object]) -> str:
    with pytest.raises(McpAccessDenied) as caught:
        await awaitable
    return str(caught.value)


async def sql(statement: str, **params: Any) -> None:
    async with metadata_session() as session:
        await session.execute(text(statement), params)
        await session.commit()


async def second_dataset(w: World, grantee: uuid.UUID | None) -> World:
    """A second Dataset in the workspace, viewable only by `grantee` (and admins)."""
    dataset_id = uuid.uuid4()
    await sql(
        "INSERT INTO datasets (id, workspace_id, connection_id, schema_name,"
        " table_name, kind) VALUES (:id, :ws, :conn, 'public', 'invoices', 'table')",
        id=dataset_id,
        ws=w.workspace_id,
        conn=w.connection_id,
    )
    if grantee is not None:
        await sql(
            "INSERT INTO dataset_members (dataset_id, user_id, workspace_id,"
            " can_view, can_chat) VALUES (:d, :u, :ws, true, false)",
            d=dataset_id,
            u=grantee,
            ws=w.workspace_id,
        )
    return replace(w, dataset_id=dataset_id)


def ids(result: dict[str, Any]) -> set[str]:
    return {item["id"] for item in result["items"]}


def route_pattern(route_id: str) -> re.Pattern[str]:
    source = (REPO / "frontend/src/lib/routePolicy.ts").read_text()
    found = re.search(rf"id: '{route_id}',\s*pattern: '([^']+)'", source)
    assert found, route_id
    return re.compile("^" + re.sub(r":\w+", r"[^/]+", found[1]) + "$")


def assert_route(link: str, route_id: str, **query: str | None) -> dict[str, list[str]]:
    parts = urlsplit(link)
    assert f"{parts.scheme}://{parts.netloc}" == BASE
    assert route_pattern(route_id).match(parts.path), (route_id, parts.path)
    params = parse_qs(parts.query, strict_parsing=True)
    assert {key: value[0] for key, value in params.items()} == {
        key: value for key, value in query.items() if value is not None
    }
    return params


# ------------------------------------------------------------------ catalog


def test_catalog_is_four_read_only_documented_tools() -> None:
    assert [t["name"] for t in tools.TOOLS] == [
        "list_datasets",
        "search_library",
        "fetch_kept_answer",
        "fetch_report",
    ]
    for tool in tools.TOOLS:
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["annotations"]["destructiveHint"] is False
        assert len(tool["description"]) > 200
        schema = tool["inputSchema"]
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False
        # Nothing to author with, run SQL through, or ask a model.
        assert not {"sql", "prompt", "question", "instructions"} & set(
            schema["properties"]
        )
    by_name = {t["name"]: t for t in tools.TOOLS}
    assert by_name["fetch_kept_answer"]["inputSchema"]["required"] == ["kind", "id"]
    assert by_name["fetch_report"]["inputSchema"]["required"] == ["id"]
    for name in ("fetch_kept_answer", "fetch_report"):
        # A cold reader is told what the id comes from.
        assert "search_library" in by_name[name]["description"]
    assert "pin" in by_name["fetch_kept_answer"]["description"]
    assert "group" in by_name["fetch_kept_answer"]["description"]


GOOD = [
    ("list_datasets", {}),
    ("search_library", {}),
    ("search_library", {"query": "x", "kind": "report", "limit": 50, "offset": 0}),
    ("search_library", {"dataset_id": str(uuid.uuid4()), "offset": 10_000}),
    ("fetch_kept_answer", {"kind": "pin", "id": str(uuid.uuid4())}),
    ("fetch_report", {"id": str(uuid.uuid4())}),
    (
        "fetch_report",
        {
            "id": str(uuid.uuid4()),
            "rate": {
                "numerator": "late",
                "denominator": "parcels",
                "group_by": "station",
                "split_by": "date",
            },
        },
    ),
]
BAD = [
    ("list_datasets", {"anything": 1}),
    ("search_library", {"limit": 0}),
    ("search_library", {"limit": 51}),
    ("search_library", {"limit": "5"}),
    ("search_library", {"limit": True}),
    ("search_library", {"offset": -1}),
    ("search_library", {"offset": 10_001}),
    ("search_library", {"query": "x" * 201}),
    ("search_library", {"kind": "answer"}),
    ("search_library", {"dataset_id": "not-a-uuid"}),
    ("search_library", {"dataset_id": uuid.uuid4().hex}),
    ("search_library", {"kind": None}),
    ("search_library", {"sql": "select 1"}),
    ("fetch_kept_answer", {"id": str(uuid.uuid4())}),
    ("fetch_kept_answer", {"kind": "report", "id": str(uuid.uuid4())}),
    ("fetch_kept_answer", {"kind": "pin", "id": "../etc/passwd"}),
    ("fetch_report", {}),
    ("fetch_report", {"id": 7}),
    ("fetch_report", {"id": str(uuid.uuid4()), "rate": None}),
    ("fetch_report", {"id": str(uuid.uuid4()), "rate": {"numerator": "late"}}),
    (
        "fetch_report",
        {
            "id": str(uuid.uuid4()),
            "rate": {"numerator": "a", "denominator": "b", "sql": "arbitrary"},
        },
    ),
    ("fetch_report", {"id": str(uuid.uuid4()), "kind": "report"}),
]


@pytest.mark.parametrize(("name", "arguments"), GOOD)
def test_schema_and_dispatch_accept_the_same_good_arguments(name, arguments) -> None:
    schema = {t["name"]: t["inputSchema"] for t in tools.TOOLS}[name]
    jsonschema.validate(arguments, schema)
    tools._parse(name, arguments)


@pytest.mark.parametrize(("name", "arguments"), BAD)
def test_schema_and_dispatch_reject_the_same_bad_arguments(name, arguments) -> None:
    schema = {t["name"]: t["inputSchema"] for t in tools.TOOLS}[name]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(arguments, schema)
    with pytest.raises(tools.InvalidToolArguments) as caught:
        tools._parse(name, arguments)
    # The message names the rule and field, never the value sent.
    message = str(caught.value)
    assert message.startswith(f"Invalid arguments for {name}: ")
    message = message.removeprefix(f"Invalid arguments for {name}: ")
    for value in arguments.values():
        if isinstance(value, str) and len(value) > 4:
            assert value not in message


def test_argument_errors_explain_the_rule_without_echoing_unknown_keys() -> None:
    cases: list[dict[str, object]] = [
        {"sensitive-key": "sensitive-value"},
        {"id": str(uuid.uuid4()), "rate": {"sensitive-key": 1}},
    ]
    for args in cases:
        with pytest.raises(tools.InvalidToolArguments) as error:
            tools._parse("fetch_report", args)
        assert "sensitive" not in str(error.value)


def test_bad_arguments_fail_before_any_database_access() -> None:
    principal = McpPrincipal(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())

    async def scenario() -> None:
        # The principal does not exist; reaching the database would say "Not found".
        with pytest.raises(tools.InvalidToolArguments):
            await call(principal, "search_library", limit=0)
        with pytest.raises(tools.InvalidToolArguments, match="Unknown tool"):
            await call(principal, "run_sql", query="select 1")

    run_db(scenario())


# ---------------------------------------------------------------- list tool


def test_list_datasets_shows_each_member_only_their_datasets_and_approved_metrics(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            ds2 = await second_dataset(w, w.outsider_id)
            layer = {
                "version": 1,
                "metrics": [
                    {
                        "name": "revenue",
                        "expression_sql": "SUM(amount)",
                        "format": "integer",
                        "description": "Total booked amount",
                        "approved": True,
                    },
                    {
                        "name": "draft_metric",
                        "expression_sql": "SUM(id)",
                        "format": "integer",
                        "approved": False,
                    },
                    {
                        "name": "orders",
                        "expression_sql": "COUNT(*)",
                        "format": "integer",
                    },
                ],
            }
            await sql(
                "UPDATE datasets SET semantic_layer = CAST(:l AS jsonb) WHERE id = :d",
                l=json.dumps(layer),
                d=w.dataset_id,
            )
            before = await _llm_calls(w.workspace_id)

            member = (await call(w.member, "list_datasets"))["datasets"]
            assert [d["dataset_id"] for d in member] == [str(w.dataset_id)]
            assert member[0]["name"] == "public.orders"
            metrics = {m["name"]: m for m in member[0]["metrics"]}
            assert set(metrics) == {"revenue", "orders"}  # the unapproved one is absent
            assert metrics["revenue"]["description"] == "Total booked amount"
            assert metrics["revenue"]["formula"] == "SUM(amount)"
            assert metrics["revenue"]["format"] == "integer"
            assert "draft_metric" not in json.dumps(member)

            other = (await call(w.outsider, "list_datasets"))["datasets"]
            assert [d["dataset_id"] for d in other] == [str(ds2.dataset_id)]
            assert other[0]["metrics"] == []
            everything = (await call(w.admin, "list_datasets"))["datasets"]
            assert {d["dataset_id"] for d in everything} == {
                str(w.dataset_id),
                str(ds2.dataset_id),
            }
            assert (await call(w.other_member, "list_datasets")) == {"datasets": []}

            # Admin-only follows backend/permissions/dataset_access.py.
            await sql(
                "UPDATE datasets SET admin_only = true WHERE id = :d", d=w.dataset_id
            )
            assert [
                d["dataset_id"]
                for d in (await call(w.member, "list_datasets"))["datasets"]
            ] == []
            assert str(w.dataset_id) in {
                d["dataset_id"]
                for d in (await call(w.admin, "list_datasets"))["datasets"]
            }
            assert pool.statements == []
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())


# ------------------------------------------------------------- search tool


async def library(w: World) -> dict[str, Any]:
    """One of everything, in the first Dataset, and a Kept Answer in a second."""
    sql_total = w.total_sql()
    pin = await _pin(w, sql_total, title="Quarterly revenue")
    group_id, children = await _group(w, {"a": sql_total, "b": sql_total})
    report_id, tiles = await _published_report(w, [sql_total, sql_total])
    ds2 = await second_dataset(w, w.outsider_id)
    other_pin = await _pin(ds2, sql_total, title="Invoice backlog")
    return {
        "pin": pin.id,
        "group": group_id,
        "children": children,
        "report": report_id,
        "tiles": tiles,
        "ds2": ds2,
        "other_pin": other_pin.id,
    }


def test_search_returns_references_and_links_scoped_to_each_members_grants(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            before = await _llm_calls(w.workspace_id)

            found = await call(w.member, "search_library")
            assert found["next_offset"] is None
            tiles = {str(t) for t in lib["tiles"]}
            # The product's Kept Answers library lists a Report's placed Pins too.
            assert ids(found) == {
                str(lib["pin"]),
                str(lib["group"]),
                str(lib["report"]),
                *tiles,
            }
            by_id = {item["id"]: item for item in found["items"]}
            pin = by_id[str(lib["pin"])]
            assert pin["kind"] == "pin"
            assert pin["title"] == "Quarterly revenue"
            assert pin["original_question"] == "What is the quarterly revenue?"
            assert pin["dataset_id"] == str(w.dataset_id)
            assert pin["dataset"] == "public.orders"
            assert set(pin) == {
                *("kind", "id", "title", "original_question"),
                *("dataset_id", "dataset", "link"),
            }
            assert_route(pin["link"], "datasetPins", pin=str(lib["pin"]))
            group = by_id[str(lib["group"])]
            assert group["kind"] == "group"
            assert_route(group["link"], "datasetPins", answer=str(lib["group"]))
            report = by_id[str(lib["report"])]
            assert report["kind"] == "report"
            assert report["original_question"] is None
            assert_route(report["link"], "dashboardDetail", view="published")
            # Children of the complete Answer are reached through it, not listed.
            assert not ids(found) & {str(c) for c in lib["children"]}

            second = await call(w.outsider, "search_library")
            assert ids(second) == {str(lib["other_pin"])}
            assert {
                i["id"] for i in (await call(w.admin, "search_library"))["items"]
            } == (ids(found) | ids(second))
            assert (await call(w.other_member, "search_library"))["items"] == []

            # A Dataset the caller cannot view looks like one with no matches.
            hidden = await call(
                w.member, "search_library", dataset_id=str(lib["ds2"].dataset_id)
            )
            nothing = await call(w.member, "search_library", query="zzzzzz")
            assert hidden == nothing == {"items": [], "next_offset": None}
            assert ids(
                await call(
                    w.admin, "search_library", dataset_id=str(lib["ds2"].dataset_id)
                )
            ) == {str(lib["other_pin"])}

            assert pool.statements == []
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())


def test_search_matches_title_and_question_words_and_filters_by_kind() -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            # Title and the original question ("What is the quarterly revenue?").
            assert ids(await call(w.member, "search_library", query="QUARTERLY")) == {
                str(lib["pin"])
            }
            assert ids(await call(w.member, "search_library", query="what is the")) >= {
                str(lib["pin"])
            }
            # Every word must match, in either field; order does not matter.
            assert ids(
                await call(w.member, "search_library", query="revenue quarterly")
            ) == {str(lib["pin"])}
            assert (await call(w.member, "search_library", query="revenue nonsense"))[
                "items"
            ] == []
            # Wildcards are literal text.
            assert (await call(w.member, "search_library", query="%"))["items"] == []
            assert (await call(w.member, "search_library", query="_"))["items"] == []
            # A Report matches on its title only.
            assert ids(
                await call(w.member, "search_library", query="Published title")
            ) == {str(lib["report"])}
            assert ids(await call(w.member, "search_library", kind="report")) == {
                str(lib["report"])
            }
            assert ids(await call(w.member, "search_library", kind="group")) == {
                str(lib["group"])
            }
            assert ids(await call(w.member, "search_library", kind="pin")) == {
                str(lib["pin"]),
                *(str(t) for t in lib["tiles"]),
            }

    run_db(scenario())


def test_search_pages_are_bounded_and_complete() -> None:
    async def scenario() -> None:
        async with world() as w:
            made = [
                (await _pin(w, w.total_sql(), title=f"Metric {n}")).id for n in range(5)
            ]
            seen: list[str] = []
            offset: int | None = 0
            pages = 0
            while offset is not None:
                page = await call(w.member, "search_library", limit=2, offset=offset)
                assert len(page["items"]) <= 2
                seen += [item["id"] for item in page["items"]]
                offset = page["next_offset"]
                pages += 1
                assert pages <= 3
            assert pages == 3
            assert len(seen) == len(set(seen)) == 5
            assert set(seen) == {str(m) for m in made}
            # Past the end is empty, not an error.
            beyond = await call(w.member, "search_library", limit=2, offset=6)
            assert beyond == {"items": [], "next_offset": None}
            exact = await call(w.member, "search_library", limit=5)
            assert exact["next_offset"] is None
            default = await call(w.member, "search_library")
            assert len(default["items"]) == 5

    run_db(scenario())


def test_search_and_fetch_exclude_archived_deleted_and_draft_items() -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            archived_pin = await _pin(w, w.total_sql(), title="Archived pin")
            deleted_pin = await _pin(w, w.total_sql(), title="Deleted pin")
            await archive_pin(w.workspace_id, archived_pin.id)
            await sql(
                "UPDATE pins SET soft_deleted_at = now() WHERE id = :i",
                i=deleted_pin.id,
            )
            archived_group, _ = await _group(w, {"z": w.total_sql()})
            await archive_kept_answer_group(w.workspace_id, archived_group)
            deleted_group, _ = await _group(w, {"y": w.total_sql()})
            await sql(
                "UPDATE kept_answer_groups SET soft_deleted_at = now() WHERE id = :i",
                i=deleted_group,
            )
            archived_report, _ = await _published_report(w, [w.total_sql()])
            await sql(
                "UPDATE dashboards SET archived_at = now() WHERE id = :i",
                i=archived_report,
            )
            deleted_report, _ = await _published_report(w, [w.total_sql()])
            await sql(
                "UPDATE dashboards SET soft_deleted_at = now() WHERE id = :i",
                i=deleted_report,
            )
            draft = await create_dashboard(
                w.workspace_id,
                DashboardDraft(
                    dataset_id=w.dataset_id, title="Draft only", created_by=w.admin_id
                ),
            )

            hidden_ids = {
                str(i)
                for i in (
                    archived_pin.id, deleted_pin.id, archived_group, deleted_group,
                    archived_report, deleted_report, draft.id,
                )
            }  # fmt: skip
            for principal in (w.member, w.admin):
                listed = ids(await call(principal, "search_library", limit=50))
                assert {
                    str(lib["pin"]),
                    str(lib["group"]),
                    str(lib["report"]),
                } <= listed
                assert not listed & hidden_ids
                assert (str(lib["other_pin"]) in listed) == (principal is w.admin)
            blocked = [
                ("fetch_kept_answer", {"kind": "pin", "id": archived_pin.id}),
                ("fetch_kept_answer", {"kind": "pin", "id": deleted_pin.id}),
                ("fetch_kept_answer", {"kind": "group", "id": archived_group}),
                ("fetch_kept_answer", {"kind": "group", "id": deleted_group}),
                ("fetch_report", {"id": archived_report}),
                ("fetch_report", {"id": deleted_report}),
                ("fetch_report", {"id": draft.id}),
            ]
            absent = await denied(call(w.admin, "fetch_report", id=str(uuid.uuid4())))
            for name, args in blocked:
                args = {**args, "id": str(args["id"])}
                # Even for an admin, and the same words as an id that never existed.
                assert await denied(call(w.admin, name, **args)) == absent

    run_db(scenario())


def test_report_audience_in_sql_matches_the_product_rule(pool: SourcePool) -> None:
    """Search must show exactly the published Reports the product's own check allows."""

    async def scenario() -> None:
        async with world() as w:
            reports: dict[tuple[str, bool, bool], uuid.UUID] = {}
            for visibility in ("private", "dataset", "workspace"):
                for by_member in (False, True):
                    for granted in (False, True):
                        report_id, _ = await _published_report(w, [w.total_sql()])
                        await sql(
                            "UPDATE dashboards SET visibility = :v, created_by = :c,"
                            " title = :t WHERE id = :i",
                            v=visibility,
                            c=w.member_id if by_member else w.admin_id,
                            t=f"{visibility} {by_member} {granted}",
                            i=report_id,
                        )
                        if granted:
                            await sql(
                                "INSERT INTO dashboard_members (dashboard_id, user_id,"
                                " workspace_id) VALUES (:d, :u, :ws)",
                                d=report_id,
                                u=w.member_id,
                                ws=w.workspace_id,
                            )
                        reports[(visibility, by_member, granted)] = report_id
            for principal, user_id in (
                (w.member, w.member_id),
                (w.admin, w.admin_id),
                (w.outsider, w.outsider_id),
            ):
                stored = [
                    await get_dashboard(w.workspace_id, r) for r in reports.values()
                ]
                expected = {
                    str(d.id)
                    for d in await filter_dashboard_view_access(
                        w.workspace_id, user_id, [d for d in stored if d]
                    )
                }
                got = ids(
                    await call(principal, "search_library", kind="report", limit=50)
                )
                if principal is w.outsider:
                    assert got == set()  # no Dataset grant
                else:
                    assert got == expected
                    assert expected  # the scenario is not vacuous
                for report_id in reports.values():
                    if str(report_id) not in got:
                        assert (
                            await denied(
                                call(principal, "fetch_report", id=str(report_id))
                            )
                            == "Resource not found"
                        )

            private_by_admin = reports[("private", False, False)]
            assert str(private_by_admin) not in ids(
                await call(w.member, "search_library", kind="report", limit=50)
            )
            assert await denied(
                call(w.member, "fetch_report", id=str(private_by_admin))
            )

    run_db(scenario())


# -------------------------------------------------------------- fetch tools


def test_fetch_kept_answer_returns_current_values_units_and_per_visual_links(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            layer = {
                "version": 1,
                "columns": [
                    {"name": "total", "unit": "USD", "currency": "USD"},
                    {"name": "amount", "unit": "secret-unit", "approved": False},
                ],
                "metrics": [
                    {
                        "name": "share",
                        "expression_sql": "SUM(amount)",
                        "format": "percent",
                    }
                ],
            }
            await sql(
                "UPDATE datasets SET semantic_layer = CAST(:l AS jsonb) WHERE id = :d",
                l=json.dumps(layer),
                d=w.dataset_id,
            )
            pin = await _pin(w, w.total_sql(), title="Total")
            group_id, children = await _group(
                w,
                {
                    "money": w.total_sql(),
                    "ratio": "SELECT sum(amount) AS total, 50 AS share FROM "
                    + w.source,
                    "hidden": "SELECT 1 AS total, 2 AS amount",
                    "broken": "SELECT nope FROM missing_table",
                },
            )
            before = await _llm_calls(w.workspace_id)
            dataset = str(w.dataset_id)

            single = await call(
                w.member, "fetch_kept_answer", kind="pin", id=str(pin.id)
            )
            assert single["kind"] == "pin" and single["id"] == str(pin.id)
            assert (
                single["dataset_id"] == dataset and single["dataset"] == "public.orders"
            )
            assert single["original_question"] == "What is the total?"
            assert_route(single["link"], "datasetPins", pin=str(pin.id))
            (visual,) = single["visuals"]
            assert visual["status"] == "current"
            assert visual["rows"] == [{"total": 100}]  # this run, not the cached -1
            assert visual["row_count"] == 1 and visual["rows_truncated"] is False
            assert visual["units"] == {"total": {"unit": "USD", "currency": "USD"}}
            assert visual["widget_spec"]["widget"] == "single_number"
            assert_route(visual["link"], "datasetPins", pin=str(pin.id))
            json.dumps(single)  # what the transport will do

            grouped = await call(
                w.member, "fetch_kept_answer", kind="group", id=str(group_id)
            )
            assert_route(grouped["link"], "datasetPins", answer=str(group_id))
            by_visual = {v["visual_id"]: v for v in grouped["visuals"]}
            assert set(by_visual) == {"money", "ratio", "hidden", "broken"}
            for name, visual in by_visual.items():
                # One link per visual, opening that visual of that Answer.
                assert_route(
                    visual["link"], "datasetPins", answer=str(group_id), visual=name
                )
            assert len({v["link"] for v in by_visual.values()}) == 4
            assert by_visual["money"]["status"] == "current"
            assert by_visual["ratio"]["units"] == {
                "total": {"unit": "USD", "currency": "USD"},
                "share": {"format": "percent"},
            }
            # The unit of `amount` is not approved, so it is not offered.
            assert by_visual["hidden"]["units"] == {
                "total": {"unit": "USD", "currency": "USD"}
            }
            broken = by_visual["broken"]
            assert broken["status"] == "failed" and broken["rows"] is None
            assert broken["widget_spec"] is None and "missing_table" not in json.dumps(
                broken
            )
            assert {str(c) for c in children} == {
                v["pin_id"] for v in by_visual.values()
            }
            assert "secret-unit" not in json.dumps([single, grouped])

            # The same Kept Answer follows the source.
            await sql(f"UPDATE {w.source} SET amount = 90 WHERE id = 1")
            again = await call(
                w.member, "fetch_kept_answer", kind="pin", id=str(pin.id)
            )
            assert again["visuals"][0]["rows"] == [{"total": 150}]
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())


def test_fetch_report_returns_published_views_with_links_and_marks_truncation(
    pool: SourcePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        async with world() as w:
            report_id, tiles = await _published_report(
                w, [w.total_sql(), w.total_sql("id = 1")]
            )
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE dashboards SET title = 'Draft title' WHERE id = :id"),
                    {"id": report_id},
                )
                await session.commit()
            before = await _llm_calls(w.workspace_id)

            report = await call(w.member, "fetch_report", id=str(report_id))
            assert report["kind"] == "report" and report["id"] == str(report_id)
            assert report["title"] == "Published title"
            found = await call(
                w.member, "search_library", kind="report", query="Published title"
            )
            assert [(item["id"], item["title"]) for item in found["items"]] == [
                (str(report_id), "Published title")
            ]
            draft = await call(
                w.member, "search_library", kind="report", query="Draft title"
            )
            assert draft["items"] == []
            assert report["dataset"] == "public.orders"
            assert report["refresh_status"] == "refreshed"
            assert_route(report["link"], "dashboardDetail", view="published")
            views = {v["visual_id"]: v for v in report["visuals"]}
            assert set(views) == {str(t) for t in tiles}
            for tile, visual in views.items():
                assert_route(
                    visual["link"], "dashboardDetail", view="published", tile=tile
                )
            assert len({v["link"] for v in views.values()}) == 2
            first, second = (views[str(t)] for t in tiles)
            assert first["status"] == second["status"] == "current"
            assert (
                first["rows"] == [{"total": 100}] and first["rows_truncated"] is False
            )
            assert second["rows"] == [{"total": 40}]
            assert first["title"] == "Tile 0"

            # A result longer than the cap is cut and says so.
            monkeypatch.setattr(tools, "MAX_ROWS", 0)
            cut = await call(w.member, "fetch_report", id=str(report_id))
            visual = cut["visuals"][0]
            assert visual["rows"] == []
            assert visual["row_count"] == 1 and visual["rows_truncated"] is True
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())


def test_outsiders_and_other_workspaces_cannot_fetch_and_no_sql_runs(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            before = await _llm_calls(w.workspace_id)
            absent = await denied(call(w.member, "fetch_report", id=str(uuid.uuid4())))
            attempts = [
                ("fetch_kept_answer", {"kind": "pin", "id": str(lib["other_pin"])}),
                ("fetch_kept_answer", {"kind": "pin", "id": str(lib["children"][0])}),
                (
                    "fetch_kept_answer",
                    {"kind": "group", "id": str(lib["pin"])},
                ),  # kind mismatch
                ("fetch_kept_answer", {"kind": "pin", "id": str(lib["group"])}),
                ("fetch_report", {"id": str(lib["pin"])}),
            ]
            for name, args in attempts:
                assert await denied(call(w.member, name, **args)) == absent
            # A viewer without a grant on the first Dataset, and a member of another
            # workspace, get the same answer for items that do exist.
            for stranger in (w.outsider, w.other_member):
                for name, args in (
                    ("fetch_kept_answer", {"kind": "pin", "id": str(lib["pin"])}),
                    ("fetch_kept_answer", {"kind": "group", "id": str(lib["group"])}),
                    ("fetch_report", {"id": str(lib["report"])}),
                ):
                    assert await denied(call(stranger, name, **args)) == absent
            assert pool.statements == []  # no customer SQL for any denied call
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())


def test_removed_grant_membership_and_revoked_token_lose_every_tool(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            reads = [
                ("list_datasets", {}),
                ("search_library", {}),
                ("fetch_kept_answer", {"kind": "pin", "id": str(lib["pin"])}),
                ("fetch_report", {"id": str(lib["report"])}),
            ]
            assert (await call(w.member, "list_datasets"))["datasets"]
            await sql(
                "DELETE FROM dataset_members WHERE dataset_id = :d AND user_id = :u",
                d=w.dataset_id,
                u=w.member_id,
            )
            assert (await call(w.member, "list_datasets")) == {"datasets": []}
            assert (await call(w.member, "search_library"))["items"] == []
            for name, args in reads[2:]:
                await denied(call(w.member, name, **args))

            # A token whose owner left the workspace, and one revoked.
            await sql(
                "DELETE FROM workspace_members WHERE workspace_id = :ws"
                " AND user_id = :u",
                ws=w.workspace_id,
                u=w.outsider_id,
            )
            for name, args in reads:
                await denied(call(w.outsider, name, **args))
            async with metadata_session() as session:
                assert await mcp_access.revoke_token(
                    session, w.admin_id, w.workspace_id, w.admin.token_id
                )
                await session.commit()
            for name, args in reads:
                await denied(call(w.admin, name, **args))
            assert pool.statements == []

    run_db(scenario())


def test_data_access_queries_enforce_the_grant_themselves() -> None:
    """Calling the storage layer directly, without dispatch, still yields nothing."""

    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            async with metadata_session() as session:
                for principal in (w.outsider, w.other_member):
                    items, next_offset = await mcp_discovery.search(
                        session,
                        principal,
                        query="",
                        dataset_id=w.dataset_id,
                        kinds=mcp_discovery.KINDS,
                        limit=50,
                        offset=0,
                    )
                    assert items == [] and next_offset is None
                    for kind, item in (("pin", lib["pin"]), ("group", lib["group"]),
                                       ("report", lib["report"])):  # fmt: skip
                        with pytest.raises(McpAccessDenied):
                            await mcp_discovery.resolve_item(
                                session, principal, kind, item
                            )
                visible = (
                    await session.scalars(mcp_discovery.viewable_datasets(w.member))
                ).all()
                assert list(visible) == [w.dataset_id]
                # A principal whose token id does not match its owner sees nothing.
                forged = McpPrincipal(w.admin_id, w.workspace_id, w.member.token_id)
                assert (
                    await session.scalars(mcp_discovery.viewable_datasets(forged))
                ).all() == []

    run_db(scenario())


# -------------------------------------------------------- links and routes


def test_link_base_comes_from_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert get_settings().etchbi_public_app_url == BASE  # trailing slash removed
    monkeypatch.setenv("ETCHBI_PUBLIC_APP_URL", "https://example.test/etchbi/")
    get_settings.cache_clear()
    assert get_settings().etchbi_public_app_url == "https://example.test/etchbi"
    for bad in (
        "localhost:5173",
        "ftp://x.test",
        "https://u:p@x.test",
        "https://x.test/?a=1",
        "",
    ):
        monkeypatch.setenv("ETCHBI_PUBLIC_APP_URL", bad)
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="ETCHBI_PUBLIC_APP_URL"):
            get_settings()


def test_links_use_the_routes_and_query_parameters_the_frontend_reads() -> None:
    page = (REPO / "frontend/src/features/pins/PinsPage.tsx").read_text()
    for param in ("pin", "answer", "visual"):
        assert f"searchParams.get('{param}')" in page
    dashboard = (
        REPO / "frontend/src/features/dashboards/DashboardPage.tsx"
    ).read_text()
    reader = (REPO / "frontend/src/features/dashboards/lib/readerView.ts").read_text()
    assert "READER_VIEW_PARAM = 'view'" in reader
    assert "linkedTileId" in dashboard


# ----------------------------------------------------- the real /mcp endpoint


def rpc(client: TestClient, token: str | None, method: str, params: Any = None):
    headers = dict(ACCEPT)
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def tool(client: TestClient, token: str, name: str, arguments: dict[str, Any]):
    response = rpc(client, token, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def speak_mcp(token: str, w: World, lib: dict[str, Any]) -> None:
    """A client's whole session, against the app as a server would run it."""
    get_engine.cache_clear()  # the app's own event loop owns its own engine
    try:
        with TestClient(create_app()) as client:
            assert rpc(client, None, "initialize", INIT).status_code == 401
            assert rpc(client, "not-a-token", "tools/list").status_code == 401
            init = rpc(client, token, "initialize", INIT).json()["result"]
            assert init["serverInfo"]["name"] == "EtchBI"
            listed = rpc(client, token, "tools/list").json()["result"]["tools"]
            assert [t["name"] for t in listed] == [t["name"] for t in tools.TOOLS]
            assert all(t["annotations"]["readOnlyHint"] for t in listed)

            datasets = tool(client, token, "list_datasets", {})
            assert [
                d["dataset_id"] for d in datasets["structuredContent"]["datasets"]
            ] == [str(w.dataset_id)]

            found = tool(client, token, "search_library", {"query": "revenue"})
            assert not found.get("isError")
            (item,) = found["structuredContent"]["items"]
            assert item["id"] == str(lib["pin"])
            assert item["link"].startswith(f"{BASE}/datasets/{w.dataset_id}/")

            fetched = tool(
                client,
                token,
                "fetch_kept_answer",
                {"kind": item["kind"], "id": item["id"]},
            )
            assert not fetched.get("isError")
            visual = fetched["structuredContent"]["visuals"][0]
            assert visual["status"] == "current"
            assert visual["rows"] == [{"total": 100}]
            assert {"status", "widget_spec", "link"} <= set(visual)
            text_form = json.loads(fetched["content"][0]["text"])
            assert text_form == fetched["structuredContent"]

            report = tool(client, token, "fetch_report", {"id": str(lib["report"])})
            statuses = [v["status"] for v in report["structuredContent"]["visuals"]]
            assert statuses == ["current", "current"]

            # Not found: the same for another Dataset's item and one that never was.
            other = tool(
                client,
                token,
                "fetch_kept_answer",
                {"kind": "pin", "id": str(lib["other_pin"])},
            )
            never = tool(
                client,
                token,
                "fetch_kept_answer",
                {"kind": "pin", "id": str(uuid.uuid4())},
            )
            assert other["isError"] and other["content"] == never["content"]
            assert other["content"][0]["text"] == "Not found"

            # Invalid arguments come back as a readable tool error, not a failure.
            too_many = tool(client, token, "search_library", {"limit": 500})
            assert too_many["isError"]
            message = too_many["content"][0]["text"]
            assert "limit" in message and "1 to 50" in message and "500" not in message
            malformed = tool(client, token, "fetch_report", {"id": "nope"})
            assert malformed["isError"]
            message = malformed["content"][0]["text"]
            assert "search_library" in message and "nope" not in message
    finally:
        get_engine.cache_clear()


def refused_mcp(token: str) -> None:
    get_engine.cache_clear()
    try:
        with TestClient(create_app()) as client:
            assert rpc(client, token, "tools/list").status_code == 401
    finally:
        get_engine.cache_clear()


def test_end_to_end_through_the_mcp_endpoint_with_a_real_token(
    pool: SourcePool,
) -> None:
    async def scenario() -> None:
        async with world() as w:
            lib = await library(w)
            async with metadata_session() as session:
                _, secret = await mcp_access.create_token(
                    session, w.member_id, w.workspace_id
                )
                await session.commit()
            before = await _llm_calls(w.workspace_id)

            await asyncio.to_thread(speak_mcp, secret, w, lib)
            assert await _llm_calls(w.workspace_id) == before

            # Revoke the credential: the same bearer is refused at the door.
            await sql("DELETE FROM mcp_tokens WHERE user_id = :u", u=w.member_id)
            await asyncio.to_thread(refused_mcp, secret)
            assert await _llm_calls(w.workspace_id) == before

    run_db(scenario())
