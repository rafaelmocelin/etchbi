from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from backend.cli import cli
from backend.evaluation.arms.consistency import (
    fingerprint,
    load_families,
    load_records,
    summarize,
    write_consistency,
)
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmRunRecord,
    CaseScore,
    ExecutedResult,
    ItemScore,
)


def _record(
    scenario_id: str,
    *,
    arm: str = "control",
    instructions_version: str | None = None,
    rep: int = 1,
    official: bool = False,
    rows: list[dict[str, Any]] | None = None,
    completed: bool = True,
    sql: str = "SELECT 1",
) -> ArmRunRecord:
    observation = ArmObservation(
        arm=arm,  # type: ignore[arg-type]
        instructions_version=instructions_version,
        scenario_id=scenario_id,
        rep=rep,
        completed=completed,
        designated_sql=[sql] if completed else [],
    )
    executed = [ExecutedResult(sql=sql, rows=rows or [], row_count=len(rows or []))]
    return ArmRunRecord(
        observation=observation,
        score=CaseScore(
            items=[ItemScore(type="result_matches_reference", passed=official)]
        ),
        executed_results=executed if completed else [],
    )


def _write_scenario(directory: Path, scenario_id: str, family: str | None) -> None:
    data: dict[str, Any] = {"scenario_id": scenario_id, "version": "v1"}
    if family is not None:
        data["family"] = family
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{scenario_id}.json").write_text(json.dumps(data), encoding="utf-8")


def _write_records(run_dir: Path, records: list[ArmRunRecord]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "records.jsonl").write_text(
        "".join(record.model_dump_json() + "\n" for record in records), encoding="utf-8"
    )


FAMILY = {"w-a": "fam", "w-b": "fam", "w-c": "fam"}


def test_family_whose_runs_all_matched_agrees_on_official() -> None:
    records = [
        _record(scenario_id, official=True, rows=[{"v": 1.0}])
        for scenario_id in ("w-a", "w-b", "w-c")
    ]
    report = summarize(records, FAMILY)

    (group,) = report.groups
    assert group.runs == 3
    assert group.official == 3
    assert group.distinct == 1
    assert group.agreed is True
    assert group.agreed_on_official is True
    assert [answer.fingerprint for answer in group.answers] == ["official"]


def test_disagreeing_family_sorts_buckets_and_keeps_example_sql() -> None:
    records = [
        _record("w-a", official=True, rows=[{"v": 10.0}], sql="SELECT good"),
        _record("w-b", official=True, rows=[{"v": 10.0}], sql="SELECT other"),
        _record("w-c", official=False, rows=[{"v": 99.0}], sql="SELECT wrong"),
    ]
    report = summarize(records, FAMILY)

    (group,) = report.groups
    assert group.distinct == 2
    assert group.agreed is False
    assert group.agreed_on_official is False
    assert [answer.count for answer in group.answers] == [2, 1]
    top, rest = group.answers
    assert top.fingerprint == "official"
    assert top.scenario_ids == ["w-a", "w-b"]
    assert top.example_sql == "SELECT good"
    assert rest.example_sql == "SELECT wrong"
    assert rest.example_values == [99.0]


def test_incomplete_run_gets_its_own_fingerprint() -> None:
    records = [
        _record("w-a", official=True, rows=[{"v": 1.0}]),
        _record("w-b", completed=False),
    ]
    assert fingerprint(records[1]) == "incomplete"

    (group,) = summarize(records, FAMILY).groups
    assert group.incomplete == 1
    assert group.distinct == 2


def test_numbers_differing_beyond_four_significant_figures_match() -> None:
    first = _record("w-a", rows=[{"share": 0.6468231}])
    second = _record("w-b", rows=[{"share": 0.6468229}])
    assert fingerprint(first) == fingerprint(second)
    assert fingerprint(first) != "official"


def test_booleans_are_ignored_and_numeric_strings_are_parsed() -> None:
    flagged = _record("w-a", rows=[{"flag": True, "total": "1234.5678", "name": "x"}])
    plain = _record("w-b", rows=[{"total": 1234.5678}])
    assert fingerprint(flagged) == fingerprint(plain)
    assert fingerprint(flagged) == "values:1235"


def test_record_with_no_numbers_is_no_result() -> None:
    record = _record("w-a", rows=[{"flag": False, "name": "none"}])
    assert fingerprint(record) == "no-result"


def test_scenario_without_family_is_its_own_family(tmp_path: Path) -> None:
    scenarios = tmp_path / "scenarios"
    _write_scenario(scenarios, "w-a", "grouped")
    _write_scenario(scenarios, "solo", None)

    families = load_families(scenarios)

    assert families == {"w-a": "grouped", "solo": "solo"}


def test_records_for_unknown_scenarios_are_ignored() -> None:
    records = [_record("w-a", rows=[{"v": 1.0}]), _record("unknown", rows=[{"v": 2.0}])]
    report = summarize(records, {"w-a": "fam"})
    assert [group.family for group in report.groups] == ["fam"]
    assert report.groups[0].runs == 1


def test_arm_labels_are_grouped_separately() -> None:
    records = [
        _record("w-a", arm="control", rows=[{"v": 1.0}], official=True),
        _record(
            "w-a",
            arm="control",
            instructions_version="bare-v1",
            rows=[{"v": 2.0}],
        ),
        _record("w-a", arm="etchbi", rows=[{"v": 1.0}], official=True),
    ]
    report = summarize(records, {"w-a": "fam"})

    # Reports order the setups from least to most help: bare, control, EtchBI.
    assert [(group.arm, group.runs) for group in report.groups] == [
        ("control[bare-v1]", 1),
        ("control", 1),
        ("etchbi", 1),
    ]
    assert [total.arm for total in report.totals] == [
        "control[bare-v1]",
        "control",
        "etchbi",
    ]


def test_load_records_skips_invalid_lines(tmp_path: Path) -> None:
    good = _record("w-a", rows=[{"v": 1.0}])
    (tmp_path / "records.jsonl").write_text(
        good.model_dump_json() + "\n\n{not json}\n", encoding="utf-8"
    )
    assert len(load_records(tmp_path)) == 1


def test_write_consistency_writes_both_files(tmp_path: Path) -> None:
    records = [
        _record("w-a", official=True, rows=[{"v": 10.0}]),
        _record("w-b", official=True, rows=[{"v": 10.0}]),
        _record("w-c", rows=[{"v": 99.0}], sql="SELECT wrong"),
    ]
    report = summarize(records, FAMILY)

    json_path, md_path = write_consistency(report, tmp_path / "out")

    assert json.loads(json_path.read_text(encoding="utf-8"))["totals"][0]["runs"] == 3
    markdown = md_path.read_text(encoding="utf-8")
    assert markdown.startswith("# Consistency")
    assert "| Arm | Families | Runs | Official |" in markdown
    assert "### fam — control" in markdown
    assert "SELECT wrong" in markdown


def test_cli_writes_both_files(tmp_path: Path) -> None:
    scenarios = tmp_path / "wordings"
    for scenario_id in FAMILY:
        _write_scenario(scenarios, scenario_id, "fam")
    run_dir = tmp_path / "run"
    _write_records(
        run_dir,
        [
            _record("w-a", official=True, rows=[{"v": 10.0}]),
            _record("w-b", rows=[{"v": 99.0}]),
        ],
    )

    result = CliRunner().invoke(
        cli,
        [
            "control-arm",
            "consistency",
            "--in",
            str(run_dir),
            "--scenarios-dir",
            str(scenarios),
        ],
    )

    assert result.exit_code == 0, result.output
    assert (run_dir / "consistency.json").exists()
    assert (run_dir / "consistency.md").exists()
    assert "control: 1 families, 2 runs" in result.output


def test_cli_errors_cleanly_without_records(tmp_path: Path) -> None:
    scenarios = tmp_path / "wordings"
    _write_scenario(scenarios, "w-a", "fam")

    result = CliRunner().invoke(
        cli,
        [
            "control-arm",
            "consistency",
            "--in",
            str(tmp_path),
            "--scenarios-dir",
            str(scenarios),
        ],
    )

    assert result.exit_code != 0
    assert "No records.jsonl or records.rescored.jsonl found" in result.output
    assert "Traceback" not in result.output


def test_load_records_reads_a_rescored_run(tmp_path: Path) -> None:
    record = _record("w-a", rows=[{"v": 1.0}], official=True)
    (tmp_path / "records.rescored.jsonl").write_text(
        record.model_dump_json() + "\n", encoding="utf-8"
    )

    assert [r.observation.scenario_id for r in load_records(tmp_path)] == ["w-a"]
