"""The run's count of visuals drawn as requested (AV-4)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from backend.cli import cli
from backend.evaluation.arms.schema import ArmObservation, ArmRunRecord, CaseScore
from backend.evaluation.proof.drawn import drawn_counts, drawn_section

BLOCKS = "present-answer-v3-blocks"


def _record(
    arm: str, version: str | None, visuals: list[dict[str, Any]]
) -> ArmRunRecord:
    observation = ArmObservation.model_validate(
        {
            "arm": arm,
            "instructions_version": version,
            "scenario_id": "q01",
            "rep": 1,
            "completed": True,
            "visuals": visuals,
        }
    )
    return ArmRunRecord(observation=observation, score=CaseScore())


def _visual(chart: object, spec: object, **extra: object) -> dict[str, Any]:
    return {
        "id": "answer",
        "title": "T",
        "sql": "select 1",
        "chart": chart,
        "spec": spec,
        **extra,
    }


LINE = {"type": "line", "x": "month", "y": ["revenue"], "compare": ""}
TIME_TREND = {"widget": "time_trend", "version": 1}
TABLE_WITH_CAPTION = {"widget": "tabular", "version": 1, "caption": "Why."}
TABLE = {"widget": "tabular", "version": 1}


def test_counts_each_kind_by_setup() -> None:
    records = [
        _record(
            "control",
            BLOCKS,
            [
                _visual(LINE, TIME_TREND),
                _visual(LINE, TABLE_WITH_CAPTION),
                _visual(LINE, TABLE),
                _visual({"type": "line"}, TABLE),
            ],
        ),
        _record("etchbi", None, [_visual(LINE, TIME_TREND)]),
    ]

    assert drawn_counts(records) == {
        BLOCKS: {"as_requested": 1, "stated": 1, "silent": 1, "no_request": 1},
        "etchbi": {"as_requested": 1, "stated": 0, "silent": 0, "no_request": 0},
    }


def test_a_request_with_no_spec_is_silent_but_a_failed_query_is_not_counted() -> None:
    records = [
        _record(
            "control",
            BLOCKS,
            [_visual(LINE, None), _visual(LINE, None, error="statement timeout")],
        )
    ]

    assert drawn_counts(records)[BLOCKS]["silent"] == 1
    assert sum(drawn_counts(records)[BLOCKS].values()) == 1


def test_visuals_without_a_chart_and_spec_are_not_counted() -> None:
    records = [
        _record("control", "present-answer-v3", [{"id": "answer", "html": "<p>x</p>"}]),
        _record("control", BLOCKS, [{"id": "answer", "sql": "select 1", "html": "x"}]),
        _record("etchbi", None, []),
    ]

    assert drawn_counts(records) == {}
    assert drawn_section(drawn_counts(records)) == []


def test_the_section_is_a_table_of_setups() -> None:
    lines = drawn_section(
        {
            "etchbi": {"as_requested": 3, "stated": 1, "silent": 0, "no_request": 2},
            BLOCKS: {"as_requested": 5, "stated": 0, "silent": 1, "no_request": 0},
        }
    )

    assert lines[1] == "## Drawn as requested"
    assert lines[3] == "| Setup | As requested | Stated | Silent | No request |"
    assert f"| {BLOCKS} | 5 | 0 | 1 | 0 |" in lines
    assert "| etchbi | 3 | 1 | 0 | 2 |" in lines


def test_proof_summarize_appends_the_count_when_records_are_present(
    tmp_path: Path,
) -> None:
    (tmp_path / "manifest.json").write_text(json.dumps({"items": []}))
    (tmp_path / "pairs.json").write_text(json.dumps({"seed": 1, "items": {}}))
    record = _record("control", BLOCKS, [_visual(LINE, TABLE)])
    (tmp_path / "records.jsonl").write_text(
        record.model_dump_json() + "\nnot json\n", encoding="utf-8"
    )

    result = CliRunner().invoke(cli, ["proof", "summarize", "--run", str(tmp_path)])

    assert result.exit_code == 0, result.output
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## Drawn as requested" in summary
    assert f"| {BLOCKS} | 0 | 0 | 1 | 0 |" in summary


def test_proof_summarize_adds_nothing_without_visuals(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(json.dumps({"items": []}))
    (tmp_path / "pairs.json").write_text(json.dumps({"seed": 1, "items": {}}))

    result = CliRunner().invoke(cli, ["proof", "summarize", "--run", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Drawn as requested" not in (tmp_path / "summary.md").read_text()
