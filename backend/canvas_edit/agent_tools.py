"""The bridge between a model tool call and a validated canvas mutation.

This is what replaced the intent router. Editing used to be reached by matching
the user's sentence against hand-written word lists before any model saw it:
`looks_like_report_edit` carried four of them, and on measured cases six of nine
ordinary questions routed into the editor — "compare Q1 and Q2 revenue" among
them, because "compare" was on the list. A word list can only ever grow, and it
was deciding meaning, which is the model's job.

So the tools now sit in the Insight agent's own tool set and the model picks,
exactly as it picks `run_sql`. What arrives here is a *typed* tool call, and
none of it is trusted: `apply_edit` re-resolves the target, rechecks the
caller's authority and re-applies the mutation policy. The model chooses; the
server decides.

The summary shown to the user is composed here rather than by the model. A
sentence claiming a mutation happened has to come from the code that performed
it.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.agents.model_client import CanvasToolOutcome
from backend.canvas_edit.apply import ApplyResult, apply_edit
from backend.storage.dashboards import StoredDashboard

__all__ = [
    "build_canvas_tool_handler",
    "build_memory_tool_handler",
]


def _outcome(result: ApplyResult, *, tool: str | None = None) -> CanvasToolOutcome:
    """Map one apply outcome onto what the user and the model each see."""
    if result.status == "applied":
        summary = result.summary or "Done."
        return CanvasToolOutcome(
            result={
                "status": "applied",
                "summary": summary,
                "undoable": result.undoable,
            },
            markdown=summary,
            # Applied edits end the turn: the change is done and described, and
            # a further model round trip would only paraphrase it.
            terminal=True,
            # Undo points to an existing operation that it reverted; the
            # current assistant turn did not apply or originate that operation.
            operation_id=(
                result.operation_id if tool != "undo_last_operation" else None
            ),
        )

    if result.status == "clarify":
        question = result.clarification or "Which view did you mean?"
        return CanvasToolOutcome(
            result={"status": "clarify", "question": question},
            markdown=question,
            terminal=True,
        )

    if result.status == "denied":
        message = result.summary or (
            "You can look at this report, but you cannot change it."
        )
        return CanvasToolOutcome(
            result={"status": "denied", "reason": message},
            markdown=message,
            terminal=True,
        )

    if result.status == "conflict":
        message = "This report changed while we were talking. Reload it and ask again."
        return CanvasToolOutcome(
            result={"status": "conflict", "reason": message},
            markdown=message,
            terminal=True,
        )

    # `failed` is the one outcome the model can usefully act on: it can pick a
    # different tool or explain itself, so the turn continues.
    message = result.summary or "That change could not be applied."
    return CanvasToolOutcome(
        result={"status": "failed", "reason": message},
        markdown="",
        terminal=False,
    )


def build_canvas_tool_handler(
    *,
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    conversation_id: uuid.UUID,
    can_edit: bool,
    selected_tile_id: str | None,
    utterance: str,
):
    """A handler the Insight loop can call for any canvas tool the model picks."""

    async def handle(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        result = await apply_edit(
            workspace_id,
            dashboard,
            tool=tool,
            arguments=arguments,
            can_edit=can_edit,
            expected_version=dashboard.version,
            selected_tile_id=selected_tile_id,
            utterance=utterance,
            conversation_id=conversation_id,
            source="ai",
        )
        return _outcome(result, tool=tool)

    return handle


def build_memory_tool_handler(
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    semantic_layer_version: str,
    user_content: str,
    user_turn_id: uuid.UUID | None = None,
    user_turn_sequence: int,
    report_id: uuid.UUID | None = None,
):
    """Write or forget typed memory through the same functions as Applied Context."""

    receipted_entry_ids: set[str] = set()

    def repair(
        reason: str, diagnostics: dict[str, Any] | None = None
    ) -> CanvasToolOutcome:
        return CanvasToolOutcome(
            result={"status": "repair_required", "reason": reason},
            terminal=False,
            diagnostics=diagnostics,
        )

    async def handle(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        from backend.context.preferences import MemoryRefused
        from backend.storage.conversation_memory import (
            forget_conversation_memory,
            write_explicit_memory,
        )

        if tool == "record_memory":
            if user_turn_id is None:
                return repair("record_memory requires the current user turn.")
            key = arguments.get("key")
            if not isinstance(key, str) or not key.strip():
                return repair(
                    "record_memory requires a stable slug key such as time-grain."
                )
            supersedes = arguments.get("supersedes_entry_id")
            if isinstance(supersedes, str):
                supersedes = supersedes.strip() or None
            elif supersedes is not None:
                return repair("supersedes_entry_id must be an entry_id string.")
            try:
                saved = await write_explicit_memory(
                    workspace_id,
                    conversation_id,
                    dataset_id=dataset_id,
                    key=key,
                    category=arguments.get("category"),
                    content=str(arguments.get("content") or ""),
                    scope_kind=arguments.get("scope_kind"),
                    user_content=user_content,
                    source_turn_id=str(user_turn_id),
                    source_turn_sequence=user_turn_sequence,
                    semantic_layer_version=semantic_layer_version,
                    actor_id=user_id,
                    report_id=report_id,
                    supersedes_entry_id=supersedes,
                )
            except MemoryRefused as exc:
                if not exc.retryable:
                    # A refused write is the model's information, never the
                    # end of the turn: it goes on to answer or build the
                    # report it was asked for.
                    return CanvasToolOutcome(
                        result={"status": "refused", "reason": str(exc)},
                        terminal=False,
                    )
                return repair(str(exc))
            entry = next(
                (item for item in saved.memory.entries if item.active),
                None,
            )
            if supersedes:
                entry = next(
                    (
                        item
                        for item in saved.memory.entries
                        if item.active and item.supersedes == supersedes
                    ),
                    entry,
                )
            else:
                entry = next(
                    (
                        item
                        for item in reversed(saved.memory.entries)
                        if item.active
                        and item.source_turn_id == str(user_turn_id)
                        and item.category != "artifact"
                    ),
                    entry,
                )
            if entry is None:
                return repair("The memory entry was not stored.")
            already = entry.entry_id in receipted_entry_ids
            receipted_entry_ids.add(entry.entry_id)
            receipt = f"Remembered ({entry.scope_kind}): {entry.content}"
            return CanvasToolOutcome(
                result={
                    "status": "already_recorded" if already else "recorded",
                    "entry_id": entry.entry_id,
                    "key": entry.key,
                    "scope_kind": entry.scope_kind,
                    "trust_level": entry.trust_level,
                    "source_kind": entry.source_kind,
                },
                markdown="" if already else receipt,
                terminal=False,
            )

        if tool == "forget_memory":
            entry_id = arguments.get("entry_id")
            if not isinstance(entry_id, str) or not entry_id.strip():
                return repair(
                    "forget_memory requires entry_id from Selected conversation memory."
                )
            try:
                forgotten = await forget_conversation_memory(
                    workspace_id,
                    conversation_id,
                    entry_id,
                    actor_id=user_id,
                )
            except ValueError as exc:
                return repair(str(exc))
            if forgotten is None:
                return repair("Conversation not found.")
            if forgotten == "version_conflict":
                return repair("Memory was updated concurrently. Retry.")
            return CanvasToolOutcome(
                result={"status": "forgotten", "entry_id": entry_id},
                markdown="Forgotten. It will not be used again.",
                terminal=False,
            )

        return repair(f"Unsupported memory tool: {tool}")

    return handle
