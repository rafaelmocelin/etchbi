"""
The model check engine (MP-6a): the 8-case screen against one model config, in process.

Evaluation code only (ADR 0024). Runs the ladder and judges the EtchBI arm's runs with
the early-stop rules of the internal model screen it was built from. It never checks,
rewrites or discards a product Answer: scoring is the arms' existing scorer, unchanged.

For each case, in ladder order, the EtchBI arm runs first and then the direct-model
control arm. The verdict comes from the EtchBI arm alone; the control arm is recorded
alongside for context.

Both arms run under ``model_config_override(config)``, so the in-process chat route and
the control arm both resolve this config, and the system workspace's own provider record
is never read. The EtchBI arm is the real chat API, called in process through
``httpx.ASGITransport`` as the internal model-check user (the same signed session a
browser login gets).
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from backend.agents.model_config import (
    ModelConfig,
    config_fingerprint,
    model_config_override,
)
from backend.evaluation.arms.control_arm import (
    build_control_dependencies,
    run_control_case,
)
from backend.evaluation.arms.etchbi_arm import (
    EtchBIApiDriver,
    EtchBIMetadataReader,
    run_etchbi_case,
)
from backend.evaluation.arms.observation import DEFAULT_INSTRUCTIONS_VERSION
from backend.evaluation.arms.runner import score_observation
from backend.evaluation.arms.schema import ArmObservation, CaseScore
from backend.evaluation.model_check.identity import mint_model_check_session
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_USER_EMAIL,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.evaluation.model_check.scenarios import (
    LADDER_CASES,
    TIME_LIMITS,
    load_model_check_scenarios,
)
from backend.query.pool import CustomerPool

logger = logging.getLogger(__name__)

ArmName = Literal["etchbi", "control"]
#: Runs one arm on one ladder case and returns its judged result.
ArmRunner = Callable[[str], Awaitable["ArmResult"]]
#: The check type that decides wrong numbers.
RESULT_MATCHES_REFERENCE = "result_matches_reference"

#: The in-process EtchBI arm's address. It names the ASGI app. No server listens.
MODEL_CHECK_BASE_URL = "http://model-check.internal"
MODEL_CHECK_HOST = "model-check.internal"


@dataclass(frozen=True, slots=True)
class ArmResult:
    arm: ArmName
    completed: bool
    passed_checks: tuple[str, ...]
    failed_checks: tuple[str, ...]
    answer_text: str | None
    seconds: float
    cost_usd: float | None
    error: str | None

    @classmethod
    def from_observation(
        cls, arm: ArmName, observation: ArmObservation, score: CaseScore
    ) -> ArmResult:
        return cls(
            arm=arm,
            completed=observation.completed,
            passed_checks=tuple(
                item.type for item in score.items if item.passed is True
            ),
            failed_checks=tuple(
                item.type for item in score.items if item.passed is False
            ),
            answer_text=observation.answer_text,
            seconds=observation.telemetry.latency_ms / 1000,
            cost_usd=(
                None
                if observation.telemetry.unknown_cost_calls
                else observation.telemetry.reported_cost_usd
            ),
            error=observation.error,
        )

    @classmethod
    def errored(cls, arm: ArmName, message: str) -> ArmResult:
        return cls(
            arm=arm,
            completed=False,
            passed_checks=(),
            failed_checks=(),
            answer_text=None,
            seconds=0.0,
            cost_usd=None,
            error=message,
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "completed": self.completed,
            "passed_checks": list(self.passed_checks),
            "failed_checks": list(self.failed_checks),
            "answer_text": self.answer_text,
            "seconds": round(self.seconds, 3),
            "cost_usd": self.cost_usd,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class CaseResult:
    case: str
    etchbi: ArmResult
    control: ArmResult
    #: The reason this case ended the run, or None when the run went on.
    failure: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "case": self.case,
            "failure": self.failure,
            "arms": {
                "etchbi": self.etchbi.to_json(),
                "control": self.control.to_json(),
            },
        }


@dataclass(frozen=True, slots=True)
class ModelCheckResult:
    cases: list[CaseResult]
    #: Cases whose EtchBI run completed with no failing check.
    passed: int
    #: Cases run (each one is an EtchBI run and a control run).
    runs: int
    #: Median seconds of the EtchBI runs, None when no case ran.
    median_seconds: float | None
    #: Cost of both arms over every case run, or None when no arm reported a cost.
    total_cost: float | None
    verdict: str
    state: Literal["passed", "failed", "error"]
    config_fingerprint: str
    model_id: str
    started_at: datetime
    finished_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "verdict": self.verdict,
            "passed": self.passed,
            "runs": self.runs,
            "median_seconds": self.median_seconds,
            "total_cost": self.total_cost,
            "config_fingerprint": self.config_fingerprint,
            "model_id": self.model_id,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "cases": [case.to_json() for case in self.cases],
        }


def _validate_cases(cases: Sequence[str]) -> None:
    unknown = [case for case in cases if case not in TIME_LIMITS]
    if unknown:
        raise ValueError(f"Not model-check ladder cases: {', '.join(unknown)}")


def _judge(
    case: str, arm: ArmResult, limit: int, strikes: int
) -> tuple[str | None, int]:
    """The screen's rules for one EtchBI run: (failure or None, strikes so far)."""
    if arm.error or not arm.completed:
        return f"failed at {case}: {arm.error or 'incomplete'}", strikes
    if RESULT_MATCHES_REFERENCE in arm.failed_checks:
        return f"failed at {case}: wrong numbers", strikes
    if arm.seconds > limit:
        return f"failed at {case}: {arm.seconds:.1f}s over the {limit}s limit", strikes
    if arm.failed_checks:
        strikes += 1
        if strikes >= 2:
            failed = ", ".join(arm.failed_checks)
            return (
                f"failed at {case}: second run with failing checks ({failed})",
                strikes,
            )
    return None, strikes


async def _run_arm(runner: ArmRunner, case: str, arm: ArmName) -> ArmResult:
    try:
        return await runner(case)
    except Exception as exc:  # an arm's failure is its own result
        logger.exception("Model check %s arm failed on %s", arm, case)
        return ArmResult.errored(arm, str(exc) or type(exc).__name__)


async def _run_ladder(
    runners: Mapping[str, ArmRunner],
    cases: Sequence[str],
    results: list[CaseResult],
    on_case: Callable[[CaseResult], Awaitable[None]] | None,
) -> tuple[str, Literal["passed", "failed"]]:
    strikes = 0
    for case in cases:
        etchbi = await _run_arm(runners["etchbi"], case, "etchbi")
        control = await _run_arm(runners["control"], case, "control")
        failure, strikes = _judge(case, etchbi, TIME_LIMITS[case], strikes)
        case_result = CaseResult(
            case=case, etchbi=etchbi, control=control, failure=failure
        )
        results.append(case_result)
        if on_case is not None:
            await on_case(case_result)
        if failure is not None:
            return failure, "failed"
    return "passed", "passed"


def _summarise(
    config: ModelConfig,
    results: list[CaseResult],
    *,
    verdict: str,
    state: Literal["passed", "failed", "error"],
    started_at: datetime,
) -> ModelCheckResult:
    costs = [
        arm.cost_usd
        for case in results
        for arm in (case.etchbi, case.control)
    ]
    return ModelCheckResult(
        cases=list(results),
        passed=sum(
            1
            for case in results
            if case.etchbi.completed
            and case.etchbi.error is None
            and not case.etchbi.failed_checks
        ),
        runs=len(results),
        median_seconds=(
            statistics.median(case.etchbi.seconds for case in results)
            if results
            else None
        ),
        total_cost=(
            round(sum(cost for cost in costs if cost is not None), 6)
            if costs and all(cost is not None for cost in costs)
            else None
        ),
        verdict=verdict,
        state=state,
        config_fingerprint=config_fingerprint(config),
        model_id=config.model_id,
        started_at=started_at,
        finished_at=datetime.now(UTC),
    )


@asynccontextmanager
async def _in_process_arms(
    cases: Sequence[str],
) -> AsyncIterator[dict[str, ArmRunner]]:
    """The two arms, in process, for the model-check system workspace.

    Must run inside ``model_config_override``: the chat route and the control arm
    resolve
    the model from it. Everything is built before the first case, so a setup problem (no
    session, no Dataset) fails the whole run instead of looking like a model failure.
    """
    from backend.api.app import create_app

    cookie_name, cookie_value = await mint_model_check_session()
    scenarios = {
        scenario.scenario_id: scenario for scenario in load_model_check_scenarios(cases)
    }
    pool = CustomerPool()
    knowledge, _, chat, resolved = await build_control_dependencies(
        MODEL_CHECK_DATASET_ID, MODEL_CHECK_WORKSPACE_ID
    )
    reader = EtchBIMetadataReader()
    transport = httpx.ASGITransport(app=create_app())

    async with httpx.AsyncClient(
        transport=transport,
        base_url=MODEL_CHECK_BASE_URL,
        timeout=600.0,
    ) as client:
        client.cookies.set(cookie_name, cookie_value, domain=MODEL_CHECK_HOST)
        driver = _SessionDriver(
            MODEL_CHECK_BASE_URL,
            MODEL_CHECK_USER_EMAIL,
            "",
            http=client,
        )

        async def etchbi(case: str) -> ArmResult:
            scenario = scenarios[case]
            observation = await run_etchbi_case(
                scenario, driver=driver, reader=reader, rep=1
            )
            record = await score_observation(scenario, observation, pool)
            return ArmResult.from_observation("etchbi", observation, record.score)

        async def control(case: str) -> ArmResult:
            scenario = scenarios[case]
            observation = await run_control_case(
                scenario,
                chat=chat,
                pool=pool,
                knowledge=knowledge,
                rep=1,
                instructions_version=DEFAULT_INSTRUCTIONS_VERSION,
                reasoning_effort=resolved.reasoning_effort or "none",
            )
            record = await score_observation(scenario, observation, pool)
            return ArmResult.from_observation("control", observation, record.score)

        yield {"etchbi": etchbi, "control": control}


class _SessionDriver(EtchBIApiDriver):
    """The EtchBI driver with the login step removed.

    The session cookie is minted in process (identity.py), so no password is posted. The
    internal login has no password, so this is the only way in.
    """

    async def login(self, client: httpx.AsyncClient) -> None:
        return None


async def run_model_check(
    config: ModelConfig,
    *,
    cases: Sequence[str] = LADDER_CASES,
    on_case: Callable[[CaseResult], Awaitable[None]] | None = None,
    arm_runners: Mapping[str, ArmRunner] | None = None,
) -> ModelCheckResult:
    """Run the model check for ``config`` and return what it found.

    ``arm_runners`` replaces the in-process arms (for tests). Each takes a ladder case
    id and returns its ``ArmResult``. ``on_case`` is awaited after every case, the
    stopping one too.

    An unexpected failure of the engine itself (not of an arm) comes back as
    ``state="error"`` with the cases finished so far. An arm that raises is that arm's
    error.
    """
    _validate_cases(cases)
    started_at = datetime.now(UTC)
    results: list[CaseResult] = []
    state: Literal["passed", "failed", "error"]
    with model_config_override(config):
        try:
            if arm_runners is not None:
                verdict, state = await _run_ladder(arm_runners, cases, results, on_case)
            else:
                async with _in_process_arms(cases) as runners:
                    verdict, state = await _run_ladder(runners, cases, results, on_case)
        except Exception as exc:
            logger.exception("Model check engine failed")
            verdict, state = f"error: {exc}", "error"
    return _summarise(
        config, results, verdict=verdict, state=state, started_at=started_at
    )
