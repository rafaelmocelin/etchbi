from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ArmTelemetry,
    ExecutedResult,
)
from backend.evaluation.phase_c_latency import (
    Arm,
    latency_record,
    run_schedule,
    runtime_source_hash,
    scenarios_for,
    schedule,
    summarize,
)
from backend.query.dialect import Dialect
from backend.storage.datasets import StoredDataset


def _scenarios(engine: str = "postgresql") -> list[ArmScenario]:
    schema, table = (
        ("gold", "daily_kpis")
        if engine == "starrocks"
        else ("etchbi_model_check", "gold.daily_kpis")
    )
    source = SimpleNamespace(
        workspace_id=uuid.uuid4(),
        id=uuid.uuid4(),
        connection_id=uuid.uuid4(),
        schema_name=schema,
        table_name=table,
        engine=engine,
    )
    return scenarios_for(cast(StoredDataset, source))


def test_latency_schedule_uses_native_source_for_both_arms() -> None:
    runs = schedule(_scenarios("starrocks"), 1, 1)
    assert len(runs) == 8
    for case, _, _ in runs:
        assert case.dataset.engine is Dialect.STARROCKS
        assert case.to_json_dict()["dataset"]["engine"] == "starrocks"
        assert (case.table.schema_name, case.table.table_name) == ("gold", "daily_kpis")


def test_repeated_schedule_balances_order_without_parallel_or_duplicate_work() -> None:
    scenarios = _scenarios()
    runs = schedule(scenarios, 3, 2)
    assert len(runs) == 22
    assert len({(s.scenario_id, rep, arm) for s, rep, arm in runs}) == 22
    assert [arm for _, _, arm in runs[:6]] == [
        "control",
        "etchbi",
        "etchbi",
        "control",
        "control",
        "etchbi",
    ]
    assert [arm for _, _, arm in runs[6:12]] == [
        "etchbi",
        "control",
        "control",
        "etchbi",
        "etchbi",
        "control",
    ]
    assert [arm for _, _, arm in runs[-4:]] == [
        "etchbi",
        "control",
        "control",
        "etchbi",
    ]


def test_missing_or_failed_pairs_cannot_make_a_latency_target_pass() -> None:
    scenarios = _scenarios()[:1]
    samples: list[tuple[int, Arm, bool, int]] = [
        (1, "control", True, 10),
        (1, "etchbi", True, 14),
        (2, "control", True, 20),
        (2, "etchbi", False, 1),
    ]
    observations = [
        ArmObservation(
            arm=arm,
            scenario_id=scenarios[0].scenario_id,
            rep=rep,
            completed=complete,
            telemetry=ArmTelemetry(latency_ms=seconds * 1000),
        )
        for rep, arm, complete, seconds in samples
    ]
    result = summarize(
        [latency_record(o) for o in observations], schedule(scenarios, 2, 1)
    )
    assert result["questions"]["completed_pairs"] == 1
    assert result["questions"]["ratio_of_medians"] == 1.4
    assert result["questions"]["within_1_5x"] is None
    assert result["incomplete"] == 1


def test_report_target_requires_four_views_and_every_report_within_budget() -> None:
    scenario = _scenarios()[-1]
    samples: list[tuple[int, Arm, int]] = [
        (1, "control", 30),
        (1, "etchbi", 20),
        (2, "control", 30),
        (2, "etchbi", 100),
    ]
    observations = [
        ArmObservation(
            arm=arm,
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
            view_titles=["a", "b", "c", "d"],
            designated_sql=["SELECT 1"] * 4,
            telemetry=ArmTelemetry(latency_ms=seconds * 1000),
        )
        for rep, arm, seconds in samples
    ]
    result = summarize(
        [latency_record(o) for o in observations], schedule([scenario], 1, 2)
    )
    assert result["reports"]["etchbi"]["median_seconds"] == 60
    assert result["reports"]["etchbi"]["all_within_90s"] is False
    observations[-1].view_titles.pop()
    result = summarize(
        [latency_record(o) for o in observations], schedule([scenario], 1, 2)
    )
    assert result["reports"]["etchbi"]["all_within_90s"] is None


@pytest.mark.asyncio
async def test_resume_preserves_incomplete_observations_and_rejects_changed_manifest(
    tmp_path: Path,
) -> None:
    scenario = _scenarios()[0]
    calls: list[Arm] = []

    async def runner(s: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        calls.append(arm)
        if arm == "control":
            return ArmObservation(
                arm=arm,
                scenario_id=s.scenario_id,
                rep=rep,
                completed=False,
            )
        return ArmObservation(
            arm=arm,
            scenario_id=s.scenario_id,
            rep=rep,
            completed=True,
            telemetry=ArmTelemetry(latency_ms=1000),
        )

    runs = schedule([scenario], 1, 1)
    first = await run_schedule(
        runs, out_dir=tmp_path, manifest={"version": 1}, runner=runner
    )
    second = await run_schedule(
        runs, out_dir=tmp_path, manifest={"version": 1}, runner=runner
    )
    assert calls == ["control", "etchbi"]
    assert first["missing"] == 0
    assert second["missing"] == 0
    third = await run_schedule(
        runs, out_dir=tmp_path, manifest={"version": 1}, runner=runner
    )
    assert second == third
    assert second["incomplete"] == 1
    assert "private value" not in (tmp_path / "observations.jsonl").read_text()
    with pytest.raises(ValueError, match="manifest changed"):
        await run_schedule(
            runs, out_dir=tmp_path, manifest={"version": 2}, runner=runner
        )
    assert calls == ["control", "etchbi"]


@pytest.mark.asyncio
async def test_returned_observation_cannot_persist_raw_output_or_errors(
    tmp_path: Path,
) -> None:
    scenario = _scenarios()[0]
    secret = f"private-observation-{uuid.uuid4().hex}"

    async def runner(s: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        return ArmObservation(
            arm=arm,
            scenario_id=s.scenario_id,
            rep=rep,
            completed=False,
            error=f"postgresql://user:{secret}@private-host/db",
            answer_text=secret,
            designated_sql=[secret],
            view_titles=[secret],
            explored_results=[ExecutedResult(sql=secret, rows=[{"value": secret}])],
            telemetry=ArmTelemetry(latency_ms=1000),
        )

    await run_schedule(
        schedule([scenario], 1, 1),
        out_dir=tmp_path,
        manifest={"version": 1},
        runner=runner,
    )
    persisted = "\n".join(p.read_text() for p in tmp_path.iterdir())
    assert secret not in persisted
    assert "private-host" not in persisted
    with pytest.raises(ValueError, match="Unresolved"):
        await run_schedule(
            schedule([scenario], 1, 1),
            out_dir=tmp_path,
            manifest={"version": 1},
            runner=runner,
        )


@pytest.mark.asyncio
async def test_second_invocation_cannot_share_a_live_run_directory(
    tmp_path: Path,
) -> None:
    scenario = _scenarios()[0]
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def runner(s: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return ArmObservation(
            arm=arm,
            scenario_id=s.scenario_id,
            rep=rep,
            completed=True,
            telemetry=ArmTelemetry(latency_ms=1000),
        )

    runs = schedule([scenario], 1, 1)
    first = asyncio.create_task(
        run_schedule(runs, out_dir=tmp_path, manifest={"version": 1}, runner=runner)
    )
    await started.wait()
    try:
        with pytest.raises(ValueError, match="owns this output directory"):
            await run_schedule(
                runs, out_dir=tmp_path, manifest={"version": 1}, runner=runner
            )
        assert calls == 1
    finally:
        release.set()
        await first
    assert calls == 2


@pytest.mark.asyncio
async def test_cancelled_paid_attempt_cannot_be_retried_by_resume(
    tmp_path: Path,
) -> None:
    scenario = _scenarios()[0]
    calls = 0

    async def cancelled(s: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError

    runs = schedule([scenario], 1, 1)
    with pytest.raises(asyncio.CancelledError):
        await run_schedule(
            runs, out_dir=tmp_path, manifest={"version": 1}, runner=cancelled
        )
    with pytest.raises(ValueError, match="Unresolved"):
        await run_schedule(
            runs, out_dir=tmp_path, manifest={"version": 1}, runner=cancelled
        )
    assert calls == 1


@pytest.mark.asyncio
async def test_transport_exception_stops_batch_and_blocks_resume(
    tmp_path: Path,
) -> None:
    scenario = _scenarios()[0]
    calls = 0

    async def failed(s: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        nonlocal calls
        calls += 1
        raise TimeoutError("private timeout detail")

    runs = schedule([scenario], 1, 1)
    summary = await run_schedule(
        runs, out_dir=tmp_path, manifest={"version": 1}, runner=failed
    )
    assert summary["missing"] == 1
    with pytest.raises(ValueError, match="Unresolved"):
        await run_schedule(
            runs, out_dir=tmp_path, manifest={"version": 1}, runner=failed
        )
    assert calls == 1


def test_runtime_hash_changes_without_a_new_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.evaluation import phase_c_latency

    source = tmp_path / "backend/agents/answer_loop.py"
    source.parent.mkdir(parents=True)
    source.write_text("original runtime")
    monkeypatch.setattr(
        phase_c_latency.subprocess,
        "check_output",
        lambda *a, **kw: b"backend/agents/answer_loop.py\0",
    )
    first = runtime_source_hash(tmp_path)
    source.write_text("changed runtime, same git revision")
    assert runtime_source_hash(tmp_path) != first
