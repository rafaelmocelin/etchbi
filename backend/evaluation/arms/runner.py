from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from backend.evaluation.arms.checks import score_case
from backend.evaluation.arms.observation import arm_label
from backend.evaluation.arms.references import SupportsQueryExecutor, _json_safe_rows
from backend.evaluation.arms.report import write_reports
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmRunRecord,
    ArmScenario,
    ComparisonReport,
    ExecutedResult,
    ViewsWithinPeriodCheck,
    WindowedResult,
)
from backend.evaluation.arms.windowing import run_windowed

logger = logging.getLogger(__name__)

ArmType = Literal["control", "etchbi", "control-bare"]

#: The observation identity (`arm`, `instructions_version`) of each arm name
#: that is not the observation's own `arm`, so failed records carry the same
#: label the resume key uses.
ARM_IDENTITIES: dict[ArmType, tuple[Literal["control", "etchbi"], str | None]] = {
    "control-bare": ("control", "bare-v1"),
}


def _record_label(record: ArmRunRecord) -> str:
    observation = record.observation
    return arm_label(observation.arm, observation.instructions_version)


async def score_observation(
    scenario: ArmScenario,
    obs: ArmObservation,
    executor_pool: SupportsQueryExecutor,
) -> ArmRunRecord:
    """Re-execute the observation's designated SQL, then score the case.

    The one scoring path for every arm: the model check scores its runs through it
    too, so the direct-model arm, EtchBI and the model check use the same scorer.
    """
    # Re-execute designated SQL through executor_pool
    ws_id = uuid.UUID(scenario.dataset.workspace_id)
    conn_id = uuid.UUID(scenario.dataset.connection_id)
    executed_results: list[ExecutedResult] = []

    for sql in obs.designated_sql:
        if not sql:
            continue
        try:
            res = await executor_pool.execute(
                ws_id,
                conn_id,
                sql,
                purpose="evaluation_rescore",
                dataset_id=uuid.UUID(scenario.dataset.dataset_id),
            )
            safe_rows = _json_safe_rows(res.rows)
            executed_results.append(
                ExecutedResult(
                    sql=sql,
                    rows=safe_rows,
                    row_count=len(safe_rows),
                )
            )
        except Exception as exc:
            logger.warning("Re-execution failed for SQL '%s': %s", sql, exc)
            executed_results.append(
                ExecutedResult(
                    sql=sql,
                    rows=[],
                    row_count=0,
                    error=str(exc),
                )
            )

    windowed_results: list[WindowedResult] = []
    if any(isinstance(item, ViewsWithinPeriodCheck) for item in scenario.checklist):
        windowed_results = await run_windowed(
            scenario, obs.designated_sql, executor_pool
        )

    # Score case
    score = score_case(scenario, obs, executed_results, windowed_results)

    return ArmRunRecord(
        observation=obs,
        score=score,
        executed_results=executed_results,
        windowed_results=windowed_results,
    )


async def run_comparison(
    scenarios: Sequence[ArmScenario],
    *,
    arms: Sequence[ArmType] = ("control", "etchbi"),
    reps: int = 3,
    out_dir: Path,
    control_runner: Callable[[ArmScenario, int], Awaitable[ArmObservation]]
    | None = None,
    etchbi_runner: Callable[[ArmScenario, int], Awaitable[ArmObservation]]
    | None = None,
    arm_runners: dict[str, Callable[[ArmScenario, int], Awaitable[ArmObservation]]]
    | None = None,
    baseline_dir: Path | None = None,
    executor_pool: SupportsQueryExecutor,
    model_id: str = "glm-5.3-flash",
    effort: str = "high",
    control_prompt_version: str = "control-v1",
    arm_labels: dict[str, str] | None = None,
    run_id: str | None = None,
) -> ComparisonReport:
    out_dir.mkdir(parents=True, exist_ok=True)
    records_file = out_dir / "records.jsonl"

    all_records: list[ArmRunRecord] = []
    completed_keys: set[tuple[str, int, str]] = set()

    # Read existing records for resume capability
    if records_file.exists():
        with records_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    rec = ArmRunRecord.model_validate(data)
                    all_records.append(rec)
                    completed_keys.add(
                        (
                            rec.observation.scenario_id,
                            rec.observation.rep,
                            _record_label(rec),
                        )
                    )
                except Exception as exc:
                    logger.warning("Failed parsing line in records.jsonl: %s", exc)

    # Merge baseline records if provided
    if baseline_dir is not None and (baseline_dir / "records.jsonl").exists():
        with (baseline_dir / "records.jsonl").open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    rec = ArmRunRecord.model_validate(data)
                    key = (
                        rec.observation.scenario_id,
                        rec.observation.rep,
                        _record_label(rec),
                    )
                    if key not in completed_keys:
                        all_records.append(rec)
                        completed_keys.add(key)
                        with records_file.open("a", encoding="utf-8") as rf:
                            rf.write(
                                json.dumps(
                                    rec.model_dump(mode="json"), ensure_ascii=False
                                )
                                + "\n"
                            )
                            rf.flush()
                except Exception as exc:
                    logger.warning(
                        "Failed parsing baseline line in %s: %s", baseline_dir, exc
                    )

    logger.info("Loaded %d existing records. Remaining to run...", len(completed_keys))
    labels = arm_labels or {}

    runners: dict[str, Callable[[ArmScenario, int], Awaitable[ArmObservation]]] = {}
    if control_runner is not None:
        runners["control"] = control_runner
    if etchbi_runner is not None:
        runners["etchbi"] = etchbi_runner
    if arm_runners is not None:
        runners.update(arm_runners)

    # Sequential loop: scenarios -> reps -> arms
    for scenario in scenarios:
        for rep in range(1, reps + 1):
            for arm in arms:
                key = (scenario.scenario_id, rep, labels.get(arm, arm))
                if key in completed_keys:
                    logger.info("Skipping already completed triple: %s", key)
                    continue

                logger.info(
                    "Executing %s | rep %d | scenario %s",
                    arm,
                    rep,
                    scenario.scenario_id,
                )

                try:
                    runner_fn = runners.get(arm)
                    if runner_fn is None:
                        raise ValueError(f"Unknown or unconfigured arm type: {arm}")
                    obs = await runner_fn(scenario, rep)
                except Exception as exc:
                    logger.exception(
                        "Error executing %s for %s rep %d: %s",
                        arm,
                        scenario.scenario_id,
                        rep,
                        exc,
                    )
                    if arm == "control-bare":
                        failed_arm, failed_version = ARM_IDENTITIES[arm]
                    elif arm == "control":
                        failed_arm, failed_version = arm, control_prompt_version
                    else:
                        failed_arm, failed_version = arm, None
                    obs = ArmObservation(
                        arm=failed_arm,
                        instructions_version=failed_version,
                        scenario_id=scenario.scenario_id,
                        rep=rep,
                        completed=False,
                        error=str(exc),
                    )

                record = await score_observation(scenario, obs, executor_pool)

                all_records.append(record)
                completed_keys.add(key)

                # Append to jsonl immediately
                with records_file.open("a", encoding="utf-8") as f:
                    f.write(
                        json.dumps(record.model_dump(mode="json"), ensure_ascii=False)
                        + "\n"
                    )
                    f.flush()

                logger.info(
                    "Completed %s | rep %d | scenario %s -> numeric_correct=%s",
                    arm,
                    rep,
                    scenario.scenario_id,
                    record.score.numeric_correct,
                )

    report = ComparisonReport(
        run_id=run_id or f"run-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}",
        created_at=datetime.now(UTC),
        model_id=model_id,
        effort=effort,
        control_prompt_version=control_prompt_version,
        records=all_records,
    )

    write_reports(report, out_dir)
    return report
