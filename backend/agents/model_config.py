"""Resolve the model provider config for a workspace (ADR 0027).

Every workspace-scoped model call resolves a ``ModelConfig`` first. The config
is the workspace's own record when one exists and the install is not locked;
otherwise it is the install default built from the environment.

Nothing here is cached across requests, so a change to a record applies to the
next call.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, cast

from backend.agents.fake_runtime import fake_model_enabled
from backend.agents.opper_client import OPPER_CHAT_URL, QUALITY_MAX_TOKENS
from backend.shared.config import Settings, get_settings
from backend.storage import model_providers

ConfigSource = Literal["workspace", "install"]
ConfigKind = Literal["openai_compatible", "bedrock"]

# Chat endpoint minus its path suffix, e.g. https://api.opper.ai/v3/compat.
OPPER_BASE_URL = OPPER_CHAT_URL.removesuffix("/chat/completions")


@dataclass(frozen=True)
class ModelConfig:
    source: ConfigSource
    kind: ConfigKind
    preset: str | None
    base_url: str | None
    region: str | None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None
    max_output_tokens: int
    strict_tools: bool
    cache_points: bool
    extra_request_fields: dict[str, Any] | None
    price_input_per_mtok: Decimal | None
    price_cached_input_per_mtok: Decimal | None
    price_output_per_mtok: Decimal | None
    version: int | None
    # Plaintext API key, or JSON AWS credentials when auth_mode is "aws_keys".
    # Hidden from repr and excluded from equality.
    secret: str | None = field(default=None, repr=False, compare=False)

    @property
    def prices(self) -> tuple[Decimal | None, Decimal | None, Decimal | None] | None:
        """(input, cached input, output) per million tokens, for unreported cost."""
        return (
            self.price_input_per_mtok,
            self.price_cached_input_per_mtok,
            self.price_output_per_mtok,
        )


def aws_credentials(config: ModelConfig) -> dict[str, str] | None:
    """Parse the stored AWS keys. None unless auth_mode is ``aws_keys``."""
    if config.auth_mode != "aws_keys" or not config.secret:
        return None
    parsed = json.loads(config.secret)
    if not isinstance(parsed, dict):
        raise ValueError("Stored AWS credentials must be a JSON object")
    return {str(name): str(value) for name, value in parsed.items()}


def install_model_config() -> ModelConfig:
    """The install default, from the environment (today's behaviour)."""
    settings = get_settings()
    if settings.etchbi_llm_provider == "bedrock":
        return _install_bedrock_config(settings)
    return ModelConfig(
        source="install",
        kind="openai_compatible",
        preset="opper",
        base_url=OPPER_BASE_URL,
        region=None,
        auth_mode="api_key",
        model_id=settings.etchbi_opper_model_id,
        reasoning_effort=settings.etchbi_opper_reasoning_effort,
        max_output_tokens=QUALITY_MAX_TOKENS,
        strict_tools=True,
        cache_points=False,
        extra_request_fields=None,
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
        version=None,
        secret=settings.opper_api_key,
    )


def _install_bedrock_config(settings: Settings) -> ModelConfig:
    access_key = settings.bedrock_access_key_id
    secret_key = settings.bedrock_secret_access_key
    if access_key and secret_key:
        auth_mode = "aws_keys"
        credentials: dict[str, str] = {
            "access_key_id": access_key,
            "secret_access_key": secret_key,
        }
        if settings.bedrock_session_token:
            credentials["session_token"] = settings.bedrock_session_token
        secret: str | None = json.dumps(credentials)
    else:
        auth_mode = "aws_role"
        secret = None
    extra = settings.etchbi_bedrock_additional_fields
    return ModelConfig(
        source="install",
        kind="bedrock",
        preset="bedrock",
        base_url=None,
        region=settings.aws_region,
        auth_mode=auth_mode,
        model_id=settings.etchbi_bedrock_model_id or "",
        reasoning_effort=None,
        max_output_tokens=settings.etchbi_bedrock_max_tokens,
        strict_tools=True,
        cache_points=settings.etchbi_bedrock_cache_points,
        extra_request_fields=json.loads(extra) if extra.strip() else None,
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
        version=None,
        secret=secret,
    )


# Internal only: set by callers that already hold a config (MP-6a model checks).
# Never set from request input.
_override: ContextVar[ModelConfig | None] = ContextVar(
    "model_config_override", default=None
)


@contextmanager
def model_config_override(config: ModelConfig) -> Iterator[None]:
    token = _override.set(config)
    try:
        yield
    finally:
        _override.reset(token)


type ModelSetup = Literal["workspace", "installation"]


async def missing_model_setup(workspace_id: uuid.UUID) -> ModelSetup | None:
    """Identify missing configuration without probing a provider or loading saved keys.

    Configured accounts can still lose access or run out of quota.
    Bedrock can use the runtime's IAM role without static keys.
    """
    if _override.get() is not None or fake_model_enabled():
        return None
    settings = get_settings()
    if settings.etchbi_llm_provider == "bedrock":
        if settings.etchbi_bedrock_model_id and settings.aws_region:
            return None
    elif settings.opper_api_key and settings.etchbi_opper_model_id:
        return None
    if settings.etchbi_model_provider_locked:
        return "installation"
    return None if await model_providers.is_configured(workspace_id) else "workspace"


async def resolve_model_config(workspace_id: uuid.UUID) -> ModelConfig:
    override = _override.get()
    if override is not None:
        return override
    if get_settings().etchbi_model_provider_locked:
        return install_model_config()

    record = await model_providers.get(workspace_id)
    if record is None:
        return install_model_config()

    secret = (
        await model_providers.decrypt_secret(workspace_id, expected=record)
        if record.has_secret
        else None
    )
    return ModelConfig(
        source="workspace",
        kind=cast(ConfigKind, record.kind),
        preset=record.preset,
        base_url=record.base_url,
        region=record.region,
        auth_mode=record.auth_mode,
        model_id=record.model_id,
        reasoning_effort=record.reasoning_effort,
        max_output_tokens=record.max_output_tokens,
        strict_tools=record.strict_tools,
        cache_points=record.cache_points,
        extra_request_fields=record.extra_request_fields,
        price_input_per_mtok=record.price_input_per_mtok,
        price_cached_input_per_mtok=record.price_cached_input_per_mtok,
        price_output_per_mtok=record.price_output_per_mtok,
        version=record.version,
        secret=secret,
    )


def config_fingerprint(config: ModelConfig) -> str:
    """Stable hash of every field that changes model behaviour. No secret."""
    payload: Mapping[str, Any] = {
        "kind": config.kind,
        "preset": config.preset,
        "base_url": config.base_url,
        "region": config.region,
        "model_id": config.model_id,
        "reasoning_effort": config.reasoning_effort,
        "max_output_tokens": config.max_output_tokens,
        "strict_tools": config.strict_tools,
        "cache_points": config.cache_points,
        "extra_request_fields": config.extra_request_fields,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
