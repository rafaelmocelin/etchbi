"""Provider-neutral model runtime: roles, envelopes, and Opper-only production.

Slice 1 owns transport identity, tracing, retries, and privacy. Context
compilation stays in ``backend/context`` (Slice 2).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Literal

from backend.shared.config import get_settings
from backend.shared.errors import ModelConfigurationError

TRANSIENT_RETRIES = 2
MAX_ATTEMPTS = TRANSIENT_RETRIES + 1
PUBLIC_MODEL_ERROR = "EtchBI couldn't complete this request. Please try again."
_RETRY_AFTER_SECONDS = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*$")


class AgentRole(StrEnum):
    INSIGHT = "insight"
    CONFIGURATOR = "configurator"


FUNCTION_NAMES: dict[AgentRole, str] = {
    AgentRole.INSIGHT: "etchbi.insight",
    AgentRole.CONFIGURATOR: "etchbi.configurator",
}

ROLE_DEADLINES_SECONDS: dict[AgentRole, float] = {
    AgentRole.INSIGHT: 120.0,
    AgentRole.CONFIGURATOR: 180.0,
}

LlmBackend = Literal["fake", "opper", "bedrock"]


def function_name_for(role: AgentRole) -> str:
    return FUNCTION_NAMES[role]


def deadline_for(role: AgentRole) -> float:
    return ROLE_DEADLINES_SECONDS[role]


def llm_backend() -> LlmBackend:
    from backend.agents.fake_runtime import fake_model_enabled

    if fake_model_enabled():
        return "fake"
    provider = get_settings().etchbi_llm_provider
    if provider == "bedrock":
        return "bedrock"
    if provider != "opper":
        raise ModelConfigurationError("ETCHBI_LLM_PROVIDER must be opper or bedrock.")
    return "opper"


def production_model_id(*, fast: bool = False) -> str:
    settings = get_settings()
    if fast:
        return settings.etchbi_opper_fast_model_id
    return settings.etchbi_opper_model_id


def parse_retry_after(header: str | None) -> float | None:
    if not header:
        return None
    match = _RETRY_AFTER_SECONDS.match(header)
    if match is None:
        return None
    return min(30.0, max(0.0, float(match.group(1))))


def retry_delay_seconds(
    attempt: int,
    *,
    retry_after: float | None = None,
    rng: random.Random | None = None,
) -> float:
    if retry_after is not None:
        return retry_after
    source = rng or random.Random()
    base = min(8.0, 2.0**attempt)
    return base * (0.5 + source.random())


def opper_tags(
    *,
    project_id: str | None,
    workspace_id: str | None = None,
    purpose: str | None = None,
    role: AgentRole | None = None,
) -> str:
    parts: list[str] = []
    if project_id:
        parts.append(f"project:{project_id}")
    if workspace_id:
        parts.append(f"workspace:{workspace_id}")
    if purpose:
        parts.append(f"purpose:{purpose}")
    if role is not None:
        parts.append(f"role:{role.value}")
    return ",".join(parts[:8])


def output_digest(output: str | None) -> str | None:
    if not output:
        return None
    return hashlib.sha256(output.encode("utf-8")).hexdigest()


def tool_call_digest(tool_calls: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    names: list[dict[str, str]] = []
    for call in tool_calls:
        name = call.get("name") or call.get("tool")
        if name:
            names.append({"name": str(name)})
    return names


def strip_reasoning_blocks(content: Sequence[Any]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if "reasoningContent" in block:
            continue
        cleaned.append(block)
    return cleaned


def hash_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
