"""OpenAI-compatible completion translation used by the Opper runtime."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from backend.agents.call_timing import CallTiming, tool_metadata_for
from backend.agents.model_client import (
    MODEL_SKILL_ROLE,
    MODEL_SKILL_VERSION,
    ToolCall,
    TurnResponse,
)
from backend.agents.runtime import AgentRole, function_name_for
from backend.observability.cost_tracker import (
    CURRENT_OPPER_PRICING_VERSION,
    record_llm_call,
)
from backend.shared.config import get_settings
from backend.shared.errors import (
    ModelTransientError,
)

logger = logging.getLogger(__name__)

_STOP_REASON = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "length": "max_tokens",
}


#: Admin prices in USD per million tokens: (input, cached input, output).
ModelPrices = tuple[Decimal | None, Decimal | None, Decimal | None]


def cost_from_prices(
    tokens: Mapping[str, int], prices: ModelPrices | None
) -> Decimal | None:
    """Cost of one call from admin prices. None when any price is unset.

    Cache reads are billed at the cached-input price; cache writes at the input
    price. Used only when the provider reports no cost of its own.
    """
    if prices is None:
        return None
    price_input, price_cached, price_output = prices
    if price_input is None or price_cached is None or price_output is None:
        return None
    billed_input = tokens.get("input", 0) + tokens.get("cache_write", 0)
    total = (
        Decimal(billed_input) * price_input
        + Decimal(tokens.get("cache_read", 0)) * price_cached
        + Decimal(tokens.get("output", 0)) * price_output
    )
    return total / Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class CompatToolCall:
    tool_use_id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CompatCompletion:
    text: str
    tool_calls: tuple[CompatToolCall, ...]
    stop_reason: str
    tokens: dict[str, int]
    reasoning: str = ""
    resolved_model: str | None = None
    trace_uuid: str | None = None
    cost_usd: Decimal | None = None
    guards: tuple[dict[str, Any], ...] = ()
    llm_call_id: uuid.UUID | None = None


class OpenAICompatChatClient(Protocol):
    """Chat transport used by the Opper insight clients."""

    @property
    def model_id(self) -> str: ...

    async def complete(
        self,
        *,
        system: Sequence[Mapping[str, Any]],
        messages: Sequence[Mapping[str, Any]],
        tool_config: Mapping[str, Any] | None,
        reasoning_effort: str,
        session_id: str,
        timing: CallTiming | None = None,
        **_kwargs: Any,
    ) -> CompatCompletion: ...


def openai_tools_from_converse(
    tool_config: Mapping[str, Any] | None,
    strict: bool = True,
) -> list[dict[str, Any]]:
    """Translate Converse tools to Chat Completions tools.

    `strict` (default) sends each schema through `strict_tool_schema`, which the
    strict-function-calling routes need. Off, the declared schema goes out as is.
    """
    if not tool_config:
        return []
    tools: list[dict[str, Any]] = []
    for raw_tool in tool_config.get("tools", []):
        if not isinstance(raw_tool, dict):
            continue
        spec = raw_tool.get("toolSpec")
        if not isinstance(spec, dict):
            continue
        schema = spec.get("inputSchema")
        parameters = (
            schema.get("json") if isinstance(schema, dict) else {"type": "object"}
        )
        declared = parameters if isinstance(parameters, dict) else {"type": "object"}
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": str(spec.get("name", "")),
                    "description": str(spec.get("description", "")),
                    "parameters": strict_tool_schema(declared)
                    if strict
                    else copy.deepcopy(declared),
                },
            }
        )
    return tools


# --- Strict-route schema adapter ---------------------------------------------
#
# Some routes (OpenAI's) enforce strict function calling: the model must emit
# EVERY property in a tool's schema, even ones outside `required`, and a
# `"strict": false` on the function does not turn that off. A model with
# nothing to put in an optional field then invents a value for it (an empty
# string, `false`, a preset next to a fixed date range), which the tool's own
# validation rightly rejects. Making each optional property nullable gives the
# model a truthful way to say "not used": it sends `null`.
#
# The adapter is transport-level only. The tools keep declaring plain optional
# fields; `strict_tool_schema` rewrites a COPY for the wire, and
# `restore_omitted_optionals` drops the nulls it invited so handlers and
# Pydantic models see the field absent, exactly as before.

_SCHEMA_DEPTH_LIMIT = 16
_COMBINATORS = ("anyOf", "oneOf", "allOf")
_DEFINITION_KEYS = ("$defs", "definitions")


def strict_tool_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of `schema` whose optional properties accept `null`.

    Every object property that is not in that object's `required` list becomes
    nullable; properties that already accept `null` are left alone. The input
    is never mutated, so the module-level tool schemas stay as declared.
    """
    adapted = copy.deepcopy(dict(schema))
    _make_optionals_nullable(adapted, 0)
    return adapted


def _make_optionals_nullable(node: Any, depth: int) -> None:
    if not isinstance(node, dict) or depth > _SCHEMA_DEPTH_LIMIT:
        return
    properties = node.get("properties")
    if isinstance(properties, dict):
        required = _required_names(node)
        for name, prop in properties.items():
            if not isinstance(prop, dict):
                continue
            _make_optionals_nullable(prop, depth + 1)
            if name not in required:
                _make_nullable(prop)
    items = node.get("items")
    if isinstance(items, list):
        for item in items:
            _make_optionals_nullable(item, depth + 1)
    else:
        _make_optionals_nullable(items, depth + 1)
    _make_optionals_nullable(node.get("additionalProperties"), depth + 1)
    for key in _COMBINATORS:
        branches = node.get(key)
        if isinstance(branches, list):
            for branch in branches:
                _make_optionals_nullable(branch, depth + 1)
    for key in _DEFINITION_KEYS:
        definitions = node.get(key)
        if isinstance(definitions, dict):
            for definition in definitions.values():
                _make_optionals_nullable(definition, depth + 1)


def _required_names(node: Mapping[str, Any]) -> set[str]:
    required = node.get("required")
    if not isinstance(required, list):
        return set()
    return {name for name in required if isinstance(name, str)}


def _directly_nullable(schema: Mapping[str, Any]) -> bool:
    declared = schema.get("type")
    if declared == "null" or (isinstance(declared, list) and "null" in declared):
        return True
    enum = schema.get("enum")
    if isinstance(enum, list) and None in enum:
        return True
    if "const" in schema and schema["const"] is None:
        return True
    for key in ("anyOf", "oneOf"):
        branches = schema.get(key)
        if isinstance(branches, list) and any(
            _directly_nullable_branch(branch) for branch in branches
        ):
            return True
    return False


def _directly_nullable_branch(branch: Any) -> bool:
    return isinstance(branch, dict) and _directly_nullable(branch)


def _make_nullable(prop: dict[str, Any]) -> None:
    if _directly_nullable(prop):
        return
    declared = prop.get("type")
    if isinstance(declared, str):
        prop["type"] = [declared, "null"]
    elif isinstance(declared, list):
        prop["type"] = [*declared, "null"]
    elif isinstance(prop.get("anyOf"), list):
        prop["anyOf"] = [*prop["anyOf"], {"type": "null"}]
    elif isinstance(prop.get("oneOf"), list):
        prop["oneOf"] = [*prop["oneOf"], {"type": "null"}]
    elif "$ref" in prop:
        prop["anyOf"] = [{"$ref": prop.pop("$ref")}, {"type": "null"}]
    elif isinstance(prop.get("allOf"), list):
        prop["anyOf"] = [{"allOf": prop.pop("allOf")}, {"type": "null"}]
    elif not isinstance(prop.get("enum"), list):
        # No type, no enum, no combinator: the property accepts anything,
        # `null` included, so there is nothing to widen.
        return
    enum = prop.get("enum")
    if isinstance(enum, list) and None not in enum:
        prop["enum"] = [*enum, None]


def _accepts_null(schema: Any, root: Mapping[str, Any], depth: int = 0) -> bool:
    """Whether the ORIGINAL schema already let `null` through."""
    if not isinstance(schema, dict):
        return True
    if depth > _SCHEMA_DEPTH_LIMIT:
        return True
    if _directly_nullable(schema):
        return True
    constrained = False
    for key in ("type", "enum", "const"):
        if key in schema:
            constrained = True
    ref = schema.get("$ref")
    if isinstance(ref, str):
        constrained = True
        target = _resolve_ref(ref, root)
        if target is not None and _accepts_null(target, root, depth + 1):
            return True
    for key in _COMBINATORS:
        branches = schema.get(key)
        if isinstance(branches, list):
            constrained = True
            if key != "allOf" and any(
                _accepts_null(branch, root, depth + 1) for branch in branches
            ):
                return True
    return not constrained


def _resolve_ref(ref: str, root: Mapping[str, Any]) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def _expand_views(
    schema: Any, root: Mapping[str, Any], depth: int = 0
) -> list[dict[str, Any]]:
    if not isinstance(schema, dict) or depth > _SCHEMA_DEPTH_LIMIT:
        return []
    views = [schema]
    ref = schema.get("$ref")
    if isinstance(ref, str):
        target = _resolve_ref(ref, root)
        if target is not None:
            views.extend(_expand_views(target, root, depth + 1))
    for key in _COMBINATORS:
        branches = schema.get(key)
        if isinstance(branches, list):
            for branch in branches:
                views.extend(_expand_views(branch, root, depth + 1))
    return views


def strip_adapter_nulls(
    value: Any, schema: Mapping[str, Any], *, _root: Mapping[str, Any] | None = None
) -> Any:
    """Drop the `null`s the strict-route adapter invited, guided by `schema`.

    `schema` is the tool's ORIGINAL (pre-adapter) input schema. A `null` is
    removed only for an object property that is optional there and did not
    already accept `null`. A `null` on a required property, on a property the
    original schema allowed to be null, or on a key the schema does not know is
    kept, so validation reports it instead of this layer hiding it.
    """
    return _strip(value, [schema], _root if _root is not None else schema, 0)


def _strip(
    value: Any, schemas: Sequence[Any], root: Mapping[str, Any], depth: int
) -> Any:
    if depth > _SCHEMA_DEPTH_LIMIT:
        return value
    views = [view for schema in schemas for view in _expand_views(schema, root)]
    if isinstance(value, dict):
        required: set[str] = set()
        property_maps: list[dict[str, Any]] = []
        additional: list[Any] = []
        for view in views:
            required |= _required_names(view)
            properties = view.get("properties")
            if isinstance(properties, dict):
                property_maps.append(properties)
            extra = view.get("additionalProperties")
            if isinstance(extra, dict):
                additional.append(extra)
        result: dict[str, Any] = {}
        for key, item in value.items():
            declared = [props[key] for props in property_maps if key in props]
            if (
                item is None
                and declared
                and key not in required
                and not any(_accepts_null(prop, root) for prop in declared)
            ):
                continue
            nested = declared or additional
            result[key] = _strip(item, nested, root, depth + 1) if nested else item
        return result
    if isinstance(value, list):
        item_schemas = [
            view["items"] for view in views if isinstance(view.get("items"), dict)
        ]
        if not item_schemas:
            return value
        return [_strip(item, item_schemas, root, depth + 1) for item in value]
    return value


def original_tool_schemas(
    tool_config: Mapping[str, Any] | None,
) -> dict[str, Mapping[str, Any]]:
    """Map each tool's name to its declared (pre-adapter) input schema."""
    schemas: dict[str, Mapping[str, Any]] = {}
    if not tool_config:
        return schemas
    for raw_tool in tool_config.get("tools", []):
        if not isinstance(raw_tool, dict):
            continue
        spec = raw_tool.get("toolSpec")
        if not isinstance(spec, dict):
            continue
        schema = spec.get("inputSchema")
        parameters = schema.get("json") if isinstance(schema, dict) else None
        if isinstance(parameters, dict):
            schemas[str(spec.get("name", ""))] = parameters
    return schemas


def restore_omitted_optionals(
    calls: Sequence[CompatToolCall],
    tool_config: Mapping[str, Any] | None,
) -> tuple[CompatToolCall, ...]:
    """Make fields the model nulled out ABSENT again, per each tool's schema."""
    schemas = original_tool_schemas(tool_config)
    if not schemas:
        return tuple(calls)
    restored: list[CompatToolCall] = []
    for call in calls:
        schema = schemas.get(call.name)
        if schema is None:
            restored.append(call)
            continue
        cleaned = strip_adapter_nulls(call.input, schema)
        restored.append(replace(call, input=cleaned) if cleaned != call.input else call)
    return tuple(restored)


def restore_completion_optionals(
    completion: CompatCompletion,
    tool_config: Mapping[str, Any] | None,
) -> CompatCompletion:
    """`restore_omitted_optionals` applied to a whole completion."""
    if not completion.tool_calls:
        return completion
    return replace(
        completion,
        tool_calls=restore_omitted_optionals(completion.tool_calls, tool_config),
    )


def openai_tool_choice_from_converse(tool_config: Mapping[str, Any] | None) -> Any:
    if not tool_config:
        return None
    choice = tool_config.get("toolChoice")
    if not isinstance(choice, dict):
        return "auto"
    named = choice.get("tool")
    if isinstance(named, dict) and named.get("name"):
        return {
            "type": "function",
            "function": {"name": str(named["name"])},
        }
    return "auto"


def openai_messages_from_converse(
    system: Sequence[Mapping[str, Any]],
    messages: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    system_text = _join_text_blocks(system)
    if system_text:
        converted.append({"role": "system", "content": system_text})
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role", ""))
        content = message.get("content")
        blocks = content if isinstance(content, list) else []
        if role == "assistant":
            converted.extend(_assistant_from_converse(blocks))
        elif role == "user":
            converted.extend(_user_from_converse(blocks))
    return converted


def tokens_from_openai_usage(usage: Mapping[str, Any] | None) -> dict[str, int]:
    if not usage:
        return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    cached = 0
    details = usage.get("prompt_tokens_details")
    if isinstance(details, dict):
        cached = int(details.get("cached_tokens") or details.get("cached") or 0)
    if cached <= 0:
        cached = int(
            usage.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0
        )
    cached = max(0, cached)
    prompt = max(0, prompt)
    return {
        "input": max(0, prompt - cached),
        "output": max(0, completion),
        "cache_read": cached,
        "cache_write": 0,
    }


def completion_from_openai_payload(
    payload: Mapping[str, Any],
    tool_config: Mapping[str, Any] | None = None,
) -> CompatCompletion:
    body = _unwrap_openai_payload(payload)
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelTransientError("Model gateway returned no choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise ModelTransientError("Model gateway returned an invalid choice")
    message = first.get("message")
    if not isinstance(message, dict):
        message = {}
    text = message.get("content")
    tool_calls: list[CompatToolCall] = []
    raw_calls = message.get("tool_calls")
    if isinstance(raw_calls, list):
        for raw in raw_calls:
            if not isinstance(raw, dict):
                continue
            function = raw.get("function")
            if not isinstance(function, dict):
                continue
            tool_calls.append(
                CompatToolCall(
                    tool_use_id=str(raw.get("id") or uuid.uuid4()),
                    name=str(function.get("name", "")),
                    input=_parse_arguments(function.get("arguments")),
                )
            )
    finish = str(first.get("finish_reason") or body.get("stopReason") or "")
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    guards_raw = meta.get("guards") if isinstance(meta, dict) else None
    guards: tuple[dict[str, Any], ...] = ()
    if isinstance(guards_raw, list):
        guards = tuple(item for item in guards_raw if isinstance(item, dict))
    tool_calls = list(restore_omitted_optionals(tool_calls, tool_config))
    cost = body.get("cost")
    cost_usd: Decimal | None = None
    if isinstance(cost, (int, float, str, Decimal)):
        try:
            cost_usd = Decimal(str(cost))
        except Exception:
            cost_usd = None
    trace = meta.get("trace_uuid") if isinstance(meta, dict) else None
    model = body.get("model")
    return CompatCompletion(
        text="" if text is None else str(text),
        tool_calls=tuple(tool_calls),
        stop_reason=_STOP_REASON.get(finish, finish),
        tokens=tokens_from_openai_usage(
            body.get("usage") if isinstance(body.get("usage"), dict) else None
        ),
        reasoning="",
        resolved_model=str(model) if model else None,
        trace_uuid=str(trace) if trace else None,
        cost_usd=cost_usd,
        guards=guards,
    )


def _require_chat(chat: OpenAICompatChatClient | None) -> OpenAICompatChatClient:
    if chat is None:
        raise ValueError("An Opper chat transport is required.")
    return chat


def _optional_timing(complete_fn: Any, timing: CallTiming | None) -> dict[str, Any]:
    if timing is None:
        return {}
    try:
        parameters = inspect.signature(complete_fn).parameters
    except (TypeError, ValueError):
        return {"timing": timing}
    if "timing" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        return {"timing": timing}
    return {}


class CompatInsightClient:
    def __init__(
        self,
        workspace_id: uuid.UUID,
        *,
        turn_id: uuid.UUID | None = None,
        context_manifest: dict[str, object] | None = None,
        context_policy_version: str | None = None,
        reasoning_effort: str | None = None,
        chat: OpenAICompatChatClient | None = None,
        pricing_version: str | None = None,
        function_name: str | None = None,
        prices: ModelPrices | None = None,
    ) -> None:
        self._workspace_id = workspace_id
        self._turn_id = turn_id
        self._context_manifest = context_manifest or {}
        self._context_policy_version = context_policy_version
        self._reasoning_effort = (
            reasoning_effort or get_settings().etchbi_opper_reasoning_effort
        )
        self._chat = _require_chat(chat)
        self._pricing_version = pricing_version or CURRENT_OPPER_PRICING_VERSION
        self._prices = prices
        #: Set by the loop that owns the turn (`set_tool_config`).
        self._tool_config: Mapping[str, Any] | None = None
        self._skill_role = MODEL_SKILL_ROLE
        self._skill_version = MODEL_SKILL_VERSION
        self._function_name = function_name or function_name_for(AgentRole.INSIGHT)

    @property
    def model_id(self) -> str:
        return self._chat.model_id

    def set_tool_config(self, tool_config: Mapping[str, Any]) -> None:
        self._tool_config = tool_config

    def set_context_manifest(
        self,
        manifest: dict[str, object],
        policy_version: str,
    ) -> None:
        self._context_manifest = manifest
        self._context_policy_version = policy_version

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ) -> Any:
        completion = await self._complete(
            system=system,
            messages=messages,
            purpose=purpose,
            conversation_id=conversation_id,
            tool_config=self._tool_config,
            reasoning_effort=self._reasoning_effort,
            skill_role=self._skill_role,
            skill_version=self._skill_version,
            on_text_delta=on_text_delta,
        )
        return TurnResponse(
            text=completion.text,
            tool_calls=[
                ToolCall(
                    tool_use_id=call.tool_use_id,
                    name=call.name,
                    input=call.input,
                )
                for call in completion.tool_calls
            ],
            stop_reason=completion.stop_reason,
            reasoning="",
            llm_call_id=completion.llm_call_id,
        )

    async def _complete(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None,
        tool_config: Mapping[str, Any] | None,
        reasoning_effort: str,
        skill_role: str,
        skill_version: str | int,
        configurator_session_id: uuid.UUID | None = None,
        on_text_delta: Any = None,
    ) -> CompatCompletion:
        timing = CallTiming()
        started_at = datetime.now(UTC)
        session_id = conversation_id or str(
            self._turn_id or configurator_session_id or self._workspace_id
        )
        parent_span_id = str(self._turn_id) if self._turn_id else None
        try:
            completion = await self._chat.complete(
                system=system,
                messages=messages,
                tool_config=tool_config,
                reasoning_effort=reasoning_effort,
                session_id=session_id,
                function_name=getattr(self, "_function_name", None),
                parent_span_id=parent_span_id,
                tags={
                    "workspace": str(self._workspace_id),
                    "purpose": purpose,
                },
                on_text_delta=on_text_delta,
                **_optional_timing(self._chat.complete, timing),
            )
        except asyncio.CancelledError:
            await self._record(
                system=system,
                purpose=purpose,
                conversation_id=conversation_id,
                tokens={"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
                tool_calls=[],
                output=None,
                started_at=started_at,
                error_code="CancelledError",
                skill_role=skill_role,
                skill_version=skill_version,
                configurator_session_id=configurator_session_id,
                reasoning_effort=reasoning_effort,
                timing=timing.as_record(),
                transport_attempts=timing.attempts,
            )
            raise
        except Exception as exc:
            await self._record(
                system=system,
                purpose=purpose,
                conversation_id=conversation_id,
                tokens={"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
                tool_calls=[],
                output=None,
                started_at=started_at,
                error_code=exc.__class__.__name__,
                skill_role=skill_role,
                skill_version=skill_version,
                configurator_session_id=configurator_session_id,
                reasoning_effort=reasoning_effort,
                timing=timing.as_record(),
                transport_attempts=timing.attempts,
            )
            raise
        # A reported cost wins; admin prices fill in only when it is absent.
        cost_usd = (
            completion.cost_usd
            if completion.cost_usd is not None
            else cost_from_prices(completion.tokens, self._prices)
        )
        llm_call_id = await self._record(
            system=system,
            purpose=purpose,
            conversation_id=conversation_id,
            tokens=completion.tokens,
            tool_calls=[{"name": call.name} for call in completion.tool_calls],
            output=None,
            started_at=started_at,
            error_code=None,
            skill_role=skill_role,
            skill_version=skill_version,
            configurator_session_id=configurator_session_id,
            output_hash=hashlib.sha256(
                (completion.text or "").encode("utf-8")
            ).hexdigest()
            if completion.text
            else None,
            function_name=getattr(self, "_function_name", None),
            parent_span_id=parent_span_id,
            provider_trace_uuid=completion.trace_uuid,
            resolved_model=completion.resolved_model,
            cost_usd_reported=cost_usd,
            guard_findings=list(completion.guards),
            reasoning_effort=reasoning_effort,
            timing=timing.as_record(),
            reasoning_tokens=timing.reasoning_token_count,
            transport_attempts=timing.attempts,
            tool_metadata=[
                tool_metadata_for(call.tool_use_id, call.name, call.input)
                for call in completion.tool_calls
            ],
        )
        return replace(completion, llm_call_id=llm_call_id)

    async def _record(
        self,
        *,
        system: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None,
        tokens: dict[str, int],
        tool_calls: list[dict[str, object]],
        output: str | None,
        started_at: datetime,
        error_code: str | None,
        skill_role: str,
        skill_version: str | int,
        configurator_session_id: uuid.UUID | None = None,
        output_hash: str | None = None,
        function_name: str | None = None,
        parent_span_id: str | None = None,
        provider_trace_uuid: str | None = None,
        resolved_model: str | None = None,
        cost_usd_reported: Decimal | None = None,
        guard_findings: list[dict[str, Any]] | None = None,
        reasoning_effort: str | None = None,
        timing: Mapping[str, int | None] | None = None,
        reasoning_tokens: int | None = None,
        transport_attempts: int | None = None,
        tool_metadata: list[dict[str, object]] | None = None,
    ) -> uuid.UUID | None:
        try:
            call = await record_llm_call(
                workspace_id=self._workspace_id,
                conversation_id=uuid.UUID(conversation_id) if conversation_id else None,
                purpose=purpose,
                model_id=self._chat.model_id,
                pricing_version=self._pricing_version,
                tokens=tokens,
                system_prompt_hash=hashlib.sha256(
                    json.dumps(system, sort_keys=True).encode("utf-8")
                ).hexdigest(),
                tool_calls=tool_calls,
                output=output,
                started_at=started_at,
                completed_at=datetime.now(UTC),
                error_code=error_code,
                skill_role=skill_role,
                skill_version=skill_version,
                turn_id=self._turn_id,
                configurator_session_id=configurator_session_id,
                context_manifest=self._context_manifest,
                context_policy_version=self._context_policy_version,
                function_name=function_name,
                parent_span_id=parent_span_id,
                provider_trace_uuid=provider_trace_uuid,
                resolved_model=resolved_model,
                cost_usd_reported=cost_usd_reported,
                guard_findings=guard_findings,
                output_hash=output_hash,
                reasoning_effort=reasoning_effort,
                timing=timing,
                reasoning_tokens=reasoning_tokens,
                transport_attempts=transport_attempts,
                tool_metadata=tool_metadata,
            )
            return call.id if call is not None else None
        except Exception:
            logger.exception("Failed to persist LLM call telemetry")
            return None


class CompatConfiguratorClient:
    def __init__(
        self,
        workspace_id: uuid.UUID,
        configurator_session_id: uuid.UUID | None = None,
        *,
        chat: OpenAICompatChatClient | None = None,
        reasoning_effort: str = "high",
        pricing_version: str | None = None,
        prices: ModelPrices | None = None,
    ) -> None:
        self._workspace_id = workspace_id
        self._configurator_session_id = configurator_session_id
        self._chat = _require_chat(chat)
        self._reasoning_effort = reasoning_effort
        self._pricing_version = pricing_version or CURRENT_OPPER_PRICING_VERSION
        self._prices = prices
        self._context_manifest: dict[str, object] = {}
        self._context_policy_version: str | None = None

    def set_context_manifest(
        self,
        manifest: dict[str, object],
        policy_version: str,
    ) -> None:
        self._context_manifest = manifest
        self._context_policy_version = policy_version

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> Any:
        from backend.agents.configurator import TOOL_CONFIG, ToolCall, TurnResponse

        insight = CompatInsightClient(
            self._workspace_id,
            chat=self._chat,
            pricing_version=self._pricing_version,
            prices=self._prices,
            context_manifest=self._context_manifest,
            context_policy_version=self._context_policy_version,
            function_name=function_name_for(AgentRole.CONFIGURATOR),
        )
        completion = await insight._complete(
            system=system,
            messages=messages,
            purpose=purpose,
            conversation_id=conversation_id,
            tool_config=TOOL_CONFIG,
            reasoning_effort=self._reasoning_effort,
            skill_role="configurator",
            skill_version=1,
            configurator_session_id=self._configurator_session_id,
        )
        raw_content = _raw_content_from_completion(completion)
        return TurnResponse(
            text=completion.text,
            tool_calls=[
                ToolCall(
                    tool_use_id=call.tool_use_id,
                    name=call.name,
                    input=call.input,
                )
                for call in completion.tool_calls
            ],
            stop_reason=completion.stop_reason,
            raw_content=raw_content,
        )


def _join_text_blocks(blocks: Sequence[Mapping[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if "cachePoint" in block or "reasoningContent" in block:
            continue
        text = block.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return "\n".join(parts)


def _assistant_from_converse(blocks: Sequence[Any]) -> list[dict[str, Any]]:
    text = _join_text_blocks([block for block in blocks if isinstance(block, dict)])
    tool_calls: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict) or "toolUse" not in block:
            continue
        tool_use = block["toolUse"]
        if not isinstance(tool_use, dict):
            continue
        arguments = tool_use.get("input", {})
        tool_calls.append(
            {
                "id": str(tool_use.get("toolUseId") or uuid.uuid4()),
                "type": "function",
                "function": {
                    "name": str(tool_use.get("name", "")),
                    "arguments": json.dumps(
                        arguments if isinstance(arguments, dict) else {},
                        ensure_ascii=True,
                        default=str,
                    ),
                },
            }
        )
    if not text and not tool_calls:
        return []
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return [message]


def _user_from_converse(blocks: Sequence[Any]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    text_parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if "cachePoint" in block or "reasoningContent" in block:
            continue
        if "toolResult" in block and isinstance(block["toolResult"], dict):
            result = block["toolResult"]
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": str(result.get("toolUseId", "")),
                    "content": _tool_result_content(result),
                }
            )
            continue
        text = block.get("text")
        if isinstance(text, str) and text:
            text_parts.append(text)
    if text_parts:
        converted.insert(0, {"role": "user", "content": "\n".join(text_parts)})
    return converted


def _tool_result_content(result: Mapping[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if "text" in item:
                parts.append(str(item["text"]))
            elif "json" in item:
                parts.append(json.dumps(item["json"], default=str))
        if parts:
            return "\n".join(parts)
    if isinstance(content, str):
        return content
    return json.dumps(result, default=str)


def _parse_arguments(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


def _unwrap_openai_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if "choices" in payload:
        return payload
    result = payload.get("result")
    if isinstance(result, dict) and "choices" in result:
        return result
    raise ModelTransientError(
        "OpenAI-compatible gateway returned an unexpected payload"
    )


def _reasoning_from_openai_message(message: Mapping[str, Any]) -> str:
    raw = message.get("reasoning_content")
    if raw is None:
        raw = message.get("reasoning")
    if isinstance(raw, dict):
        raw = raw.get("text") or raw.get("content") or ""
    if isinstance(raw, str):
        return raw
    return ""


def _reasoning_from_converse_blocks(blocks: Sequence[Any]) -> str:
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict) or "reasoningContent" not in block:
            continue
        payload = block["reasoningContent"]
        if not isinstance(payload, dict):
            continue
        text_block = payload.get("reasoningText")
        if isinstance(text_block, dict) and isinstance(text_block.get("text"), str):
            parts.append(text_block["text"])
        elif isinstance(payload.get("text"), str):
            parts.append(payload["text"])
    return "\n".join(part for part in parts if part)


def _raw_content_from_completion(
    completion: CompatCompletion,
) -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    if completion.reasoning.strip():
        raw.append(
            {"reasoningContent": {"reasoningText": {"text": completion.reasoning}}}
        )
    if completion.text:
        raw.append({"text": completion.text})
    for call in completion.tool_calls:
        raw.append(
            {
                "toolUse": {
                    "toolUseId": call.tool_use_id,
                    "name": call.name,
                    "input": call.input,
                }
            }
        )
    return raw
