"""Provider selection for chat clients: hermetic, no AWS and no Opper calls."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import boto3  # type: ignore[import-untyped]
import pytest

from backend.agents.bedrock_client import BedrockChatClient
from backend.agents.chat_clients import build_chat_client, pricing_version_for_provider
from backend.agents.configurator import build_configurator_client
from backend.agents.model_client import build_insight_client
from backend.agents.opper_client import (
    OpperChatClient,
    OpperConfiguratorClient,
    OpperInsightClient,
)
from backend.agents.runtime import AgentRole
from backend.observability.cost_tracker import (
    CURRENT_BEDROCK_PRICING_VERSION,
    CURRENT_OPPER_PRICING_VERSION,
)
from backend.shared.config import get_settings
from backend.shared.errors import ModelConfigurationError

BEDROCK_MODEL_ID = "us.anthropic.claude-sonnet-5-5-v1:0"
OPPER_MODEL_ID = "openai/test-chat-model"


@pytest.fixture(autouse=True)
def _no_aws_and_no_fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", OPPER_MODEL_ID)
    monkeypatch.delenv("ETCHBI_BEDROCK_MODEL_ID", raising=False)
    get_settings.cache_clear()

    def no_aws(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("tests must not create a real boto3 client")

    monkeypatch.setattr(boto3, "client", no_aws)
    try:
        yield
    finally:
        get_settings.cache_clear()


def _use_provider(monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", provider)
    get_settings.cache_clear()


def _use_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_provider(monkeypatch, "bedrock")
    monkeypatch.setenv("ETCHBI_BEDROCK_MODEL_ID", BEDROCK_MODEL_ID)
    get_settings.cache_clear()


def test_opper_provider_builds_opper_chat_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_provider(monkeypatch, "opper")

    chat = build_chat_client(AgentRole.CONFIGURATOR)

    assert isinstance(chat, OpperChatClient)
    assert chat.model_id == OPPER_MODEL_ID
    assert chat._role == AgentRole.CONFIGURATOR
    assert pricing_version_for_provider() == CURRENT_OPPER_PRICING_VERSION


def test_bedrock_provider_builds_bedrock_chat_client_lazily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_bedrock(monkeypatch)

    chat = build_chat_client(AgentRole.CONFIGURATOR)

    assert isinstance(chat, BedrockChatClient)
    assert chat.model_id == BEDROCK_MODEL_ID
    assert chat._role == AgentRole.CONFIGURATOR
    # Building the client must not reach boto3; the runtime client is lazy.
    assert chat._runtime_client is None
    assert pricing_version_for_provider() == CURRENT_BEDROCK_PRICING_VERSION


def test_bedrock_without_model_id_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_provider(monkeypatch, "bedrock")

    with pytest.raises(ModelConfigurationError, match="ETCHBI_BEDROCK_MODEL_ID"):
        build_chat_client(AgentRole.INSIGHT)


def test_insight_and_configurator_clients_use_bedrock_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uuid

    _use_bedrock(monkeypatch)
    workspace_id = uuid.uuid4()

    insight = asyncio.run(build_insight_client(workspace_id))
    configurator = asyncio.run(build_configurator_client(workspace_id))

    assert isinstance(insight, OpperInsightClient)
    assert isinstance(insight._chat, BedrockChatClient)
    assert insight._pricing_version == CURRENT_BEDROCK_PRICING_VERSION
    assert isinstance(configurator, OpperConfiguratorClient)
    assert isinstance(configurator._chat, BedrockChatClient)
    assert configurator._pricing_version == CURRENT_BEDROCK_PRICING_VERSION


def test_insight_and_configurator_clients_keep_opper_under_opper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uuid

    _use_provider(monkeypatch, "opper")
    workspace_id = uuid.uuid4()

    insight = asyncio.run(build_insight_client(workspace_id))
    configurator = asyncio.run(build_configurator_client(workspace_id))

    assert isinstance(insight, OpperInsightClient)
    assert isinstance(insight._chat, OpperChatClient)
    assert insight._chat.model_id == OPPER_MODEL_ID
    assert insight._pricing_version == CURRENT_OPPER_PRICING_VERSION
    assert isinstance(configurator, OpperConfiguratorClient)
    assert isinstance(configurator._chat, OpperChatClient)
    assert configurator._pricing_version == CURRENT_OPPER_PRICING_VERSION
