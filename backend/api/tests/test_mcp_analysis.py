"""MCP analysis against disposable metadata, PostgreSQL and approved file rows."""

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.tests.test_mcp_refresh import (
    SourcePool,
    _llm_calls,
    _token,
    world,
)
from backend.imports.loader import parse_upload
from backend.mcp_server import analysis
from backend.models.schema import datasets_table
from backend.query.pool import CustomerPool
from backend.shared.db import metadata_session
from backend.storage import file_sources
from backend.storage.mcp_access import (
    McpAccessDenied,
    McpPrincipal,
    require_dataset_access,
    revoke_token,
)
from backend.storage.tests.test_file_sources import Account
from backend.storage.tests.test_file_sources import install as install

pytestmark = pytest.mark.asyncio

DISPATCH = b"""date,station,parcels,late
2026-08-01,Cedar,112,7
2026-08-01,River,140,6
2026-08-01,Hill,80,0
2026-08-02,Cedar,110,5
2026-08-02,River,152,4
2026-08-02,Hill,56,3
"""
WEEKEND = {"start": "2026-08-01", "end": "2026-08-02"}
PREVIOUS = {"start": "2026-07-25", "end": "2026-07-26"}
PARCELS = {"op": "sum", "column": "parcels"}
LATE = {"op": "sum", "column": "late"}
RATE = {"op": "ratio", "numerator": "late", "denominator": "parcels"}


@pytest_asyncio.fixture
async def pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[CustomerPool]:
    reader = CustomerPool()
    monkeypatch.setattr(analysis, "shared_customer_pool", lambda: reader)
    try:
        yield reader
    finally:
        await reader.close()


async def _allow(
    session: AsyncSession,
    principal: McpPrincipal,
    dataset_id: UUID,
    *,
    draft: bool = False,
) -> None:
    # The injected authorizer owns the opt-in and role decision. These principals
    # have the requested scope. Still require a real live grant on each check.
    await require_dataset_access(session, principal, dataset_id)


async def test_approved_file_totals_station_rates_and_missing_weekend(
    install: tuple[Account, Account], pool: CustomerPool
):
    admin, other = install
    snapshot = await parse_upload("dispatch.csv", DISPATCH)
    saved = await file_sources.create(*admin, "Dispatch", snapshot)
    who = await _token(*admin)
    dataset = {"dataset_id": str(saved.dataset_id)}
    description = await analysis.dispatch(
        who, "describe_dataset", dataset, authorize=_allow
    )
    assert description == {
        **dataset,
        "date_range": WEEKEND,
        "reporting_date": "date",
        "metrics": [],
        "units": {
            k: {"format": "number"} for k in ("date", "station", "parcels", "late")
        },
        "columns": [
            {"name": "date", "type": "date"},
            {"name": "station", "type": "category"},
            {"name": "parcels", "type": "number"},
            {"name": "late", "type": "number"},
        ],
    }
    with pytest.raises(McpAccessDenied):
        await analysis.dispatch(
            await _token(*other), "describe_dataset", dataset, authorize=_allow
        )

    async def read(**changes):
        args = {
            **dataset,
            "date_range": WEEKEND,
            "measures": [PARCELS, LATE, RATE, {"op": "count"}],
            **changes,
        }
        return await analysis.dispatch(who, "analyze_dataset", args, authorize=_allow)

    (total,) = (await read())["rows"]
    assert (int(total["parcels"]), int(total["late"]), total["row_count"]) == (
        650,
        25,
        6,
    )
    assert float(total["late_per_parcels"]) == pytest.approx(25 / 650)
    by_station = await read(group_by=["station"])
    assert by_station["status"] == "current"
    expected = [
        ("River", 10, 292, "3.4%"),
        ("Cedar", 12, 222, "5.4%"),
        ("Hill", 3, 136, "2.2%"),
    ]
    for row, (name, late, volume, rate) in zip(
        by_station["rows"], expected, strict=True
    ):
        assert row["station"] == name
        assert (int(row["late"]), int(row["parcels"])) == (late, volume)
        assert float(row["late_per_parcels"]) == pytest.approx(late / volume)
        assert row["late_per_parcels (display)"] == rate
    assert by_station["rates"][0]["overall"]["highest_rate"] == ["Cedar"]
    # A requested ratio alone still carries its two sums, without changing
    # the requested row shape or running an independent second aggregation.
    for groups in [["station", "date"], ["date", "station"]]:
        grouped = await read(group_by=groups, measures=[RATE])
        (summary,) = grouped["rates"]
        assert summary["overall"]["percent"] == "3.85%"
        assert summary["overall"]["denominator"] == 650
        sunday = next(r for r in summary["splits"] if r["split"] == "2026-08-02")
        assert sunday["highest_rate"] == ["Hill"]
        assert sunday["highest_numerator"] == ["Cedar"]
        assert sunday["denominator"] == 318
        assert all(
            "late" not in item and "parcels" not in item for item in grouped["rows"]
        )
        assert not any(k.startswith("__") for k in grouped["rows"][0])
    inverse = {"op": "ratio", "numerator": "parcels", "denominator": "late"}
    (direct, inverted) = (await read(group_by=["station"], measures=[RATE, inverse]))[
        "rates"
    ]
    assert direct["overall"]["highest_rate"] == ["Cedar"]
    assert inverted["overall"]["highest_rate"] == ["Hill"]
    assert inverted["overall"]["denominator"] == direct["overall"]["numerator"] == 25
    only_hill = await read(filters=[{"column": "station", "values": ["Hill"]}])
    assert int(only_hill["rows"][0]["parcels"]) == 136
    daily = await read(
        group_by=["date", "station"],
        filters=[{"column": "station", "values": ["Hill", "Cedar"]}],
        measures=[PARCELS],
    )
    assert [
        (row["date"], row["station"], int(row["parcels"])) for row in daily["rows"]
    ] == [
        ("2026-08-01", "Cedar", 112),
        ("2026-08-01", "Hill", 80),
        ("2026-08-02", "Cedar", 110),
        ("2026-08-02", "Hill", 56),
    ]
    for groups in ([], ["station"]):
        missing = await read(group_by=groups, date_range=PREVIOUS)
        assert missing["status"] == "empty" and missing["rows"] == []
        assert not missing.get("rates")
    injected = await read(filters=[{"column": "station", "values": ["x') OR TRUE --"]}])
    assert injected["status"] == "empty"
    assert await _llm_calls(admin[0]) == 0


async def test_postgres_actual_types_zero_denominator_and_bounds(monkeypatch):
    reader = SourcePool()
    monkeypatch.setattr(analysis, "shared_customer_pool", lambda: reader)
    async with world() as w:
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.text(
                    f"ALTER TABLE {w.source} ADD COLUMN squad text, "
                    "ADD COLUMN day date, "
                    "ADD COLUMN clicks integer, ADD COLUMN signups integer"
                )
            )
            await session.execute(
                sa.text(
                    f"UPDATE {w.source} SET squad='Team ' || id, day='2026-08-02', "
                    "clicks=2-id, signups=1"
                )
            )
            await session.execute(
                sa.update(datasets_table)
                .where(
                    datasets_table.c.workspace_id == w.workspace_id,
                    datasets_table.c.id == w.dataset_id,
                )
                .values(
                    table_name=w.source,
                    semantic_layer={
                        "columns": [
                            {"name": name}
                            for name in ("day", "squad", "clicks", "signups")
                        ],
                        "metrics": [
                            {
                                "name": "revenue",
                                "unit": "USD",
                                "format": "integer",
                                "expression_sql": "SUM(clicks) + SUM(signups)",
                                "description": "Sales",
                            }
                        ],
                    },
                )
            )
        args = {
            "dataset_id": str(w.dataset_id),
            "date_range": WEEKEND,
            "measures": [
                {"op": "ratio", "numerator": "signups", "denominator": "clicks"}
            ],
            "group_by": ["squad"],
        }
        description = await analysis.dispatch(
            w.admin,
            "describe_dataset",
            {"dataset_id": args["dataset_id"]},
            authorize=_allow,
        )
        assert description["metrics"] == [
            {
                "name": "revenue",
                "unit": "USD",
                "format": "currency",
                "description": "Sales",
                "aggregation": None,
            }
        ]
        ranked = await analysis.dispatch(
            w.admin,
            "analyze_dataset",
            {**args, "measures": [{"op": "metric", "name": "revenue"}], "limit": 1},
            authorize=_allow,
        )
        assert ranked["units"] == {"revenue": {"format": "currency", "unit": "USD"}}
        assert len(ranked["rows"]) == 1
        assert ranked["rows"][0]["revenue"] == 2
        assert ranked["rows"][0]["revenue (display)"].startswith("$")
        result = await analysis.dispatch(
            w.admin, "analyze_dataset", args, authorize=_allow
        )
        assert result["rows"][1] == {"squad": "Team 2", "signups_per_clicks": None}
        team = result["rates"][0]["overall"]["groups"][1]
        assert team["group"] == "Team 2" and team["reason"] == "zero_denominator"
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.text(f"UPDATE {w.source} SET signups=NULL WHERE id=2")
            )
        incomplete = await analysis.dispatch(
            w.admin, "analyze_dataset", {**args, "group_by": []}, authorize=_allow
        )
        assert incomplete["rates"][0]["overall"]["reason"] == "missing_value"
        assert incomplete["rows"] == [{"signups_per_clicks": None}]
        async with metadata_session() as session, session.begin():
            await session.execute(
                sa.text(
                    f"INSERT INTO {w.source} "
                    "SELECT i, 1, 'Team ' || i, '2026-08-01', 1, 1 "
                    "FROM generate_series(3,201) i"
                )
            )
        with pytest.raises(analysis.AnalysisError, match="200"):
            await analysis.dispatch(w.admin, "analyze_dataset", args, authorize=_allow)
        assert await _llm_calls(w.workspace_id) == 0


async def test_denial_workspace_isolation_revocation_and_safe_errors(monkeypatch):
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
        args = {"dataset_id": str(w.dataset_id), "measures": [{"op": "count"}]}

        async def denied(*args, **kwargs):
            raise McpAccessDenied()

        async def unchecked(*args, **kwargs):
            pass

        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(w.admin, "analyze_dataset", args, authorize=denied)
        # The data layer still scopes the lookup when a callback makes no check.
        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(
                w.other_member, "analyze_dataset", args, authorize=unchecked
            )
        assert not reader.statements
        reader.fail_on = "COUNT"
        with pytest.raises(analysis.AnalysisError) as caught:
            await analysis.dispatch(w.admin, "analyze_dataset", args, authorize=_allow)
        assert not any(
            word in str(caught.value)
            for word in ("password", "host", "SELECT", w.source)
        )
        reader.fail_on = None

        async def revoke_after_aggregate(sql):
            if "COUNT" in sql:
                async with metadata_session() as session, session.begin():
                    assert await revoke_token(
                        session, w.admin_id, w.workspace_id, w.admin.token_id
                    )

        reader.after = revoke_after_aggregate
        with pytest.raises(McpAccessDenied):
            await analysis.dispatch(w.admin, "analyze_dataset", args, authorize=_allow)
