from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    LlmCall,
    WorkspaceCostDaily,
    llm_calls_table,
    workspace_cost_daily_table,
)
from backend.shared.db import metadata_session

logger = logging.getLogger(__name__)

CURRENT_BEDROCK_PRICING_VERSION = "2026-Q2"
LEGACY_BEDROCK_PRICING_VERSION = "2025-Q1"
CURRENT_CLOUDFLARE_PRICING_VERSION = "2026-Q3-cf"
CLOUDFLARE_GLM_FLASH_MODEL_ID = "@cf/zai-org/glm-5.3-flash"
CURRENT_FIREWORKS_PRICING_VERSION = "2026-Q3-fw"
FIREWORKS_DEEPSEEK_V4_PRO_MODEL_ID = "accounts/fireworks/models/deepseek-v4-pro-0813"
FIREWORKS_DEEPSEEK_V4_FLASH_MODEL_ID = (
    "accounts/fireworks/models/deepseek-v4-flash-0731"
)
FIREWORKS_GLM_53_MODEL_ID = "accounts/fireworks/models/glm-5p3"
FIREWORKS_GLM_53_FLASH_MODEL_ID = "accounts/fireworks/models/glm-5p3-flash"
CURRENT_OPPER_PRICING_VERSION = "2026-Q3-opper"
# Workspace model providers without a built-in price table; cost comes from the
# admin-entered prices or stays unknown.
CUSTOM_PRICING_VERSION = "custom"
FAKE_MODEL_ID = "fake/etchbi"
FAKE_PRICING_VERSION = "fake-v1"
OPPER_MUSE_SPARK_13_MODEL_ID = "meta/muse-spark-1.3"
OPPER_GEMINI_38_FLASH_MODEL_ID = "gemini/gemini-3.8-flash"
OPPER_GROK_46_MODEL_ID = "xai/grok-4.6"
OPPER_QWEN_38_MAX_MODEL_ID = "alibaba:global/qwen3.8-max"
OPPER_GPT_56_TERRA_MODEL_ID = "openai/gpt-5.6-terra"
OPPER_GLM_53_FLASH_MODEL_ID = "deepinfra/zai-org/GLM-5.3-Flash"
OPPER_MIMO_V26_PRO_MODEL_ID = "deepinfra/XiaomiMiMo/MiMo-V2.6-Pro"
OPPER_GPT_61_SOL_AWS_MODEL_ID = "aws/gpt-6.1-sol"
OPPER_GPT_61_SOL_OPENAI_MODEL_ID = "openai/gpt-6.1-sol"
LLM_INFERENCE_COST_CATEGORY = "llm_inference"
USD_MICRO = Decimal("0.000001")
ONE_MILLION = Decimal("1000000")
# Unpriced (model_id, pricing_version) pairs already warned about in this process.
_warned_unpriced: set[tuple[str, str]] = set()


@dataclass(frozen=True, slots=True)
class PricingRates:
    input_per_million: Decimal
    cache_read_per_million: Decimal
    cache_write_per_million: Decimal
    output_per_million: Decimal


def _usd(value: str) -> Decimal:
    return Decimal(value)


# AWS Bedrock snapshot published 2026-05-01, normalized under the 2026-Q2 label.
# `cache_write_per_million` tracks the standard 5-minute Bedrock cache-write rate.
# The current schema stores one cache-write token bucket and does not distinguish
# between 5-minute and 1-hour prompt-cache TTLs.
PRICING_TABLE: dict[tuple[str, str], PricingRates] = {
    (FAKE_MODEL_ID, FAKE_PRICING_VERSION): PricingRates(
        input_per_million=_usd("0"),
        cache_read_per_million=_usd("0"),
        cache_write_per_million=_usd("0"),
        output_per_million=_usd("0"),
    ),
    (
        "us.anthropic.claude-sonnet-4-6",
        CURRENT_BEDROCK_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("3.00"),
        cache_read_per_million=_usd("0.30"),
        cache_write_per_million=_usd("3.75"),
        output_per_million=_usd("15.00"),
    ),
    (
        "global.anthropic.claude-haiku-4-5-20251001-v1:0",
        CURRENT_BEDROCK_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("1.00"),
        cache_read_per_million=_usd("0.10"),
        cache_write_per_million=_usd("1.25"),
        output_per_million=_usd("5.00"),
    ),
    (
        "us.anthropic.claude-opus-4-7",
        CURRENT_BEDROCK_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("5.00"),
        cache_read_per_million=_usd("0.50"),
        cache_write_per_million=_usd("6.25"),
        output_per_million=_usd("25.00"),
    ),
    (
        "anthropic.claude-3-7-sonnet-20250219-v1:0",
        LEGACY_BEDROCK_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("3.00"),
        cache_read_per_million=_usd("0.30"),
        cache_write_per_million=_usd("3.75"),
        output_per_million=_usd("15.00"),
    ),
    (
        CLOUDFLARE_GLM_FLASH_MODEL_ID,
        CURRENT_CLOUDFLARE_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("0.15"),
        cache_read_per_million=_usd("0.03"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("0.50"),
    ),
    (
        FIREWORKS_DEEPSEEK_V4_PRO_MODEL_ID,
        CURRENT_FIREWORKS_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("1.32"),
        cache_read_per_million=_usd("0.044"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("3.96"),
    ),
    (
        FIREWORKS_DEEPSEEK_V4_FLASH_MODEL_ID,
        CURRENT_FIREWORKS_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("0.22"),
        cache_read_per_million=_usd("0.007"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("0.66"),
    ),
    (
        FIREWORKS_GLM_53_MODEL_ID,
        CURRENT_FIREWORKS_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("1.40"),
        cache_read_per_million=_usd("0.26"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("4.40"),
    ),
    (
        FIREWORKS_GLM_53_FLASH_MODEL_ID,
        CURRENT_FIREWORKS_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("0.15"),
        cache_read_per_million=_usd("0.03"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("0.50"),
    ),
    (
        OPPER_MUSE_SPARK_13_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        input_per_million=_usd("1.25"),
        cache_read_per_million=_usd("0.15"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("4.25"),
    ),
    (
        OPPER_GEMINI_38_FLASH_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper Gemini Developer API intro rates through 2026-12-31.
        # Cached input is Google's usual 25% of input; thinking bills as output.
        input_per_million=_usd("0.75"),
        cache_read_per_million=_usd("0.1875"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("3.75"),
    ),
    (
        OPPER_GROK_46_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper xAI Grok 4.6 <200k prompt rates. Bake-off prompts stay under
        # the 200k cliff ($4 / $1 / $12). Cached input is $0.50; writes $0.
        input_per_million=_usd("2.00"),
        cache_read_per_million=_usd("0.50"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("6.00"),
    ),
    (
        OPPER_QWEN_38_MAX_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper Alibaba Cloud Qwen3.8-Max. Implicit cache reads $0.25;
        # writes are not billed separately.
        input_per_million=_usd("2.00"),
        cache_read_per_million=_usd("0.25"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("6.00"),
    ),
    (
        OPPER_GPT_56_TERRA_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper OpenAI GPT-5.6 Terra. Cached input is 10% of input ($0.20);
        # writes are not billed separately.
        input_per_million=_usd("2.00"),
        cache_read_per_million=_usd("0.20"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("12.00"),
    ),
    (
        OPPER_GLM_53_FLASH_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper DeepInfra GLM-5.3-Flash list rates. Cached input is 20% of
        # input ($0.03); writes are not billed separately.
        input_per_million=_usd("0.15"),
        cache_read_per_million=_usd("0.03"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("0.50"),
    ),
    (
        OPPER_MIMO_V26_PRO_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper DeepInfra MiMo-V2.6-Pro list rates, read from the Opper model
        # catalog (GET /v3/models, 2026-09-28). Writes are not billed separately.
        input_per_million=_usd("0.435"),
        cache_read_per_million=_usd("0.0036"),
        cache_write_per_million=_usd("0.00"),
        output_per_million=_usd("0.87"),
    ),
    (
        OPPER_GPT_61_SOL_AWS_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper AWS GPT-6.1 Sol list rates, read from the Opper model catalog
        # (GET /v3/compat/models, 2026-10-06).
        input_per_million=_usd("2.00"),
        cache_read_per_million=_usd("0.10"),
        cache_write_per_million=_usd("2.50"),
        output_per_million=_usd("10.00"),
    ),
    (
        OPPER_GPT_61_SOL_OPENAI_MODEL_ID,
        CURRENT_OPPER_PRICING_VERSION,
    ): PricingRates(
        # Opper OpenAI GPT-6.1 Sol list rates, read from the Opper model catalog
        # (GET /v3/compat/models, 2026-10-12): the same as the AWS route.
        input_per_million=_usd("2.00"),
        cache_read_per_million=_usd("0.10"),
        cache_write_per_million=_usd("2.50"),
        output_per_million=_usd("10.00"),
    ),
}


_SAFE_OUTCOME_KEYS = frozenset({"status", "path", "code", "gave_up", "scope_repairs"})


def _redact_tool_outcome(value: object, *, key: str = "") -> object:
    """Keep bounded diagnostic identifiers, never free-form model feedback."""
    if isinstance(value, Mapping):
        return {
            name: _redact_tool_outcome(item, key=name)
            for name, item in value.items()
            if isinstance(name, str)
            and name not in {"problem", "repair"}
            and not (
                isinstance(item, str)
                and name not in _SAFE_OUTCOME_KEYS
                and (len(item) > 64 or any(char.isspace() for char in item))
            )
        }
    if isinstance(value, list):
        return [
            _redact_tool_outcome(item, key=key)
            for item in value
            if not (
                isinstance(item, str)
                and key not in _SAFE_OUTCOME_KEYS
                and (len(item) > 64 or any(char.isspace() for char in item))
            )
        ]
    return value


async def record_llm_call(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    purpose: str,
    model_id: str,
    pricing_version: str,
    tokens: Mapping[str, int],
    system_prompt_hash: str,
    tool_calls: list[dict[str, object]],
    output: str | None,
    started_at: datetime,
    completed_at: datetime | None,
    error_code: str | None = None,
    skill_role: str | None = None,
    skill_version: str | int | None = None,
    turn_id: uuid.UUID | None = None,
    configurator_session_id: uuid.UUID | None = None,
    context_manifest: Mapping[str, object] | None = None,
    context_policy_version: str | None = None,
    persist_content: bool = False,
    function_name: str | None = None,
    parent_span_id: str | None = None,
    provider_trace_uuid: str | None = None,
    resolved_model: str | None = None,
    cost_usd_reported: Decimal | None = None,
    guard_findings: list[dict[str, object]] | None = None,
    output_hash: str | None = None,
    reasoning_effort: str | None = None,
    timing: Mapping[str, int | None] | None = None,
    reasoning_tokens: int | None = None,
    transport_attempts: int | None = None,
    tool_metadata: list[dict[str, object]] | None = None,
) -> LlmCall:
    prompt_token_count = _token_count(tokens, "input")
    completion_token_count = _token_count(tokens, "output")
    cache_read_token_count = _token_count(tokens, "cache_read")
    cache_write_token_count = _token_count(tokens, "cache_write")
    usage_unknown = (
        error_code is not None
        and cost_usd_reported is None
        and not any(
            (
                prompt_token_count,
                completion_token_count,
                cache_read_token_count,
                cache_write_token_count,
            )
        )
    )
    cost_category = classify_cost_category(purpose)
    cost_unknown = False
    if cost_usd_reported is not None:
        # The gateway's own figure wins, so a model with no rate in the table
        # (one being tried out) still gets its call recorded and costed.
        cost_usd_estimated = Decimal(cost_usd_reported).quantize(
            USD_MICRO, rounding=ROUND_HALF_UP
        )
    elif (model_id, pricing_version) not in PRICING_TABLE:
        # Never fail a call over a price: record it at 0 and flag it.
        cost_usd_estimated = Decimal("0").quantize(USD_MICRO)
        cost_unknown = True
        _warn_unpriced(model_id=model_id, pricing_version=pricing_version)
    else:
        cost_usd_estimated = estimate_cost_usd(
            rates=_pricing_rates(model_id=model_id, pricing_version=pricing_version),
            prompt_token_count=prompt_token_count,
            completion_token_count=completion_token_count,
            cache_read_token_count=cache_read_token_count,
            cache_write_token_count=cache_write_token_count,
        )
    stored_output = output
    stored_tools: list[dict[str, object]] = list(tool_calls)
    stored_hash = output_hash
    if not persist_content:
        if stored_output and stored_hash is None:
            stored_hash = hashlib.sha256(stored_output.encode("utf-8")).hexdigest()
        stored_output = None
        stored_tools = [
            {"name": str(call.get("name") or call.get("tool") or "")}
            for call in stored_tools
            if isinstance(call, dict)
        ]

    first_byte_ms = timing.get("first_byte_ms") if timing else None
    first_reasoning_ms = timing.get("first_reasoning_ms") if timing else None
    first_content_ms = timing.get("first_content_ms") if timing else None
    stream_end_ms = timing.get("stream_end_ms") if timing else None

    llm_call = LlmCall(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        turn_id=turn_id,
        configurator_session_id=configurator_session_id,
        purpose=purpose,
        model_id=model_id,
        pricing_version=pricing_version,
        system_prompt_hash=system_prompt_hash,
        prompt_token_count=prompt_token_count,
        completion_token_count=completion_token_count,
        cache_read_token_count=cache_read_token_count,
        cache_write_token_count=cache_write_token_count,
        cost_usd_estimated=cost_usd_estimated,
        usage_unknown=usage_unknown,
        cost_unknown=cost_unknown,
        cost_category=cost_category,
        tool_calls=stored_tools,
        output=stored_output,
        started_at=started_at,
        completed_at=completed_at,
        error_code=error_code,
        skill_role=skill_role,
        skill_version=None if skill_version is None else str(skill_version),
        context_manifest=dict(context_manifest or {}),
        context_policy_version=context_policy_version,
        function_name=function_name,
        parent_span_id=parent_span_id,
        provider_trace_uuid=provider_trace_uuid,
        resolved_model=resolved_model,
        cost_usd_reported=cost_usd_reported,
        guard_findings=list(guard_findings or []),
        output_hash=stored_hash,
        reasoning_effort=reasoning_effort,
        first_byte_ms=first_byte_ms,
        first_reasoning_ms=first_reasoning_ms,
        first_content_ms=first_content_ms,
        stream_end_ms=stream_end_ms,
        reasoning_token_count=reasoning_tokens,
        transport_attempts=transport_attempts,
        tool_metadata=[
            {
                **entry,
                **(
                    {"outcome": _redact_tool_outcome(entry["outcome"])}
                    if not persist_content and "outcome" in entry
                    else {}
                ),
            }
            for entry in (tool_metadata or [])
        ],
    )

    async with metadata_session() as session:
        session.add(llm_call)
        await session.flush()
        await _increment_daily_cost(
            session,
            day=_utc_day(started_at),
            workspace_id=workspace_id,
            cost_category=cost_category,
            cost_usd_estimated=cost_usd_estimated,
            usage_unknown=usage_unknown,
        )
        await session.commit()

    return llm_call


async def stamp_tool_outcome(
    llm_call_id: uuid.UUID,
    tool_use_id: str,
    outcome: Mapping[str, object],
    *,
    persist_content: bool = False,
) -> None:
    """Stamp the execution outcome of a tool onto its llm_calls row.

    Locates the tool_metadata entry matching tool_use_id and merges outcome dict.
    If no entry matches, appends the tool id and its outcome.
    If the row does not exist, logs debug and no-ops safely.
    """
    stored_outcome = dict(outcome)
    if not persist_content:
        stored_outcome = cast(dict[str, object], _redact_tool_outcome(stored_outcome))
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(llm_calls_table.c.tool_metadata).where(
                llm_calls_table.c.id == llm_call_id
            )
        )
        row = result.first()
        if row is None:
            logger.debug(
                "Cannot stamp tool outcome: llm_call %s not found", llm_call_id
            )
            return

        current_metadata = list(row[0] or [])
        matched = False
        new_metadata: list[dict[str, object]] = []
        for entry in current_metadata:
            if isinstance(entry, dict) and entry.get("tool_use_id") == tool_use_id:
                matched = True
                updated = dict(entry)
                updated["outcome"] = stored_outcome
                new_metadata.append(updated)
            else:
                new_metadata.append(entry if isinstance(entry, dict) else {})

        if not matched:
            new_metadata.append({"tool_use_id": tool_use_id, "outcome": stored_outcome})

        await session.execute(
            sa.update(llm_calls_table)
            .where(llm_calls_table.c.id == llm_call_id)
            .values(tool_metadata=new_metadata)
        )
        await session.commit()


async def roll_up_daily_costs(
    day: date,
    *,
    workspace_id: uuid.UUID | None = None,
) -> list[WorkspaceCostDaily]:
    async with metadata_session() as session:
        rows = await _roll_up_daily_costs(session, day=day, workspace_id=workspace_id)
        await session.commit()
        return rows


def classify_cost_category(purpose: str) -> str:
    del purpose
    return LLM_INFERENCE_COST_CATEGORY


def estimate_cost_usd(
    *,
    rates: PricingRates,
    prompt_token_count: int,
    completion_token_count: int,
    cache_read_token_count: int,
    cache_write_token_count: int,
) -> Decimal:
    total = (
        Decimal(prompt_token_count) * rates.input_per_million
        + Decimal(completion_token_count) * rates.output_per_million
        + Decimal(cache_read_token_count) * rates.cache_read_per_million
        + Decimal(cache_write_token_count) * rates.cache_write_per_million
    ) / ONE_MILLION
    return total.quantize(USD_MICRO, rounding=ROUND_HALF_UP)


def _warn_unpriced(*, model_id: str, pricing_version: str) -> None:
    key = (model_id, pricing_version)
    if key in _warned_unpriced:
        return
    _warned_unpriced.add(key)
    logger.warning(
        "No price for model %r at pricing version %r; recording cost as 0 "
        "(cost_unknown)",
        model_id,
        pricing_version,
    )


def _pricing_rates(*, model_id: str, pricing_version: str) -> PricingRates:
    try:
        return PRICING_TABLE[(model_id, pricing_version)]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported pricing key: {(model_id, pricing_version)!r}"
        ) from exc


def _token_count(tokens: Mapping[str, int], key: str) -> int:
    count = int(tokens.get(key, 0))
    if count < 0:
        raise ValueError(f"Token count for {key!r} must be non-negative.")
    return count


def _utc_day(moment: datetime) -> date:
    if moment.tzinfo is None:
        return moment.date()
    return moment.astimezone(UTC).date()


async def _increment_daily_cost(
    session: AsyncSession,
    *,
    day: date,
    workspace_id: uuid.UUID,
    cost_category: str,
    cost_usd_estimated: Decimal,
    usage_unknown: bool,
) -> None:
    await session.execute(
        insert(workspace_cost_daily_table)
        .values(
            workspace_id=workspace_id,
            day=day,
            cost_category=cost_category,
            cost_usd_total=cost_usd_estimated,
            llm_call_count=1,
            unknown_cost_call_count=int(usage_unknown),
        )
        .on_conflict_do_update(
            index_elements=[
                workspace_cost_daily_table.c.workspace_id,
                workspace_cost_daily_table.c.day,
                workspace_cost_daily_table.c.cost_category,
            ],
            set_={
                "cost_usd_total": (
                    workspace_cost_daily_table.c.cost_usd_total + cost_usd_estimated
                ),
                "llm_call_count": workspace_cost_daily_table.c.llm_call_count + 1,
                "unknown_cost_call_count": (
                    workspace_cost_daily_table.c.unknown_cost_call_count
                    + int(usage_unknown)
                ),
            },
        )
    )


async def _roll_up_daily_costs(
    session: AsyncSession,
    *,
    day: date,
    workspace_id: uuid.UUID | None,
) -> list[WorkspaceCostDaily]:
    day_expr = sa.cast(sa.func.timezone("UTC", llm_calls_table.c.started_at), sa.Date)
    statement = (
        sa.select(
            llm_calls_table.c.workspace_id,
            day_expr.label("day"),
            llm_calls_table.c.cost_category,
            sa.func.sum(llm_calls_table.c.cost_usd_estimated).label("cost_usd_total"),
            sa.func.count().label("llm_call_count"),
            sa.func.sum(sa.cast(llm_calls_table.c.usage_unknown, sa.Integer())).label(
                "unknown_cost_call_count"
            ),
        )
        .where(day_expr == day)
        .group_by(
            llm_calls_table.c.workspace_id,
            day_expr,
            llm_calls_table.c.cost_category,
        )
    )
    if workspace_id is not None:
        statement = statement.where(llm_calls_table.c.workspace_id == workspace_id)

    rows = (await session.execute(statement)).all()
    rollups: list[WorkspaceCostDaily] = []
    for row in rows:
        await session.execute(
            insert(workspace_cost_daily_table)
            .values(
                workspace_id=row.workspace_id,
                day=row.day,
                cost_category=row.cost_category,
                cost_usd_total=row.cost_usd_total,
                llm_call_count=row.llm_call_count,
                unknown_cost_call_count=row.unknown_cost_call_count,
            )
            .on_conflict_do_update(
                index_elements=[
                    workspace_cost_daily_table.c.workspace_id,
                    workspace_cost_daily_table.c.day,
                    workspace_cost_daily_table.c.cost_category,
                ],
                set_={
                    "cost_usd_total": row.cost_usd_total,
                    "llm_call_count": row.llm_call_count,
                    "unknown_cost_call_count": row.unknown_cost_call_count,
                },
            )
        )
        rollups.append(
            WorkspaceCostDaily(
                workspace_id=row.workspace_id,
                day=row.day,
                cost_category=row.cost_category,
                cost_usd_total=row.cost_usd_total,
                llm_call_count=row.llm_call_count,
                unknown_cost_call_count=row.unknown_cost_call_count,
            )
        )

    return rollups
