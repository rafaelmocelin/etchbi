"""MP-5: workspace model provider API, labels and data-flow copy.

Hermetic: the probe's chat client is always a fake (the builder is monkeypatched
in the route module). No model or AWS call is made.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.agents import model_labels
from backend.agents.model_config import ModelConfig, install_model_config
from backend.agents.model_labels import data_flow_sentence, label_for
from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.api.app import create_app
from backend.api.routes import model_provider as route
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import ModelConfigurationError, ModelRequestRejected
from backend.storage import model_providers

REPO_ROOT = Path(__file__).resolve().parents[3]
SOL_LOW_EVIDENCE = "shared/model-evidence/gpt-6.1-sol-low-2026-10-13.json"
INSTALL_OPPER_KEY = "install-opper-key-canary"
STORED_KEY = "sk-stored-workspace-key-canary"
AUDIT_CANARY = "sk-canary-AUDIT-7731"
AWS_SECRET_CANARY = "aws-secret-canary-9911"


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
                " VALUES (:id, 'MP Corp', :slug, 'internal')"
            ),
            {"id": tenant.workspace_id, "slug": f"mp-{tenant.workspace_id.hex}"},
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
                    "email": f"{label}-{user_id.hex}@mp.test",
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
                "llm_calls",
                "audit_log_entries",
                "model_providers",
                "workspace_members",
            ):
                await session.execute(
                    text(f"DELETE FROM {table} WHERE workspace_id = :id"),
                    {"id": workspace_id},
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


def _client() -> TestClient:
    return TestClient(create_app())


def _url(tenant: Tenant, suffix: str = "") -> str:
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
        "prices": {
            "input_per_mtok": 1.25,
            "cached_input_per_mtok": None,
            "output_per_mtok": 10,
        },
        "secret": STORED_KEY,
    }
    body.update(overrides)
    return body


def _bedrock_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "bedrock",
        "preset": None,
        "base_url": None,
        "region": "us-east-1",
        "auth_mode": "aws_keys",
        "model_id": "us.anthropic.test-model-v1:0",
        "reasoning_effort": None,
        "max_output_tokens": 8192,
        "strict_tools": True,
        "cache_points": True,
        "prices": None,
        "secret": None,
        "aws_keys": {
            "access_key_id": "AKIACANARY",
            "secret_access_key": AWS_SECRET_CANARY,
            "session_token": None,
        },
    }
    body.update(overrides)
    return body


def _put(tenant: Tenant, body: dict[str, Any]) -> Any:
    with _client() as client:
        return client.put(_url(tenant), headers=tenant.admin_headers(), json=body)


def _stored_secret(tenant: Tenant) -> str | None:
    return run_db(model_providers.decrypt_secret(tenant.workspace_id))


def _audit_rows(tenant: Tenant) -> list[dict[str, Any]]:
    async def load() -> list[dict[str, Any]]:
        async with metadata_session() as session:
            rows = await session.execute(
                text(
                    "SELECT event_type, payload::text AS payload"
                    " FROM audit_log_entries WHERE workspace_id = :id"
                    " ORDER BY created_at"
                ),
                {"id": tenant.workspace_id},
            )
            return [dict(row) for row in rows.mappings().all()]

    return run_db(load())


def _llm_call_rows(tenant: Tenant, purpose: str) -> list[dict[str, Any]]:
    async def load() -> list[dict[str, Any]]:
        async with metadata_session() as session:
            rows = await session.execute(
                text(
                    "SELECT purpose, model_id, error_code, usage_unknown"
                    " FROM llm_calls WHERE workspace_id = :id AND purpose = :purpose"
                ),
                {"id": tenant.workspace_id, "purpose": purpose},
            )
            return [dict(row) for row in rows.mappings().all()]

    return run_db(load())


# --- GET ---------------------------------------------------------------------


def test_get_install_source_returns_install_config_without_secret(
    tenant: Tenant,
) -> None:
    with _client() as client:
        response = client.get(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "install"
    assert body["locked"] is False
    assert body["kind"] == "openai_compatible"
    assert body["preset"] == "opper"
    assert body["model_id"] == "openai/gpt-6.1-sol"
    assert body["reasoning_effort"] == "low"
    assert body["has_secret"] is True
    assert body["version"] is None
    assert body["updated_at"] is None
    assert body["updated_by_email"] is None
    assert body["prices"] == {
        "input_per_mtok": None,
        "cached_input_per_mtok": None,
        "output_per_mtok": None,
    }
    assert body["label"] == "verified"
    assert body["label_evidence"] == SOL_LOW_EVIDENCE
    assert body["data_flow"] == (
        "Prompts and query results go to the Opper gateway, "
        "which forwards them to the model's provider."
    )
    assert "secret" not in body
    assert "aws_keys" not in body
    assert INSTALL_OPPER_KEY not in response.text


def test_get_workspace_source_after_save_shows_record_metadata(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body()).status_code == 200

    with _client() as client:
        response = client.get(_url(tenant), headers=tenant.admin_headers())

    body = response.json()
    assert body["source"] == "workspace"
    assert body["version"] == 1
    assert body["updated_at"]
    assert body["updated_by_email"].startswith("admin-")
    assert body["has_secret"] is True
    assert STORED_KEY not in response.text
    assert INSTALL_OPPER_KEY not in response.text


def test_get_returns_install_and_locked_true_when_install_is_locked(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _put(tenant, _opper_body(model_id="openai/gpt-5-mini")).status_code == 200
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    with _client() as client:
        response = client.get(_url(tenant), headers=tenant.admin_headers())

    body = response.json()
    assert response.status_code == 200
    assert body["source"] == "install"
    assert body["locked"] is True
    assert body["model_id"] == "openai/gpt-6.1-sol"
    assert body["updated_by_email"] is None
    assert STORED_KEY not in response.text


def test_get_is_forbidden_to_members_without_manage_workspace(tenant: Tenant) -> None:
    with _client() as client:
        response = client.get(_url(tenant), headers=tenant.member_headers())

    assert response.status_code == 403


def test_other_workspace_cannot_read_or_write_this_model(
    tenant: Tenant,
    other_tenant: Tenant,
) -> None:
    assert _put(tenant, _opper_body()).status_code == 200

    with _client() as client:
        read = client.get(_url(tenant), headers=other_tenant.admin_headers())
        write = client.put(
            _url(tenant),
            headers=other_tenant.admin_headers(),
            json=_opper_body(model_id="openai/gpt-5-mini"),
        )

    assert read.status_code == 403
    assert write.status_code == 403
    assert _stored_secret(tenant) == STORED_KEY


# --- PUT ---------------------------------------------------------------------


def test_put_creates_record_with_version_one_and_no_secret_in_response(
    tenant: Tenant,
) -> None:
    response = _put(tenant, _opper_body())

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "workspace"
    assert body["version"] == 1
    assert body["has_secret"] is True
    assert body["prices"]["input_per_mtok"] == 1.25
    assert body["prices"]["output_per_mtok"] == 10
    assert body["label"] == "verified"
    assert STORED_KEY not in response.text
    assert _stored_secret(tenant) == STORED_KEY


def test_second_put_bumps_version_and_keeps_secret_when_omitted(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body()).status_code == 200
    body_without_secret = _opper_body(model_id="openai/gpt-6.1-sol-2")
    del body_without_secret["secret"]

    response = _put(tenant, body_without_secret)

    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 2
    assert body["has_secret"] is True
    assert body["model_id"] == "openai/gpt-6.1-sol-2"
    assert _stored_secret(tenant) == STORED_KEY


def test_put_with_a_new_secret_replaces_the_stored_one(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body()).status_code == 200

    response = _put(tenant, _opper_body(secret="sk-replacement-canary"))

    assert response.status_code == 200
    assert _stored_secret(tenant) == "sk-replacement-canary"


def test_switching_to_no_auth_clears_the_stored_secret(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body()).status_code == 200

    response = _put(
        tenant,
        _opper_body(
            preset="ollama",
            base_url="http://localhost:11434/v1",
            auth_mode="none",
            model_id="llama-local",
            reasoning_effort=None,
            secret=None,
        ),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["has_secret"] is False
    assert body["auth_mode"] == "none"
    assert body["data_flow"] == "Prompts and query results go to localhost."
    assert _stored_secret(tenant) is None


def test_switching_auth_mode_requires_a_new_secret(tenant: Tenant) -> None:
    assert _put(tenant, _bedrock_body()).status_code == 200

    # Switching from aws_keys to aws_role clears the keys; switching back
    # to aws_keys without sending keys must not reuse any stored value.
    assert (
        _put(tenant, _bedrock_body(auth_mode="aws_role", aws_keys=None)).status_code
        == 200
    )
    response = _put(tenant, _bedrock_body(aws_keys=None))

    assert response.status_code == 422
    assert response.json()["detail"] == "Enter the AWS keys."


def test_bedrock_aws_keys_are_stored_as_json_and_never_returned(tenant: Tenant) -> None:
    response = _put(
        tenant,
        _bedrock_body(
            aws_keys={
                "access_key_id": "AKIACANARY",
                "secret_access_key": AWS_SECRET_CANARY,
                "session_token": "session-canary",
            }
        ),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "bedrock"
    assert body["preset"] == "bedrock"
    assert body["region"] == "us-east-1"
    assert body["has_secret"] is True
    assert body["label"] == "not_verified"
    assert body["data_flow"] == (
        "Prompts and query results go to Amazon Bedrock in us-east-1, "
        "in the AWS account of the keys saved for this workspace."
    )
    assert AWS_SECRET_CANARY not in response.text
    stored = json.loads(_stored_secret(tenant) or "{}")
    assert stored == {
        "access_key_id": "AKIACANARY",
        "secret_access_key": AWS_SECRET_CANARY,
        "session_token": "session-canary",
    }


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (_opper_body(kind="anthropic"), "Choose a provider kind"),
        (_opper_body(auth_mode="aws_keys"), "does not fit a openai_compatible"),
        (_opper_body(preset="ollama", base_url=None), "Enter the base URL."),
        (
            _opper_body(preset="ollama", base_url="ftp://models.example/v1"),
            "must start with http:// or https://",
        ),
        (_opper_body(model_id="   "), "Enter the model ID."),
        (_opper_body(max_output_tokens=0), "Max output tokens must be a positive"),
        (
            _opper_body(
                prices={
                    "input_per_mtok": -1,
                    "cached_input_per_mtok": None,
                    "output_per_mtok": 1,
                }
            ),
            "Prices must be zero or more.",
        ),
        (_opper_body(secret=None), "Enter the API key."),
        (_opper_body(secret="   "), "Enter the API key."),
        (
            _opper_body(aws_keys={"access_key_id": "a", "secret_access_key": "b"}),
            "Send the API key in secret",
        ),
        (
            _bedrock_body(region=None),
            "Enter the AWS region.",
        ),
        (_bedrock_body(aws_keys=None), "Enter the AWS keys."),
        (
            _bedrock_body(aws_keys=None, secret="sk-wrong-place"),
            "Send AWS keys in aws_keys",
        ),
        (
            _bedrock_body(aws_keys={"access_key_id": " ", "secret_access_key": "b"}),
            "Enter the AWS keys.",
        ),
    ],
)
def test_put_validation_errors_are_plain_422s(
    tenant: Tenant,
    body: dict[str, Any],
    detail: str,
) -> None:
    response = _put(tenant, body)

    assert response.status_code == 422
    assert detail in response.json()["detail"]
    assert run_db(model_providers.get(tenant.workspace_id)) is None


def test_locked_put_returns_409_and_writes_nothing(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    response = _put(tenant, _opper_body())

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "This install's administrator has fixed the model; it can't be changed here."
    )
    assert run_db(model_providers.get(tenant.workspace_id)) is None


def test_audit_payload_records_fields_and_never_the_secret(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body(secret=AUDIT_CANARY)).status_code == 200

    rows = _audit_rows(tenant)

    assert [row["event_type"] for row in rows] == ["model_provider.changed"]
    assert AUDIT_CANARY not in rows[0]["payload"]
    assert STORED_KEY not in rows[0]["payload"]
    payload = json.loads(rows[0]["payload"])
    assert set(payload) == {"changed_fields", "before", "after", "secret_changed"}
    assert payload["secret_changed"] is True
    # The first save from the install default changes the stored price.
    assert "price_input_per_mtok" in payload["changed_fields"]
    assert payload["before"]["price_input_per_mtok"] is None
    assert payload["after"]["price_input_per_mtok"] == 1.25
    assert "secret" not in payload["after"]
    assert payload["after"]["model_id"] == "openai/gpt-6.1-sol"


def test_audit_reports_secret_unchanged_when_omitted(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body()).status_code == 200
    body = _opper_body(model_id="openai/gpt-6.1-sol-2")
    del body["secret"]

    assert _put(tenant, body).status_code == 200

    second = json.loads(_audit_rows(tenant)[-1]["payload"])
    assert second["secret_changed"] is False
    assert second["changed_fields"] == ["model_id"]


def test_concurrent_first_save_is_retried_once_as_an_update(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_upsert = model_providers.upsert
    calls: list[int] = []

    class _Orig(Exception):
        sqlstate = "23505"

    async def racing_upsert(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("INSERT", {}, _Orig("duplicate key"))
        return await real_upsert(*args, **kwargs)

    monkeypatch.setattr(model_providers, "upsert", racing_upsert)

    response = _put(tenant, _opper_body())

    assert response.status_code == 200
    assert len(calls) == 2


def test_concurrent_save_that_keeps_conflicting_returns_409(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Orig(Exception):
        sqlstate = "23505"

    async def always_conflicting(*_args: Any, **_kwargs: Any) -> Any:
        raise IntegrityError("INSERT", {}, _Orig("duplicate key"))

    monkeypatch.setattr(model_providers, "upsert", always_conflicting)

    response = _put(tenant, _opper_body())

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Someone else just saved this setting; reload and try again."
    )


# --- DELETE ------------------------------------------------------------------


def test_delete_returns_to_install_and_audits_the_reset(tenant: Tenant) -> None:
    assert _put(tenant, _opper_body(secret=AUDIT_CANARY)).status_code == 200

    with _client() as client:
        response = client.delete(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "install"
    assert body["has_secret"] is True
    assert body["version"] is None
    assert run_db(model_providers.get(tenant.workspace_id)) is None

    rows = _audit_rows(tenant)
    assert [row["event_type"] for row in rows] == [
        "model_provider.changed",
        "model_provider.reset",
    ]
    assert AUDIT_CANARY not in rows[1]["payload"]
    assert json.loads(rows[1]["payload"])["secret_changed"] is True


def test_delete_without_a_record_is_a_no_op(tenant: Tenant) -> None:
    with _client() as client:
        response = client.delete(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 200
    assert response.json()["source"] == "install"
    assert _audit_rows(tenant) == []


def test_locked_delete_returns_409_and_keeps_the_record(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _put(tenant, _opper_body()).status_code == 200
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    with _client() as client:
        response = client.delete(_url(tenant), headers=tenant.admin_headers())

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "This install's administrator has fixed the model; it can't be changed here."
    )
    assert run_db(model_providers.get(tenant.workspace_id)) is not None


def test_member_cannot_put_delete_or_test(tenant: Tenant) -> None:
    with _client() as client:
        put = client.put(
            _url(tenant), headers=tenant.member_headers(), json=_opper_body()
        )
        delete = client.delete(_url(tenant), headers=tenant.member_headers())
        probe = client.post(
            _url(tenant, "/test"), headers=tenant.member_headers(), json=_opper_body()
        )

    assert put.status_code == 403
    assert delete.status_code == 403
    assert probe.status_code == 403
    assert run_db(model_providers.get(tenant.workspace_id)) is None


# --- POST /test ----------------------------------------------------------------


class _FakeChat:
    def __init__(self, behaviour: str = "tool") -> None:
        self.behaviour = behaviour
        self.calls: list[dict[str, Any]] = []

    @property
    def model_id(self) -> str:
        return "fake-model"

    async def complete(self, **kwargs: Any) -> CompatCompletion:
        self.calls.append(kwargs)
        if self.behaviour == "error":
            raise ModelRequestRejected(f"Provider rejected key {STORED_KEY}")
        if self.behaviour == "hang":
            await asyncio.sleep(3600)
        tool_calls: tuple[CompatToolCall, ...] = ()
        if self.behaviour == "tool":
            tool_calls = (
                CompatToolCall(tool_use_id="t1", name="echo_ok", input={"ok": "yes"}),
            )
        return CompatCompletion(
            text="",
            tool_calls=tool_calls,
            stop_reason="tool_use",
            tokens={"input": 12, "output": 3},
            resolved_model="openai/gpt-6.1-sol-2026-10",
        )


def _use_fake_chat(
    monkeypatch: pytest.MonkeyPatch,
    fake: _FakeChat,
) -> list[ModelConfig]:
    seen: list[ModelConfig] = []

    def builder(config: ModelConfig, _role: object) -> _FakeChat:
        seen.append(config)
        return fake

    monkeypatch.setattr(route, "build_chat_client_for", builder)
    return seen


def test_probe_reports_tool_call_and_records_one_llm_call(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeChat("tool")
    seen = _use_fake_chat(monkeypatch, fake)

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"),
            headers=tenant.admin_headers(),
            json=_opper_body(secret="sk-probe-unsaved"),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["tool_called"] is True
    assert body["model_echo"] == "openai/gpt-6.1-sol-2026-10"
    assert body["error"] is None
    assert isinstance(body["latency_ms"], int)
    assert seen[0].secret == "sk-probe-unsaved"
    call = fake.calls[0]
    assert call["tool_config"]["tools"][0]["toolSpec"]["name"] == "echo_ok"
    assert call["reasoning_effort"] == "low"
    assert run_db(model_providers.get(tenant.workspace_id)) is None

    rows = _llm_call_rows(tenant, "model_provider_test")
    assert len(rows) == 1
    assert rows[0]["error_code"] is None


def test_probe_uses_the_stored_secret_when_omitted(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _put(tenant, _opper_body()).status_code == 200
    seen = _use_fake_chat(monkeypatch, _FakeChat("tool"))
    body = _opper_body()
    del body["secret"]

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"), headers=tenant.admin_headers(), json=body
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert seen[0].secret == STORED_KEY


@pytest.mark.parametrize("operation", ["save", "probe"])
def test_saved_key_is_not_reused_after_a_concurrent_provider_change(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    assert _put(tenant, _opper_body()).status_code == 200
    seen = _use_fake_chat(monkeypatch, _FakeChat("tool"))
    real_get = model_providers.get
    real_upsert = model_providers.upsert
    changed = False

    async def racing_get(workspace_id: uuid.UUID) -> Any:
        nonlocal changed
        record = await real_get(workspace_id)
        if not changed:
            changed = True
            assert record is not None
            draft = route._plan_save(
                route.ModelProviderWriteRequest.model_validate(
                    {**_opper_body(), "base_url": "https://new-provider.example/v1"}
                ),
                record,
                for_test=False,
            ).draft
            await real_upsert(
                workspace_id, draft, secret="new-provider-key", actor_id=None
            )
        return record

    monkeypatch.setattr(model_providers, "get", racing_get)
    body = _opper_body()
    del body["secret"]
    with _client() as client:
        if operation == "save":
            response = client.put(
                _url(tenant), headers=tenant.admin_headers(), json=body
            )
        else:
            response = client.post(
                _url(tenant, "/test"), headers=tenant.admin_headers(), json=body
            )

    if operation == "save":
        assert response.status_code == 409
    else:
        assert response.status_code == 200
        assert response.json()["ok"] is False
    assert seen == []
    saved = run_db(real_get(tenant.workspace_id))
    assert saved is not None
    assert saved.base_url == "https://new-provider.example/v1"


def test_probe_provider_error_is_plain_text_without_the_secret(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fake_chat(monkeypatch, _FakeChat("error"))

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"),
            headers=tenant.admin_headers(),
            json=_opper_body(secret=STORED_KEY),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["tool_called"] is False
    assert body["error"] == "Provider rejected key [redacted]"
    assert STORED_KEY not in response.text
    rows = _llm_call_rows(tenant, "model_provider_test")
    assert [row["error_code"] for row in rows] == ["ModelRequestRejected"]


def test_probe_timeout_returns_ok_false(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fake_chat(monkeypatch, _FakeChat("hang"))
    monkeypatch.setattr(route, "TEST_TIMEOUT_SECONDS", 0.05)

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"),
            headers=tenant.admin_headers(),
            json=_opper_body(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "The model did not answer within 0.05 seconds."
    assert _llm_call_rows(tenant, "model_provider_test")[0]["error_code"] == "timeout"


def test_probe_without_a_tool_call_is_not_ok(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fake_chat(monkeypatch, _FakeChat("none"))

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"), headers=tenant.admin_headers(), json=_opper_body()
        )

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is False
    assert body["tool_called"] is False
    assert body["error"] == "The model answered but did not call the test tool."


def test_probe_build_failure_still_answers(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_builder(_config: ModelConfig, _role: object) -> _FakeChat:
        raise ModelConfigurationError("A base URL is required")

    monkeypatch.setattr(route, "build_chat_client_for", broken_builder)

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"), headers=tenant.admin_headers(), json=_opper_body()
        )

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "base URL" in response.json()["error"]


def test_probe_is_refused_on_a_locked_install(
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    with _client() as client:
        response = client.post(
            _url(tenant, "/test"), headers=tenant.admin_headers(), json=_opper_body()
        )

    assert response.status_code == 409


# --- labels and data-flow copy -------------------------------------------------


@pytest.mark.parametrize(
    ("preset", "base_url", "recipient"),
    [
        ("anthropic", "https://api.anthropic.com/v1", "Anthropic"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "Google"),
        ("anthropic", "https://proxy.example.test/v1", "proxy.example.test"),
        ("gemini", "https://proxy.example.test/openai", "proxy.example.test"),
    ],
)
def test_compatible_preset_round_trip(
    preset: str, base_url: str, recipient: str
) -> None:
    payload = route.ModelProviderWriteRequest(
        kind="openai_compatible",
        preset=preset,
        base_url=base_url,
        auth_mode="api_key",
        secret=STORED_KEY,
        model_id="test-model",
        max_output_tokens=32768,
        strict_tools=False,
        cache_points=False,
    )
    plan = route._plan_save(payload, None, for_test=False)
    assert plan.secret == STORED_KEY
    config = route._config_from_fields(plan.draft, version=1, secret=None)
    label, evidence = label_for(config)
    response = route._response_for(
        config,
        has_secret=True,
        locked=False,
        version=1,
        updated_at=None,
        updated_by_email=None,
        label=label,
        label_evidence=evidence,
    )
    assert response.preset == preset
    assert response.base_url == base_url
    assert response.auth_mode == "api_key"
    assert not response.strict_tools and not response.cache_points
    assert response.label == "not_verified"
    assert response.label_evidence is None
    assert response.data_flow == f"Prompts and query results go to {recipient}."


def test_install_opper_sol_low_is_verified_with_evidence() -> None:
    config = install_model_config()
    label, evidence = label_for(config)

    assert label == "verified"
    assert evidence == SOL_LOW_EVIDENCE
    summary = json.loads((REPO_ROOT / SOL_LOW_EVIDENCE).read_text(encoding="utf-8"))
    assert summary["model_id"] == config.model_id
    assert summary["reasoning_effort"] == config.reasoning_effort


def test_verified_model_evidence_is_a_consistent_public_summary() -> None:
    entries = model_labels.load_verified_models()
    assert entries

    for entry in entries:
        path = REPO_ROOT / entry.evidence
        # Evidence ships with the source: a reviewed file under shared/, never a
        # path into private reports.
        assert entry.evidence.startswith("shared/model-evidence/")
        assert path.is_file()
        summary = json.loads(path.read_text(encoding="utf-8"))

        assert summary["schema_version"] == 1
        assert entry.model_id_pattern.search(summary["model_id"])
        assert summary["reasoning_effort"] == entry.reasoning_effort
        assert summary["limits"]

        scenarios = summary["scenarios"]
        assert len(scenarios) == len(set(scenarios)) > 0
        scenario_dir = REPO_ROOT / summary["scenario_dir"]
        for scenario in scenarios:
            assert (scenario_dir / f"{scenario}.v1.json").is_file(), scenario

        runs = len(scenarios) * summary["repetitions"]
        # Both arms ran: EtchBI and the direct-model control.
        assert set(summary["arms"]) == {"etchbi", "control"}
        for arm in summary["arms"].values():
            assert arm["runs"] == runs
            assert 0 <= arm["completed"] <= arm["runs"]
            assert arm["checks"]
            for counts in arm["checks"].values():
                assert 0 <= counts["passed"] <= counts["scored"] <= runs

        # The label claims accuracy: every completed EtchBI run matched the
        # reference result.
        etchbi = summary["arms"]["etchbi"]
        reference = etchbi["checks"]["result_matches_reference"]
        assert etchbi["completed"] == etchbi["runs"]
        assert reference["scored"] > 0
        assert reference["passed"] == reference["scored"]


def _config(**overrides: Any) -> ModelConfig:
    values: dict[str, Any] = {
        "source": "workspace",
        "kind": "openai_compatible",
        "preset": "opper",
        "base_url": "https://api.opper.ai/v3/compat",
        "region": None,
        "auth_mode": "api_key",
        "model_id": "openai/gpt-6.1-sol",
        "reasoning_effort": "low",
        "max_output_tokens": 32768,
        "strict_tools": True,
        "cache_points": False,
        "extra_request_fields": None,
        "price_input_per_mtok": None,
        "price_cached_input_per_mtok": None,
        "price_output_per_mtok": None,
        "version": 1,
        "secret": None,
    }
    values.update(overrides)
    return ModelConfig(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"model_id": "openai/gpt-6.1-sol", "reasoning_effort": "high"},
        {"model_id": "openai/gpt-6.1-sol-mini"},
        {"preset": "openai", "base_url": "https://api.openai.com/v1"},
        {"preset": None, "base_url": "https://models.example/v1"},
        {
            "kind": "bedrock",
            "preset": "bedrock",
            "base_url": None,
            "region": "us-east-1",
            "auth_mode": "aws_role",
            "model_id": "openai/gpt-6.1-sol",
            "reasoning_effort": None,
        },
    ],
)
def test_labels_are_not_verified_outside_the_benchmarked_configuration(
    overrides: dict[str, Any],
) -> None:
    assert label_for(_config(**overrides)) == ("not_verified", None)


def test_verified_models_file_loads_with_one_sol_low_entry() -> None:
    entries = model_labels.load_verified_models()

    assert len(entries) == 1
    assert entries[0].kind == "openai_compatible"
    assert entries[0].preset == "opper"
    assert entries[0].reasoning_effort == "low"
    assert entries[0].model_id_pattern.search("openai/gpt-6.1-sol")
    assert not entries[0].model_id_pattern.search("openai/gpt-6.1-sol-2")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        (
            {"preset": "opper", "base_url": "https://api.opper.ai/v3/compat"},
            "Prompts and query results go to the Opper gateway, "
            "which forwards them to the model's provider.",
        ),
        (
            {"preset": "openrouter", "base_url": "https://openrouter.ai/api/v1"},
            "Prompts and query results go to OpenRouter, "
            "which forwards them to the model's provider.",
        ),
        (
            {"preset": "openai", "base_url": "https://api.openai.com/v1"},
            "Prompts and query results go to OpenAI.",
        ),
        (
            {
                "preset": "azure_openai",
                "base_url": "https://acme.openai.azure.com/openai/deployments/x",
            },
            "Prompts and query results go to your Azure OpenAI resource at "
            "acme.openai.azure.com.",
        ),
        (
            {"preset": "ollama", "base_url": "http://gpu-box.internal:11434/v1"},
            "Prompts and query results go to gpu-box.internal.",
        ),
        (
            {"preset": "vllm", "base_url": "https://vllm.example.com/v1"},
            "Prompts and query results go to vllm.example.com.",
        ),
        (
            {"preset": None, "base_url": "https://models.example/v1"},
            "Prompts and query results go to models.example.",
        ),
        (
            {"preset": "custom", "base_url": None},
            "Prompts and query results go to the model provider you configured.",
        ),
        (
            {"preset": "someone-new", "base_url": "https://new.example/v1"},
            "Prompts and query results go to new.example.",
        ),
        (
            {
                "kind": "bedrock",
                "preset": "bedrock",
                "base_url": None,
                "region": "eu-west-2",
                "auth_mode": "aws_keys",
                "reasoning_effort": None,
            },
            "Prompts and query results go to Amazon Bedrock in eu-west-2, "
            "in the AWS account of the keys saved for this workspace.",
        ),
    ],
)
def test_data_flow_sentence_names_where_prompts_go(
    overrides: dict[str, Any],
    expected: str,
) -> None:
    assert data_flow_sentence(_config(**overrides)) == expected


def test_data_flow_sentence_for_install_opper_is_the_gateway_sentence() -> None:
    assert data_flow_sentence(install_model_config()) == (
        "Prompts and query results go to the Opper gateway, "
        "which forwards them to the model's provider."
    )


def test_data_flow_sentence_handles_a_missing_host() -> None:
    config = _config(preset="azure_openai", base_url=None)

    assert data_flow_sentence(config) == (
        "Prompts and query results go to your Azure OpenAI resource."
    )


def test_put_response_shape_matches_get(tenant: Tenant) -> None:
    put_body = _put(tenant, _opper_body()).json()
    with _client() as client:
        get_body = client.get(_url(tenant), headers=tenant.admin_headers()).json()

    assert set(put_body) == set(get_body)
    assert isinstance(datetime.fromisoformat(put_body["updated_at"]), datetime)
    assert Decimal(str(put_body["prices"]["input_per_mtok"])) == Decimal("1.25")


def test_changing_the_base_url_needs_the_key_again(tenant: Tenant) -> None:
    custom = _opper_body(preset="custom", base_url="https://one.example/v1")
    assert _put(tenant, custom).status_code == 200

    moved = _opper_body(preset="custom", base_url="https://two.example/v1")
    del moved["secret"]
    response = _put(tenant, moved)

    assert response.status_code == 422
    assert _stored_secret(tenant) == STORED_KEY


def test_same_base_url_keeps_the_stored_key(tenant: Tenant) -> None:
    custom = _opper_body(preset="custom", base_url="https://one.example/v1")
    assert _put(tenant, custom).status_code == 200

    again = _opper_body(
        preset="custom", base_url="https://one.example/v1", model_id="other/model"
    )
    del again["secret"]
    response = _put(tenant, again)

    assert response.status_code == 200
    assert _stored_secret(tenant) == STORED_KEY
