"""
MP-6a: the model check engine's rules, model override, estimate and result shape.

Hermetic. The arms are injected for the rules. The override tests spy on the provider
record and the chat client factory. Nothing calls a model.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from backend.agents import chat_clients
from backend.agents.model_client import build_insight_client
from backend.agents.model_config import (
    ModelConfig,
    config_fingerprint,
    model_config_override,
    resolve_model_config,
)
from backend.auth.session_cookie import SESSION_COOKIE_NAME
from backend.cli import cli
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmTelemetry,
    CaseScore,
    ItemScore,
)
from backend.evaluation.model_check.estimate import (
    SOL_LOW_PROFILE,
    estimate_model_check_cost,
)
from backend.evaluation.model_check.ids import MODEL_CHECK_WORKSPACE_ID
from backend.evaluation.model_check.run import (
    ArmResult,
    CaseResult,
    ModelCheckResult,
    _in_process_arms,
    run_model_check,
)
from backend.evaluation.model_check.scenarios import LADDER_CASES, TIME_LIMITS
from backend.evaluation.model_check.setup import setup_model_check
from backend.evaluation.tests.test_model_check_setup import (  # noqa: F401
    clean_model_check,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import model_providers

SOL_MODEL = "openai/gpt-6.1-sol"
OVERRIDE_MODEL = "openai/override-model"


@pytest.fixture(autouse=True)
def _hermetic_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_IGNORE_DOTENV", "1")
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "opper-install-key")
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", SOL_MODEL)
    monkeypatch.setenv("ETCHBI_OPPER_REASONING_EFFORT", "low")
    monkeypatch.delenv("ETCHBI_MODEL_PROVIDER_LOCKED", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _config(
    *,
    model_id: str = SOL_MODEL,
    preset: str | None = "opper",
    kind: str = "openai_compatible",
    prices: tuple[Decimal | None, Decimal | None, Decimal | None] = (None, None, None),
) -> ModelConfig:
    return ModelConfig(
        source="workspace",
        kind=kind,  # type: ignore[arg-type]
        preset=preset,
        base_url="https://api.example.test/v3/compat",
        region=None,
        auth_mode="api_key",
        model_id=model_id,
        reasoning_effort="low",
        max_output_tokens=32768,
        strict_tools=True,
        cache_points=False,
        extra_request_fields=None,
        price_input_per_mtok=prices[0],
        price_cached_input_per_mtok=prices[1],
        price_output_per_mtok=prices[2],
        version=1,
        secret="override-secret",
    )


def _arm(
    arm: str = "etchbi",
    *,
    completed: bool = True,
    failed: tuple[str, ...] = (),
    seconds: float = 10.0,
    cost: float | None = 0.01,
    error: str | None = None,
) -> ArmResult:
    return ArmResult(
        arm=arm,  # type: ignore[arg-type]
        completed=completed,
        passed_checks=("result_matches_reference",),
        failed_checks=failed,
        answer_text="An answer.",
        seconds=seconds,
        cost_usd=cost,
        error=error,
    )


def _runners(
    etchbi: Callable[[str], Awaitable[ArmResult]] | None = None,
    control: Callable[[str], Awaitable[ArmResult]] | None = None,
) -> dict[str, Callable[[str], Awaitable[ArmResult]]]:
    async def passing_etchbi(case: str) -> ArmResult:
        return _arm("etchbi")

    async def passing_control(case: str) -> ArmResult:
        return _arm("control")

    return {
        "etchbi": etchbi or passing_etchbi,
        "control": control or passing_control,
    }


# --- The screen's early-stop rules -------------------------------------------------


@pytest.mark.asyncio
async def test_every_case_passing_finishes_the_ladder_as_passed() -> None:
    result = await run_model_check(_config(), arm_runners=_runners())

    assert result.verdict == "passed"
    assert result.state == "passed"
    assert [case.case for case in result.cases] == list(LADDER_CASES)
    assert result.runs == len(LADDER_CASES)
    assert result.passed == len(LADDER_CASES)


@pytest.mark.asyncio
async def test_an_etchbi_error_stops_at_that_case() -> None:
    async def etchbi(case: str) -> ArmResult:
        if case == LADDER_CASES[2]:
            return _arm("etchbi", completed=False, error="boom")
        return _arm("etchbi")

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict == f"failed at {LADDER_CASES[2]}: boom"
    assert result.state == "failed"
    assert result.runs == 3


@pytest.mark.asyncio
async def test_an_incomplete_etchbi_run_stops_as_incomplete() -> None:
    async def etchbi(case: str) -> ArmResult:
        return _arm("etchbi", completed=False)

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict == f"failed at {LADDER_CASES[0]}: incomplete"
    assert result.runs == 1


@pytest.mark.asyncio
async def test_wrong_numbers_stop_on_the_first_run() -> None:
    async def etchbi(case: str) -> ArmResult:
        if case == LADDER_CASES[1]:
            return _arm("etchbi", failed=("result_matches_reference", "text"))
        return _arm("etchbi")

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict == f"failed at {LADDER_CASES[1]}: wrong numbers"
    assert result.runs == 2


@pytest.mark.asyncio
async def test_a_run_over_its_time_limit_stops() -> None:
    limited = LADDER_CASES[0]
    limit = TIME_LIMITS[limited]

    async def etchbi(case: str) -> ArmResult:
        if case == limited:
            return _arm("etchbi", seconds=limit + 1)
        return _arm("etchbi")

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict.startswith(f"failed at {limited}: ")
    assert f"over the {limit}s limit" in result.verdict
    assert result.runs == 1


@pytest.mark.asyncio
async def test_one_failing_check_is_tolerated_and_the_second_stops() -> None:
    async def etchbi(case: str) -> ArmResult:
        if case in (LADDER_CASES[0], LADDER_CASES[3]):
            return _arm("etchbi", failed=("answered_without_question",))
        return _arm("etchbi")

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict == (
        f"failed at {LADDER_CASES[3]}: second run with failing checks "
        "(answered_without_question)"
    )
    assert result.runs == 4
    assert result.passed == 2


@pytest.mark.asyncio
async def test_cost_never_stops_the_run() -> None:
    async def etchbi(case: str) -> ArmResult:
        return _arm("etchbi", cost=1000.0)

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.verdict == "passed"
    assert result.runs == len(LADDER_CASES)
    assert result.total_cost == pytest.approx(len(LADDER_CASES) * (1000.0 + 0.01))


@pytest.mark.asyncio
async def test_a_control_error_is_recorded_but_does_not_decide_the_verdict() -> None:
    async def control(case: str) -> ArmResult:
        return _arm("control", completed=False, error="control broke")

    result = await run_model_check(_config(), arm_runners=_runners(control=control))

    assert result.verdict == "passed"
    assert all(case.control.error == "control broke" for case in result.cases)


@pytest.mark.asyncio
async def test_an_arm_that_raises_is_that_arm_error_not_an_engine_error() -> None:
    async def etchbi(case: str) -> ArmResult:
        raise RuntimeError("chat route 500")

    result = await run_model_check(_config(), arm_runners=_runners(etchbi=etchbi))

    assert result.state == "failed"
    assert result.verdict == f"failed at {LADDER_CASES[0]}: chat route 500"


@pytest.mark.asyncio
async def test_an_engine_crash_is_state_error_with_the_cases_so_far() -> None:
    seen: list[str] = []

    async def on_case(case_result: CaseResult) -> None:
        seen.append(case_result.case)
        if len(seen) == 2:
            raise RuntimeError("progress write failed")

    result = await run_model_check(_config(), arm_runners=_runners(), on_case=on_case)

    assert result.state == "error"
    assert result.verdict == "error: progress write failed"
    assert len(result.cases) == 2


@pytest.mark.asyncio
async def test_on_case_is_awaited_for_every_case_including_the_stopping_one() -> None:
    seen: list[str] = []

    async def etchbi(case: str) -> ArmResult:
        return (
            _arm("etchbi", completed=False, error="stop here")
            if case == LADDER_CASES[1]
            else _arm("etchbi")
        )

    async def on_case(case_result: CaseResult) -> None:
        seen.append(case_result.case)

    await run_model_check(
        _config(), arm_runners=_runners(etchbi=etchbi), on_case=on_case
    )

    assert seen == list(LADDER_CASES[:2])


@pytest.mark.asyncio
async def test_unknown_cases_are_rejected_before_anything_runs() -> None:
    with pytest.raises(ValueError, match="not-a-case"):
        await run_model_check(_config(), cases=["not-a-case"], arm_runners=_runners())


# --- The override ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_both_arms_resolve_the_given_config_under_the_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(model_id=OVERRIDE_MODEL)
    seen: list[tuple[str, ModelConfig]] = []

    async def no_provider_read(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the system workspace's provider record was read")

    monkeypatch.setattr(model_providers, "get", no_provider_read)

    async def etchbi(case: str) -> ArmResult:
        seen.append(("etchbi", await resolve_model_config(MODEL_CHECK_WORKSPACE_ID)))
        return _arm("etchbi")

    async def control(case: str) -> ArmResult:
        seen.append(("control", await resolve_model_config(MODEL_CHECK_WORKSPACE_ID)))
        return _arm("control")

    result = await run_model_check(
        config,
        cases=LADDER_CASES[:2],
        arm_runners=_runners(etchbi=etchbi, control=control),
    )

    assert result.verdict == "passed"
    assert [name for name, _ in seen] == ["etchbi", "control"] * 2
    assert all(resolved == config for _, resolved in seen)
    assert result.config_fingerprint == config_fingerprint(config)
    assert result.model_id == OVERRIDE_MODEL


@pytest.mark.asyncio
async def test_the_chat_routes_model_factory_sees_the_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat route's path to the model client picks up the override."""
    config = _config(model_id=OVERRIDE_MODEL)
    built: list[ModelConfig] = []
    original = chat_clients.build_chat_client_for

    def spy(cfg: ModelConfig, role: Any) -> Any:
        built.append(cfg)
        return original(cfg, role)

    monkeypatch.setattr(chat_clients, "build_chat_client_for", spy)

    async def no_provider_read(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the system workspace's provider record was read")

    monkeypatch.setattr(model_providers, "get", no_provider_read)

    async def etchbi(case: str) -> ArmResult:
        client = await build_insight_client(MODEL_CHECK_WORKSPACE_ID)
        assert client is not None
        return _arm("etchbi")

    result = await run_model_check(
        config, cases=LADDER_CASES[:1], arm_runners=_runners(etchbi=etchbi)
    )

    assert result.verdict == "passed"
    assert built and all(cfg.model_id == OVERRIDE_MODEL for cfg in built)


@pytest.mark.asyncio
async def test_no_provider_record_is_written_for_the_system_workspace() -> None:
    async def etchbi(case: str) -> ArmResult:
        await resolve_model_config(MODEL_CHECK_WORKSPACE_ID)
        return _arm("etchbi")

    await run_model_check(
        _config(), cases=LADDER_CASES[:2], arm_runners=_runners(etchbi=etchbi)
    )

    async def count_records() -> int:
        async with metadata_session() as session:
            return int(
                await session.scalar(
                    text(
                        "SELECT count(*) FROM model_providers WHERE workspace_id = :ws"
                    ),
                    {"ws": MODEL_CHECK_WORKSPACE_ID},
                )
                or 0
            )

    assert await count_records() == 0


@pytest.mark.asyncio
async def test_an_override_reaches_a_route_handler_through_middleware_and_a_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The in-process EtchBI arm's transport carries the override and session cookie.

    The chat route runs its controller in a task spawned by the request, behind
    Starlette's middleware, and streams the result. This mirrors that shape with the
    real transport.
    """
    app = FastAPI()

    class PassThrough(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: Any) -> Any:
            return await call_next(request)

    app.add_middleware(PassThrough)

    @app.post("/stream")
    async def stream(request: Request) -> StreamingResponse:
        cookie = request.cookies.get(SESSION_COOKIE_NAME)

        async def events() -> Any:
            queue: asyncio.Queue[bytes | None] = asyncio.Queue()

            async def controller() -> None:
                resolved = await resolve_model_config(MODEL_CHECK_WORKSPACE_ID)
                await queue.put(f"{resolved.model_id}|{cookie}".encode())
                await queue.put(None)

            task = asyncio.create_task(controller())
            while (item := await queue.get()) is not None:
                yield item
            await task

        return StreamingResponse(events(), media_type="text/event-stream")

    async def no_provider_read(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the system workspace's provider record was read")

    monkeypatch.setattr(model_providers, "get", no_provider_read)
    with model_config_override(_config(model_id=OVERRIDE_MODEL)):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://model-check.internal",
            timeout=600.0,
        ) as client:
            client.cookies.set(
                SESSION_COOKIE_NAME, "signed-cookie", domain="model-check.internal"
            )
            body: list[str] = []
            async with client.stream(
                "POST", "http://model-check.internal/stream"
            ) as response:
                async for line in response.aiter_lines():
                    if line:
                        body.append(line)

    assert body == [f"{OVERRIDE_MODEL}|signed-cookie"]


@pytest.mark.asyncio
async def test_in_process_etchbi_arm_runs_the_chat_route_as_the_internal_user(
    monkeypatch: pytest.MonkeyPatch,
    clean_model_check: None,  # noqa: F811
) -> None:
    """Plumbing only: the real app, the minted cookie and the SSE turn, fake LLM.

    The fake backend answers with a canned smoke reply, so the checks fail. What this
    asserts is that the arm completes with no error: the session authenticates, the
    conversation is created, the turn streams and the result is read back.
    """
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()
    await setup_model_check()
    config = _config(model_id="fake/etchbi", preset=None, kind="openai_compatible")

    with model_config_override(config):
        async with _in_process_arms(LADDER_CASES[:1]) as runners:
            arm = await runners["etchbi"](LADDER_CASES[0])

    assert arm.arm == "etchbi"
    assert arm.error is None
    assert arm.completed is True


# --- The estimate ------------------------------------------------------------------


def _expected_cost(rates: tuple[float, float, float]) -> float:
    input_rate, cached_rate, output_rate = rates
    total = 0.0
    for etchbi, control in SOL_LOW_PROFILE.values():
        for profile in (etchbi, control):
            total += profile.input * input_rate
            total += profile.cached * cached_rate
            total += profile.output * output_rate
    return total / 1_000_000


def test_the_estimate_is_unknown_for_a_model_with_no_price() -> None:
    config = _config(
        model_id="custom/unpriced", preset="custom", kind="openai_compatible"
    )

    cost, minutes = estimate_model_check_cost(config)

    assert cost is None
    assert minutes > 0


def test_admin_prices_give_a_number_from_the_token_table() -> None:
    config = _config(
        model_id="custom/unpriced",
        preset="custom",
        prices=(Decimal("2.00"), Decimal("0.10"), Decimal("10.00")),
    )

    cost, minutes = estimate_model_check_cost(config)

    assert cost is not None
    assert cost == pytest.approx(_expected_cost((2.0, 0.10, 10.0)), abs=1e-6)
    seconds = sum(
        profile.seconds
        for etchbi, control in SOL_LOW_PROFILE.values()
        for profile in (etchbi, control)
    )
    assert minutes == math.ceil(seconds / 60)


def test_partial_admin_prices_fall_back_to_the_price_table_or_unknown() -> None:
    partial = _config(
        model_id="custom/unpriced",
        preset="custom",
        prices=(Decimal("2.00"), None, Decimal("10.00")),
    )
    assert estimate_model_check_cost(partial)[0] is None


def test_sol_on_opper_is_priced_from_the_cost_tracker_table() -> None:
    cost, _ = estimate_model_check_cost(_config(model_id=SOL_MODEL, preset="opper"))

    assert cost is not None
    assert cost == pytest.approx(_expected_cost((2.0, 0.10, 10.0)), abs=1e-6)


def test_an_unknown_case_has_no_estimate() -> None:
    with pytest.raises(ValueError, match="nope"):
        estimate_model_check_cost(_config(), cases=["nope"])


# --- The result shape --------------------------------------------------------------


def test_unknown_call_cost_does_not_appear_free() -> None:
    observation = ArmObservation(
        arm="control",
        scenario_id=LADDER_CASES[0],
        rep=1,
        completed=True,
        telemetry=ArmTelemetry(reported_cost_usd=0.01, unknown_cost_calls=1),
    )
    arm = ArmResult.from_observation("control", observation, CaseScore())
    assert arm.cost_usd is None


@pytest.mark.asyncio
async def test_total_cost_is_unknown_when_any_arm_is_unpriced() -> None:
    async def control(case: str) -> ArmResult:
        return _arm("control", cost=None)

    result = await run_model_check(_config(), arm_runners=_runners(control=control))

    assert result.total_cost is None


def test_arm_result_maps_an_observation_and_its_score() -> None:
    observation = ArmObservation(
        arm="etchbi",
        scenario_id="s2d-by-squad-aug-overall",
        rep=1,
        completed=True,
        answer_text="Answer.",
        telemetry=ArmTelemetry(latency_ms=12_500, reported_cost_usd=0.0131),
    )
    score = CaseScore(
        items=[
            ItemScore(type="result_matches_reference", passed=True),
            ItemScore(type="answered_without_question", passed=False),
            ItemScore(type="grounded", passed=None),
        ]
    )

    arm = ArmResult.from_observation("etchbi", observation, score)

    assert arm.completed is True
    assert arm.passed_checks == ("result_matches_reference",)
    assert arm.failed_checks == ("answered_without_question",)
    assert arm.seconds == pytest.approx(12.5)
    assert arm.cost_usd == pytest.approx(0.0131)
    assert arm.error is None


def test_model_check_result_json_has_the_stored_shape() -> None:
    config = _config()
    result = ModelCheckResult(
        cases=[
            CaseResult(
                case=LADDER_CASES[0],
                etchbi=_arm("etchbi"),
                control=_arm("control"),
                failure=None,
            )
        ],
        passed=1,
        runs=1,
        median_seconds=10.0,
        total_cost=0.02,
        verdict="passed",
        state="passed",
        config_fingerprint=config_fingerprint(config),
        model_id=config.model_id,
        started_at=_started(),
        finished_at=_started(),
    )

    payload = result.to_json()

    assert set(payload) == {
        "state",
        "verdict",
        "passed",
        "runs",
        "median_seconds",
        "total_cost",
        "config_fingerprint",
        "model_id",
        "started_at",
        "finished_at",
        "cases",
    }
    case = payload["cases"][0]
    assert set(case) == {"case", "failure", "arms"}
    assert set(case["arms"]["etchbi"]) == {
        "arm",
        "completed",
        "passed_checks",
        "failed_checks",
        "answer_text",
        "seconds",
        "cost_usd",
        "error",
    }


def _started() -> datetime:
    return datetime(2026, 10, 31, 12, tzinfo=UTC)


# --- The CLI -----------------------------------------------------------------------


def test_the_cli_rejects_a_malformed_workspace_id() -> None:
    result = CliRunner().invoke(cli, ["model-check", "run", "--workspace", "nope"])

    assert result.exit_code != 0
    assert "must be a UUID" in result.output


def test_the_cli_rejects_an_unknown_case() -> None:
    result = CliRunner().invoke(
        cli,
        [
            "model-check",
            "run",
            "--workspace",
            str(uuid.uuid4()),
            "--cases",
            "s2d-by-squad-aug-overall,not-a-case",
        ],
    )

    assert result.exit_code != 0
    assert "not-a-case" in result.output


def test_the_cli_estimate_prints_minutes_and_a_cost_for_the_install_model() -> None:
    result = CliRunner().invoke(
        cli,
        ["model-check", "estimate", "--workspace", str(uuid.uuid4())],
    )

    assert result.exit_code == 0, result.output
    assert f"Model: {SOL_MODEL}" in result.output
    assert "Estimate for the full ladder: about" in result.output
    assert "$" in result.output
