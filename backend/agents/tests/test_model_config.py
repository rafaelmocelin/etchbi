"""Model provider resolver: install defaults, workspace records, fingerprints.

Hermetic: no boto3 client, no model call. DB tests use the metadata DB only.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import boto3  # type: ignore[import-untyped]
import pytest
from sqlalchemy import text

from backend.agents.bedrock_client import BedrockChatClient
from backend.agents.chat_clients import build_chat_client_for, pricing_version_for
from backend.agents.configurator import build_configurator_client
from backend.agents.model_client import build_insight_client
from backend.agents.model_config import (
    ModelConfig,
    aws_credentials,
    config_fingerprint,
    install_model_config,
    missing_model_setup,
    model_config_override,
    resolve_model_config,
)
from backend.agents.opper_client import (
    OPPER_CHAT_URL,
    OpperChatClient,
    OpperConfiguratorClient,
    OpperInsightClient,
)
from backend.agents.runtime import AgentRole
from backend.evaluation.arms import control_arm
from backend.observability.cost_tracker import (
    CURRENT_BEDROCK_PRICING_VERSION,
    CURRENT_OPPER_PRICING_VERSION,
    CUSTOM_PRICING_VERSION,
)
from backend.reports.tests.test_build_report import run_db
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import ModelConfigurationError
from backend.storage import model_providers
from backend.storage.model_providers import ModelProviderDraft

OPPER_KEY = "opper-install-key"
INSTALL_AWS_KEY = "AKIAINSTALLKEY"
INSTALL_AWS_SECRET = "install-aws-secret"
INSTALL_SESSION = "install-session-token"
WORKSPACE_OPPER_KEY = "opper-workspace-key-secret"
WORKSPACE_AWS_KEY = "AKIAWORKSPACEKEY"
WORKSPACE_AWS_SECRET = "workspace-aws-secret"


@pytest.fixture(autouse=True)
def _hermetic_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_IGNORE_DOTENV", "1")
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", OPPER_KEY)
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", "openai/install-model")
    monkeypatch.setenv("ETCHBI_OPPER_REASONING_EFFORT", "low")
    monkeypatch.delenv("ETCHBI_BEDROCK_MODEL_ID", raising=False)
    monkeypatch.delenv("BEDROCK_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("BEDROCK_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.delenv("BEDROCK_SESSION_TOKEN", raising=False)
    monkeypatch.delenv("ETCHBI_MODEL_PROVIDER_LOCKED", raising=False)
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    get_settings.cache_clear()

    def no_aws(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("tests must not create a real boto3 client")

    monkeypatch.setattr(boto3, "client", no_aws)
    try:
        yield
    finally:
        get_settings.cache_clear()


def _use_bedrock_install(
    monkeypatch: pytest.MonkeyPatch, *, keys: bool, session: bool = False
) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("ETCHBI_BEDROCK_MODEL_ID", "us.anthropic.install-model-v1:0")
    monkeypatch.setenv("ETCHBI_BEDROCK_MAX_TOKENS", "8192")
    monkeypatch.setenv("ETCHBI_BEDROCK_CACHE_POINTS", "false")
    monkeypatch.setenv(
        "ETCHBI_BEDROCK_ADDITIONAL_FIELDS", '{"thinking": {"type": "x"}}'
    )
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    if keys:
        monkeypatch.setenv("BEDROCK_ACCESS_KEY_ID", INSTALL_AWS_KEY)
        monkeypatch.setenv("BEDROCK_SECRET_ACCESS_KEY", INSTALL_AWS_SECRET)
    if session:
        monkeypatch.setenv("BEDROCK_SESSION_TOKEN", INSTALL_SESSION)
    get_settings.cache_clear()


def _opper_config(**overrides: Any) -> ModelConfig:
    base = ModelConfig(
        source="workspace",
        kind="openai_compatible",
        preset="opper",
        base_url="https://api.opper.example/v2",
        region=None,
        auth_mode="api_key",
        model_id="openai/workspace-model",
        reasoning_effort="medium",
        max_output_tokens=4096,
        strict_tools=True,
        cache_points=False,
        extra_request_fields=None,
        price_input_per_mtok=Decimal("1.250000"),
        price_cached_input_per_mtok=None,
        price_output_per_mtok=Decimal("10.000000"),
        version=3,
        secret=WORKSPACE_OPPER_KEY,
    )
    return dataclasses.replace(base, **overrides)


def _bedrock_config(**overrides: Any) -> ModelConfig:
    base = ModelConfig(
        source="workspace",
        kind="bedrock",
        preset="bedrock",
        base_url=None,
        region="ap-southeast-2",
        auth_mode="aws_keys",
        model_id="us.anthropic.workspace-model-v1:0",
        reasoning_effort=None,
        max_output_tokens=12000,
        strict_tools=True,
        cache_points=False,
        extra_request_fields={"thinking": {"type": "enabled"}},
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
        version=2,
        secret=json.dumps(
            {
                "access_key_id": WORKSPACE_AWS_KEY,
                "secret_access_key": WORKSPACE_AWS_SECRET,
            }
        ),
    )
    return dataclasses.replace(base, **overrides)


# --- install defaults -------------------------------------------------------


def test_install_opper_config_comes_from_settings() -> None:
    config = install_model_config()

    assert config.source == "install"
    assert config.kind == "openai_compatible"
    assert config.preset == "opper"
    assert config.base_url == OPPER_CHAT_URL.removesuffix("/chat/completions")
    assert config.auth_mode == "api_key"
    assert config.secret == OPPER_KEY
    assert config.model_id == "openai/install-model"
    assert config.reasoning_effort == "low"
    assert config.max_output_tokens == 32768
    assert config.strict_tools is True
    assert config.cache_points is False
    assert config.version is None
    assert repr(config).count(OPPER_KEY) == 0


def test_install_bedrock_with_keys_uses_aws_keys_and_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=True, session=True)

    config = install_model_config()

    assert config.kind == "bedrock"
    assert config.preset == "bedrock"
    assert config.auth_mode == "aws_keys"
    assert config.region == "eu-west-2"
    assert config.model_id == "us.anthropic.install-model-v1:0"
    assert config.reasoning_effort is None
    assert config.max_output_tokens == 8192
    assert config.cache_points is False
    assert config.extra_request_fields == {"thinking": {"type": "x"}}
    assert aws_credentials(config) == {
        "access_key_id": INSTALL_AWS_KEY,
        "secret_access_key": INSTALL_AWS_SECRET,
        "session_token": INSTALL_SESSION,
    }
    assert INSTALL_AWS_SECRET not in repr(config)
    assert INSTALL_AWS_KEY not in repr(config)


def test_install_bedrock_without_keys_uses_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=False)

    config = install_model_config()

    assert config.auth_mode == "aws_role"
    assert config.secret is None
    assert config.extra_request_fields == {"thinking": {"type": "x"}}
    assert aws_credentials(config) is None


def test_install_bedrock_without_fields_has_no_extra_request_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=False)
    monkeypatch.setenv("ETCHBI_BEDROCK_ADDITIONAL_FIELDS", "")
    get_settings.cache_clear()

    assert install_model_config().extra_request_fields is None


def test_aws_credentials_is_none_for_api_key_configs() -> None:
    assert aws_credentials(_opper_config()) is None


def test_repr_never_shows_the_secret() -> None:
    config = _opper_config()

    assert WORKSPACE_OPPER_KEY not in repr(config)
    assert config.secret == WORKSPACE_OPPER_KEY


# --- resolver (metadata DB) -------------------------------------------------


def _draft(**overrides: object) -> ModelProviderDraft:
    values: dict[str, object] = {
        "kind": "openai_compatible",
        "preset": "opper",
        "base_url": "https://api.opper.example/v2",
        "region": None,
        "auth_mode": "api_key",
        "model_id": "openai/workspace-model",
        "reasoning_effort": "medium",
        "max_output_tokens": 4096,
        "strict_tools": True,
        "cache_points": False,
        "extra_request_fields": None,
        "price_input_per_mtok": Decimal("1.250000"),
        "price_cached_input_per_mtok": None,
        "price_output_per_mtok": Decimal("10.000000"),
    }
    values.update(overrides)
    return ModelProviderDraft(**values)  # type: ignore[arg-type]


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Model config', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"mc-{workspace_id.hex[:10]}"},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        await session.commit()


def test_resolve_without_record_returns_install() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> ModelConfig:
        await _seed_workspace(workspace_id)
        try:
            return await resolve_model_config(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    config = run_db(scenario())

    assert config.source == "install"
    assert config.model_id == "openai/install-model"


def test_resolve_with_record_returns_workspace_with_decrypted_secret() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> ModelConfig:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _draft(),
                secret=WORKSPACE_OPPER_KEY,
                actor_id=None,
            )
            return await resolve_model_config(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    config = run_db(scenario())

    assert config.source == "workspace"
    assert config.kind == "openai_compatible"
    assert config.model_id == "openai/workspace-model"
    assert config.reasoning_effort == "medium"
    assert config.max_output_tokens == 4096
    assert config.price_input_per_mtok == Decimal("1.250000")
    assert config.version == 1
    assert config.secret == WORKSPACE_OPPER_KEY


def test_resolve_rejects_credentials_from_a_concurrent_provider_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    real_get = model_providers.get

    async def racing_get(workspace_id: uuid.UUID) -> Any:
        record = await real_get(workspace_id)
        await model_providers.upsert(
            workspace_id,
            _draft(base_url="https://new-provider.example/v1"),
            secret="new-provider-key",
            actor_id=None,
        )
        return record

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _draft(),
                secret=WORKSPACE_OPPER_KEY,
                actor_id=None,
            )
            monkeypatch.setattr(model_providers, "get", racing_get)
            with pytest.raises(ModelConfigurationError, match="changed"):
                await resolve_model_config(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_resolve_with_bedrock_record_keeps_aws_credentials_in_secret() -> None:
    workspace_id = uuid.uuid4()
    credentials = json.dumps(
        {"access_key_id": WORKSPACE_AWS_KEY, "secret_access_key": WORKSPACE_AWS_SECRET}
    )

    async def scenario() -> ModelConfig:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _draft(
                    kind="bedrock",
                    preset="bedrock",
                    base_url=None,
                    region="ap-southeast-2",
                    auth_mode="aws_keys",
                    model_id="us.anthropic.workspace-model-v1:0",
                    reasoning_effort=None,
                    cache_points=True,
                    extra_request_fields={"thinking": {"type": "enabled"}},
                ),
                secret=credentials,
                actor_id=None,
            )
            return await resolve_model_config(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    config = run_db(scenario())

    assert config.kind == "bedrock"
    assert config.region == "ap-southeast-2"
    assert aws_credentials(config) == {
        "access_key_id": WORKSPACE_AWS_KEY,
        "secret_access_key": WORKSPACE_AWS_SECRET,
    }
    assert WORKSPACE_AWS_SECRET not in repr(config)


def test_locked_install_ignores_workspace_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    async def scenario() -> ModelConfig:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _draft(),
                secret=WORKSPACE_OPPER_KEY,
                actor_id=None,
            )
            return await resolve_model_config(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    config = run_db(scenario())

    assert config.source == "install"
    assert config.secret == OPPER_KEY
    assert config.model_id == "openai/install-model"


def test_override_wins_inside_the_block_and_resets_after() -> None:
    workspace_id = uuid.uuid4()
    override = _opper_config(model_id="openai/checked-candidate")

    async def scenario() -> tuple[ModelConfig, ModelConfig]:
        await _seed_workspace(workspace_id)
        try:
            with model_config_override(override):
                inside = await resolve_model_config(workspace_id)
            after = await resolve_model_config(workspace_id)
            return inside, after
        finally:
            await _cleanup_workspace(workspace_id)

    inside, after = run_db(scenario())

    assert inside is override
    assert after.source == "install"
    assert after.model_id == "openai/install-model"


# --- fingerprint -------------------------------------------------------------


def test_fingerprint_ignores_secret_version_source_and_prices() -> None:
    base = _opper_config()
    changed = dataclasses.replace(
        base,
        secret="another-secret",
        version=99,
        source="install",
        price_input_per_mtok=Decimal("9.000000"),
        price_output_per_mtok=None,
    )

    assert config_fingerprint(changed) == config_fingerprint(base)


def test_fingerprint_changes_with_model_behaviour_fields() -> None:
    base = _opper_config()
    fingerprints = {
        config_fingerprint(base),
        config_fingerprint(dataclasses.replace(base, model_id="openai/other")),
        config_fingerprint(dataclasses.replace(base, reasoning_effort="high")),
        config_fingerprint(
            dataclasses.replace(base, base_url="https://elsewhere.example/v1")
        ),
        config_fingerprint(dataclasses.replace(base, max_output_tokens=2048)),
        config_fingerprint(dataclasses.replace(base, strict_tools=False)),
    }

    assert len(fingerprints) == 6


def test_fingerprint_is_sha256_hex() -> None:
    value = config_fingerprint(_bedrock_config())

    assert len(value) == 64
    assert all(char in "0123456789abcdef" for char in value)


# --- chat clients from a config ---------------------------------------------


def test_bedrock_config_builds_bedrock_client_with_its_own_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=True, session=True)

    chat = build_chat_client_for(_bedrock_config(), AgentRole.INSIGHT)

    assert isinstance(chat, BedrockChatClient)
    assert chat.model_id == "us.anthropic.workspace-model-v1:0"
    assert chat._runtime_client is None
    assert chat._max_tokens == 12000
    assert chat._cache_points is False
    assert chat._additional_fields == {"thinking": {"type": "enabled"}}
    kwargs = chat._client_kwargs
    assert kwargs["region_name"] == "ap-southeast-2"
    assert kwargs["aws_access_key_id"] == WORKSPACE_AWS_KEY
    assert kwargs["aws_secret_access_key"] == WORKSPACE_AWS_SECRET
    # The install session token must not leak into a workspace's keys.
    assert "aws_session_token" not in kwargs


def test_bedrock_aws_role_config_sends_no_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=True, session=True)
    config = _bedrock_config(auth_mode="aws_role", secret=None)

    chat = build_chat_client_for(config, AgentRole.CONFIGURATOR)

    assert isinstance(chat, BedrockChatClient)
    kwargs = chat._client_kwargs
    assert "aws_access_key_id" not in kwargs
    assert "aws_secret_access_key" not in kwargs
    assert "aws_session_token" not in kwargs
    assert kwargs["region_name"] == "ap-southeast-2"


def test_bedrock_install_config_builds_same_client_as_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock_install(monkeypatch, keys=True, session=True)

    chat = build_chat_client_for(install_model_config(), AgentRole.INSIGHT)

    assert isinstance(chat, BedrockChatClient)
    assert chat._max_tokens == 8192
    assert chat._cache_points is False
    assert chat._additional_fields == {"thinking": {"type": "x"}}
    assert chat._client_kwargs["aws_session_token"] == INSTALL_SESSION


def test_opper_config_builds_opper_client_with_its_key_model_and_tokens() -> None:
    config = _opper_config(max_output_tokens=4096)

    chat = build_chat_client_for(config, AgentRole.CONFIGURATOR)

    assert isinstance(chat, OpperChatClient)
    assert chat.model_id == "openai/workspace-model"
    assert chat._token == WORKSPACE_OPPER_KEY
    assert chat._max_tokens == 4096
    assert chat._role == AgentRole.CONFIGURATOR


def test_opper_config_without_secret_does_not_fall_back_to_install_key() -> None:
    chat = build_chat_client_for(_opper_config(secret=None), AgentRole.INSIGHT)

    assert isinstance(chat, OpperChatClient)
    assert chat._token == ""


def test_install_opper_client_keeps_quality_max_tokens() -> None:
    chat = build_chat_client_for(install_model_config(), AgentRole.INSIGHT)

    assert isinstance(chat, OpperChatClient)
    assert chat._token == OPPER_KEY
    assert chat._max_tokens == 32768


# --- pricing version --------------------------------------------------------


def test_pricing_version_for_each_kind() -> None:
    assert pricing_version_for(_bedrock_config()) == CURRENT_BEDROCK_PRICING_VERSION
    assert pricing_version_for(_opper_config()) == CURRENT_OPPER_PRICING_VERSION
    assert pricing_version_for(_opper_config(preset="openai")) == CUSTOM_PRICING_VERSION
    assert pricing_version_for(_opper_config(preset="custom")) == CUSTOM_PRICING_VERSION


# --- call sites: the resolved config drives every workspace-scoped model call --


def _bedrock_record_draft() -> ModelProviderDraft:
    return _draft(
        kind="bedrock",
        preset="bedrock",
        base_url=None,
        region="ap-southeast-2",
        auth_mode="aws_keys",
        model_id="us.anthropic.workspace-model-v1:0",
        reasoning_effort=None,
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
    )


def _workspace_aws_credentials() -> str:
    return json.dumps(
        {
            "access_key_id": WORKSPACE_AWS_KEY,
            "secret_access_key": WORKSPACE_AWS_SECRET,
        }
    )


def test_bedrock_record_drives_its_workspace_and_install_stays_opper() -> None:
    bedrock_ws = uuid.uuid4()
    install_ws = uuid.uuid4()

    async def scenario() -> tuple[Any, Any, Any, Any]:
        await _seed_workspace(bedrock_ws)
        await _seed_workspace(install_ws)
        try:
            await model_providers.upsert(
                bedrock_ws,
                _bedrock_record_draft(),
                secret=_workspace_aws_credentials(),
                actor_id=None,
            )
            return (
                await build_insight_client(bedrock_ws),
                await build_configurator_client(bedrock_ws),
                await build_insight_client(install_ws),
                await build_configurator_client(install_ws),
            )
        finally:
            await _cleanup_workspace(bedrock_ws)
            await _cleanup_workspace(install_ws)

    insight, configurator, install_insight, install_configurator = run_db(scenario())

    # Building a Bedrock client never reaches boto3 (the autouse fixture forbids it).
    assert isinstance(insight, OpperInsightClient)
    assert isinstance(insight._chat, BedrockChatClient)
    assert insight._chat.model_id == "us.anthropic.workspace-model-v1:0"
    assert insight._pricing_version == CURRENT_BEDROCK_PRICING_VERSION
    assert insight._reasoning_effort == "none"
    assert isinstance(configurator, OpperConfiguratorClient)
    assert isinstance(configurator._chat, BedrockChatClient)
    assert configurator._pricing_version == CURRENT_BEDROCK_PRICING_VERSION
    assert configurator._reasoning_effort == "none"

    assert isinstance(install_insight, OpperInsightClient)
    assert isinstance(install_insight._chat, OpperChatClient)
    assert install_insight._chat.model_id == "openai/install-model"
    assert install_insight._pricing_version == CURRENT_OPPER_PRICING_VERSION
    assert install_insight._reasoning_effort == "low"
    assert isinstance(install_configurator, OpperConfiguratorClient)
    assert isinstance(install_configurator._chat, OpperChatClient)


def test_locked_install_builds_install_clients_despite_a_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "true")
    get_settings.cache_clear()

    async def scenario() -> Any:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _bedrock_record_draft(),
                secret=_workspace_aws_credentials(),
                actor_id=None,
            )
            return await build_insight_client(workspace_id)
        finally:
            await _cleanup_workspace(workspace_id)

    insight = run_db(scenario())

    assert isinstance(insight._chat, OpperChatClient)
    assert insight._chat.model_id == "openai/install-model"
    assert insight._pricing_version == CURRENT_OPPER_PRICING_VERSION


def test_control_arm_chat_comes_from_the_workspace_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    stored = SimpleNamespace(
        id=dataset_id,
        connection_id=uuid.uuid4(),
        schema_version="v1",
        latest_data_date=None,
        latest_data_date_computed_at=None,
        schema_name="gold",
        table_name="daily_kpis",
        semantic_layer={},
        profiling={},
    )

    async def fake_get(_workspace_id: uuid.UUID, _dataset_id: uuid.UUID) -> Any:
        return stored

    monkeypatch.setattr(control_arm.storage_datasets, "get", fake_get)

    async def scenario() -> Any:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id,
                _bedrock_record_draft(),
                secret=_workspace_aws_credentials(),
                actor_id=None,
            )
            return await control_arm.build_control_dependencies(
                dataset_id, workspace_id
            )
        finally:
            await _cleanup_workspace(workspace_id)

    _knowledge, _pool, chat, config = run_db(scenario())

    assert isinstance(chat, BedrockChatClient)
    assert chat.model_id == "us.anthropic.workspace-model-v1:0"
    assert config.source == "workspace"
    assert config.reasoning_effort is None


def test_model_setup_hint_respects_workspace_boundaries_locks_and_role_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace)
        try:
            assert await missing_model_setup(workspace) is None
            monkeypatch.delenv("OPPER_API_KEY")
            get_settings.cache_clear()
            assert await missing_model_setup(workspace) == "workspace"
            with model_config_override(_opper_config()):
                assert await missing_model_setup(workspace) is None
            await model_providers.upsert(
                workspace, _draft(auth_mode="none"), secret=None, actor_id=None
            )
            assert await missing_model_setup(workspace) is None
            assert await missing_model_setup(uuid.uuid4()) == "workspace"
            monkeypatch.setenv("ETCHBI_MODEL_PROVIDER_LOCKED", "1")
            get_settings.cache_clear()
            assert await missing_model_setup(workspace) == "installation"
            _use_bedrock_install(monkeypatch, keys=False)
            assert await missing_model_setup(workspace) is None
        finally:
            await _cleanup_workspace(workspace)

    run_db(scenario())
