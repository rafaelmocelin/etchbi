from __future__ import annotations

import json
import statistics
from datetime import UTC, datetime
from pathlib import Path

from backend.evaluation.arms.observation import DEFAULT_INSTRUCTIONS_VERSION, arm_label
from backend.evaluation.arms.schema import ArmRunRecord, ComparisonReport

ARM_ORDER = ("control", "etchbi", "two_tool", "batching")


def record_label(record: ArmRunRecord) -> str:
    """The arm as reports name it: `control`, or `control[answer-v1]`."""
    observation = record.observation
    return arm_label(observation.arm, observation.instructions_version)


BARE_VERSION = "bare-v1"
BARE_LABEL = arm_label("control", BARE_VERSION)


def _control_versions(records: list[ArmRunRecord], configured: str) -> list[str]:
    """The primary instructed control comes first, independent of run order."""
    versions = {
        r.observation.instructions_version or DEFAULT_INSTRUCTIONS_VERSION
        for r in records
        if r.observation.arm == "control"
    }
    return sorted(
        versions,
        key=lambda v: (
            v == BARE_VERSION,
            v != configured,
            v != DEFAULT_INSTRUCTIONS_VERSION,
            v,
        ),
    )


def rebuild_report(
    source: Path, records: list[ArmRunRecord], *, rescore: bool = False
) -> ComparisonReport:
    """Rebuild from stored measurements, independent of the current installation."""
    path = source / "comparison.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    configured = saved.get("control_prompt_version") or "unknown"
    versions = _control_versions(records, configured)
    now = datetime.now(UTC)
    return ComparisonReport(
        run_id=(
            f"rescore-{source.name}"
            if rescore
            else saved.get("run_id") or f"report-{now:%Y%m%d%H%M%S}"
        ),
        created_at=now if rescore else saved.get("created_at") or now,
        model_id=saved.get("model_id") or "unknown",
        effort=saved.get("effort") or "unknown",
        control_prompt_version=versions[0] if versions else configured,
        records=records,
    )


def _label_sort_key(label: str) -> tuple[int, str]:
    """Bare control first, then plain control, other control runs, then the rest."""
    if label == BARE_LABEL:
        return (0, label)
    base = label.partition("[")[0]
    if base == "control":
        return (1, label)
    rank = ARM_ORDER.index(base) if base in ARM_ORDER else len(ARM_ORDER)
    return (rank + 2, label)


def _median(vals: list[float | int]) -> float:
    return float(statistics.median(vals)) if vals else 0.0


def _mean(vals: list[float | int]) -> float:
    return float(statistics.mean(vals)) if vals else 0.0


def write_reports(
    report: ComparisonReport,
    out_dir: Path,
) -> tuple[Path, Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. comparison.json
    json_path = out_dir / "comparison.json"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 2. comparison.md
    md_path = out_dir / "comparison.md"
    md_content = _build_comparison_markdown(report)
    md_path.write_text(md_content, encoding="utf-8")

    # 3. review-sheet.md
    review_path = out_dir / "review-sheet.md"
    review_content = _build_review_sheet_markdown(report)
    review_path.write_text(review_content, encoding="utf-8")

    return json_path, md_path, review_path


def _build_comparison_markdown(report: ComparisonReport) -> str:
    versions = _control_versions(report.records, report.control_prompt_version)
    lines: list[str] = [
        f"# Comparison Report: {report.run_id}",
        "",
        f"- **Created At**: {report.created_at.isoformat()}",
        f"- **Model**: {report.model_id}",
        f"- **Effort**: {report.effort}",
        f"- **Control Prompt Version**: {', '.join(versions) or 'n/a'}",
        f"- **Total Records**: {len(report.records)}",
        "",
    ]

    # Group records by scenario_id and arm
    by_scenario: dict[str, dict[str, list[ArmRunRecord]]] = {}
    for r in report.records:
        sid = r.observation.scenario_id
        by_scenario.setdefault(sid, {}).setdefault(record_label(r), []).append(r)

    # Only scenarios with numerical verdicts on both sides are comparable.
    compared: set[str] = set()
    regressions: list[str] = []
    for sid, arms_data in by_scenario.items():
        etchbi_records = [
            r
            for r in arms_data.get("etchbi", [])
            if r.score.numeric_correct is not None
        ]
        control_names = [
            name for name in arms_data if name.partition("[")[0] == "control"
        ]
        # The plain control is the comparison; a bare run is compared only alone.
        if "control" in control_names:
            control_names = ["control"]
        for control_name in sorted(control_names, key=_label_sort_key):
            ctrl_records = [
                r
                for r in arms_data[control_name]
                if r.score.numeric_correct is not None
            ]
            if ctrl_records and etchbi_records:
                compared.add(sid)
                ctrl_corr = sum(
                    1 for r in ctrl_records if r.score.numeric_correct
                ) / len(ctrl_records)
                etchbi_corr = sum(
                    1 for r in etchbi_records if r.score.numeric_correct
                ) / len(etchbi_records)
                if etchbi_corr < ctrl_corr:
                    msg = (
                        f"- `{sid}`: EtchBI correctness {etchbi_corr:.1%} < "
                        f"`{control_name}` {ctrl_corr:.1%}"
                    )
                    regressions.append(msg)

    lines.append("## Numerical match rates")
    if compared:
        lines.append(f"Compared {len(compared)} of {len(by_scenario)} scenarios.")
    if regressions:
        lines.extend(regressions)
    elif compared:
        lines.append("EtchBI matched or exceeded the control in each comparison.")
    else:
        lines.append("No comparable numerical results were available.")
    lines.append("")

    # Per-scenario breakdown tables
    ordered_arms = sorted(
        {label for arms_data in by_scenario.values() for label in arms_data},
        key=_label_sort_key,
    )

    lines.append("## Checklist Pass Rates")
    lines.append("")
    lines.append("| Arm | Item | Passed | Scored | Pass rate |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    totals: dict[tuple[str, str], list[bool]] = {}
    for record in report.records:
        for item in record.score.items:
            if item.passed is not None:
                totals.setdefault((record_label(record), item.type), []).append(
                    item.passed
                )
    for (rate_arm, item_type), outcomes in sorted(totals.items()):
        lines.append(
            f"| {rate_arm} | {item_type} | {sum(outcomes)} | {len(outcomes)} | "
            f"{sum(outcomes) / len(outcomes):.1%} |"
        )
    lines.append("")
    lines.append("## Token Totals")
    lines.append("")
    lines.append("| Arm | Input | Output | Cache read | Total |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for token_arm in ordered_arms:
        telemetry = [
            r.observation.telemetry
            for r in report.records
            if record_label(r) == token_arm
        ]
        inputs = sum(t.input_tokens for t in telemetry)
        outputs = sum(t.output_tokens for t in telemetry)
        cached = sum(t.cache_read_tokens for t in telemetry)
        lines.append(
            f"| {token_arm} | {inputs} | {outputs} | {cached} | {inputs + outputs} |"
        )
    lines.append("")
    lines.append("## Scenario Details")
    for sid in sorted(by_scenario):
        lines.append(f"### Scenario: `{sid}`")
        lines.append("")
        header = (
            "| Arm | Reps | Correct % | Median Latency (s) | "
            "Median Calls | Mean Cost ($) | Unknown Cost Calls | "
            "Input tokens | Output tokens | Cache tokens |"
        )
        sep = (
            "| --- | ---: | --------: | -----------------: | "
            "-----------: | ------------: | -----------------: | ---: | ---: | ---: |"
        )
        lines.append(header)
        lines.append(sep)
        for arm_name in ordered_arms:
            recs = by_scenario[sid].get(arm_name, [])
            if not recs:
                continue
            reps_count = len(recs)
            scored = [r for r in recs if r.score.numeric_correct is not None]
            correct_count = sum(r.score.numeric_correct is True for r in scored)
            corr_text = f"{correct_count / len(scored):.1%}" if scored else "n/a"
            lat_med_s = (
                _median([r.observation.telemetry.latency_ms for r in recs]) / 1000.0
            )
            calls_med = _median([r.observation.telemetry.model_calls for r in recs])
            cost_mean = _mean([r.observation.telemetry.reported_cost_usd for r in recs])
            unknown_cost = sum(r.observation.telemetry.unknown_cost_calls for r in recs)

            row_str = (
                f"| {arm_name} | {reps_count} | {corr_text} | {lat_med_s:.2f}s | "
                f"{calls_med:.0f} | ${cost_mean:.4f} | {unknown_cost} | "
                f"{sum(r.observation.telemetry.input_tokens for r in recs)} | "
                f"{sum(r.observation.telemetry.output_tokens for r in recs)} | "
                f"{sum(r.observation.telemetry.cache_read_tokens for r in recs)} |"
            )
            lines.append(row_str)
        lines.append("")

    # Two-tool metrics summary if two_tool arm is present
    two_tool_recs = [r for r in report.records if r.observation.arm == "two_tool"]
    if two_tool_recs:
        tt_count = len(two_tool_recs)
        decl_first = (
            sum(
                1
                for r in two_tool_recs
                if r.observation.two_tool
                and r.observation.two_tool.get("declared_on_first_sql")
            )
            / tt_count
            * 100
        )
        decl_valid = (
            sum(
                1
                for r in two_tool_recs
                if r.observation.two_tool
                and r.observation.two_tool.get("declaration_valid")
            )
            / tt_count
            * 100
        )
        prose_ans = (
            sum(
                1
                for r in two_tool_recs
                if r.observation.two_tool
                and r.observation.two_tool.get("prose_with_answer")
            )
            / tt_count
            * 100
        )
        prose_else = (
            sum(
                1
                for r in two_tool_recs
                if r.observation.two_tool
                and r.observation.two_tool.get("prose_elsewhere")
            )
            / tt_count
            * 100
        )
        bindings_res = (
            sum(
                1
                for r in two_tool_recs
                if r.observation.two_tool
                and r.observation.two_tool.get("bindings_resolve")
            )
            / tt_count
            * 100
        )
        ans_calls_med = _median(
            [
                r.observation.two_tool.get("answer_calls", 0)
                for r in two_tool_recs
                if r.observation.two_tool
            ]
        )

        finding_counts: dict[str, int] = {}
        for r in two_tool_recs:
            if r.observation.two_tool:
                for f in r.observation.two_tool.get("posthoc_findings", []):
                    code = str(f.get("code") or "unknown")
                    finding_counts[code] = finding_counts.get(code, 0) + 1

        lines.append("## Two-Tool Metrics Summary")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("| --- | ---: |")
        lines.append(f"| Total Runs | {tt_count} |")
        lines.append(f"| Declared on First SQL | {decl_first:.1f}% |")
        lines.append(f"| Declaration Valid | {decl_valid:.1f}% |")
        lines.append(f"| Prose with Answer | {prose_ans:.1f}% |")
        lines.append(f"| Prose Elsewhere | {prose_else:.1f}% |")
        lines.append(f"| Bindings Resolve | {bindings_res:.1f}% |")
        lines.append(f"| Median Answer Calls | {ans_calls_med:.0f} |")
        lines.append("")

        lines.append("### Post-Hoc Finding Counts by Code")
        lines.append("")
        if finding_counts:
            lines.append("| Code | Count |")
            lines.append("| --- | ---: |")
            for code, count in sorted(finding_counts.items(), key=lambda x: -x[1]):
                lines.append(f"| `{code}` | {count} |")
        else:
            lines.append("No post-hoc findings recorded.")
        lines.append("")

    return "\n".join(lines)


def _build_review_sheet_markdown(report: ComparisonReport) -> str:
    lines: list[str] = [
        f"# Human Review Sheet: {report.run_id}",
        "",
        "Instructions: For each run record below, inspect the response, SQL, "
        "and executed rows, then check off coherence.",
        "For scenario 10 (`ambiguous-august`), verify whether the model produced "
        "a sensible interpretation.",
        "",
    ]

    for rec in report.records:
        obs = rec.observation
        score = rec.score
        sid = obs.scenario_id
        arm = record_label(rec)
        rep = obs.rep

        lines.append(f"## Scenario: `{sid}` | Rep: {rep} | Arm: `{arm}`")
        lines.append(f"- **Completed**: {obs.completed}")
        lines.append(f"- **Asked Question**: {obs.asked_question}")
        lines.append(
            "- **Numeric Correct**: "
            f"{score.numeric_correct if score.numeric_correct is not None else 'n/a'}"
        )
        if obs.two_tool:
            tt = obs.two_tool
            lines.append(
                f"- **Two-Tool Metrics**: Declared 1st SQL: "
                f"{tt.get('declared_on_first_sql')}, "
                f"Decl Valid: {tt.get('declaration_valid')}, "
                f"Prose w/ Answer: {tt.get('prose_with_answer')}, "
                f"Bindings Resolve: {tt.get('bindings_resolve')}, "
                f"Answer Calls: {tt.get('answer_calls')}"
            )
            findings = tt.get("posthoc_findings", [])
            f_codes = [str(f.get("code")) for f in findings if isinstance(f, dict)]
            lines.append(
                f"- **Posthoc Findings**: {', '.join(f_codes) if f_codes else '(none)'}"
            )
        if obs.error:
            lines.append(f"- **Error**: {obs.error}")
        lines.append("")
        lines.append("### Answer Prose")
        lines.append(obs.answer_text or "*(none)*")
        lines.append("")

        lines.append("### Designated SQL")
        if obs.designated_sql:
            for sql in obs.designated_sql:
                lines.append(f"```sql\n{sql}\n```")
        else:
            lines.append("*(none)*")
        lines.append("")

        lines.append("### Executed Results (First 15 Rows)")
        if rec.executed_results:
            for res_idx, res in enumerate(rec.executed_results):
                lines.append(f"**Query {res_idx + 1} ({res.row_count} rows total):**")
                if res.error:
                    lines.append(f"Error: {res.error}")
                elif res.rows:
                    sample = res.rows[:15]
                    lines.append("```json")
                    lines.append(json.dumps(sample, indent=2, ensure_ascii=False))
                    lines.append("```")
                else:
                    lines.append("*(empty result)*")
        else:
            lines.append("*(no executed results)*")
        lines.append("")

        lines.append("### Human Review Checkboxes")
        lines.append(
            "- [ ] **Coherence**: Answer prose, query result, and visual display agree."
        )
        if sid == "ambiguous-august":
            lines.append(
                "- [ ] **Sensible interpretation**: "
                "Model chose a defensible, helpful view of performance."
            )
        lines.append(
            "- **Reviewer Notes**: "
            "____________________________________________________________________"
        )
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)
