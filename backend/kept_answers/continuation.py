"""Keep continuation: one observation after the first Keep, not a second analysis.

The frontend posts this sentinel as a hidden user turn when Keep creates a
report. The chat route and Insight loop treat that turn as a constrained
response: canvas surface state is visible, mutating construction and edit
tools are not. Memory tools stay so a preference can still be recorded.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from backend.canvas_edit.tools import MEMORY_TOOL_NAMES

# Lockstep with frontend/src/features/conversations/conversationShell.ts
KEEP_CONTINUATION_TEXT = (
    "The kept answer is now on the canvas. Offer at most one relevant "
    "observation or next question. Do not create or apply another "
    "artifact unless asked."
)


def is_keep_continuation(content: str | None) -> bool:
    return (content or "").strip() == KEEP_CONTINUATION_TEXT


def already_keep_continued(prior_turns: Sequence[Any]) -> bool:
    """True when the latest user turn is already the continuation sentinel."""
    for turn in reversed(prior_turns):
        if getattr(turn, "role", None) == "user":
            return is_keep_continuation(getattr(turn, "content", None))
    return False


def continuation_canvas_offer(
    specs: list[dict[str, Any]],
    handler: Any,
    surface_state: str,
    *,
    continuation: bool,
) -> tuple[list[dict[str, Any]], Any, str]:
    """Keep the canvas block and memory tools; drop edit/construction tools."""
    if not continuation:
        return specs, handler, surface_state
    memory_specs = [
        spec
        for spec in specs
        if str(spec.get("toolSpec", {}).get("name", "")) in MEMORY_TOOL_NAMES
    ]
    if not memory_specs:
        return [], None, surface_state

    async def memory_only(tool: str, arguments: dict[str, Any]) -> Any:
        return await handler(tool, arguments)

    return memory_specs, memory_only, surface_state
