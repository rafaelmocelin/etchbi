from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from backend.observability import cost_tracker
from backend.observability.cost_tracker import (
    CLOUDFLARE_GLM_FLASH_MODEL_ID,
    CURRENT_BEDROCK_PRICING_VERSION,
    CURRENT_CLOUDFLARE_PRICING_VERSION,
    CURRENT_FIREWORKS_PRICING_VERSION,
    CURRENT_OPPER_PRICING_VERSION,
    FIREWORKS_DEEPSEEK_V4_PRO_MODEL_ID,
    FIREWORKS_GLM_53_MODEL_ID,
    LEGACY_BEDROCK_PRICING_VERSION,
    LLM_INFERENCE_COST_CATEGORY,
    OPPER_GEMINI_38_FLASH_MODEL_ID,
    OPPER_GLM_53_FLASH_MODEL_ID,
    OPPER_GPT_56_TERRA_MODEL_ID,
    OPPER_GPT_61_SOL_AWS_MODEL_ID,
    OPPER_GROK_46_MODEL_ID,
    OPPER_MIMO_V26_PRO_MODEL_ID,
    OPPER_MUSE_SPARK_13_MODEL_ID,
    OPPER_QWEN_38_MAX_MODEL_ID,
    record_llm_call,
    stamp_tool_outcome,
)
from backend.shared.db import get_engine, metadata_session


def run_cost_tracker_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Test', 'test', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO connections"
                " (id, workspace_id, name, host, port, database_name, username,"
                "  password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Test', 'h', 5432, 'db', 'u', :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                "INSERT INTO datasets"
                " (id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :ws, :conn, 'public', 'orders', 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.execute(
            text(
                "INSERT INTO conversations (id, workspace_id, dataset_id)"
                " VALUES (:id, :ws, :ds)"
            ),
            {"id": conversation_id, "ws": workspace_id, "ds": dataset_id},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_cost_daily WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM llm_calls WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text(
                "DELETE FROM conversation_turns"
                " WHERE conversation_id IN ("
                "  SELECT id FROM conversations WHERE workspace_id = :ws"
                " )"
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


def test_record_llm_call_persists_sonnet_cost_and_daily_rollup() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        started_at = datetime(2026, 5, 2, 11, 30, tzinfo=UTC)
        completed_at = datetime(2026, 5, 2, 11, 31, tzinfo=UTC)
        expected_cost = Decimal("0.014925")

        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            conversation_id,
            connection_id=connection_id,
            dataset_id=dataset_id,
        )
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                purpose="answer-question",
                model_id="us.anthropic.claude-sonnet-4-6",
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 300,
                },
                system_prompt_hash="abc123",
                tool_calls=[{"tool": "sql"}],
                output="Revenue increased month over month.",
                started_at=started_at,
                completed_at=completed_at,
            )

            assert llm_call.workspace_id == workspace_id
            assert llm_call.conversation_id == conversation_id
            assert llm_call.pricing_version == CURRENT_BEDROCK_PRICING_VERSION
            assert llm_call.cost_category == LLM_INFERENCE_COST_CATEGORY
            assert llm_call.cost_usd_estimated == expected_cost

            async with metadata_session() as session:
                rollup = (
                    await session.execute(
                        text(
                            """
                            SELECT cost_usd_total, llm_call_count
                            FROM workspace_cost_daily
                            WHERE workspace_id = :workspace_id
                              AND day = :day
                              AND cost_category = :cost_category
                            """
                        ),
                        {
                            "workspace_id": workspace_id,
                            "day": started_at.date(),
                            "cost_category": LLM_INFERENCE_COST_CATEGORY,
                        },
                    )
                ).one()

            assert rollup.cost_usd_total == expected_cost
            assert rollup.llm_call_count == 1
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


@pytest.mark.parametrize(
    ("model_id", "tokens", "expected_cost"),
    [
        pytest.param(
            "global.anthropic.claude-haiku-4-5-20251001-v1:0",
            {
                "input": 4_000,
                "output": 250,
                "cache_read": 1_500,
                "cache_write": 600,
            },
            Decimal("0.006150"),
            id="haiku-4-5",
        ),
        pytest.param(
            "us.anthropic.claude-opus-4-7",
            {
                "input": 3_000,
                "output": 700,
                "cache_read": 500,
                "cache_write": 200,
            },
            Decimal("0.034000"),
            id="opus-4-7",
        ),
    ],
)
def test_record_llm_call_uses_latest_bedrock_rates(
    model_id: str,
    tokens: dict[str, int],
    expected_cost: Decimal,
) -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 5, 2, 12, 0, tzinfo=UTC)
        completed_at = datetime(2026, 5, 2, 12, 1, tzinfo=UTC)

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=model_id,
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens=tokens,
                system_prompt_hash="fixture-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )

            assert llm_call.cost_usd_estimated == expected_cost
            assert llm_call.cost_category == LLM_INFERENCE_COST_CATEGORY
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_cloudflare_glm_flash_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 3, 12, 1, tzinfo=UTC)
        expected_cost = Decimal("0.000580")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=CLOUDFLARE_GLM_FLASH_MODEL_ID,
                pricing_version=CURRENT_CLOUDFLARE_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="glm-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == CLOUDFLARE_GLM_FLASH_MODEL_ID
            assert llm_call.pricing_version == CURRENT_CLOUDFLARE_PRICING_VERSION
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_fireworks_deepseek_v4_pro_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 12, 1, tzinfo=UTC)
        expected_cost = Decimal("0.004664")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=FIREWORKS_DEEPSEEK_V4_PRO_MODEL_ID,
                pricing_version=CURRENT_FIREWORKS_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="fw-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == FIREWORKS_DEEPSEEK_V4_PRO_MODEL_ID
            assert llm_call.pricing_version == CURRENT_FIREWORKS_PRICING_VERSION
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_fireworks_glm_53_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 12, 1, tzinfo=UTC)
        expected_cost = Decimal("0.005260")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=FIREWORKS_GLM_53_MODEL_ID,
                pricing_version=CURRENT_FIREWORKS_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="fw-glm-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == FIREWORKS_GLM_53_MODEL_ID
            assert llm_call.pricing_version == CURRENT_FIREWORKS_PRICING_VERSION
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_muse_spark_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 12, 1, tzinfo=UTC)
        expected_cost = Decimal("0.004775")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_MUSE_SPARK_13_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_MUSE_SPARK_13_MODEL_ID
            assert llm_call.pricing_version == CURRENT_OPPER_PRICING_VERSION
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_gemini_38_flash_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.003563")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_GEMINI_38_FLASH_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-gemini-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_GEMINI_38_FLASH_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_grok_46_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.007500")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_GROK_46_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-grok-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_GROK_46_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_qwen_38_max_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.007250")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_QWEN_38_MAX_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-qwen-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_QWEN_38_MAX_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_gpt_56_terra_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.010200")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_GPT_56_TERRA_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-terra-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_GPT_56_TERRA_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_glm_53_flash_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 4, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 4, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.000580")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_GLM_53_FLASH_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-glm-flash-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_GLM_53_FLASH_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_mimo_v26_pro_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 9, 28, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 9, 28, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.001309")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_MIMO_V26_PRO_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-mimo-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_MIMO_V26_PRO_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_uses_opper_aws_gpt_61_sol_rates() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 10, 6, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 10, 6, 16, 1, tzinfo=UTC)
        expected_cost = Decimal("0.009100")

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id=OPPER_GPT_61_SOL_AWS_MODEL_ID,
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={
                    "input": 2_000,
                    "output": 500,
                    "cache_read": 1_000,
                    "cache_write": 0,
                },
                system_prompt_hash="opper-sol-hash",
                tool_calls=[],
                output="ok",
                started_at=started_at,
                completed_at=completed_at,
            )
            assert llm_call.model_id == OPPER_GPT_61_SOL_AWS_MODEL_ID
            assert llm_call.cost_usd_estimated == expected_cost
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_an_unpriced_model_is_recorded_at_the_gateways_reported_cost() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 10, 6, 16, 0, tzinfo=UTC)
        completed_at = datetime(2026, 10, 6, 16, 1, tzinfo=UTC)
        kwargs: dict[str, Any] = {
            "conversation_id": None,
            "purpose": "answer-question",
            "model_id": "someprovider/model-being-tried",
            "pricing_version": CURRENT_OPPER_PRICING_VERSION,
            "tokens": {
                "input": 2_000,
                "output": 500,
                "cache_read": 0,
                "cache_write": 0,
            },
            "system_prompt_hash": "unpriced-hash",
            "tool_calls": [],
            "output": "ok",
            "started_at": started_at,
            "completed_at": completed_at,
        }

        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                cost_usd_reported=Decimal("0.0012345"),
                **kwargs,
            )
            assert llm_call.cost_usd_estimated == Decimal("0.001235")
            assert llm_call.cost_usd_reported == Decimal("0.0012345")

            assert llm_call.cost_unknown is False

            # With no reported cost the call is still recorded, at zero.
            unpriced = await record_llm_call(workspace_id=workspace_id, **kwargs)
            assert unpriced.cost_usd_estimated == Decimal("0")
            assert unpriced.cost_unknown is True
            assert unpriced.cost_usd_reported is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def _cost_call_kwargs(model_id: str, pricing_version: str) -> dict[str, Any]:
    return {
        "conversation_id": None,
        "purpose": "answer-question",
        "model_id": model_id,
        "pricing_version": pricing_version,
        "tokens": {"input": 1_000, "output": 100, "cache_read": 0, "cache_write": 0},
        "system_prompt_hash": "cost-unknown-hash",
        "tool_calls": [],
        "output": "ok",
        "started_at": datetime(2026, 10, 30, 9, 0, tzinfo=UTC),
        "completed_at": datetime(2026, 10, 30, 9, 1, tzinfo=UTC),
    }


def test_unknown_price_records_zero_cost_flagged_and_rolls_up_as_zero() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                **_cost_call_kwargs(
                    "nobody/unpriced-model", CURRENT_OPPER_PRICING_VERSION
                ),
            )
            assert llm_call.cost_usd_estimated == Decimal("0")
            assert llm_call.cost_unknown is True

            async with metadata_session() as session:
                row = (
                    await session.execute(
                        text(
                            "SELECT cost_usd_total, llm_call_count,"
                            " unknown_cost_call_count FROM workspace_cost_daily"
                            " WHERE workspace_id = :ws"
                        ),
                        {"ws": workspace_id},
                    )
                ).one()
            assert row.cost_usd_total == Decimal("0")
            assert row.llm_call_count == 1
            assert row.unknown_cost_call_count == 0
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_unknown_price_warns_once_per_model_and_pricing_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Record warnings directly on the module logger instead of via caplog: an earlier
    # test can reconfigure logging (e.g. turn off propagation), which hides records
    # from caplog. The warn-once set is reset so test ordering does not matter.
    warned: list[tuple[object, ...]] = []

    def record_warning(message: str, *args: object, **kwargs: object) -> None:
        warned.append(args)

    monkeypatch.setattr(cost_tracker, "_warned_unpriced", set())
    monkeypatch.setattr(cost_tracker.logger, "warning", record_warning)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        model_id = "nobody/warn-once-model"
        other_model_id = "nobody/warn-once-other-model"
        try:
            for _ in range(2):
                await record_llm_call(
                    workspace_id=workspace_id,
                    **_cost_call_kwargs(model_id, CURRENT_OPPER_PRICING_VERSION),
                )
            assert warned == [(model_id, CURRENT_OPPER_PRICING_VERSION)]

            # A distinct model under the same pricing version warns again.
            await record_llm_call(
                workspace_id=workspace_id,
                **_cost_call_kwargs(other_model_id, CURRENT_OPPER_PRICING_VERSION),
            )
            assert warned == [
                (model_id, CURRENT_OPPER_PRICING_VERSION),
                (other_model_id, CURRENT_OPPER_PRICING_VERSION),
            ]

            # The same model under a different pricing version also warns again.
            await record_llm_call(
                workspace_id=workspace_id,
                **_cost_call_kwargs(model_id, LEGACY_BEDROCK_PRICING_VERSION),
            )
            assert warned[-1] == (model_id, LEGACY_BEDROCK_PRICING_VERSION)
            assert len(warned) == 3
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_known_price_is_not_flagged_cost_unknown() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                **_cost_call_kwargs(
                    OPPER_GPT_61_SOL_AWS_MODEL_ID, CURRENT_OPPER_PRICING_VERSION
                ),
            )
            # 1,000 input at $2/M plus 100 output at $10/M.
            assert llm_call.cost_usd_estimated == Decimal("0.003000")
            assert llm_call.cost_unknown is False
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_reported_cost_wins_over_unknown_price_and_is_not_flagged() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                cost_usd_reported=Decimal("0.0042"),
                **_cost_call_kwargs(
                    "nobody/reported-model", CURRENT_OPPER_PRICING_VERSION
                ),
            )
            assert llm_call.cost_usd_estimated == Decimal("0.004200")
            assert llm_call.cost_unknown is False
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_preserves_historical_pricing_versions() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        started_at = datetime(2026, 5, 2, 13, 0, tzinfo=UTC)
        completed_at = datetime(2026, 5, 2, 13, 1, tzinfo=UTC)

        await _seed_workspace(workspace_id)
        try:
            historical_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id="anthropic.claude-3-7-sonnet-20250219-v1:0",
                pricing_version=LEGACY_BEDROCK_PRICING_VERSION,
                tokens={
                    "input": 1_500,
                    "output": 250,
                    "cache_read": 750,
                    "cache_write": 200,
                },
                system_prompt_hash="historical",
                tool_calls=[],
                output=None,
                started_at=started_at,
                completed_at=completed_at,
            )
            current_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="answer-question",
                model_id="us.anthropic.claude-opus-4-7",
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens={
                    "input": 1_000,
                    "output": 200,
                    "cache_read": 100,
                    "cache_write": 80,
                },
                system_prompt_hash="current",
                tool_calls=[],
                output=None,
                started_at=started_at,
                completed_at=completed_at,
            )

            assert historical_call.pricing_version == LEGACY_BEDROCK_PRICING_VERSION
            assert historical_call.cost_usd_estimated == Decimal("0.009225")
            assert current_call.pricing_version == CURRENT_BEDROCK_PRICING_VERSION
            assert current_call.cost_usd_estimated == Decimal("0.010550")

            async with metadata_session() as session:
                rollup = (
                    await session.execute(
                        text(
                            """
                            SELECT cost_usd_total, llm_call_count
                            FROM workspace_cost_daily
                            WHERE workspace_id = :workspace_id
                              AND day = :day
                              AND cost_category = :cost_category
                            """
                        ),
                        {
                            "workspace_id": workspace_id,
                            "day": started_at.date(),
                            "cost_category": LLM_INFERENCE_COST_CATEGORY,
                        },
                    )
                ).one()

            assert rollup.cost_usd_total == Decimal("0.019775")
            assert rollup.llm_call_count == 2
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_defaults_to_hash_not_body() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        started_at = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
        output = "Revenue increased month over month."
        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            conversation_id,
            connection_id=connection_id,
            dataset_id=dataset_id,
        )
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                purpose="answer-question",
                model_id="us.anthropic.claude-sonnet-4-6",
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens={"input": 10, "output": 4, "cache_read": 0, "cache_write": 0},
                system_prompt_hash="abc123",
                tool_calls=[{"name": "run_sql", "input": {"sql": "SELECT 1"}}],
                output=output,
                started_at=started_at,
                completed_at=started_at,
                function_name="etchbi.insight",
                parent_span_id="turn-1",
                provider_trace_uuid="trace-uuid",
                resolved_model="deepinfra/zai-org/GLM-5.3-Flash",
                cost_usd_reported=Decimal("0.01"),
                guard_findings=[{"code": "ok"}],
            )
            assert llm_call.output is None
            assert (
                llm_call.output_hash
                == hashlib.sha256(output.encode("utf-8")).hexdigest()
            )
            assert llm_call.tool_calls == [{"name": "run_sql"}]
            assert llm_call.function_name == "etchbi.insight"
            assert llm_call.parent_span_id == "turn-1"
            assert llm_call.provider_trace_uuid == "trace-uuid"
            assert llm_call.resolved_model == "deepinfra/zai-org/GLM-5.3-Flash"
            assert llm_call.cost_usd_reported == Decimal("0.010000")
            assert llm_call.cost_usd_estimated == Decimal("0.010000")
            assert llm_call.guard_findings == [{"code": "ok"}]
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_cancelled_call_marks_provider_usage_unknown() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            started_at = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)
            call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="build_dashboard_tile",
                model_id="deepinfra/zai-org/GLM-5.3-Flash",
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
                system_prompt_hash="abc123",
                tool_calls=[],
                output=None,
                started_at=started_at,
                completed_at=started_at,
                error_code="CancelledError",
            )
            assert call.usage_unknown is True
            async with metadata_session() as session:
                daily_unknown = await session.scalar(
                    text(
                        "SELECT unknown_cost_call_count FROM workspace_cost_daily "
                        "WHERE workspace_id = :workspace_id"
                    ),
                    {"workspace_id": workspace_id},
                )
                ops_unknown = await session.scalar(
                    text(
                        "SELECT unknown_cost_call_count FROM etchbi_ops.v_cost_daily "
                        "WHERE workspace_id = :workspace_id"
                    ),
                    {"workspace_id": workspace_id},
                )
            assert daily_unknown == 1
            assert ops_unknown == 1
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_persist_content_keeps_output() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        started_at = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
        output = "Privileged capture."
        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            conversation_id,
            connection_id=connection_id,
            dataset_id=dataset_id,
        )
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                purpose="answer-question",
                model_id="us.anthropic.claude-sonnet-4-6",
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens={"input": 10, "output": 4, "cache_read": 0, "cache_write": 0},
                system_prompt_hash="abc123",
                tool_calls=[{"name": "run_sql", "input": {"sql": "SELECT 1"}}],
                output=output,
                started_at=started_at,
                completed_at=started_at,
                persist_content=True,
            )
            assert llm_call.output == output
            assert llm_call.tool_calls == [
                {"name": "run_sql", "input": {"sql": "SELECT 1"}}
            ]
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_record_llm_call_timing_and_tool_metadata_roundtrip() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        started_at = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)
        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            conversation_id,
            connection_id=connection_id,
            dataset_id=dataset_id,
        )
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                purpose="plan_report",
                model_id="deepinfra/zai-org/GLM-5.3-Flash",
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={"input": 100, "output": 50, "cache_read": 0, "cache_write": 0},
                system_prompt_hash="hash123",
                tool_calls=[{"name": "propose_report"}],
                output=None,
                started_at=started_at,
                completed_at=started_at,
                reasoning_effort="high",
                timing={
                    "first_byte_ms": 120,
                    "first_reasoning_ms": 150,
                    "first_content_ms": 300,
                    "stream_end_ms": 850,
                },
                reasoning_tokens=32,
                transport_attempts=2,
                tool_metadata=[
                    {
                        "tool_use_id": "tool-1",
                        "name": "propose_report",
                        "fields": [
                            {
                                "name": "metrics",
                                "source": "specified",
                                "high_risk": False,
                            }
                        ],
                        "contradictory": False,
                    }
                ],
            )
            assert llm_call.reasoning_effort == "high"
            assert llm_call.first_byte_ms == 120
            assert llm_call.first_reasoning_ms == 150
            assert llm_call.first_content_ms == 300
            assert llm_call.stream_end_ms == 850
            assert llm_call.reasoning_token_count == 32
            assert llm_call.transport_attempts == 2
            assert llm_call.tool_metadata == [
                {
                    "tool_use_id": "tool-1",
                    "name": "propose_report",
                    "fields": [
                        {"name": "metrics", "source": "specified", "high_risk": False}
                    ],
                    "contradictory": False,
                }
            ]

            # Verify persisted in database
            async with metadata_session() as session:
                result = await session.execute(
                    text(
                        "SELECT reasoning_effort, first_byte_ms, first_reasoning_ms, "
                        "first_content_ms, stream_end_ms, reasoning_token_count, "
                        "transport_attempts, tool_metadata "
                        "FROM llm_calls WHERE id = :id"
                    ),
                    {"id": llm_call.id},
                )
                row = result.mappings().one()
                assert row["reasoning_effort"] == "high"
                assert row["first_byte_ms"] == 120
                assert row["first_reasoning_ms"] == 150
                assert row["first_content_ms"] == 300
                assert row["stream_end_ms"] == 850
                assert row["reasoning_token_count"] == 32
                assert row["transport_attempts"] == 2
                assert row["tool_metadata"] == [
                    {
                        "tool_use_id": "tool-1",
                        "name": "propose_report",
                        "fields": [
                            {
                                "name": "metrics",
                                "source": "specified",
                                "high_risk": False,
                            }
                        ],
                        "contradictory": False,
                    }
                ]
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)


def test_stamp_tool_outcome_updates_matching_and_appends_unmatched() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        started_at = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)
        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            conversation_id,
            connection_id=connection_id,
            dataset_id=dataset_id,
        )
        try:
            llm_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                purpose="plan_report",
                model_id="deepinfra/zai-org/GLM-5.3-Flash",
                pricing_version=CURRENT_OPPER_PRICING_VERSION,
                tokens={"input": 10, "output": 5, "cache_read": 0, "cache_write": 0},
                system_prompt_hash="hash",
                tool_calls=[],
                output=None,
                started_at=started_at,
                completed_at=started_at,
                tool_metadata=[{"tool_use_id": "tool-match", "name": "propose_report"}],
            )

            # 1. Update matching entry
            await stamp_tool_outcome(
                llm_call.id,
                "tool-match",
                {
                    "status": "repair_required",
                    "issues": [{"path": "fields", "code": "missing_field"}],
                },
            )

            async with metadata_session() as session:
                meta = await session.scalar(
                    text("SELECT tool_metadata FROM llm_calls WHERE id = :id"),
                    {"id": llm_call.id},
                )
                assert meta == [
                    {
                        "tool_use_id": "tool-match",
                        "name": "propose_report",
                        "outcome": {
                            "status": "repair_required",
                            "issues": [{"path": "fields", "code": "missing_field"}],
                        },
                    }
                ]

            # 2. Append unmatched entry
            await stamp_tool_outcome(
                llm_call.id,
                "tool-new",
                {"status": "accepted"},
            )

            async with metadata_session() as session:
                meta = await session.scalar(
                    text("SELECT tool_metadata FROM llm_calls WHERE id = :id"),
                    {"id": llm_call.id},
                )
                assert len(meta) == 2
                assert meta[1] == {
                    "tool_use_id": "tool-new",
                    "outcome": {"status": "accepted"},
                }

            # 3. No-op on missing row
            missing_id = uuid.uuid4()
            await stamp_tool_outcome(missing_id, "tool-x", {"status": "ok"})
        finally:
            await _cleanup_workspace(workspace_id)

    run_cost_tracker_test(scenario)
