"""Configurator agent loop controller (Phase 1, Slice 6).

ConfiguratorLoopController orchestrates the Sonnet-backed clarification session:
  - Assembles a three-layer prompt (skill + dataset context) on each turn.
  - Dispatches three tools: run_profile_query, ask_clarification,
    finalize_semantic_layer.
  - Uses a high runaway-turn guard; partial progress saved via try/finally.
  - Emits TypedSSEEvent to an async event_sink for downstream SSE streaming.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import sqlalchemy as sa
from pydantic import ValidationError

from backend.agents.fake_runtime import (
    messages_include_tool_results,
    record_fake_llm_call,
)
from backend.agents.runtime import llm_backend, strip_reasoning_blocks
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.context.prompt import (
    CompiledContext,
    ConfiguratorContextRequest,
    apply_compiled_manifest,
    compile_configurator,
)
from backend.jobs.queue import enqueue
from backend.models.prompt_assembler import Conversation, ConversationTurn
from backend.models.schema import datasets_table
from backend.observability.cost_tracker import FAKE_MODEL_ID
from backend.observability.purposes import CLARIFICATION_TURN, FINALIZE_SEMANTIC_LAYER
from backend.query.dialect import Dialect
from backend.query.pool import SupportsQueryExecutor as SupportsProfileQueryExecutor
from backend.semantic.evidence_probe import CustomerMetricEvidenceProbe
from backend.semantic.latest_data_date import read_latest_data_date
from backend.semantic.schema import SemanticLayerV1, normalize_semantic_layer
from backend.semantic.validation import (
    ScalarExpressionSafetyValidator,
    validate_representative_metric,
    validate_semantic_readiness,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import EtchBIError, Surface
from backend.shared.sse_events import (
    AskClarificationStarted,
    Done,
    Error,
    ProseChunk,
    QueryCompleted,
    QueryFailed,
    QueryStarted,
    SSEEvent,
    ThinkingTraceEntry,
    TypedSSEEvent,
)
from backend.storage.configurator_sessions import PublicConfiguratorState
from backend.storage.datasets import StoredDataset, update_drift
from backend.storage.datasets import get as get_dataset

logger = logging.getLogger(__name__)

MODEL_RETRY_BASE_DELAY_SECONDS = 1.0
DEFAULT_CONFIGURATOR_MAX_TURNS = 120
CONFIRMED_ANSWERS_BEFORE_FINALIZE = 8

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "for",
        "from",
        "i",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "they",
        "this",
        "to",
        "what",
        "when",
        "with",
    }
)
_REPEAT_TOPICS = frozenset(
    {
        "currency",
        "timezone",
        "grain",
        "metric",
        "metrics",
        "population",
        "manual",
        "weekly",
        "daily",
        "timestamp",
        "conversion",
    }
)

# Tool schemas for the configurator agent.
TOOL_CONFIG: dict[str, Any] = {
    "tools": [
        {
            "toolSpec": {
                "name": "run_profile_query",
                "description": (
                    "Run a read-only SELECT query against the customer database."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "sql": {
                                "type": "string",
                                "description": "A SELECT-only SQL query.",
                            },
                            "purpose": {
                                "type": "string",
                                "description": (
                                    "Human-readable purpose for the trace debugger."
                                ),
                            },
                        },
                        "required": ["sql", "purpose"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "ask_clarification",
                "description": (
                    "Ask one question with suggested answers. Always provide "
                    "at least two options; the admin can also answer "
                    "in their own words."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "options": {
                                "type": "array",
                                "minItems": 2,
                                "items": {"type": "string", "minLength": 1},
                            },
                        },
                        "required": ["question", "options"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "finalize_semantic_layer",
                "description": (
                    "Persist the completed semantic layer and finish the session."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "layer": {
                                "type": "object",
                                "additionalProperties": True,
                                "description": (
                                    "Full semantic layer persisted as sent. "
                                    "Include table, columns, and any named "
                                    "metrics — not only "
                                    "knowledge_contract_version. OpenAI-compatible "
                                    "gateways drop undeclared keys."
                                ),
                                "properties": {
                                    "knowledge_contract_version": {
                                        "type": "integer",
                                        "const": 1,
                                    },
                                    "version": {"type": "integer"},
                                    "table": {
                                        "type": "object",
                                        "additionalProperties": True,
                                    },
                                    "columns": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "additionalProperties": True,
                                        },
                                    },
                                    "metrics": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "additionalProperties": True,
                                        },
                                    },
                                    "glossary": {
                                        "type": "object",
                                        "additionalProperties": True,
                                    },
                                    "notes_for_insight_agent": {"type": "string"},
                                    "stats_freshness": {"type": "string"},
                                },
                                "required": ["knowledge_contract_version"],
                            },
                            "starter_questions": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "quality_score": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 10,
                            },
                        },
                        "required": ["layer", "starter_questions", "quality_score"],
                    }
                },
            }
        },
    ]
}

# Sentinel put into answer_queue by /configurator/finalize to force wrap-up.
FINALIZE_SIGNAL = "__ETCHBI_FINALIZE__"

_PROFILE_STEP_LABELS: dict[str, str] = {
    "list_tables": "Discovering tables in schema",
    "inspect_columns": "Reading the column schema",
    "column_stats": "Profiling distributions and null rates",
    "top_k_categories": "Sampling top values for low-cardinality columns",
    "sample_rows": "Sampling rows for end-to-end sanity",
}


@dataclass(frozen=True, slots=True)
class ToolCall:
    tool_use_id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class TurnResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    # Full content array from the model call. Provider reasoning blocks
    # are stripped before this is echoed into subsequent turns.
    raw_content: list[dict[str, Any]] = field(default_factory=list)


EventSink = Callable[[TypedSSEEvent], Awaitable[None] | None]
CheckpointSink = Callable[[dict[str, Any]], Awaitable[None] | None]


class SemanticReadinessBlocked(Exception):
    """A new semantic contract failed deterministic readiness validation."""

    def __init__(
        self,
        layer: dict[str, Any],
        next_action: str,
        findings: tuple[Any, ...] = (),
    ) -> None:
        super().__init__(next_action)
        self.layer = layer
        self.next_action = next_action
        self.findings = findings


class EmptyFinalizeLayer(Exception):
    """The finalize tool received a layer with no table, columns, or metrics."""


def _parse_json_object(value: object) -> dict[str, Any] | None:
    """Parse a dict, or a JSON object encoded as a string."""

    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _extract_finalize_layer(payload: dict[str, Any]) -> dict[str, Any]:
    """Accept a layer object, a JSON-encoded layer, or flattened tool args.

    OpenAI-compatible gateways (Opper) sometimes send `layer` as a JSON string
    instead of an object. Raising EtchBIError for that used to kill the session.
    """

    nested = _parse_json_object(payload.get("layer"))
    if nested is not None and _layer_carries_knowledge(nested):
        return nested
    flattened = {
        key: value
        for key, value in payload.items()
        if key not in {"starter_questions", "quality_score"}
    }
    if _layer_carries_knowledge(flattened):
        return flattened
    if nested is not None:
        return nested
    raise EmptyFinalizeLayer()


def _layer_carries_knowledge(layer: dict[str, Any]) -> bool:
    table = layer.get("table")
    if isinstance(table, dict) and any(
        isinstance(table.get(key), str) and str(table.get(key)).strip()
        for key in (
            "purpose",
            "grain",
            "canonical_timestamp",
            "timezone",
            "population_notes",
        )
    ):
        return True
    columns = layer.get("columns")
    if isinstance(columns, list) and any(isinstance(item, dict) for item in columns):
        return True
    metrics = layer.get("metrics")
    if isinstance(metrics, list) and any(isinstance(item, dict) for item in metrics):
        return True
    glossary = layer.get("glossary")
    return isinstance(glossary, dict) and any(glossary)


def _normalized_clarification_tokens(text: str) -> frozenset[str]:
    cleaned = re.sub(r"`+", " ", text.lower())
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return frozenset(
        token for token in cleaned.split() if token not in _STOPWORDS and len(token) > 1
    )


def is_repeat_clarification(question: str, prior_question: str) -> bool:
    """True when a new ask restates a question the admin already answered."""

    new_tokens = _normalized_clarification_tokens(question)
    old_tokens = _normalized_clarification_tokens(prior_question)
    if not new_tokens or not old_tokens:
        return False
    shared = new_tokens & old_tokens
    containment = len(shared) / min(len(new_tokens), len(old_tokens))
    if containment >= 0.55:
        return True
    shared_topics = new_tokens & old_tokens & _REPEAT_TOPICS
    return bool(shared_topics) and containment >= 0.28


def matching_confirmed_answer(
    question: str, confirmed: list[tuple[str, str]]
) -> str | None:
    for prior_question, answer in confirmed:
        if is_repeat_clarification(question, prior_question):
            return answer
    return None


def _readiness_blocked_tool_text(error: SemanticReadinessBlocked) -> str:
    lines = [
        "SEMANTIC_LAYER_NOT_READY: Do not ask the administrator about this. "
        "Fix the layer and call finalize_semantic_layer again with the complete "
        "table, columns, and optional metrics."
    ]
    if error.findings:
        for finding in error.findings:
            code = getattr(finding, "code", "")
            path = getattr(finding, "path", "")
            message = getattr(finding, "message", "")
            action = getattr(finding, "next_action", "")
            lines.append(f"- {code} {path}: {message} Next: {action}")
    else:
        lines.append(error.next_action)
    return "\n".join(lines)


class SupportsConfiguratorInvoke(Protocol):
    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> TurnResponse: ...


class ConfiguratorLoopController:
    """Drives the Configurator agent clarification loop.

    Prompt context is compiled through the shared Context Compiler. Resume
    checkpoints are operations; confirmed clarifications are conversation
    turns. Tool history stays on the raw messages list.
    """

    def __init__(
        self,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        client: SupportsConfiguratorInvoke,
        customer_pool: SupportsProfileQueryExecutor,
        event_sink: EventSink,
        answer_queue: asyncio.Queue[str],
        *,
        resume_state: PublicConfiguratorState | None = None,
        resume_question: str | None = None,
        resume_answers: tuple[tuple[str, str], ...] = (),
        checkpoint_sink: CheckpointSink | None = None,
        max_turns: int = DEFAULT_CONFIGURATOR_MAX_TURNS,
        model_retry_base_delay_seconds: float = MODEL_RETRY_BASE_DELAY_SECONDS,
    ) -> None:
        self._workspace_id = workspace_id
        self._dataset_id = dataset_id
        self._client = client
        self._customer_pool = customer_pool
        self._event_sink = event_sink
        self._answer_queue = answer_queue
        self._resume_state = resume_state
        self._resume_question = resume_question
        self._confirmed_answers: list[tuple[str, str]] = list(resume_answers)
        self._checkpoint_sink = checkpoint_sink
        self._max_turns = max_turns
        self._model_retry_base_delay_seconds = model_retry_base_delay_seconds

    async def run(self) -> None:
        finalized = False
        partial_layer: dict[str, Any] | None = None
        force_finalize_requested = False

        try:
            dataset = await get_dataset(self._workspace_id, self._dataset_id)
            if dataset is None:
                raise EtchBIError(f"Dataset {self._dataset_id} not found")

            connection_id = dataset.connection_id
            if (
                self._resume_state is not None
                and self._resume_state.draft_semantic_layer
            ):
                partial_layer = dict(self._resume_state.draft_semantic_layer)
            else:
                partial_layer = await self._load_semantic_layer_for_preservation()
            await self._update_state("clarifying")

            resume_instruction = ""
            if self._resume_question is not None:
                # The admin is already looking at this question. Calling the
                # model first let it ask a replacement and stacked two
                # unanswered cards on the clarify step.
                pending_answer = await self._answer_queue.get()
                if pending_answer == FINALIZE_SIGNAL:
                    force_finalize_requested = True
                    resume_instruction = (
                        " The admin requested finalization now. Call "
                        "finalize_semantic_layer with knowledge_contract_version, "
                        "table, columns, and any named metrics together."
                    )
                else:
                    self._confirmed_answers.append(
                        (self._resume_question, pending_answer)
                    )
            if len(self._confirmed_answers) >= CONFIRMED_ANSWERS_BEFORE_FINALIZE:
                force_finalize_requested = True
                resume_instruction += (
                    " Enough facts are already confirmed. Call "
                    "finalize_semantic_layer now; do not ask another question."
                )
            compiled = self._compile_context(
                dataset,
                semantic_layer=partial_layer,
                current_request=self._current_request() + resume_instruction,
            )
            apply_compiled_manifest(self._client, compiled)
            system = compiled.system
            messages = list(compiled.messages)

            reached_turn_cap = False
            for _turn in range(self._max_turns):
                purpose = (
                    FINALIZE_SEMANTIC_LAYER
                    if force_finalize_requested
                    else CLARIFICATION_TURN
                )
                response = await self._invoke_turn_with_retry(
                    system=system,
                    messages=messages,
                    purpose=purpose,
                )

                # Emit any prose the model included alongside tool calls.
                if response.text:
                    await self._emit_safe(
                        TypedSSEEvent(
                            event=SSEEvent.PROSE_CHUNK,
                            payload=ProseChunk(markdown=response.text),
                        )
                    )

                # Append the assistant turn to history without provider
                # reasoning blocks. Opper is the production transport; thinking
                # tokens are discarded and never echoed back.
                if response.raw_content:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": strip_reasoning_blocks(response.raw_content),
                        }
                    )
                else:
                    assistant_content: list[dict[str, Any]] = []
                    if response.text:
                        assistant_content.append({"text": response.text})
                    for tc in response.tool_calls:
                        assistant_content.append(
                            {
                                "toolUse": {
                                    "toolUseId": tc.tool_use_id,
                                    "name": tc.name,
                                    "input": tc.input,
                                }
                            }
                        )
                    if assistant_content:
                        messages.append(
                            {"role": "assistant", "content": assistant_content}
                        )

                # Dispatch tool calls; collect tool results for next user turn
                tool_results: list[dict[str, Any]] = []
                asked_clarification = False
                for tc in response.tool_calls:
                    if tc.name == "run_profile_query":
                        result_text = await self._handle_run_profile_query(
                            tc, connection_id, Dialect.of(dataset)
                        )
                        tool_results.append(
                            {
                                "toolResult": {
                                    "toolUseId": tc.tool_use_id,
                                    "content": [{"text": result_text}],
                                }
                            }
                        )

                    elif tc.name == "ask_clarification":
                        if purpose == FINALIZE_SEMANTIC_LAYER:
                            force_finalize_requested = True
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "content": [
                                            {
                                                "text": (
                                                    "Do not ask another "
                                                    "clarification. The admin "
                                                    "requested finalization; "
                                                    "call finalize_semantic_layer "
                                                    "now."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        if asked_clarification:
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "ASK_CLARIFICATION_ALREADY"
                                                    "_PENDING: you already asked "
                                                    "a question this turn. Wait "
                                                    "for that answer. Do not ask "
                                                    "a second question."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        asked_clarification = True

                        question = str(tc.input.get("question", ""))
                        options: list[str] = [
                            str(o) for o in tc.input.get("options", [])
                        ]
                        prior_answer = matching_confirmed_answer(
                            question, self._confirmed_answers
                        )
                        if prior_answer is not None:
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "ALREADY_ANSWERED: the admin "
                                                    "already confirmed "
                                                    f"{prior_answer!r} for this "
                                                    "topic. Do not ask it again. "
                                                    "Use that fact in "
                                                    "finalize_semantic_layer."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            if (
                                len(self._confirmed_answers)
                                >= CONFIRMED_ANSWERS_BEFORE_FINALIZE
                            ):
                                force_finalize_requested = True
                            continue
                        if (
                            len(self._confirmed_answers)
                            >= CONFIRMED_ANSWERS_BEFORE_FINALIZE
                        ):
                            force_finalize_requested = True
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "ENOUGH_CLARIFICATION: "
                                                    f"{len(self._confirmed_answers)} "
                                                    "facts are already confirmed. "
                                                    "Do not ask another question. "
                                                    "Call finalize_semantic_layer "
                                                    "now with the complete layer."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        await self._emit_safe(
                            TypedSSEEvent(
                                event=SSEEvent.ASK_CLARIFICATION_STARTED,
                                payload=AskClarificationStarted(
                                    question=question, options=options
                                ),
                            )
                        )
                        answer = await self._answer_queue.get()
                        if answer == FINALIZE_SIGNAL:
                            # Ask the model to produce a real finalized layer on the
                            # next turn instead of marking the Dataset ready with an
                            # empty starter-question list or out-of-rubric score.
                            force_finalize_requested = True
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "content": [
                                            {
                                                "text": (
                                                    "The admin requested finalization "
                                                    "now. Use the best available "
                                                    "information to call "
                                                    "finalize_semantic_layer with a "
                                                    "1-10 quality_score and starter "
                                                    "questions."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        self._confirmed_answers.append((question, answer))
                        tool_results.append(
                            {
                                "toolResult": {
                                    "toolUseId": tc.tool_use_id,
                                    "content": [{"text": answer}],
                                }
                            }
                        )

                    elif tc.name == "finalize_semantic_layer":
                        try:
                            await self._write_finalized(tc.input)
                        except EmptyFinalizeLayer:
                            force_finalize_requested = True
                            logger.warning(
                                "Configurator finalize layer was empty",
                                extra={
                                    "dataset_id": str(self._dataset_id),
                                    "workspace_id": str(self._workspace_id),
                                },
                            )
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "EMPTY_FINALIZE_LAYER: the layer "
                                                    "contained no table, columns, or "
                                                    "metrics. The tool accepts the "
                                                    "full object — re-send "
                                                    "knowledge_contract_version, "
                                                    "table, columns, and any named "
                                                    "metrics together. Do not ask "
                                                    "the administrator; call "
                                                    "finalize_semantic_layer again."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        except ValidationError as exc:
                            # A malformed field in the final payload is a
                            # correctable mistake, not the end of the session.
                            # Letting it escape discarded the whole profile and
                            # clarification conversation and left the Dataset
                            # stranded in `clarifying` with nothing to resume.
                            force_finalize_requested = True
                            logger.warning(
                                "Configurator finalize payload rejected",
                                extra={
                                    "dataset_id": str(self._dataset_id),
                                    "workspace_id": str(self._workspace_id),
                                    "error_count": exc.error_count(),
                                },
                            )
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "SEMANTIC_LAYER_SCHEMA_ERROR: "
                                                    "the layer did not match the "
                                                    "schema. Fix only the fields "
                                                    "listed and call "
                                                    "finalize_semantic_layer "
                                                    f"again.\n{exc.json()}"
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        except EtchBIError as exc:
                            # Non-object layers, missing contract version, and
                            # out-of-range quality scores used to escape and
                            # mark the durable session `error`. Finish now then
                            # no-oped because the in-memory task was already
                            # done.
                            force_finalize_requested = True
                            logger.warning(
                                "Configurator finalize rejected",
                                extra={
                                    "dataset_id": str(self._dataset_id),
                                    "workspace_id": str(self._workspace_id),
                                    "error": str(exc),
                                },
                            )
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {
                                                "text": (
                                                    "FINALIZE_REJECTED: "
                                                    f"{exc}. Fix the payload and "
                                                    "call finalize_semantic_layer "
                                                    "again. Do not ask the "
                                                    "administrator."
                                                )
                                            }
                                        ],
                                    }
                                }
                            )
                            continue
                        except SemanticReadinessBlocked as exc:
                            force_finalize_requested = True
                            partial_layer = exc.layer
                            await self._save_partial_progress(partial_layer)
                            await self._checkpoint_partial_layer(partial_layer)
                            tool_results.append(
                                {
                                    "toolResult": {
                                        "toolUseId": tc.tool_use_id,
                                        "status": "error",
                                        "content": [
                                            {"text": _readiness_blocked_tool_text(exc)}
                                        ],
                                    }
                                }
                            )
                            continue
                        await self._emit_safe(
                            TypedSSEEvent(event=SSEEvent.DONE, payload=Done())
                        )
                        finalized = True
                        break

                if finalized:
                    break

                if tool_results:
                    messages.append({"role": "user", "content": tool_results})

                # Model finished speaking without tools — the session is incomplete,
                # but it did not hit the hard turn cap.
                if not response.tool_calls and response.stop_reason == "end_turn":
                    break
            else:
                reached_turn_cap = True

            if not finalized:
                await self._emit_safe(
                    TypedSSEEvent(
                        event=SSEEvent.ERROR,
                        payload=Error(
                            code=(
                                "TurnCapReached"
                                if reached_turn_cap
                                else "ConfiguratorIncomplete"
                            ),
                            message=(
                                "Configurator reached the turn cap without finalizing."
                                if reached_turn_cap
                                else "Configurator stopped before finalizing."
                            ),
                            surface=Surface.INLINE,
                        ),
                    )
                )

        except Exception:
            logger.exception(
                "Configurator run failed",
                extra={
                    "dataset_id": str(self._dataset_id),
                    "workspace_id": str(self._workspace_id),
                },
            )
            await self._emit_safe(
                TypedSSEEvent(
                    event=SSEEvent.ERROR,
                    payload=Error(
                        code="ConfiguratorError",
                        message=(
                            "An error occurred during configuration. "
                            "Check server logs for details."
                        ),
                        surface=Surface.INLINE,
                    ),
                )
            )
            raise

        finally:
            if not finalized and partial_layer is not None:
                try:
                    await self._save_partial_progress(partial_layer)
                except Exception:  # noqa: BLE001
                    pass

    # ── internals ──────────────────────────────────────────────────────────────

    async def _invoke_turn_with_retry(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
    ) -> TurnResponse:
        max_attempts = max(1, get_settings().etchbi_model_max_attempts)
        for attempt in range(1, max_attempts + 1):
            started = time.monotonic()
            try:
                response = await self._client.invoke_turn(
                    system=system,
                    messages=messages,
                    purpose=purpose,
                    conversation_id=None,
                )
                elapsed_ms = int((time.monotonic() - started) * 1000)
                logger.info(
                    "Configurator model turn completed",
                    extra={
                        "dataset_id": str(self._dataset_id),
                        "workspace_id": str(self._workspace_id),
                        "purpose": purpose,
                        "attempt": attempt,
                        "duration_ms": elapsed_ms,
                    },
                )
                return response
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                retryable = _is_retryable_model_timeout(exc)
                logger.warning(
                    "Configurator model turn failed",
                    extra={
                        "dataset_id": str(self._dataset_id),
                        "workspace_id": str(self._workspace_id),
                        "purpose": purpose,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "duration_ms": elapsed_ms,
                        "error_code": exc.__class__.__name__,
                        "retryable": retryable,
                    },
                )
                if not retryable or attempt >= max_attempts:
                    raise

                await self._emit_safe(
                    TypedSSEEvent(
                        event=SSEEvent.THINKING_TRACE_ENTRY,
                        payload=ThinkingTraceEntry(
                            text=(
                                "Still waiting on the model; retrying the same "
                                "configuration step."
                            ),
                        ),
                    )
                )
                delay = self._model_retry_base_delay_seconds * (2 ** (attempt - 1))
                if delay > 0:
                    await asyncio.sleep(delay)

        raise RuntimeError("Configurator model retry loop exited unexpectedly.")

    async def _load_semantic_layer_for_preservation(self) -> dict[str, Any]:
        async with metadata_session() as session:
            row = await session.execute(
                sa.select(datasets_table.c.semantic_layer).where(
                    datasets_table.c.workspace_id == self._workspace_id,
                    datasets_table.c.id == self._dataset_id,
                )
            )
            layer = row.scalar_one_or_none()
        return dict(layer) if isinstance(layer, dict) else {}

    def _compile_context(
        self,
        dataset: StoredDataset,
        *,
        semantic_layer: dict[str, Any],
        current_request: str,
    ) -> CompiledContext:
        dialect = Dialect.of(dataset)
        return compile_configurator(
            ConfiguratorContextRequest(
                workspace_id=str(self._workspace_id),
                dataset=AuthorizedDatasetKnowledge(
                    workspace_id=str(self._workspace_id),
                    dataset_id=str(self._dataset_id),
                    relation_ref=dialect.relation(
                        dataset.schema_name, dataset.table_name
                    ),
                    dialect=dialect,
                    semantic_layer=semantic_layer,
                    semantic_version="draft",
                    profiling=dataset.profiling,
                    authorized_workspace_id=str(self._workspace_id),
                    authorized_dataset_id=str(self._dataset_id),
                    latest_data_date=(
                        dataset.latest_data_date.date().isoformat()
                        if dataset.latest_data_date is not None
                        else None
                    ),
                    latest_data_date_computed_at=(
                        dataset.latest_data_date_computed_at.isoformat()
                        if dataset.latest_data_date_computed_at is not None
                        else None
                    ),
                ),
                current_request=current_request,
                conversation=self._clarification_conversation(),
                surface_state=json.dumps(
                    {"draft_semantic_layer": semantic_layer},
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                operations=self._operations_payload(),
            )
        )

    def _clarification_conversation(self) -> Conversation:
        turns: list[ConversationTurn] = []
        for question, answer in self._confirmed_answers:
            turns.append(ConversationTurn(role="assistant", text=question))
            turns.append(ConversationTurn(role="user", text=answer))
        return Conversation(turns=tuple(turns))

    def _operations_payload(self) -> str:
        if self._resume_state is None and not self._confirmed_answers:
            return ""
        checkpoint: dict[str, Any] = {}
        if self._resume_state is not None:
            checkpoint = self._resume_state.model_dump(
                mode="json",
                exclude={"draft_semantic_layer"},
            )
        if self._confirmed_answers:
            checkpoint["confirmed_answers"] = [
                {"question": question, "answer": answer}
                for question, answer in self._confirmed_answers
            ]
            checkpoint.pop("pending_question", None)
            unresolved = checkpoint.get("unresolved_questions")
            if isinstance(unresolved, list):
                answered = {question for question, _answer in self._confirmed_answers}
                checkpoint["unresolved_questions"] = [
                    item for item in unresolved if item not in answered
                ]
        return json.dumps(checkpoint, sort_keys=True, separators=(",", ":"))

    def _current_request(self) -> str:
        if self._resume_state is None:
            return "Begin dataset configuration."
        return (
            "Resume dataset configuration from the durable public checkpoint in "
            "recent operations and conversation history. Do not assume access to "
            "any prior private reasoning or hidden model state. Treat confirmed "
            "answers as settled fact: do not ask them again. If grain, time, "
            "population, and units are already confirmed, call "
            "finalize_semantic_layer instead of asking another question."
        )

    async def _checkpoint_partial_layer(self, layer: dict[str, Any]) -> None:
        if self._checkpoint_sink is None:
            return
        result = self._checkpoint_sink(layer)
        if result is not None and hasattr(result, "__await__"):
            await result

    async def _handle_run_profile_query(
        self, tc: ToolCall, connection_id: uuid.UUID, dialect: Dialect
    ) -> str:
        sql = str(tc.input.get("sql", ""))
        purpose = str(tc.input.get("purpose", "profile_query"))
        query_id = str(uuid.uuid4())

        label = _PROFILE_STEP_LABELS.get(purpose, f"Running profile query: {purpose}")
        await self._emit_safe(
            TypedSSEEvent(
                event=SSEEvent.THINKING_TRACE_ENTRY,
                payload=ThinkingTraceEntry(text=label),
            )
        )
        await self._emit_safe(
            TypedSSEEvent(
                event=SSEEvent.QUERY_STARTED,
                payload=QueryStarted(query_id=query_id, sql=sql, purpose=purpose),
            )
        )

        t0 = time.monotonic()
        try:
            result = await self._customer_pool.execute(
                self._workspace_id,
                connection_id,
                sql,
                purpose=purpose,
                dataset_id=self._dataset_id,
            )
        except EtchBIError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            message = self._profile_query_failure_message(exc)
            logger.warning(
                "Configurator profile query failed",
                extra={
                    "dataset_id": str(self._dataset_id),
                    "workspace_id": str(self._workspace_id),
                    "purpose": purpose,
                    "query_id": query_id,
                    "error_code": type(exc).__name__,
                },
            )
            await self._emit_safe(
                TypedSSEEvent(
                    event=SSEEvent.QUERY_FAILED,
                    payload=QueryFailed(
                        query_id=query_id,
                        duration_ms=duration_ms,
                        error_code=type(exc).__name__,
                        message=message,
                    ),
                )
            )
            return self._profile_query_tool_error(exc, dialect)

        duration_ms = int((time.monotonic() - t0) * 1000)

        await self._emit_safe(
            TypedSSEEvent(
                event=SSEEvent.QUERY_COMPLETED,
                payload=QueryCompleted(
                    query_id=query_id,
                    row_count=len(result.rows),
                    duration_ms=duration_ms,
                    result_sample=result.rows[:3],
                ),
            )
        )

        return json.dumps(result.rows[:20], default=str, ensure_ascii=True)

    def _profile_query_failure_message(self, error: EtchBIError) -> str:
        if type(error).__name__ == "SafetyHarnessError":
            return (
                "Query rejected before execution. Invalid SQL shape; rewrite as one "
                "valid SELECT."
            )
        if type(error).__name__ == "StatementTimeout":
            return "Query timed out. Simplify it or sample fewer rows/columns."
        if type(error).__name__ == "RowLimitExceeded":
            return (
                "Query returned too many rows. Aggregate more or add a tighter LIMIT."
            )
        return (
            "Customer database rejected the query. Re-check identifiers and "
            "simplify it."
        )

    def _profile_query_tool_error(self, error: EtchBIError, dialect: Dialect) -> str:
        if type(error).__name__ == "SafetyHarnessError":
            return (
                "PROFILE_QUERY_ERROR: The SQL was rejected before execution. "
                f"Submit exactly one valid {dialect.label} SELECT statement. "
                "Do not send multiple statements. For top-value profiling, "
                "run one column per query or use a CTE/parenthesized subqueries so "
                "ORDER BY/LIMIT stays valid."
            )
        if type(error).__name__ == "StatementTimeout":
            return (
                "PROFILE_QUERY_ERROR: The query exceeded the 30 second timeout. "
                "Retry with a simpler aggregate, fewer columns, or a limited subquery."
            )
        if type(error).__name__ == "RowLimitExceeded":
            return (
                "PROFILE_QUERY_ERROR: The query returned more than 10000 rows. "
                "Aggregate more aggressively or apply a tighter LIMIT."
            )
        return (
            "PROFILE_QUERY_ERROR: The customer database rejected the query. "
            "Double-check identifiers, quoting, and SQL shape before retrying."
        )

    async def _write_finalized(self, payload: dict[str, Any]) -> None:
        raw_layer = payload.get("layer")
        if isinstance(raw_layer, str):
            logger.warning(
                "Configurator finalize layer was a JSON string",
                extra={
                    "dataset_id": str(self._dataset_id),
                    "workspace_id": str(self._workspace_id),
                    "layer_chars": len(raw_layer),
                },
            )
        layer_value = _extract_finalize_layer(payload)
        if not _layer_carries_knowledge(layer_value):
            raise EmptyFinalizeLayer()
        dataset = await get_dataset(self._workspace_id, self._dataset_id)
        if dataset is None:
            raise EtchBIError(f"Dataset {self._dataset_id} not found")
        dialect = Dialect.of(dataset)
        layer = normalize_semantic_layer(dict(layer_value), dialect=dialect)

        # Legacy layers without this contract remain readable from storage, but
        # every newly finalized Configurator payload must satisfy the current
        # provenance and real-data readiness gate.
        if layer.get("knowledge_contract_version") != 1:
            raise EtchBIError(
                "Final semantic layer must declare knowledge_contract_version=1."
            )
        semantic = SemanticLayerV1.model_validate(layer, context=dialect)
        metric_validation = None
        if semantic.metrics:
            representative_metric = next(
                (
                    metric
                    for metric in semantic.metrics
                    if metric.aggregation_behavior == "ratio"
                ),
                semantic.metrics[0],
            )
            metric_validation = await validate_representative_metric(
                semantic,
                metric_name=representative_metric.name,
                validation_scope="full-dataset",
                safety_validator=ScalarExpressionSafetyValidator(dialect),
                evidence_probe=CustomerMetricEvidenceProbe(
                    executor=self._customer_pool,
                    workspace_id=self._workspace_id,
                    connection_id=dataset.connection_id,
                    dataset_id=self._dataset_id,
                    dialect=dialect,
                    relation=dialect.relation(
                        dataset.schema_name,
                        dataset.table_name,
                    ),
                ),
            )
        readiness = validate_semantic_readiness(
            semantic,
            representative_metric=metric_validation,
        )
        layer["semantic_validation"] = readiness.model_dump(mode="json")
        if not readiness.ready:
            next_action = readiness.findings[0].next_action
            raise SemanticReadinessBlocked(
                layer, next_action, findings=readiness.findings
            )

        starter_questions_value = payload.get("starter_questions", [])
        if not isinstance(starter_questions_value, list) or any(
            not isinstance(question, str) for question in starter_questions_value
        ):
            raise EtchBIError("Starter questions must be a list of strings.")
        starter_questions = list(starter_questions_value)

        try:
            quality_score = int(payload.get("quality_score", 0))
        except (TypeError, ValueError) as exc:
            raise EtchBIError("Quality score must be an integer.") from exc
        if quality_score < 1 or quality_score > 10:
            raise EtchBIError("Quality score must be between 1 and 10.")

        # A relative Report can be requested as soon as setup returns. Read
        # before the metadata transaction so the ready state and anchor agree.
        try:
            latest = await read_latest_data_date(
                dataset, pool=self._customer_pool, semantic_layer=layer
            )
            computed_at = datetime.now(UTC)
        except EtchBIError as exc:
            logger.warning(
                "Could not initialize the Dataset date",
                extra={"dataset_id": str(dataset.id), "error_type": type(exc).__name__},
            )
            latest = computed_at = None

        async with metadata_session() as session:
            await session.execute(
                sa.update(datasets_table)
                .where(
                    datasets_table.c.workspace_id == self._workspace_id,
                    datasets_table.c.id == self._dataset_id,
                )
                .values(
                    semantic_layer=layer,
                    latest_data_date=latest,
                    latest_data_date_computed_at=computed_at,
                    quality_score=quality_score,
                    starter_questions=starter_questions,
                    configurator_state="ready",
                )
            )
            await session.commit()

        await update_drift(
            self._workspace_id,
            self._dataset_id,
            drift_detected_at=None,
            drift_summary=None,
        )

        await enqueue(
            "profile_dataset",
            payload={
                "workspace_id": str(self._workspace_id),
                "dataset_id": str(self._dataset_id),
            },
        )

    async def _save_partial_progress(self, partial_layer: dict[str, Any]) -> None:
        async with metadata_session() as session:
            await session.execute(
                sa.update(datasets_table)
                .where(
                    datasets_table.c.workspace_id == self._workspace_id,
                    datasets_table.c.id == self._dataset_id,
                )
                .values(
                    semantic_layer=partial_layer,
                    configurator_state="clarifying",
                )
            )
            await session.commit()

    async def _update_state(self, state: str) -> None:
        async with metadata_session() as session:
            await session.execute(
                sa.update(datasets_table)
                .where(
                    datasets_table.c.workspace_id == self._workspace_id,
                    datasets_table.c.id == self._dataset_id,
                )
                .values(configurator_state=state)
            )
            await session.commit()

    async def _emit_safe(self, event: TypedSSEEvent) -> None:
        try:
            result = self._event_sink(event)
            if result is not None and hasattr(result, "__await__"):
                await result
        except Exception:  # noqa: BLE001
            pass


# ── Production client support ──────────────────────────────────────────────────


def _is_retryable_model_timeout(exc: Exception) -> bool:
    retryable_names = {
        "ConnectionClosedError",
        "ConnectTimeoutError",
        "EndpointConnectionError",
        "ReadTimeoutError",
    }
    return exc.__class__.__name__ in retryable_names


class FakeConfiguratorClient:
    def __init__(
        self,
        workspace_id: uuid.UUID,
        *,
        configurator_session_id: uuid.UUID | None = None,
        model_id: str = FAKE_MODEL_ID,
    ) -> None:
        self._workspace_id = workspace_id
        self._configurator_session_id = configurator_session_id
        self._model_id = model_id

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> TurnResponse:
        started_at = datetime.now(UTC)

        if purpose == FINALIZE_SEMANTIC_LAYER or messages_include_tool_results(
            messages
        ):
            response = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="fake-finalize-1",
                        name="finalize_semantic_layer",
                        input={
                            "layer": {
                                "knowledge_contract_version": 1,
                                "table": {
                                    "purpose": (
                                        "Sample dataset used for end-to-end smoke "
                                        "tests."
                                    ),
                                    "grain": "One row per order",
                                    "canonical_timestamp": "ordered_at",
                                    "timezone": "UTC",
                                    "population_notes": "All sample orders",
                                    "metadata": {
                                        "confidence": "high",
                                        "freshness": "current",
                                        "approved": True,
                                        "provenance": [
                                            {
                                                "source": "schema",
                                                "source_id": "orders",
                                            }
                                        ],
                                    },
                                },
                                "columns": [
                                    {
                                        "name": "ordered_at",
                                        "type": "timestamp",
                                        "confidence": "high",
                                        "freshness": "current",
                                        "approved": True,
                                        "provenance": [
                                            {
                                                "source": "schema",
                                                "source_id": "ordered_at",
                                            }
                                        ],
                                    }
                                ],
                                "metrics": [
                                    {
                                        "name": "order_count",
                                        "expression_sql": "COUNT(*)",
                                        "format": "integer",
                                        "aggregation_behavior": "additive",
                                        "confidence": "high",
                                        "freshness": "current",
                                        "approved": True,
                                        "provenance": [
                                            {
                                                "source": "validated_derivation",
                                                "source_id": "order-count",
                                            }
                                        ],
                                    }
                                ],
                            },
                            "starter_questions": [
                                "How many sample orders do we have?",
                            ],
                            "quality_score": 8,
                        },
                    )
                ],
                stop_reason="tool_use",
            )
        else:
            response = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="fake-profile-1",
                        name="run_profile_query",
                        input={
                            "sql": "SELECT 1 AS smoke_test_ok",
                            "purpose": "Smoke-test the dataset",
                        },
                    )
                ],
                stop_reason="tool_use",
            )

        try:
            await record_fake_llm_call(
                workspace_id=self._workspace_id,
                system=system,
                purpose=purpose,
                # Configurator runs are dataset-scoped; there is no conversation
                # row to satisfy the llm_calls.conversation_id foreign key.
                conversation_id=None,
                tool_calls=[
                    {"name": tool_call.name, "input": tool_call.input}
                    for tool_call in response.tool_calls
                ],
                output=None,
                skill_role="configurator",
                started_at=started_at,
                configurator_session_id=self._configurator_session_id,
            )
        except Exception:
            pass

        return response


async def build_configurator_client(
    workspace_id: uuid.UUID,
    configurator_session_id: uuid.UUID | None = None,
) -> SupportsConfiguratorInvoke:
    if llm_backend() == "fake":
        return FakeConfiguratorClient(
            workspace_id=workspace_id,
            configurator_session_id=configurator_session_id,
        )
    # Local imports: chat_clients and opper_client import the agents package.
    from backend.agents.chat_clients import build_chat_client_for, pricing_version_for
    from backend.agents.model_config import resolve_model_config
    from backend.agents.opper_client import OpperConfiguratorClient
    from backend.agents.runtime import AgentRole

    config = await resolve_model_config(workspace_id)
    return OpperConfiguratorClient(
        workspace_id,
        configurator_session_id,
        chat=build_chat_client_for(config, AgentRole.CONFIGURATOR),
        reasoning_effort=config.reasoning_effort or "none",
        pricing_version=pricing_version_for(config),
        prices=config.prices,
    )
