from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from backend.evaluation.arms.report import _label_sort_key, record_label
from backend.evaluation.arms.schema import ArmRunRecord, EvaluationModel

logger = logging.getLogger(__name__)

OFFICIAL = "official"
INCOMPLETE = "incomplete"
NO_RESULT = "no-result"
EXAMPLE_VALUE_COUNT = 8


class ConsistencyAnswer(EvaluationModel):
    """One distinct answer within a family and arm, with the runs that gave it."""

    fingerprint: str
    count: int
    scenario_ids: list[str]
    example_sql: str | None = None
    example_values: list[float]


class ConsistencyGroup(EvaluationModel):
    """The runs of one arm on one family's wordings."""

    family: str
    arm: str
    runs: int
    official: int
    incomplete: int
    distinct: int
    agreed: bool
    agreed_on_official: bool
    answers: list[ConsistencyAnswer]


class ConsistencyTotal(EvaluationModel):
    """One arm label summed across families."""

    arm: str
    families: int
    runs: int
    official: int
    families_agreed: int
    families_agreed_on_official: int


class ConsistencyReport(EvaluationModel):
    groups: list[ConsistencyGroup]
    totals: list[ConsistencyTotal]


def load_families(scenarios_dir: Path) -> dict[str, str]:
    """Map each scenario id to its family; a scenario without one is its own family."""
    families: dict[str, str] = {}
    for path in sorted(scenarios_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        scenario_id = data["scenario_id"]
        families[scenario_id] = data.get("family") or scenario_id
    return families


RECORD_FILES = ("records.jsonl", "records.rescored.jsonl")


def records_path(run_dir: Path) -> Path | None:
    """The run's records: a run's `records.jsonl`, else a rescore's output."""
    for name in RECORD_FILES:
        if (run_dir / name).is_file():
            return run_dir / name
    return None


def load_records(run_dir: Path) -> list[ArmRunRecord]:
    """Parse the run's records; a line that fails validation is logged and skipped."""
    records: list[ArmRunRecord] = []
    path = records_path(run_dir)
    if path is None:
        raise FileNotFoundError(f"No {' or '.join(RECORD_FILES)} in {run_dir}")
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                records.append(ArmRunRecord.model_validate_json(line))
            except (ValidationError, ValueError) as exc:
                logger.warning("Skipping line %d of %s: %s", number, path, exc)
    return records


def _numeric(value: Any) -> float | None:
    """The value as a finite number, or None. Booleans are never numbers."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(Decimal(value.strip()))
        except (InvalidOperation, ValueError):
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _numeric_values(record: ArmRunRecord) -> list[float]:
    """Every numeric cell of the record's designated results, in row order."""
    values: list[float] = []
    for result in record.executed_results:
        if result.error:
            continue
        for row in result.rows:
            for value in row.values():
                number = _numeric(value)
                if number is not None:
                    values.append(number)
    return values


def _round_sig(number: float) -> float:
    rounded = float(f"{number:.4g}")
    return 0.0 if rounded == 0 else rounded


def fingerprint(record: ArmRunRecord) -> str:
    """The answer a run gave: `official`, `incomplete`, or its rounded numbers."""
    observation = record.observation
    if not observation.completed or observation.error:
        return INCOMPLETE
    if any(
        item.type == "result_matches_reference" and item.passed
        for item in record.score.items
    ):
        return OFFICIAL
    values = _numeric_values(record)
    if not values:
        return NO_RESULT
    rounded = sorted(_round_sig(value) for value in values)
    return "values:" + ",".join(f"{value:.4g}" for value in rounded)


def _answer(fingerprint_key: str, runs: list[ArmRunRecord]) -> ConsistencyAnswer:
    first = runs[0]
    designated = first.observation.designated_sql
    return ConsistencyAnswer(
        fingerprint=fingerprint_key,
        count=len(runs),
        scenario_ids=sorted({run.observation.scenario_id for run in runs}),
        example_sql=designated[0] if designated else None,
        example_values=_numeric_values(first)[:EXAMPLE_VALUE_COUNT],
    )


def _group(family: str, arm: str, runs: list[ArmRunRecord]) -> ConsistencyGroup:
    by_fingerprint: dict[str, list[ArmRunRecord]] = defaultdict(list)
    for run in runs:
        by_fingerprint[fingerprint(run)].append(run)
    answers = sorted(
        (_answer(key, bucket) for key, bucket in by_fingerprint.items()),
        key=lambda answer: (-answer.count, answer.fingerprint),
    )
    distinct = len(answers)
    agreed = distinct == 1
    return ConsistencyGroup(
        family=family,
        arm=arm,
        runs=len(runs),
        official=sum(1 for run in runs if fingerprint(run) == OFFICIAL),
        incomplete=sum(1 for run in runs if fingerprint(run) == INCOMPLETE),
        distinct=distinct,
        agreed=agreed,
        agreed_on_official=agreed and answers[0].fingerprint == OFFICIAL,
        answers=answers,
    )


def summarize(
    records: list[ArmRunRecord], families: dict[str, str]
) -> ConsistencyReport:
    """Group the runs by (family, arm label) and total them per arm label."""
    buckets: dict[tuple[str, str], list[ArmRunRecord]] = defaultdict(list)
    for record in records:
        family = families.get(record.observation.scenario_id)
        if family is None:
            continue
        buckets[(family, record_label(record))].append(record)

    groups = [
        _group(family, arm, runs)
        for (family, arm), runs in sorted(
            buckets.items(), key=lambda item: (item[0][0], _label_sort_key(item[0][1]))
        )
    ]

    totals: list[ConsistencyTotal] = []
    for arm in sorted({group.arm for group in groups}, key=_label_sort_key):
        arm_groups = [group for group in groups if group.arm == arm]
        totals.append(
            ConsistencyTotal(
                arm=arm,
                families=len(arm_groups),
                runs=sum(group.runs for group in arm_groups),
                official=sum(group.official for group in arm_groups),
                families_agreed=sum(group.agreed for group in arm_groups),
                families_agreed_on_official=sum(
                    group.agreed_on_official for group in arm_groups
                ),
            )
        )
    return ConsistencyReport(groups=groups, totals=totals)


def _markdown(report: ConsistencyReport) -> str:
    lines: list[str] = [
        "# Consistency",
        "",
        "Each family asks one question in several wordings, and each wording is run "
        'several times. "Official" means the run matched the reference answer. '
        "Distinct answers counts the different results the runs gave; results that "
        "are not official are grouped by their numbers rounded to four significant "
        "figures, so two runs that differ only in formatting can appear as separate "
        "answers. Read them before drawing a conclusion.",
        "",
        "## Totals",
        "",
        "| Arm | Families | Runs | Official | Agreed on one answer | "
        "Agreed on the official answer |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for total in report.totals:
        lines.append(
            f"| {total.arm} | {total.families} | {total.runs} | {total.official} | "
            f"{total.families_agreed} | {total.families_agreed_on_official} |"
        )

    arms = [total.arm for total in report.totals]
    cells = {(group.family, group.arm): group for group in report.groups}
    families = sorted({group.family for group in report.groups})
    lines += [
        "",
        "## Families by arm",
        "",
        "Each cell is `official/runs · answers`.",
        "",
        "| Family | " + " | ".join(arms) + " |",
        "| --- | " + " | ".join("---" for _ in arms) + " |",
    ]
    for family in families:
        row = []
        for arm in arms:
            group = cells.get((family, arm))
            if group is None:
                row.append("—")
            else:
                row.append(
                    f"{group.official}/{group.runs} · {len(group.answers)} answers"
                )
        lines.append(f"| {family} | " + " | ".join(row) + " |")

    disagreeing = [group for group in report.groups if group.distinct > 1]
    if disagreeing:
        lines += ["", "## Disagreeing families", ""]
    for group in disagreeing:
        lines += ["", f"### {group.family} — {group.arm}", ""]
        for answer in group.answers:
            values = ", ".join(f"{value:g}" for value in answer.example_values)
            lines.append(
                f"- `{answer.fingerprint}`: {answer.count} run(s); scenarios "
                f"{', '.join(answer.scenario_ids)}"
                + (f"; first values {values}" if values else "")
            )
            if answer.example_sql:
                lines += ["", "```sql", answer.example_sql, "```", ""]
    return "\n".join(lines) + "\n"


def write_consistency(report: ConsistencyReport, out_dir: Path) -> tuple[Path, Path]:
    """Write consistency.json and consistency.md into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "consistency.json"
    md_path = out_dir / "consistency.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(_markdown(report), encoding="utf-8")
    return json_path, md_path
