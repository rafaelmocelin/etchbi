"""Shared fake model helpers for E2E smoke tests and local development.

When ETCHBI_MODEL_FAKE is enabled (1/true/yes/on), FakeConfiguratorClient
and FakeInsightClient return deterministic tool calls, and the chat route
short-circuits with a scripted fake turn.

All paths still record LLM calls to llm_calls for observability parity.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from backend.observability.cost_tracker import (
    FAKE_MODEL_ID,
    FAKE_PRICING_VERSION,
    record_llm_call,
)


def fake_model_enabled() -> bool:
    """Return True when ETCHBI_MODEL_FAKE is set to a truthy value."""
    return os.getenv("ETCHBI_MODEL_FAKE", "").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def messages_include_tool_results(messages: list[dict[str, Any]]) -> bool:
    """Return True if the last message contains toolResult blocks."""
    if not messages:
        return False
    content = messages[-1].get("content", [])
    if not isinstance(content, list):
        return False
    return any(isinstance(block, dict) and "toolResult" in block for block in content)


async def record_fake_llm_call(
    *,
    workspace_id: str | bytes | int | Any,
    system: list[dict[str, Any]],
    purpose: str,
    conversation_id: str | None,
    tool_calls: list[dict[str, object]],
    output: str | None,
    skill_role: str,
    skill_version: int = 1,
    started_at: datetime,
    turn_id: object | None = None,
    configurator_session_id: object | None = None,
    context_manifest: dict[str, object] | None = None,
    context_policy_version: str | None = None,
) -> None:
    """Record a zero-token LLM call for observability parity in fake mode."""
    system_hash = hashlib.sha256(
        json.dumps(system, sort_keys=True).encode("utf-8")
    ).hexdigest()
    await record_llm_call(
        workspace_id=uuid.UUID(str(workspace_id)),
        conversation_id=uuid.UUID(conversation_id) if conversation_id else None,
        purpose=purpose,
        model_id=FAKE_MODEL_ID,
        pricing_version=FAKE_PRICING_VERSION,
        tokens={
            "input": 0,
            "output": 0,
            "cache_read": 0,
            "cache_write": 0,
        },
        system_prompt_hash=system_hash,
        tool_calls=tool_calls,
        output=output,
        started_at=started_at,
        completed_at=datetime.now(UTC),
        error_code=None,
        skill_role=skill_role,
        skill_version=skill_version,
        turn_id=uuid.UUID(str(turn_id)) if turn_id is not None else None,
        configurator_session_id=(
            uuid.UUID(str(configurator_session_id))
            if configurator_session_id is not None
            else None
        ),
        context_manifest=context_manifest,
        context_policy_version=context_policy_version,
    )
