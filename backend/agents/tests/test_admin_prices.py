"""Admin prices fill in a call's cost only when the provider reports none.

Hermetic: a fake chat returns a fixed completion and ``record_llm_call`` is
replaced, so nothing reaches the database or a model.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from backend.agents import openai_compat_client
from backend.agents.openai_compat_client import (
    CompatCompletion,
    CompatConfiguratorClient,
    CompatInsightClient,
    cost_from_prices,
)

PRICES = (Decimal("1.25"), Decimal("0.125"), Decimal("10"))
TOKENS = {"input": 1000, "output": 200, "cache_read": 500, "cache_write": 100}
# (1000 + 100 cache write) * 1.25 + 500 * 0.125 + 200 * 10, per million tokens.
PRICED_COST = Decimal("0.0034375")


class _FakeChat:
    model_id = "openai/fake-model"

    def __init__(self, completion: CompatCompletion) -> None:
        self._completion = completion

    async def complete(self, **_kwargs: Any) -> CompatCompletion:
        return self._completion


def _completion(cost: Decimal | None) -> CompatCompletion:
    return CompatCompletion(
        text="ok",
        tool_calls=(),
        stop_reason="end_turn",
        tokens=dict(TOKENS),
        cost_usd=cost,
    )


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    async def fake_record(**kwargs: Any) -> None:
        calls.append(kwargs)
        return None

    monkeypatch.setattr(openai_compat_client, "record_llm_call", fake_record)
    yield calls


def _insight_turn(client: CompatInsightClient) -> None:
    asyncio.run(
        client._complete(
            system=[],
            messages=[],
            purpose="admin_price_test",
            conversation_id=None,
            tool_config=None,
            reasoning_effort="low",
            skill_role="answer",
            skill_version=4,
        )
    )


def test_cost_from_prices_bills_each_token_class_at_its_price() -> None:
    assert cost_from_prices(TOKENS, PRICES) == PRICED_COST


def test_cost_from_prices_is_unknown_without_prices() -> None:
    assert cost_from_prices(TOKENS, None) is None


def test_cost_from_prices_is_unknown_when_any_price_is_unset() -> None:
    assert cost_from_prices(TOKENS, (PRICES[0], None, PRICES[2])) is None
    assert cost_from_prices(TOKENS, (None, PRICES[1], PRICES[2])) is None


def test_insight_records_admin_price_cost_when_provider_reports_none(
    recorded: list[dict[str, Any]],
) -> None:
    client = CompatInsightClient(
        uuid.uuid4(), chat=_FakeChat(_completion(None)), prices=PRICES
    )

    _insight_turn(client)

    assert len(recorded) == 1
    assert recorded[0]["cost_usd_reported"] == PRICED_COST
    assert recorded[0]["tokens"] == TOKENS


def test_provider_reported_cost_wins_over_admin_prices(
    recorded: list[dict[str, Any]],
) -> None:
    client = CompatInsightClient(
        uuid.uuid4(), chat=_FakeChat(_completion(Decimal("0.00042"))), prices=PRICES
    )

    _insight_turn(client)

    assert recorded[0]["cost_usd_reported"] == Decimal("0.00042")


def test_unpriced_call_stays_unreported(recorded: list[dict[str, Any]]) -> None:
    client = CompatInsightClient(uuid.uuid4(), chat=_FakeChat(_completion(None)))

    _insight_turn(client)

    assert recorded[0]["cost_usd_reported"] is None


def test_configurator_records_admin_price_cost(
    recorded: list[dict[str, Any]],
) -> None:
    client = CompatConfiguratorClient(
        uuid.uuid4(), chat=_FakeChat(_completion(None)), prices=PRICES
    )

    asyncio.run(client.invoke_turn(system=[], messages=[], purpose="admin_price_test"))

    assert recorded[0]["cost_usd_reported"] == PRICED_COST


def test_failed_telemetry_write_is_logged_and_does_not_fail_the_turn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken_record(**_kwargs: Any) -> None:
        raise RuntimeError("telemetry database is down")

    monkeypatch.setattr(openai_compat_client, "record_llm_call", broken_record)
    client = CompatInsightClient(
        uuid.uuid4(), chat=_FakeChat(_completion(None)), prices=PRICES
    )

    with caplog.at_level(logging.ERROR, logger=openai_compat_client.__name__):
        _insight_turn(client)

    failures = [r for r in caplog.records if "Failed to persist" in r.getMessage()]
    assert failures
    assert failures[0].exc_info is not None
