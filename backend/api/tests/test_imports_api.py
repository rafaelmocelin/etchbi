"""Admin-only file review, consent, lifecycle and failure surfaces."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import asyncpg  # type: ignore[import-untyped]
import httpx
import pytest

from backend.api.app import create_app
from backend.api.tests.test_datasets_api import (
    _auth_headers,
    _cleanup_workspace_member,
    _seed_workspace_member,
)
from backend.imports.files import MAX_BYTES
from backend.semantic.tests.test_import_files import _pdf, _ruled_table, _workbook
from backend.semantic.tests.test_import_loader import EXAMPLE
from backend.storage import datasets, file_sources
from backend.storage.tests.test_file_sources import Account
from backend.storage.tests.test_file_sources import install as install

pytestmark = pytest.mark.asyncio
_ORDERS = b"ID,Item,Units,At\n0001,Apples,8,2026-10-10\n0002,Pears,3,2026-10-12"


def _client(account: Account) -> httpx.AsyncClient:
    workspace, actor = account
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url=f"http://test/api/workspaces/{workspace}/",
        headers={**_auth_headers(actor, workspace), "X-EtchBI-Import": "1"},
    )


async def test_unauthorized_upload_never_parses(
    install: tuple[Account, Account],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account, _ = install
    member = uuid.uuid4(), uuid.uuid4()
    await _seed_workspace_member(*member, role="member")

    def unexpected(*args: object) -> None:
        pytest.fail("Unauthorized uploads cannot reach the parser")

    monkeypatch.setattr("backend.api.routes.imports.parse_upload", unexpected)
    try:
        async with _client(member) as client:
            files = {"file": ("orders.csv", _ORDERS)}
            for path in (
                "imports/preview",
                "imports",
                f"/api/workspaces/{account[0]}/imports",
            ):
                response = await client.post(
                    f"http://test{path}" if path.startswith("/") else path, files=files
                )
                assert response.status_code == 403
            client.headers.clear()
            assert (
                await client.post("imports/preview", files=files)
            ).status_code == 401
        async with _client(account) as client:
            del client.headers["x-etchbi-import"]
            assert (await client.post("imports", files=files)).status_code == 403
    finally:
        await _cleanup_workspace_member(*member)


async def test_preview_review_replace_and_remove(
    install: tuple[Account, Account],
) -> None:
    account, other = install
    async with _client(account) as client:
        files = {"file": ("orders.csv", _ORDERS)}
        preview = await client.post("imports/preview", files=files)
        assert preview.status_code == 200, preview.text
        assert preview.headers["cache-control"] == "no-store"
        body = preview.json()
        assert body["rows"][0] == ["0001", "Apples", 8, "2026-10-10"]
        assert body["row_count"] == 2
        assert await datasets.list_for_workspace(account[0]) == []
        data = {"name": "Inventory", "digest": body["digest"], "mode": "ready"}
        new_files = {"file": ("orders.csv", _ORDERS.replace(b"Apples", b"Plums"))}
        stale = await client.post("imports", files=new_files, data=data)
        assert stale.status_code == 409
        created = await client.post("imports", files=files, data=data)
        assert created.status_code == 201, created.text
        result = created.json()
        assert result["configurator_state"] == "ready" and result["report_id"] is None
        dataset_id = result["dataset_id"]
        path = f"imports/{dataset_id}"
        metadata = (await client.get(f"datasets/{dataset_id}")).json()
        assert metadata["file_source"]["digest"] == body["digest"]
        assert metadata["engine"] == "file"
        assert metadata["display_name"] == "Inventory"
        listed = (await client.get("datasets")).json()
        assert listed[0]["display_name"] == "Inventory"
        updated = (await client.post("imports/preview", files=new_files)).json()
        replace = {"digest": updated["digest"], "previous_digest": body["digest"]}
        async with _client(other) as different:
            assert (
                await different.put(path, files=new_files, data=replace)
            ).status_code == 404
        response = await client.put(path, files=new_files, data=replace)
        assert (
            response.status_code == 200 and response.json()["dataset_id"] == dataset_id
        )
        assert (
            await client.put(path, files=new_files, data=replace)
        ).status_code == 409
        old = await client.delete(path, headers={"X-EtchBI-Digest": body["digest"]})
        assert old.status_code == 409
        deleted = await client.delete(
            path, headers={"X-EtchBI-Digest": updated["digest"]}
        )
        assert deleted.status_code == 204
        assert await datasets.list_for_workspace(account[0]) == []


async def test_file_schema_keeps_installed_types_and_dataset_access(
    install: tuple[Account, Account],
) -> None:
    import sqlalchemy as sa

    from backend.api.tests.test_datasets_api import _seed_dataset_grant
    from backend.imports.loader import parse_upload
    from backend.models.schema import workspace_members_table
    from backend.shared.db import metadata_session

    owner, other = install
    workspace, viewer = owner[0], other[1]
    original = await parse_upload(
        "orders.csv", b"Order,Cost USD,Day\n001,1.5,2026-08-01"
    )
    saved = await file_sources.create(*owner, "Orders", original)
    path = f"datasets/{saved.dataset_id}/schema"
    expected = [
        {"name": name, "data_type": kind, "is_nullable": True, "column_default": None}
        for name, kind in [
            ("col_order", "text"),
            ("cost_usd", "numeric"),
            ("day", "date"),
        ]
    ]
    async with _client(owner) as admin, _client(other) as elsewhere:
        result = await admin.get(path)
        assert result.status_code == 200, result.text
        assert result.json() == expected
        assert (await elsewhere.get(path)).status_code == 404

    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.insert(workspace_members_table).values(
                workspace_id=workspace, user_id=viewer, role="viewer"
            )
        )
    async with _client((workspace, viewer)) as reader:
        assert (await reader.get(path)).status_code == 403
        await _seed_dataset_grant(
            workspace, saved.dataset_id, viewer, can_view=True, can_chat=False
        )
        # Whole numbers fit the existing numeric column without narrowing it.
        replacement = await parse_upload(
            "orders.csv", b"Order,Cost USD,Day\n002,2,2026-08-02"
        )
        await file_sources.replace(
            *owner, saved.dataset_id, original.digest, replacement
        )
        assert (await reader.get(path)).json() == expected


async def test_selections_and_portable_reports(
    install: tuple[Account, Account],
) -> None:
    account, _ = install
    async with _client(account) as client:
        files = {"file": ("sheets.xlsx", _workbook())}
        workbook = (
            await client.post("imports/preview", files=files, data={"selection": "1"})
        ).json()
        assert workbook["options"] == ["First sheet", "Other sheet"]
        assert workbook["rows"][0][0] == "0007"
        assert workbook["warnings"]
        named = {"selection_label": "Other sheet"}
        assert (
            await client.post("imports/preview", files=files, data=named)
        ).json() == workbook
        missing = await client.post(
            "imports/preview", files=files, data={"selection_label": "Gone"}
        )
        assert missing.status_code == 422
        assert missing.json()["detail"]["options"] == workbook["options"]
        assert (
            await client.post(
                "imports/preview", files=files, data={**named, "selection": "0"}
            )
        ).status_code == 422
        assert (
            await client.post(
                "imports",
                files=files,
                data={**named, "name": "Orders", "digest": workbook["digest"]},
            )
        ).status_code == 422
        assert (
            await client.post(
                "imports",
                files=files,
                data={
                    "selection": "0",
                    "name": "Other",
                    "digest": workbook["digest"],
                },
            )
        ).status_code == 409
        document = _pdf(_ruled_table("Apples", 3), _ruled_table("Pears", 8))
        pdf = await client.post(
            "imports/preview",
            files={"file": ("orders.pdf", document)},
            data={"selection": "1"},
        )
        assert pdf.json()["rows"] == [["Pears", 8]]
        assert len(pdf.json()["options"]) == 3
        handoff = {"file": (EXAMPLE.name, EXAMPLE.read_bytes())}
        report = (await client.post("imports/preview", files=handoff)).json()
        assert len(report["rows"]) == 5 and report["row_count"] == 56
        assert len(report["report"]["views"]) == 6
        assert "rows" not in report["report"] and "sql" not in report["report"]
        opened = await client.post(
            "imports",
            files=handoff,
            data={
                "digest": report["digest"],
                "name": "Search",
            },
        )
        assert opened.status_code == 201 and opened.json()["report_id"]


async def test_ordinary_options_and_safe_storage_errors(
    install: tuple[Account, Account], monkeypatch: pytest.MonkeyPatch
) -> None:
    account, _ = install
    async with _client(account) as client:
        files = {"file": ("orders.csv", _ORDERS)}
        body = (await client.post("imports/preview", files=files)).json()
        data = {"name": "Orders", "digest": body["digest"]}
        for fields in (
            {"x": "item", "y": "unknown", "aggregate": "sum"},
            {"aggregate": "unsafe"},
            {"mode": "configure", "aggregate": "count"},
            {"mode": "other"},
            {"name": " "},
            {"sql": "SELECT foo"},
        ):
            bad = await client.post("imports", files=files, data={**data, **fields})
            assert bad.status_code == 422
        queued = await client.post(
            "imports", files=files, data={**data, "mode": "configure"}
        )
        assert queued.json()["configurator_state"] == "pending"
        saved = await client.post(
            "imports",
            files=files,
            data={
                **data,
                "name": "Items",
                "aggregate": "sum",
                "x": "item",
                "y": "units",
            },
        )
        assert saved.status_code == 201 and saved.json()["report_id"]

        async def fail(*args: object, **kwargs: object) -> None:
            raise asyncpg.InsufficientPrivilegeError("confidential database error")

        monkeypatch.setattr(file_sources, "create", fail)
        response = await client.post("imports", files=files, data=data)
        assert response.status_code == 503
        assert "confidential" not in response.text


async def test_limits_malformed_and_precision(install: tuple[Account, Account]) -> None:
    account, _ = install
    async with _client(account) as client:
        preview = "imports/preview"
        large = await client.post(
            preview, files={"file": ("large.csv", b"a" * (MAX_BYTES + 1))}
        )
        assert large.status_code == 413

        async def chunks() -> AsyncIterator[bytes]:
            yield (
                b'--demo\r\nContent-Disposition: form-data; name="file"; '
                b'filename="data.csv"\r\n\r\n'
            )
            for _ in range(11):
                yield b"1" * (1024 * 1024)

        headers = {"Content-Type": "multipart/form-data; boundary=demo"}
        chunked = await client.post(preview, content=chunks(), headers=headers)
        assert chunked.status_code == 413
        partial = await client.post(preview, content=b"--demo\r\n", headers=headers)
        assert partial.status_code == 400
        duplicate = await client.post(
            preview,
            files=[
                ("file", ("x.csv", _ORDERS)),
                ("selection", (None, "0")),
                ("selection", (None, "1")),
            ],
        )
        assert duplicate.status_code == 400
        bad = await client.post(preview, files={"file": ("bad.xlsx", b"confidential")})
        assert bad.status_code == 422 and "confidential" not in bad.text
        precise = (
            b"id,amount,description\n9007199254740993,3.123456789123456789,"
            + b"x" * 800
        )
        data = (
            await client.post(preview, files={"file": ("numbers.csv", precise)})
        ).json()
        row = data["rows"][0]
        assert row[:2] == ["9007199254740993", "3.123456789123456789"]
        assert len(row[2]) == 240


async def test_busy_reader_does_not_consume_the_body_and_recovers(
    install: tuple[Account, Account],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.routes import imports

    gate = asyncio.BoundedSemaphore(1)
    monkeypatch.setattr(imports, "_ACTIVE_UPLOADS", gate)
    reads = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal reads
        reads += 1
        yield b"test"

    headers = {"Content-Type": "multipart/form-data; boundary=demo"}
    async with _client(install[0]) as client:
        async with gate:
            busy = await client.post("imports/preview", content=body(), headers=headers)
            assert busy.status_code == 429 and busy.headers["retry-after"] == "5"
            assert reads == 0

        async def slow() -> AsyncIterator[bytes]:
            yield b"--demo\r\n"
            await asyncio.Event().wait()

        with monkeypatch.context() as limit:
            limit.setattr(imports, "_UPLOAD_TIMEOUT", 0.025)
            timed_out = await client.post(
                "imports/preview", content=slow(), headers=headers
            )
            assert timed_out.status_code == 408
        valid = await client.post(
            "imports/preview", files={"file": ("orders.csv", _ORDERS)}
        )
        assert valid.status_code == 200


@pytest.mark.parametrize("dated", [False, True])
async def test_reading_describes_only_the_imported_results(
    install: tuple[Account, Account], dated: bool
) -> None:
    import json

    from backend.imports.loader import parse_upload
    from backend.pin_refresh.engine import refresh_pin
    from backend.query.pool import CustomerPool
    from backend.storage import dashboards, report_versions

    account, _ = install
    workspace, actor = account
    content = {
        "version": 1,
        "title": "Shipping",
        "as_of": "2026-08-31",
        "source": "Shipping operations",
        "summary": "Two completed orders.",
        "columns": ["site", "units"],
        "rows": [["2026-08-30" if dated else "West", 2]],
        "views": [
            {
                "title": "Units",
                "type": "number",
                "y": "units",
                "reading": "Both were shipped.",
            }
        ],
    }
    original = await parse_upload("orders.etchbi.json", json.dumps(content).encode())
    saved = await file_sources.create(*account, "Shipping", original)
    assert saved.report_id
    report = await dashboards.get_dashboard(workspace, saved.report_id)
    assert report
    tile_id = str(report.layout[0]["i"])
    path = f"dashboards/{report.id}"
    expected = (
        "Snapshot of 2026-08-31 · Shipping operations\n\n"
        "Two completed orders.\n\nBoth were shipped."
    )
    pool = CustomerPool()
    try:
        async with _client(account) as client:

            async def check(source: str, reading: str | None) -> None:
                response = await client.get(path, params={"source": source})
                assert response.status_code == 200, response.text
                tile = response.json()["layout"][0]
                assert (tile["period_default"] is not None) is dated
                assert tile["reading"] == reading
                assert bool(tile["reading_label"]) is bool(reading)

            await check("draft", expected)
            if not dated:
                # Before the file_snapshot marker, a reading still had the
                # timestamp shared with its original import.
                from backend.api.dashboard_hydration import reading_for_result

                ds = await datasets.get(workspace, saved.dataset_id)
                assert ds and ds.file_source
                original_scope = {"written_at": ds.file_source["imported_at"]}
                text, label = reading_for_result(
                    expected, original_scope, None, ds.file_source, None
                )
                assert text == expected and label and label["file_snapshot"] is True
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
            await check("published", expected)
            changed = await parse_upload(
                "orders.etchbi.json",
                json.dumps(
                    {**content, "rows": [["2026-08-30" if dated else "West", 7]]}
                ).encode(),
            )
            await file_sources.replace(
                *account, saved.dataset_id, original.digest, changed
            )
            await check("draft", None)
            fresh = await refresh_pin(workspace, uuid.UUID(tile_id), pool=pool)
            assert fresh.status == "refreshed", fresh.error
            await check("draft", None)
            await check("published", expected)
            # A query bypassing the publication cache reads the new table.
            live = await client.get(
                f"{path}/tiles/{tile_id}/data",
                params={"source": "published", "force_refresh": True},
            )
            assert live.status_code == 200, live.text
            assert live.json()["reading_obsolete"] is True
            updated = await report_versions.refresh_published_report(
                workspace, report.id, pool=pool, requested_by=actor
            )
            assert updated.status == "refreshed", updated.error
            await check("published", None)
            # A second replacement must never resurrect the original text.
            await file_sources.replace(
                *account, saved.dataset_id, changed.digest, original
            )
            await check("published", None)
    finally:
        await pool.close()


async def test_file_filters_keep_missing_empty_whitespace_and_literal_labels_distinct(
    install: tuple[Account, Account],
) -> None:
    from backend.imports.loader import parse_upload
    from backend.storage import dashboards
    from backend.storage.dashboard_controls import DashboardControlSelections

    account, _ = install
    fixture = EXAMPLE.with_name("categories.etchbi.json")
    snapshot = await parse_upload(fixture.name, fixture.read_bytes())
    saved = await file_sources.create(*account, "Sites", snapshot)
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    assert report
    path = f"dashboards/{report.id}"
    number = f"{path}/tiles/{report.layout[0]['i']}/data"
    async with _client(account) as client:
        response = await client.get(f"{path}/filter-values", params={"column": "site"})
        assert response.status_code == 200, response.text
        assert set(response.json()["values"]) == {"A", "A ", "Missing", "", None}

        tile = (await client.get(path)).json()["layout"][1]
        assert {i["label"] for i in tile["widget_spec"]["items"]} == {
            "A",
            '"A "',
            '"Missing"',
            "Empty text",
            "Missing",
        }
        for selection, expected in [
            (["site:A"], 20),
            (["site:A "], 10),
            (["site:"], 30),
            ([":missing:site"], 40),
            (["site:Missing"], 50),
            ([":missing:site", "site:", "site:A "], 80),
            ([":missing:site", "site:A", "team:South"], 40),
        ]:
            result = await client.get(number, params={"filters": selection})
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["applied_columns"], body
            assert int(body["widget_spec"]["value"]) == expected
            assert not body["reading_matches"]

        nested = await client.get(
            f"{path}/filter-values",
            params={"column": "team", "filters": [":missing:site", "site:A "]},
        )
        assert set(nested.json()["values"]) == {"South", "East"}

    view = {
        "version": 1,
        "filters": [
            {"column": "site", "kind": "multi_select", "values": ["", None, "A "]}
        ],
    }
    assert (
        DashboardControlSelections.model_validate(view).model_dump(
            mode="json", exclude_none=True
        )
        == view
    )


@pytest.mark.parametrize("partial", [False, True])
async def test_generated_file_dates_have_only_one_effective_control(
    install: tuple[Account, Account], partial: bool
) -> None:
    import json

    from backend.api.routes.dashboards import _visible_controls
    from backend.imports.loader import parse_upload
    from backend.storage import dashboards

    account, _ = install
    data = {
        "version": 1,
        "title": "Daily shipments",
        "as_of": "2026-01-03",
        "columns": ["day", "site", "units"],
        "rows": [
            [None if partial else "2026-01-01", "East", 5],
            ["2026-01-02", "West", 13],
        ],
        "views": [
            {"type": "number", "title": "Units", "y": "units"},
            {"type": "bar", "title": "By day", "x": "day", "y": "units"},
            {"type": "table", "title": "Records"},
        ],
    }
    snapshot = await parse_upload("days.etchbi.json", json.dumps(data).encode())
    saved = await file_sources.create(*account, "Daily", snapshot)
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    ds = await datasets.get(account[0], saved.dataset_id)
    assert report and report.controls and ds
    day = {"column": "day", "kind": "multi_select"}
    if partial:
        assert "period" not in report.controls and report.controls["filters"] == [day]
        params = {"filters": "day:2026-01-02"}
    else:
        assert report.controls["period"] and not report.controls.get("filters")
        params = {"date_range": "2026-01-02:2026-01-02"}
        explicit = {**day, "depends_on": None}
        legacy = {**report.controls, "filters": [day, explicit]}
        controls = _visible_controls(legacy, report.id, ds)
        assert controls and controls["filters"] == [explicit]
        assert _visible_controls(legacy, uuid.uuid4(), ds) == legacy
    async with _client(account) as client:
        number, bar, detail = [
            (
                await client.get(
                    f"dashboards/{report.id}/tiles/{item['i']}/data", params=params
                )
            ).json()
            for item in report.layout
        ]
        assert int(number["widget_spec"]["value"]) == 13
        assert bar["widget_spec"]["items"] == [{"label": "2026-01-02", "value": 13}]
        assert detail["widget_spec"]["rows"] == [
            {"day": "2026-01-02", "site": "West", "units": 13}
        ]


async def test_generated_views_keep_missing_groups_and_zero_distinct(
    install: tuple[Account, Account],
) -> None:
    from backend.imports.loader import parse_upload
    from backend.storage import dashboards

    account, _ = install
    fixture = EXAMPLE.with_name("gaps.etchbi.json")
    snapshot = await parse_upload(fixture.name, fixture.read_bytes())
    saved = await file_sources.create(*account, "Units", snapshot)
    assert saved.report_id
    report = await dashboards.get_dashboard(account[0], saved.report_id)
    assert report
    path = f"dashboards/{report.id}"
    async with _client(account) as client:
        response = await client.get(path)
        assert response.status_code == 200, response.text
        number, bar, line = [t["widget_spec"] for t in response.json()["layout"]]
        assert number["value"] == "4"
        assert bar["items"] == [
            {"label": "Missing", "value": 4},
            {"label": "South", "value": 0},
            {"label": "North", "value": None},
        ]
        assert line["series"]["points"] == [
            {"x": "2026-01-01", "y": 0},
            {"x": "2026-01-02", "y": None},
            {"x": "2026-01-03", "y": 4},
        ]
        for site, value, day in [
            ("North", None, "2026-01-02"),
            ("South", 0, "2026-01-01"),
        ]:
            projected = []
            for tile in report.layout:
                result = await client.get(
                    f"{path}/tiles/{tile['i']}/data", params={"filters": f"site:{site}"}
                )
                assert result.status_code == 200, result.text
                projected.append(result.json()["widget_spec"])
            assert projected[0]["value"] == ("Missing" if value is None else "0")
            assert projected[1]["items"] == [{"label": site, "value": value}]
            assert projected[2]["series"]["points"] == [{"x": day, "y": value}]


async def test_manual_rate_accepts_only_two_numeric_headings_and_a_separate_group(
    install: tuple[Account, Account],
) -> None:
    account, _ = install
    files = {"file": ("traffic.csv", b"Site,Clicks,Views\nSmall,1,2\nLarge,9,98\n")}
    async with _client(account) as client:
        body = (await client.post("imports/preview", files=files)).json()
        data = {
            "name": "Traffic",
            "mode": "ready",
            "selection": "0",
            "digest": body["digest"],
            "aggregate": "ratio",
            "x": "site",
            "y": "clicks",
            "denominator": "views",
        }
        for invalid in (
            {"x": "views"},
            {"denominator": "site"},
            {"denominator": "clicks"},
            {"aggregate": "avg"},
            {"denominator": "unknown"},
        ):
            response = await client.post(
                "imports", files=files, data={**data, **invalid}
            )
            assert response.status_code == 422
        assert await datasets.list_for_workspace(account[0]) == []
        saved = await client.post("imports", files=files, data=data)
        assert saved.status_code == 201 and saved.json()["report_id"]
