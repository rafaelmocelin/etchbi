from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from backend.evaluation.arms.runner import run_comparison
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ResultMatchesReferenceCheck,
    ScenarioDataset,
)
from backend.query.pool import QueryResult


class FakePool:
    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        **kwargs: Any,
    ) -> QueryResult:
        if "error" in sql:
            raise RuntimeError("Database error")
        return QueryResult(rows=[{"val": 100}])


@pytest.fixture
def sample_scenarios() -> list[ArmScenario]:
    return [
        ArmScenario(
            scenario_id="case_1",
            version="v1",
            title="Case 1",
            kind="question",
            prompt="Prompt 1",
            dataset=ScenarioDataset(
                workspace_id=str(uuid.uuid4()),
                dataset_id=str(uuid.uuid4()),
                connection_id=str(uuid.uuid4()),
            ),
            checklist=[ResultMatchesReferenceCheck()],
        ),
        ArmScenario(
            scenario_id="case_2",
            version="v1",
            title="Case 2",
            kind="question",
            prompt="Prompt 2",
            dataset=ScenarioDataset(
                workspace_id=str(uuid.uuid4()),
                dataset_id=str(uuid.uuid4()),
                connection_id=str(uuid.uuid4()),
            ),
            checklist=[ResultMatchesReferenceCheck()],
        ),
    ]


@pytest.mark.asyncio
async def test_runner_sequential_ordering_and_reports(
    tmp_path: Path, sample_scenarios: list[ArmScenario]
) -> None:
    execution_order: list[tuple[str, int, str]] = []

    async def fake_control(scenario: ArmScenario, rep: int) -> ArmObservation:
        execution_order.append((scenario.scenario_id, rep, "control"))
        return ArmObservation(
            arm="control",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
            answer_text="Control answer",
            designated_sql=["SELECT 100"],
        )

    async def fake_etchbi(scenario: ArmScenario, rep: int) -> ArmObservation:
        execution_order.append((scenario.scenario_id, rep, "etchbi"))
        # In case_2 rep 1, raise an error to test error capture
        if scenario.scenario_id == "case_2" and rep == 1:
            raise RuntimeError("EtchBI crashed")
        return ArmObservation(
            arm="etchbi",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
            answer_text="EtchBI answer",
            designated_sql=["SELECT 100"],
        )

    pool = FakePool()
    report = await run_comparison(
        sample_scenarios,
        arms=("control", "etchbi"),
        reps=2,
        out_dir=tmp_path,
        control_runner=fake_control,
        etchbi_runner=fake_etchbi,
        executor_pool=pool,
        run_id="test-run-123",
    )

    # Check ordering: case_1 rep 1 (ctrl, etchbi), rep 2 (ctrl, etchbi),
    # case_2 rep 1 (ctrl, etchbi), rep 2 (ctrl, etchbi)
    expected_order = [
        ("case_1", 1, "control"),
        ("case_1", 1, "etchbi"),
        ("case_1", 2, "control"),
        ("case_1", 2, "etchbi"),
        ("case_2", 1, "control"),
        ("case_2", 1, "etchbi"),
        ("case_2", 2, "control"),
        ("case_2", 2, "etchbi"),
    ]
    assert execution_order == expected_order

    # Check error was captured
    c2_rep1_etchbi = next(
        r
        for r in report.records
        if r.observation.scenario_id == "case_2"
        and r.observation.rep == 1
        and r.observation.arm == "etchbi"
    )
    assert not c2_rep1_etchbi.observation.completed
    assert "EtchBI crashed" in str(c2_rep1_etchbi.observation.error)

    # Check report files written
    assert (tmp_path / "records.jsonl").exists()
    assert (tmp_path / "comparison.json").exists()
    assert (tmp_path / "comparison.md").exists()
    assert (tmp_path / "review-sheet.md").exists()

    # Total lines in records.jsonl is 8
    lines = (tmp_path / "records.jsonl").read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 8


@pytest.mark.asyncio
async def test_runner_resume_skips_existing(
    tmp_path: Path, sample_scenarios: list[ArmScenario]
) -> None:
    pool = FakePool()

    # First run only rep 1
    call_count = 0

    async def fake_control(scenario: ArmScenario, rep: int) -> ArmObservation:
        nonlocal call_count
        call_count += 1
        return ArmObservation(
            arm="control",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
            designated_sql=["SELECT 100"],
        )

    async def fake_etchbi(scenario: ArmScenario, rep: int) -> ArmObservation:
        nonlocal call_count
        call_count += 1
        return ArmObservation(
            arm="etchbi",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
            designated_sql=["SELECT 100"],
        )

    # Run rep 1 only (4 records)
    await run_comparison(
        sample_scenarios,
        arms=("control", "etchbi"),
        reps=1,
        out_dir=tmp_path,
        control_runner=fake_control,
        etchbi_runner=fake_etchbi,
        executor_pool=pool,
    )
    assert call_count == 4

    # Run again with reps=2. The first 4 should be skipped,
    # only the next 4 should be called.
    call_count = 0
    report2 = await run_comparison(
        sample_scenarios,
        arms=("control", "etchbi"),
        reps=2,
        out_dir=tmp_path,
        control_runner=fake_control,
        etchbi_runner=fake_etchbi,
        executor_pool=pool,
    )

    assert call_count == 4  # only rep 2 ran!
    assert len(report2.records) == 8
