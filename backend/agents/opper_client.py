"""Opper ZDR Gateway preset of the OpenAI-compatible client.

The transport lives in ``openai_http_client``. This module fixes the Opper
URL, takes the key and project from install settings, and keeps the Insight
and Configurator wiring. Fake model still wins over Opper for hermetic tests.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from typing import Any

import httpx

from backend.agents.fake_runtime import fake_model_enabled
from backend.agents.openai_compat_client import (
    CompatConfiguratorClient,
    CompatInsightClient,
    OpenAICompatChatClient,
)
from backend.agents.openai_http_client import (
    OpenAICompatHttpClient,
    _error_for_body,  # noqa: F401  (re-exported for callers and tests)
    _reasoning_payload,  # noqa: F401  (re-exported for callers and tests)
)
from backend.agents.runtime import AgentRole, function_name_for
from backend.shared.config import get_settings

OPPER_CHAT_URL = "https://api.opper.ai/v3/compat/chat/completions"
QUALITY_MAX_TOKENS = 32_768


def opper_llm_enabled() -> bool:
    if fake_model_enabled():
        return False
    return get_settings().etchbi_llm_provider == "opper"


def opper_quality_model_id() -> str:
    return get_settings().etchbi_opper_model_id


def opper_fast_model_id() -> str:
    return get_settings().etchbi_opper_fast_model_id


class OpperChatClient(OpenAICompatHttpClient):
    """The Opper preset: fixed URL, Opper headers, install key and project."""

    def __init__(
        self,
        *,
        model_id: str | None = None,
        transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
        sleep: Any = None,
        timeout: float | None = None,
        role: AgentRole = AgentRole.INSIGHT,
        rng: random.Random | None = None,
        api_key: str | None = None,
        max_tokens: int | None = None,
        strict_tools: bool = True,
        extra_body: Mapping[str, Any] | None = None,
    ) -> None:
        settings = get_settings()
        # api_key and max_tokens overrides come from a resolved ModelConfig.
        # None keeps the install settings; an empty string means "no key".
        super().__init__(
            model_id=model_id or settings.etchbi_opper_model_id,
            url=OPPER_CHAT_URL,
            max_tokens=max_tokens if max_tokens is not None else QUALITY_MAX_TOKENS,
            role=role,
            api_key=api_key if api_key is not None else settings.opper_api_key,
            auth_style="bearer",
            strict_tools=strict_tools,
            extra_body=extra_body,
            opper=True,
            project_id=settings.opper_project_id,
            transport=transport,
            sleep=sleep,
            timeout=timeout,
            rng=rng,
        )


def _chat_for(role: AgentRole) -> OpenAICompatChatClient:
    # Local import: chat_clients imports this module.
    from backend.agents.chat_clients import build_chat_client

    return build_chat_client(role)


class OpperInsightClient(CompatInsightClient):
    def __init__(
        self,
        workspace_id: Any,
        *,
        role: AgentRole = AgentRole.INSIGHT,
        chat: OpenAICompatChatClient | None = None,
        reasoning_effort: str | None = None,
        **kwargs: Any,
    ) -> None:
        from backend.agents.chat_clients import pricing_version_for_provider

        requested = reasoning_effort or get_settings().etchbi_opper_reasoning_effort
        function_name = kwargs.pop("function_name", None) or function_name_for(role)
        kwargs.setdefault("pricing_version", pricing_version_for_provider())
        super().__init__(
            workspace_id,
            reasoning_effort=requested,
            chat=chat or _chat_for(role),
            function_name=function_name,
            **kwargs,
        )


class OpperConfiguratorClient(CompatConfiguratorClient):
    def __init__(
        self,
        workspace_id: Any,
        configurator_session_id: Any = None,
        **kwargs: Any,
    ) -> None:
        from backend.agents.chat_clients import pricing_version_for_provider

        settings = get_settings()
        kwargs.setdefault("chat", _chat_for(AgentRole.CONFIGURATOR))
        kwargs.setdefault(
            "reasoning_effort",
            settings.etchbi_opper_reasoning_effort,
        )
        kwargs.setdefault("pricing_version", pricing_version_for_provider())
        super().__init__(workspace_id, configurator_session_id, **kwargs)
