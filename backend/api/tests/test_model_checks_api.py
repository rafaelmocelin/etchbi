"""MP-6b: the model check routes, the passed-check label and the started audit event.

Hermetic: starting a check only enqueues a job. The worker is not run here, so no model
is called. The model-check system (its workspace and Dataset) is provisioned by the
fixture when a test needs it, and removed afterwards.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.routes import model_checks as route
from backend.evaluation.model_check.estimate import estimate_model_check_cost
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_CONNECTION_ID,
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.evaluation.model_check.scenarios import LADDER_CASES
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage import model_checks

REPO_ROOT = Path(__file__).resolve().parents[3]
INSTALL_OPPER_KEY = "install-opper-key-canary"
STORED_KEY = "sk-stored-check-key-canary"
OTHER_MODEL = "openai/gpt-mp6b-unverified"


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


@pytest.fixture(autouse=True)
def _install_opper(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_IGNORE_DOTENV", "1")
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", INSTALL_OPPER_KEY)
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", "openai/gpt-6.1-sol")
    monkeypatch.setenv("ETCHBI_OPPER_REASONING_EFFORT", "low")
    monkeypatch.delenv("ETCHBI_MODEL_PROVIDER_LOCKED", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@dataclass(frozen=True)
class Tenant:
    workspace_id: uuid.UUID
    admin_id: uuid.UUID
    member_id: uuid.UUID

    def admin_headers(self) -> dict[str, str]:
        return _auth_headers(self.admin_id, self.workspace_id)

    def member_headers(self) -> dict[str, str]:
        return _auth_headers(self.member_id, self.workspace_id)


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-workspace-id": str(workspace_id), "x-user-id": str(user_id)}


async def _seed_tenant(tenant: Tenant) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Check Corp', :slug, 'internal')"
            ),
            {"id": tenant.workspace_id, "slug": f"chk-{tenant.workspace_id.hex}"},
        )
        for user_id, role, label in (
            (tenant.admin_id, "admin", "admin"),
            (tenant.member_id, "member", "member"),
        ):
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :name, 'x')"
                ),
                {
                    "id": user_id,
                    "email": f"{label}-{user_id.hex}@check.test",
                    "name": label.title(),
                },
            )
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:workspace_id, :user_id, :role)"
                ),
                {"workspace_id": tenant.workspace_id, "user_id": user_id, "role": role},
            )
        await session.commit()


async def _cleanup(workspace_ids: list[uuid.UUID], user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            for table in (
                "audit_log_entries",
                "model_checks",
                "model_providers",
                "workspace_members",
            ):
                await session.execute(
                    text(f"DELETE FROM {table} WHERE workspace_id = :id"),
                    {"id": workspace_id},
                )
            await session.execute(
                text("DELETE FROM jobs WHERE payload->>'workspace_id' = :id"),
                {"id": str(workspace_id)},
            )
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
            )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"), {"id": user_id}
            )
        await session.commit()


@pytest.fixture
def tenant() -> Iterator[Tenant]:
    value = Tenant(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    run_db(_seed_tenant(value))
    try:
        yield value
    finally:
        run_db(_cleanup([value.workspace_id], [value.admin_id, value.member_id]))


@pytest.fixture
def other_tenant() -> Iterator[Tenant]:
    value = Tenant(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    run_db(_seed_tenant(value))
    try:
        yield value
    finally:
        run_db(_cleanup([value.workspace_id], [value.admin_id, value.member_id]))


async def _provision_system() -> list[str]:
    """Create the model-check system rows that are missing. Returns what it created."""
    created: list[str] = []
    async with metadata_session() as session:
        if (
            await session.execute(
                text("SELECT 1 FROM workspaces WHERE id = :id"),
                {"id": MODEL_CHECK_WORKSPACE_ID},
            )
        ).first() is None:
            await session.execute(
                text(
                    "INSERT INTO workspaces (id, name, slug, tagging)"
                    " VALUES (:id, 'Model check (system)', 'chk-system-test',"
                    " 'internal')"
                ),
                {"id": MODEL_CHECK_WORKSPACE_ID},
            )
            created.append("workspace")
        if (
            await session.execute(
                text("SELECT 1 FROM connections WHERE id = :id"),
                {"id": MODEL_CHECK_CONNECTION_ID},
            )
        ).first() is None:
            await session.execute(
                text(
                    "INSERT INTO connections "
                    "(id, workspace_id, name, host, port, database_name, username,"
                    " password_ciphertext, password_nonce, password_key_version)"
                    " VALUES (:id, :ws, 'Check data', 'db', 5432, 'etchbi', 'reader',"
                    " :ct, :nonce, 'v1')"
                ),
                {
                    "id": MODEL_CHECK_CONNECTION_ID,
                    "ws": MODEL_CHECK_WORKSPACE_ID,
                    "ct": b"ct",
                    "nonce": b"n",
                },
            )
            created.append("connection")
        if (
            await session.execute(
                text("SELECT 1 FROM datasets WHERE id = :id"),
                {"id": MODEL_CHECK_DATASET_ID},
            )
        ).first() is None:
            await session.execute(
                text(
                    """
                    INSERT INTO datasets (
                        id, workspace_id, connection_id, schema_name, table_name, kind,
                        semantic_layer, profiling, starter_questions,
                        configurator_state
                    ) VALUES (
                        :id, :ws, :conn, 'etchbi_model_check', 'gold.daily_kpis',
                        'table', '{}'::jsonb, '{}'::jsonb, '[]'::jsonb, 'ready'
                    )
                    """
                ),
                {
                    "id": MODEL_CHECK_DATASET_ID,
                    "ws": MODEL_CHECK_WORKSPACE_ID,
                    "conn": MODEL_CHECK_CONNECTION_ID,
                },
            )
            created.append("dataset")
        await session.commit()
    return created


async def _unprovision(created: list[str]) -> None:
    async with metadata_session() as session:
        if "dataset" in created:
            await session.execute(
                text("DELETE FROM datasets WHERE id = :id"),
                {"id": MODEL_CHECK_DATASET_ID},
            )
        if "connection" in created:
            await session.execute(
                text("DELETE FROM connections WHERE id = :id"),
                {"id": MODEL_CHECK_CONNECTION_ID},
            )
        if "workspace" in created:
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"),
                {"id": MODEL_CHECK_WORKSPACE_ID},
            )
        await session.commit()


@pytest.fixture
def system_ready() -> Iterator[None]:
    created = run_db(_provision_system())
    try:
        yield
    finally:
        run_db(_unprovision(created))


def _client() -> TestClient:
    return TestClient(create_app())


def _url(tenant: Tenant, suffix: str = "") -> str:
    return f"/api/workspaces/{tenant.workspace_id}/model-provider/checks{suffix}"


def _model_url(tenant: Tenant, suffix: str = "") -> str:
    return f"/api/workspaces/{tenant.workspace_id}/model-provider{suffix}"


def _opper_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "openai_compatible",
        "preset": "opper",
        "base_url": None,
        "region": None,
        "auth_mode": "api_key",
        "model_id": "openai/gpt-6.1-sol",
        "reasoning_effort": "low",
        "max_output_tokens": 32768,
        "strict_tools": True,
        "cache_points": False,
        "prices": None,
        "secret": STORED_KEY,
    }
    body.update(overrides)
    return body


def _case_json(
    name: str = "s2d-by-squad-aug-overall", answer: str = "42"
) -> dict[str, Any]:
    return {
        "case": name,
        "failure": None,
        "arms": {
            "etchbi": {
                "arm": "etchbi",
                "completed": True,
                "passed_checks": ["row_count"],
                "failed_checks": [],
                "answer_text": answer,
                "seconds": 2.5,
                "cost_usd": 0.5,
                "error": None,
            },
            "control": {
                "arm": "control",
                "completed": True,
                "passed_checks": [],
                "failed_checks": [],
                "answer_text": "control answer",
                "seconds": 1.0,
                "cost_usd": 0.4,
                "error": None,
            },
        },
    }


async def _start_and_finish(
    tenant: Tenant,
    check_id: uuid.UUID,
    state: str,
    *,
    cases: list[dict[str, Any]] | None = None,
) -> None:
    """Move a queued check to ``state`` the way the handler would."""
    assert await model_checks.start(tenant.workspace_id, check_id)
    result = {
        "state": state,
        "verdict": state,
        "passed": 1 if state == "passed" else 0,
        "runs": len(cases or []),
        "median_seconds": 2.5,
        "total_cost": 0.9,
        "cases": cases or [],
    }
    assert await model_checks.finish(
        tenant.workspace_id,
        check_id,
        state=state,
        result=result,
        total_cost=Decimal("0.900000"),
    )


async def _job_states(tenant: Tenant) -> list[tuple[str, int]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT state, max_attempts FROM jobs"
                " WHERE kind = 'model_check' AND payload->>'workspace_id' = :ws"
            ),
            {"ws": str(tenant.workspace_id)},
        )
        return [(state, attempts) for state, attempts in rows.all()]


async def _audit_events(tenant: Tenant, event_type: str) -> list[dict[str, Any]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT payload FROM audit_log_entries"
                " WHERE workspace_id = :ws AND event_type = :event"
            ),
            {"ws": tenant.workspace_id, "event": event_type},
        )
        return [payload for (payload,) in rows.all()]


def _start(client: TestClient, tenant: Tenant) -> dict[str, Any]:
    response = client.post(_url(tenant), headers=tenant.admin_headers())
    assert response.status_code == 201, response.text
    return response.json()


# --- estimate -----------------------------------------------------------------------


def test_estimate_reports_minutes_and_a_cost_once_the_model_is_priced(
    tenant: Tenant,
) -> None:
    client = _client()
    priced = _opper_body(
        prices={
            "input_per_mtok": 1.25,
            "cached_input_per_mtok": 0.125,
            "output_per_mtok": 10,
        }
    )
    assert (
        client.put(
            _model_url(tenant), headers=tenant.admin_headers(), json=priced
        ).status_code
        == 200
    )

    response = client.get(_url(tenant, "/estimate"), headers=tenant.admin_headers())

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"cost_usd", "minutes", "model_id"}
    assert body["model_id"] == "openai/gpt-6.1-sol"
    assert body["minutes"] >= 1
    expected_cost, expected_minutes = estimate_model_check_cost(
        run_db(_resolved_config(tenant))
    )
    assert body["cost_usd"] == pytest.approx(expected_cost)
    assert body["minutes"] == expected_minutes


async def _resolved_config(tenant: Tenant):  # type: ignore[no-untyped-def]
    from backend.agents.model_config import resolve_model_config

    return await resolve_model_config(tenant.workspace_id)


# --- start --------------------------------------------------------------------------


def test_start_queues_a_check_and_enqueues_one_attempt_job(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()

    body = _start(client, tenant)

    assert body["state"] == "queued"
    assert body["model_id"] == "openai/gpt-6.1-sol"
    assert body["is_current_config"] is True
    assert body["created_by_email"].startswith("admin-")
    assert body["passed"] == 0 and body["runs"] == 0
    assert "cases" not in body
    assert run_db(_job_states(tenant)) == [("pending", 1)]

    events = run_db(_audit_events(tenant, "model_check.started"))
    assert len(events) == 1
    assert events[0]["model_id"] == "openai/gpt-6.1-sol"
    assert events[0]["config_fingerprint"] == body["config_fingerprint"]
    assert set(events[0]["estimate"]) == {"cost_usd", "minutes"}
    assert STORED_KEY not in str(events)


def test_a_second_start_while_one_is_running_is_refused(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    _start(client, tenant)

    response = client.post(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "A model check is already running for this workspace."
    )
    assert len(run_db(_job_states(tenant))) == 1


def test_a_running_check_also_blocks_a_new_start(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    run_db(_start_running(tenant, uuid.UUID(body["id"])))

    response = client.post(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 409


async def _start_running(tenant: Tenant, check_id: uuid.UUID) -> None:
    assert await model_checks.start(tenant.workspace_id, check_id)


def test_two_starts_at_once_yield_one_check(tenant: Tenant, system_ready: None) -> None:
    request = SimpleNamespace(state=SimpleNamespace(user_id=tenant.admin_id))

    async def race() -> list[Any]:
        results = await asyncio.gather(
            route.start_model_check(tenant.workspace_id, request),  # type: ignore[arg-type]
            route.start_model_check(tenant.workspace_id, request),  # type: ignore[arg-type]
            return_exceptions=True,
        )
        return list(results)

    results = run_db(race())

    created = [result for result in results if not isinstance(result, BaseException)]
    refused = [result for result in results if isinstance(result, HTTPException)]
    assert len(created) == 1
    assert len(refused) == 1 and refused[0].status_code == 409
    assert run_db(_job_states(tenant)) == [("pending", 1)]


def test_an_abandoned_check_does_not_block_a_new_start(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    check_id = uuid.UUID(body["id"])

    async def abandon() -> None:
        # A worker that died mid-run leaves its row running and never touched again.
        assert await model_checks.start(tenant.workspace_id, check_id)
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE model_checks SET updated_at = now() - interval '4 hours'"
                    " WHERE id = :id"
                ),
                {"id": check_id},
            )
            await session.commit()

    run_db(abandon())

    response = client.post(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 201, response.text
    stale = run_db(model_checks.get(tenant.workspace_id, check_id))
    assert stale is not None and stale.state == "error"


def test_start_is_refused_when_the_model_check_system_is_not_set_up(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Provisioning tests may already have installed the system in this disposable
    # database. Query explicitly absent identities rather than relying on order.
    monkeypatch.setattr(route, "MODEL_CHECK_WORKSPACE_ID", uuid.uuid4())
    monkeypatch.setattr(route, "MODEL_CHECK_DATASET_ID", uuid.uuid4())
    client = _client()

    response = client.post(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Model checks aren't set up on this install. "
        "An administrator needs to run model-check setup."
    )
    assert run_db(_job_states(tenant)) == []


def test_a_finished_check_does_not_block_a_new_start(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    run_db(_start_and_finish(tenant, uuid.UUID(body["id"]), "passed"))

    second = client.post(_url(tenant), headers=tenant.admin_headers())

    assert second.status_code == 201


# --- list and detail ----------------------------------------------------------------


def test_list_returns_summaries_newest_first_without_answers(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    first = _start(client, tenant)
    run_db(
        _start_and_finish(
            tenant, uuid.UUID(first["id"]), "passed", cases=[_case_json()]
        )
    )
    second = _start(client, tenant)

    response = client.get(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 200
    rows = response.json()
    assert [row["id"] for row in rows] == [second["id"], first["id"]]
    assert all("cases" not in row for row in rows)
    finished = rows[1]
    assert finished["state"] == "passed"
    assert finished["verdict"] == "passed"
    assert finished["passed"] == 1
    assert finished["runs"] == 1
    assert finished["total_cost"] == pytest.approx(0.9)
    assert finished["is_current_config"] is True


def test_list_is_limited_to_the_latest_twenty(tenant: Tenant) -> None:
    async def seed() -> None:
        async with metadata_session() as session:
            for _ in range(22):
                await model_checks.add_queued(
                    session,
                    tenant.workspace_id,
                    config_fingerprint="f",
                    model_id="m",
                    created_by=None,
                )
            await session.commit()

    run_db(seed())
    response = _client().get(_url(tenant), headers=tenant.admin_headers())
    assert response.status_code == 200
    assert len(response.json()) == 20


def test_detail_returns_the_per_case_answer_text(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    run_db(
        _start_and_finish(
            tenant,
            uuid.UUID(body["id"]),
            "passed",
            cases=[_case_json(answer="The total is 1,234.")],
        )
    )

    response = client.get(
        _url(tenant, f"/{body['id']}"), headers=tenant.admin_headers()
    )

    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["id"] == body["id"]
    assert len(detail["cases"]) == 1
    case = detail["cases"][0]
    assert case["case"] == "s2d-by-squad-aug-overall"
    assert case["arms"]["etchbi"]["answer_text"] == "The total is 1,234."
    assert case["arms"]["control"]["answer_text"] == "control answer"


def test_a_progress_row_reports_runs_and_passes_from_its_cases(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    check_id = uuid.UUID(body["id"])

    async def progress() -> None:
        assert await model_checks.start(tenant.workspace_id, check_id)
        assert await model_checks.update_progress(
            tenant.workspace_id, check_id, result={"cases": [_case_json()]}
        )

    run_db(progress())
    response = client.get(
        _url(tenant, f"/{body['id']}"), headers=tenant.admin_headers()
    )

    summary = response.json()
    assert summary["state"] == "running"
    assert summary["runs"] == 1
    assert summary["passed"] == 1
    assert summary["median_seconds"] == 2.5
    assert summary["verdict"] is None


# --- cancel -------------------------------------------------------------------------


def test_cancelling_a_queued_check_also_removes_its_job(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)

    response = client.post(
        _url(tenant, f"/{body['id']}/cancel"), headers=tenant.admin_headers()
    )

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    assert response.json()["finished_at"] is not None
    assert run_db(_job_states(tenant)) == [("cancelled", 1)]


def test_cancelling_a_running_check_keeps_its_partial_result(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    check_id = uuid.UUID(body["id"])

    async def progress() -> None:
        assert await model_checks.start(tenant.workspace_id, check_id)
        assert await model_checks.update_progress(
            tenant.workspace_id, check_id, result={"cases": [_case_json()]}
        )

    run_db(progress())
    response = client.post(
        _url(tenant, f"/{body['id']}/cancel"), headers=tenant.admin_headers()
    )

    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    detail = client.get(
        _url(tenant, f"/{body['id']}"), headers=tenant.admin_headers()
    ).json()
    assert len(detail["cases"]) == 1


def test_cancelling_a_finished_check_is_refused(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    run_db(_start_and_finish(tenant, uuid.UUID(body["id"]), "failed"))

    response = client.post(
        _url(tenant, f"/{body['id']}/cancel"), headers=tenant.admin_headers()
    )

    assert response.status_code == 409
    assert (
        response.json()["detail"] == "Only a queued or running check can be cancelled."
    )


def test_cancelling_twice_is_refused_the_second_time(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    first = client.post(
        _url(tenant, f"/{body['id']}/cancel"), headers=tenant.admin_headers()
    )
    second = client.post(
        _url(tenant, f"/{body['id']}/cancel"), headers=tenant.admin_headers()
    )
    assert first.status_code == 200
    assert second.status_code == 409


# --- access -------------------------------------------------------------------------


def test_a_member_cannot_use_any_check_route(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    headers = tenant.member_headers()

    assert client.get(_url(tenant, "/estimate"), headers=headers).status_code == 403
    assert client.get(_url(tenant), headers=headers).status_code == 403
    assert (
        client.get(_url(tenant, f"/{body['id']}"), headers=headers).status_code == 403
    )
    assert client.post(_url(tenant), headers=headers).status_code == 403
    assert (
        client.post(_url(tenant, f"/{body['id']}/cancel"), headers=headers).status_code
        == 403
    )


def test_another_workspaces_check_is_not_found(
    tenant: Tenant, other_tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    body = _start(client, tenant)
    check_path = f"/{body['id']}"

    get_other = client.get(
        f"/api/workspaces/{other_tenant.workspace_id}/model-provider/checks{check_path}",
        headers=other_tenant.admin_headers(),
    )
    cancel_other = client.post(
        f"/api/workspaces/{other_tenant.workspace_id}/model-provider/checks{check_path}/cancel",
        headers=other_tenant.admin_headers(),
    )

    assert get_other.status_code == 404
    assert cancel_other.status_code == 404
    still = run_db(model_checks.get(tenant.workspace_id, uuid.UUID(body["id"])))
    assert still is not None and still.state == "queued"


def test_unknown_check_is_not_found(tenant: Tenant) -> None:
    response = _client().get(
        _url(tenant, f"/{uuid.uuid4()}"), headers=tenant.admin_headers()
    )
    assert response.status_code == 404


def test_the_model_check_routes_are_declared_with_manage_workspace() -> None:
    inventory = json.loads(
        (REPO_ROOT / "shared" / "route-capabilities.json").read_text()
    )
    checks = [
        row for row in inventory["routes"] if "/model-provider/checks" in row["path"]
    ]
    assert {(row["method"], row["path"]) for row in checks} == {
        ("GET", "/api/workspaces/{workspace_id}/model-provider/checks/estimate"),
        ("POST", "/api/workspaces/{workspace_id}/model-provider/checks"),
        ("GET", "/api/workspaces/{workspace_id}/model-provider/checks"),
        ("GET", "/api/workspaces/{workspace_id}/model-provider/checks/{check_id}"),
        (
            "POST",
            "/api/workspaces/{workspace_id}/model-provider/checks/{check_id}/cancel",
        ),
    }
    assert {row["capability"] for row in checks} == {"manage_workspace"}


# --- passed-check label -------------------------------------------------------------


def _label(client: TestClient, tenant: Tenant) -> dict[str, Any]:
    response = client.get(_model_url(tenant), headers=tenant.admin_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    return {"label": body["label"], "evidence": body["label_evidence"]}


def test_a_passed_check_gives_the_passed_check_label_for_that_configuration(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    assert (
        client.put(
            _model_url(tenant),
            headers=tenant.admin_headers(),
            json=_opper_body(model_id=OTHER_MODEL),
        ).status_code
        == 200
    )
    assert _label(client, tenant) == {"label": "not_verified", "evidence": None}

    body = _start(client, tenant)
    run_db(
        _start_and_finish(
            tenant, uuid.UUID(body["id"]), "passed",
            cases=[_case_json(case) for case in LADDER_CASES],
        )
    )

    assert _label(client, tenant) == {"label": "passed_check", "evidence": body["id"]}


def test_a_failed_check_does_not_give_the_label(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    client.put(
        _model_url(tenant),
        headers=tenant.admin_headers(),
        json=_opper_body(model_id=OTHER_MODEL),
    )
    body = _start(client, tenant)
    run_db(_start_and_finish(tenant, uuid.UUID(body["id"]), "failed"))

    assert _label(client, tenant)["label"] == "not_verified"


def test_a_partial_pass_does_not_give_the_full_model_check_label(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    client.put(
        _model_url(tenant),
        headers=tenant.admin_headers(),
        json=_opper_body(model_id=OTHER_MODEL),
    )
    body = _start(client, tenant)
    run_db(
        _start_and_finish(
            tenant, uuid.UUID(body["id"]), "passed", cases=[_case_json(LADDER_CASES[0])]
        )
    )

    assert _label(client, tenant)["label"] == "not_verified"


def test_a_check_for_another_model_never_counts(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    client.put(
        _model_url(tenant),
        headers=tenant.admin_headers(),
        json=_opper_body(model_id=OTHER_MODEL),
    )

    # A passed check for the install's Sol configuration, not the workspace's model.
    async def passed_for_other_fingerprint() -> None:
        async with metadata_session() as session:
            row = await model_checks.add_queued(
                session,
                tenant.workspace_id,
                config_fingerprint="a-different-configuration",
                model_id="openai/gpt-6.1-sol",
                created_by=tenant.admin_id,
            )
            await session.commit()
        await _start_and_finish(tenant, row.id, "passed")

    run_db(passed_for_other_fingerprint())

    assert _label(client, tenant)["label"] == "not_verified"


def test_changing_the_model_drops_the_label(tenant: Tenant, system_ready: None) -> None:
    client = _client()
    client.put(
        _model_url(tenant),
        headers=tenant.admin_headers(),
        json=_opper_body(model_id=OTHER_MODEL),
    )
    body = _start(client, tenant)
    run_db(
        _start_and_finish(
            tenant, uuid.UUID(body["id"]), "passed",
            cases=[_case_json(case) for case in LADDER_CASES],
        )
    )
    assert _label(client, tenant)["label"] == "passed_check"

    client.put(
        _model_url(tenant),
        headers=tenant.admin_headers(),
        json=_opper_body(model_id="openai/gpt-mp6b-another"),
    )

    assert _label(client, tenant) == {"label": "not_verified", "evidence": None}


def test_a_verified_model_keeps_its_label_after_a_failed_check(
    tenant: Tenant, system_ready: None
) -> None:
    client = _client()
    # No workspace record: the install's Sol low configuration, which is verified.
    body = _start(client, tenant)
    run_db(_start_and_finish(tenant, uuid.UUID(body["id"]), "failed"))

    label = _label(client, tenant)
    assert label["label"] == "verified"
    assert label["evidence"]
