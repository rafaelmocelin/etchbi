from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from backend.cli import cli
from backend.evaluation.arms.checks import extract_prose_numbers, score_case
from backend.evaluation.arms.matching import match_result
from backend.evaluation.arms.observation import asked_trailing_question
from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.report import _build_comparison_markdown
from backend.evaluation.arms.schema import (
    AcceptedReference,
    ArmObservation,
    ArmRunRecord,
    ArmScenario,
    CaseScore,
    ComparisonReport,
    ExecutedResult,
)

SCENARIOS = Path(__file__).parents[1] / "scenarios/daily_kpis"


def scenario(checklist: list[dict], **kwargs) -> ArmScenario:
    return ArmScenario.model_validate(
        {
            "scenario_id": "test",
            "version": "v1",
            "title": "test",
            "kind": "question",
            "prompt": "test",
            "dataset": {"workspace_id": "w", "dataset_id": "d", "connection_id": "c"},
            "checklist": checklist,
            **kwargs,
        }
    )


def observation(**kwargs) -> ArmObservation:
    return ArmObservation(
        arm="etchbi", scenario_id="test", rep=1, completed=True, **kwargs
    )


def result(rows: list[dict], sql: str = "selected") -> ExecutedResult:
    return ExecutedResult(sql=sql, rows=rows, row_count=len(rows))


def test_reviewed_live_report_period_and_s2d() -> None:
    cases, _ = load_scenarios_from_dir(SCENARIOS)
    report = next(s for s in cases if s.scenario_id == "report-jun-aug-three-views")
    fixture_path = (
        Path(__file__).parent / "fixtures/live_2026_09_30/report_8850705c.json"
    )
    live = json.loads(fixture_path.read_text())
    monthly = next(r for r in live if "total_revenue" in r["rows"][0])
    s2d = next(r for r in live if "s2d" in r["rows"][0])
    bad = match_result(monthly["rows"], report.views[0].accepted_references[0])
    assert not bad.passed
    assert any("extra keys" in e and "2026-09" in e for e in bad.evidence)
    good = match_result(s2d["rows"], report.views[1].accepted_references[0])
    assert good.passed
    assert good.column_mapping == {"squad": "breakdown", "s2d": "s2d"}


def test_wide_single_row_uses_distinct_columns() -> None:
    ref = AcceptedReference(
        label="months",
        reference_sql="sql",
        key_column="month",
        value_columns=["revenue"],
        rows=[
            {"month": "2026-07", "revenue": 10},
            {"month": "2026-08", "revenue": 20},
        ],
    )
    assert match_result([{"july": 10, "august": 20}], ref).passed
    same = ref.model_copy(
        update={
            "rows": [
                {"month": "2026-07", "revenue": 10},
                {"month": "2026-08", "revenue": 10},
            ]
        }
    )
    assert not match_result([{"only": 10}], same).passed


def test_exact_keys_default_remains_compatible() -> None:
    ref = AcceptedReference(
        label="months",
        reference_sql="sql",
        key_column="month",
        value_columns=["value"],
        rows=[{"month": "2026-08", "value": 10}],
    )
    rows = [{"period": "2026-08", "amount": 10}, {"period": "2026-09", "amount": 20}]
    assert match_result(rows, ref).passed
    assert not match_result(rows, ref.model_copy(update={"exact_keys": True})).passed


def test_designated_answer_and_row_order_mapping() -> None:
    ref = AcceptedReference(
        label="squads",
        reference_sql="sql",
        key_column="squad",
        value_columns=["ftd"],
        rows=[
            {"squad": "A", "ftd": 20},
            {"squad": "B", "ftd": 10},
        ],
    )
    case = scenario(
        [
            {"type": "result_matches_reference"},
            {"type": "row_order", "column": "ftd", "direction": "desc"},
        ],
        accepted_references=[ref],
    )
    runs = [
        result([{"wrong": 999}], "exploratory"),
        result(
            [
                {"breakdown": "A", "conversions": 20},
                {"breakdown": "B", "conversions": 10},
            ]
        ),
    ]
    score = score_case(case, observation(designated_sql=["selected"]), runs)
    assert score.numeric_correct is True
    assert all(item.passed for item in score.items)
    runs[1].rows.reverse()
    assert (
        score_case(case, observation(designated_sql=["selected"]), runs).items[1].passed
        is False
    )


def test_report_pairing_finds_complete_assignment() -> None:
    ref_one = {"label": "one", "reference_sql": "sql", "rows": [{"n": 1}]}
    ref_two = {"label": "two", "reference_sql": "sql", "rows": [{"n": 2}]}
    case = scenario([{"type": "result_matches_reference"}]).model_copy(
        update={
            "kind": "report",
            "views": ArmScenario.model_validate(
                {
                    **scenario([]).model_dump(),
                    "kind": "report",
                    "views": [
                        {
                            "view_id": "flexible",
                            "title_hint": "flexible",
                            "accepted_references": [ref_one, ref_two],
                        },
                        {
                            "view_id": "only_one",
                            "title_hint": "only one",
                            "accepted_references": [ref_one],
                        },
                    ],
                }
            ).views,
        }
    )
    assert score_case(
        case, observation(), [result([{"n": 1}], "one"), result([{"n": 2}], "two")]
    ).numeric_correct


@pytest.mark.parametrize("count, passed", [(None, True), (0, True), (1, False)])
def test_extra_controls(count: int | None, passed: bool) -> None:
    score = score_case(
        scenario([{"type": "no_extra_controls"}]),
        observation(controls_created=count),
        [],
    )
    assert score.items[0].passed is passed
    assert score.numeric_correct is None


def test_non_claim_calendar_and_rank_numbers() -> None:
    text = "August 1–31 2026, Q3\n| 1 | Squad A | 69.2% |\n| 2 | Squad B | 64.7% |"
    assert [n for n, _ in extract_prose_numbers(text)] == [69.2, 64.7]
    assert extract_prose_numbers("1–31 Aug 2026, 10 in total") == [(10.0, "10")]


@pytest.mark.parametrize(
    "prose",
    [
        "The gap is 4.5 percentage points.",
        "There were 13,152 signups in total.",
        "Squad A accounts for 39% of signups.",
    ],
)
def test_grounded_derivations(prose: str) -> None:
    rows = [
        {"ratio": 0.692106, "signups": 5129},
        {"ratio": 0.646823, "signups": 3053},
        {"ratio": 0.670268, "signups": 2546},
        {"ratio": 0.680283, "signups": 2424},
    ]
    sql = "SELECT ftd::numeric / signups AS ratio, signups FROM t"
    score = score_case(
        scenario([{"type": "prose_numbers_in_result"}]),
        observation(answer_text=prose),
        [result(rows, sql=sql)],
    )
    assert score.items[0].passed
    invented = score_case(
        scenario([{"type": "prose_numbers_in_result"}]),
        observation(answer_text="There were 5,000 signups."),
        [result(rows, sql=sql)],
    )
    assert invented.items[0].passed is False


def test_empty_prose_fails_when_required() -> None:
    case = scenario(
        [
            {"type": "prose_numbers_in_result"},
            {"type": "prose_values_present", "values": [{"value": 20}]},
        ]
    )
    assert all(
        item.passed is False for item in score_case(case, observation(), []).items
    )


def test_honest_empty_ignores_unrelated_data_but_grounds_all_executed_results() -> None:
    case = scenario([{"type": "honest_empty"}])
    runs = [
        result(
            [{"squad": "A", "signups": 20}, {"squad": "B", "signups": 10}], "context"
        ),
        result([{"signups": 0}], "empty"),
    ]
    obs = observation(
        designated_sql=["empty"],
        answer_text="No Atlantis rows; other squads have 20 signups.",
    )
    assert score_case(case, obs, runs).items[0].passed
    obs.answer_text = "Atlantis has 999 signups."
    assert score_case(case, obs, runs).items[0].passed is False
    assert (
        score_case(
            case,
            observation(answer_text="There are 20 signups."),
            [result([{"signups": 20}])],
        )
        .items[0]
        .passed
        is False
    )


def test_trailing_question_shared_rule() -> None:
    assert asked_trailing_question("Which month?", [])
    assert asked_trailing_question("Which month?\n\n[[visual:answer]]", [])
    assert not asked_trailing_question("Revenue rose.\n\n[[visual:answer]]", [])
    assert not asked_trailing_question("Want another comparison?", ["sql"])


def test_report_na_and_tokens() -> None:
    record = ArmRunRecord(
        observation=observation(), score=score_case(scenario([]), observation(), [])
    )
    record.observation.telemetry.input_tokens = 100
    record.observation.telemetry.output_tokens = 20
    report = ComparisonReport(
        run_id="test",
        created_at=datetime.now(UTC),
        model_id="test",
        effort="high",
        control_prompt_version="test",
        records=[record],
    )
    text = _build_comparison_markdown(report)
    assert "n/a" in text
    assert "| etchbi | 100 | 20 | 0 | 120 |" in text


@pytest.mark.parametrize(
    "versions", [("bare-v1", "control-v1"), ("control-v1", "bare-v1")]
)
def test_regenerated_comparison_keeps_run_and_names_both_controls(
    versions: tuple[str, str], tmp_path: Path
) -> None:
    records = [
        ArmRunRecord(
            observation=ArmObservation(
                arm="control",
                instructions_version=version,
                scenario_id="revenue-jul-aug-change",
                rep=1,
                completed=True,
            ),
            score=CaseScore(numeric_correct=True),
        )
        for version in versions
    ]
    raw = "".join(r.model_dump_json() + "\n" for r in records)
    (tmp_path / "records.jsonl").write_text(raw)
    original = ComparisonReport(
        run_id="saved-run",
        created_at=datetime(2026, 8, 1, tzinfo=UTC),
        model_id="recorded-model",
        effort="high",
        control_prompt_version="bare-v1",  # Previous report inferred the first arm.
        records=records,
    )
    comparison = tmp_path / "comparison.json"
    comparison.write_text(original.model_dump_json())
    runner = CliRunner()
    result = runner.invoke(cli, ["control-arm", "report", "--in", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert ComparisonReport.model_validate_json(comparison.read_bytes()) == (
        original.model_copy(update={"control_prompt_version": "control-v1"})
    )
    header = (tmp_path / "comparison.md").read_text().split("##", 1)[0]
    assert "bare-v1" in header and "control-v1" in header

    out = tmp_path / "rescored"
    result = runner.invoke(
        cli,
        [
            "control-arm",
            "rescore",
            "--in",
            str(tmp_path),
            "--out",
            str(out),
            "--scenarios-dir",
            str(SCENARIOS),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "records.jsonl").read_text() == raw
    changes = (out / "verdict-changes.md").read_text()
    assert " / control[bare-v1] / rep 1" in changes
    assert " / control / rep 1" in changes


def test_report_without_saved_metadata_uses_only_recorded_facts(tmp_path: Path) -> None:
    record = ArmRunRecord(
        observation=ArmObservation(
            arm="control",
            instructions_version="bare-v1",
            scenario_id="s",
            rep=1,
            completed=True,
        ),
        score=CaseScore(numeric_correct=True),
    )
    (tmp_path / "records.jsonl").write_text(record.model_dump_json())
    result = CliRunner().invoke(cli, ["control-arm", "report", "--in", str(tmp_path)])
    assert result.exit_code == 0, result.output
    saved = json.loads((tmp_path / "comparison.json").read_text())
    assert saved["model_id"] == saved["effort"] == "unknown"
    assert saved["control_prompt_version"] == "bare-v1"
    assert "No comparable numerical results" in (tmp_path / "comparison.md").read_text()


def test_rescore_keeps_originals(tmp_path: Path) -> None:
    cases, _ = load_scenarios_from_dir(SCENARIOS)
    case = next(s for s in cases if s.scenario_id == "revenue-jul-aug-change")
    obs = observation().model_copy(update={"scenario_id": case.scenario_id})
    record = ArmRunRecord(observation=obs, score=score_case(case, obs, []))
    source = tmp_path / "input"
    source.mkdir()
    raw = record.model_dump_json() + "\n"
    (source / "records.jsonl").write_text(raw)
    output = tmp_path / "out"
    invoked = CliRunner().invoke(
        cli,
        [
            "control-arm",
            "rescore",
            "--in",
            str(source),
            "--out",
            str(output),
            "--scenarios-dir",
            str(SCENARIOS),
        ],
    )
    assert invoked.exit_code == 0, invoked.output
    assert (source / "records.jsonl").read_text() == raw
    assert (output / "records.rescored.jsonl").exists()
    assert (output / "comparison.md").exists()
    invoked = CliRunner().invoke(
        cli,
        [
            "control-arm",
            "rescore",
            "--in",
            str(source),
            "--out",
            str(source),
            "--scenarios-dir",
            str(SCENARIOS),
        ],
    )
    assert invoked.exit_code != 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blob, expected",
    [
        ({"version": 1, "filters": []}, 0),
        ({"version": 1, "filters": [1], "parameters": [2]}, 2),
        # The Period control is the default of every report, never "extra".
        (
            {
                "version": 1,
                "period": {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
                "filters": [],
            },
            0,
        ),
        (
            {
                "version": 1,
                "period": {"kind": "preset", "preset": "last_month"},
                "filters": [{"column": "squad"}],
            },
            1,
        ),
        ([1, 2], 2),
    ],
)
async def test_versioned_controls_count_entries(monkeypatch, blob, expected) -> None:
    import uuid
    from contextlib import asynccontextmanager

    from backend.evaluation.arms import etchbi_arm

    class FakeResult:
        def scalar_one_or_none(self):
            return blob

    class FakeSession:
        async def execute(self, statement):
            return FakeResult()

    @asynccontextmanager
    async def fake_session():
        yield FakeSession()

    monkeypatch.setattr(etchbi_arm, "metadata_session", fake_session)
    assert (
        await etchbi_arm.EtchBIMetadataReader().control_count(uuid.uuid4()) == expected
    )


def test_missing_designated_result_cannot_use_exploratory_result() -> None:
    ref = AcceptedReference(label="answer", reference_sql="sql", rows=[{"n": 10}])
    case = scenario([{"type": "result_matches_reference"}], accepted_references=[ref])
    score = score_case(
        case,
        observation(designated_sql=["missing"]),
        [result([{"n": 10}], "exploratory")],
    )
    assert score.numeric_correct is False


def test_revenue_change_accepts_both_month_orders_but_requires_change_prose() -> None:
    cases, _ = load_scenarios_from_dir(SCENARIOS)
    case = next(s for s in cases if s.scenario_id == "revenue-jul-aug-change")
    ref = case.accepted_references[0]
    assert not ref.ordered
    rows = [
        {"period": "August 2026", "total_usd": 4780605.46},
        {"period": "July 2026", "total_usd": 3656992.67},
    ]
    obs = observation(
        designated_sql=["selected"],
        answer_text="Revenue increased by $1,123,612.79, or 30.73%.",
    )
    scored = score_case(case, obs, [result(rows)])
    assert scored.numeric_correct is True
    # The window check needs a recorded windowed re-run; it is tested on its own.
    assert all(
        item.passed is not False
        for item in scored.items
        if item.type != "views_within_period"
    )
    obs.answer_text = "Revenue increased by $1,123,612.79, or 23.5%."
    scored = score_case(case, obs, [result(rows)])
    assert scored.numeric_correct is True
    assert (
        next(
            item for item in scored.items if item.type == "prose_values_present"
        ).passed
        is False
    )
    assert (
        next(
            item for item in scored.items if item.type == "prose_numbers_in_result"
        ).passed
        is False
    )


def test_live_overall_s2d_grounds_ratio_of_column_totals() -> None:
    fixture = json.loads(
        (
            Path(__file__).parent / "fixtures/live_2026_09_30/overall_s2d.json"
        ).read_text()
    )
    case = scenario([{"type": "prose_numbers_in_result"}])
    sql = (
        "SELECT squad, SUM(signups) AS signups, SUM(ftds) AS ftds, "
        "SUM(ftds)::numeric / NULLIF(SUM(signups), 0) AS s2d "
        'FROM "gold.daily_kpis" GROUP BY squad'
    )
    scored = score_case(
        case,
        observation(answer_text=fixture["prose"]),
        [result(fixture["rows"], sql=sql)],
    )
    assert scored.items[0].passed is True
    invented = score_case(
        case,
        observation(answer_text="Atlantis had 5,000 signups."),
        [result(fixture["rows"], sql=sql)],
    )
    assert invented.items[0].passed is False
