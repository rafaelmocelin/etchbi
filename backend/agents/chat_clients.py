"""Chat client and pricing version for the configured LLM provider.

Every place that builds a chat client goes through here. ``build_chat_client_for``
builds from a resolved ``ModelConfig`` (per workspace); ``build_chat_client``
is the install default. The fake backend never reaches this module on the
production paths; it keeps its own fake clients.
"""

from __future__ import annotations

from backend.agents.bedrock_client import BedrockChatClient
from backend.agents.model_config import (
    ModelConfig,
    aws_credentials,
    install_model_config,
)
from backend.agents.openai_compat_client import OpenAICompatChatClient
from backend.agents.openai_http_client import AuthStyle, OpenAICompatHttpClient
from backend.agents.opper_client import OpperChatClient
from backend.agents.runtime import AgentRole
from backend.observability.cost_tracker import (
    CURRENT_BEDROCK_PRICING_VERSION,
    CURRENT_OPPER_PRICING_VERSION,
    CUSTOM_PRICING_VERSION,
)
from backend.shared.errors import ModelConfigurationError


def build_chat_client_for(
    config: ModelConfig, role: AgentRole
) -> OpenAICompatChatClient:
    if config.kind == "bedrock":
        if not config.model_id:
            raise ModelConfigurationError(
                "ETCHBI_BEDROCK_MODEL_ID is required when ETCHBI_LLM_PROVIDER=bedrock"
            )
        # Every override is passed explicitly, even when empty, so a workspace
        # config never falls back to install settings for keys or options.
        return BedrockChatClient(
            model_id=config.model_id,
            role=role,
            region=config.region,
            credentials=aws_credentials(config) or {},
            max_tokens=config.max_output_tokens,
            cache_points=config.cache_points,
            additional_fields=config.extra_request_fields or {},
        )
    if config.preset == "opper":
        # Opper keeps its preset client: fixed URL, Opper headers and cost
        # parsing. An empty key (no secret stored) makes it refuse to call,
        # rather than fall back to the install key.
        return OpperChatClient(
            model_id=config.model_id,
            role=role,
            api_key=config.secret or "",
            max_tokens=config.max_output_tokens,
            strict_tools=config.strict_tools,
            extra_body=config.extra_request_fields,
        )
    if not config.base_url:
        raise ModelConfigurationError(
            f"A base URL is required for the {config.preset or 'custom'} model provider"
        )
    auth_style: AuthStyle
    if config.preset == "azure_openai":
        auth_style = "api-key"
    elif config.auth_mode == "none":
        auth_style = "none"
    else:
        auth_style = "bearer"
    return OpenAICompatHttpClient(
        model_id=config.model_id,
        role=role,
        url=config.base_url.rstrip("/") + "/chat/completions",
        api_key=config.secret,
        auth_style=auth_style,
        max_tokens=config.max_output_tokens,
        strict_tools=config.strict_tools,
        extra_body=config.extra_request_fields,
        opper=False,
    )


def build_chat_client(role: AgentRole) -> OpenAICompatChatClient:
    return build_chat_client_for(install_model_config(), role)


def pricing_version_for(config: ModelConfig) -> str:
    if config.kind == "bedrock":
        return CURRENT_BEDROCK_PRICING_VERSION
    if config.preset == "opper":
        return CURRENT_OPPER_PRICING_VERSION
    return CUSTOM_PRICING_VERSION


def pricing_version_for_provider() -> str:
    return pricing_version_for(install_model_config())
