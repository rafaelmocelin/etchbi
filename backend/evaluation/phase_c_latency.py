"""Repeated, sequential C-9 comparisons against an already owned acceptance API.

The caller boots an isolated runtime, loads credentials privately and calls
``measure_latency``. No runtime is created here. Resume preserves failures and
refuses a changed run manifest; it never retries a failed paid call implicitly.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import statistics
import subprocess
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ArmTelemetry,
    scenario_source,
)
from backend.shared.config import get_settings
from backend.shared.database_isolation import validate_disposable_database_url

if TYPE_CHECKING:
    from backend.storage.datasets import StoredDataset

Arm = Literal["control", "etchbi"]
Run = tuple[ArmScenario, int, Arm]
Runner = Callable[[ArmScenario, int, Arm], Awaitable[ArmObservation]]
OUTCOME_LIMIT = "Small synthetic sample; order, cache and provider variance apply."


class LatencyRecord(BaseModel):
    """Only measurement fields; no model output, SQL, rows, titles or raw errors."""

    model_config = ConfigDict(extra="forbid")
    arm: Arm
    scenario_id: str
    rep: int = Field(ge=1)
    completed: bool
    error: Literal["arm_error", "call_exception"] | None = None
    query_count: int = Field(default=0, ge=0)
    view_count: int = Field(default=0, ge=0)
    telemetry: ArmTelemetry = Field(default_factory=ArmTelemetry)


def latency_record(observation: ArmObservation) -> LatencyRecord:
    if observation.arm not in {"control", "etchbi"}:
        raise ValueError("Unexpected measurement arm.")
    return LatencyRecord(
        arm="control" if observation.arm == "control" else "etchbi",
        scenario_id=observation.scenario_id,
        rep=observation.rep,
        completed=observation.completed,
        error="arm_error" if observation.error is not None else None,
        query_count=len(observation.designated_sql),
        view_count=len(observation.view_titles),
        telemetry=observation.telemetry.model_copy(deep=True),
    )


def runtime_source_hash(root: Path) -> str:
    """Include tracked and untracked runtime source, including dirty changes."""
    paths = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-c",
                "-o",
                "--exclude-standard",
                "-z",
                "--",
                "backend",
                "shared",
            ],
            cwd=root,
        )
        .decode()
        .split("\0")
    )
    digest = hashlib.sha256()
    for name in sorted(set(paths)):
        path = Path(name)
        if (
            not name
            or "tests" in path.parts
            or path.suffix not in {".py", ".md", ".json", ".toml", ".lock"}
        ):
            continue
        digest.update(name.encode() + b"\0")
        digest.update((root / path).read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _append_json(path: Path, value: dict[str, Any]) -> None:
    with path.open("a") as output:
        output.write(json.dumps(value) + "\n")
        output.flush()
        os.fsync(output.fileno())


def scenarios_for(source: StoredDataset) -> list[ArmScenario]:
    dataset, table = scenario_source(source)
    prompts = [
        (
            "revenue",
            "question",
            "August revenue versus July",
            "What was total revenue in USD for August 2026 compared with July 2026? "
            "Use CPA + RS + SLS + adjustments and include all rows.",
        ),
        (
            "conversion",
            "question",
            "Signup conversion by squad",
            "For August 2026, what share of signups became first-time deposits "
            "by squad? "
            "Use SUM(ftd) / SUM(signups), include all rows, and rank highest first.",
        ),
        (
            "operators",
            "question",
            "Top operators by first-time deposits",
            "Which five operators generated the most first-time deposits "
            "in August 2026? "
            "Use ftd, include all rows, and rank highest first.",
        ),
        (
            "report",
            "report",
            "Four-view performance Report",
            "Build a performance report for August 2026 compared with July 2026 "
            "with exactly four views: (1) total revenue in USD "
            "(CPA + RS + SLS + adjustments) and change from July as a KPI, "
            "(2) total first-time deposits (ftd) and change "
            "from July as a KPI, (3) daily revenue in August as a line chart, "
            "(4) August first-time deposits by operator as a bar chart. "
            "Include all rows and do not add extra views or filters.",
        ),
    ]
    return [
        ArmScenario(
            scenario_id=f"c9-extended-{name}",
            version="1",
            title=title,
            kind="report" if kind == "report" else "question",
            prompt=prompt,
            dataset=dataset,
            table=table,
        )
        for name, kind, title, prompt in prompts
    ]


def schedule(
    scenarios: Sequence[ArmScenario], reps: int, report_reps: int
) -> list[Run]:
    if reps < 1 or report_reps < 1:
        raise ValueError("Repetitions must be positive.")
    result: list[Run] = []
    for index, scenario in enumerate(scenarios):
        count = report_reps if scenario.kind == "report" else reps
        for rep in range(1, count + 1):
            arms: tuple[Arm, Arm] = (
                ("control", "etchbi") if (index + rep) % 2 else ("etchbi", "control")
            )
            result.extend((scenario, rep, arm) for arm in arms)
    return result


def _key(observation: ArmObservation | LatencyRecord) -> tuple[str, int, str]:
    return observation.scenario_id, observation.rep, observation.arm


def _complete(observation: LatencyRecord) -> bool:
    return (
        observation.completed
        and observation.error is None
        and observation.telemetry.latency_ms > 0
    )


def summarize(
    observations: Sequence[LatencyRecord], runs: Sequence[Run]
) -> dict[str, Any]:
    by_key = {_key(obs): obs for obs in observations}
    per_case: dict[str, Any] = {}
    all_control: list[float] = []
    all_etchbi: list[float] = []
    for scenario_id in dict.fromkeys(
        s.scenario_id for s, _, _ in runs if s.kind == "question"
    ):
        reps = {rep for s, rep, _ in runs if s.scenario_id == scenario_id}
        control: list[float] = []
        etchbi: list[float] = []
        for rep in sorted(reps):
            left = by_key.get((scenario_id, rep, "control"))
            right = by_key.get((scenario_id, rep, "etchbi"))
            if left and right and _complete(left) and _complete(right):
                control.append(left.telemetry.latency_ms / 1000)
                etchbi.append(right.telemetry.latency_ms / 1000)
        per_case[scenario_id] = _paired_metrics(control, etchbi, len(reps))
        all_control.extend(control)
        all_etchbi.extend(etchbi)
    reports: dict[str, Any] = {}
    for arm in ("control", "etchbi"):
        expected = [
            (s.scenario_id, rep, arm)
            for s, rep, a in runs
            if s.kind == "report" and a == arm
        ]
        recorded = [by_key[k] for k in expected if k in by_key]
        valid = [
            o for o in recorded if _complete(o) and o.view_count == o.query_count == 4
        ]
        seconds = [o.telemetry.latency_ms / 1000 for o in valid]
        reports[arm] = {
            "expected": len(expected),
            "recorded": len(recorded),
            "completed_four_view_reports": len(valid),
            "median_seconds": statistics.median(seconds) if seconds else None,
            "max_seconds": max(seconds) if seconds else None,
            "all_within_90s": (
                all(t <= 90 for t in seconds)
                if expected and len(valid) == len(expected)
                else None
            ),
        }
    expected_pairs = sum(s.kind == "question" and a == "control" for s, _, a in runs)
    return {
        "expected_observations": len(runs),
        "recorded": len(observations),
        "complete": sum(_complete(o) for o in observations),
        "incomplete": sum(not _complete(o) for o in observations),
        "missing": len(runs) - len(observations),
        "questions": _paired_metrics(all_control, all_etchbi, expected_pairs),
        "question_cases": per_case,
        "reports": reports,
        "reported_cost_usd": sum(o.telemetry.reported_cost_usd for o in observations),
        "unknown_cost_calls": sum(o.telemetry.unknown_cost_calls for o in observations),
        "model_calls": sum(o.telemetry.model_calls for o in observations),
        "limitations": OUTCOME_LIMIT
        + " Costs are reported values, not reconciled billing.",
    }


def _paired_metrics(
    control: list[float], etchbi: list[float], expected: int
) -> dict[str, Any]:
    left = statistics.median(control) if control else None
    right = statistics.median(etchbi) if etchbi else None
    ratio = right / left if left and right is not None else None
    return {
        "expected_pairs": expected,
        "completed_pairs": len(control),
        "control_median_seconds": left,
        "etchbi_median_seconds": right,
        "ratio_of_medians": ratio,
        "within_1_5x": (
            ratio <= 1.5 if ratio is not None and len(control) == expected else None
        ),
    }


async def run_schedule(
    runs: Sequence[Run], *, out_dir: Path, manifest: dict[str, Any], runner: Runner
) -> dict[str, Any]:
    """Exclusively own the run directory until every scheduled call has settled."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / ".run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another run owns this output directory.") from exc
        try:
            return await _run_schedule_locked(
                runs, out_dir=out_dir, manifest=manifest, runner=runner
            )
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


async def _run_schedule_locked(
    runs: Sequence[Run], *, out_dir: Path, manifest: dict[str, Any], runner: Runner
) -> dict[str, Any]:
    """Durable sequential execution; useful to test without calling any model."""
    manifest_path = out_dir / "manifest.json"
    records_path = out_dir / "observations.jsonl"
    attempts_path = out_dir / "attempts.jsonl"
    if manifest_path.exists():
        if json.loads(manifest_path.read_text()) != manifest:
            raise ValueError("Run manifest changed; use a new output directory.")
    elif records_path.exists():
        raise ValueError("Observations without a manifest cannot be resumed.")
    else:
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    observations = (
        [
            LatencyRecord.model_validate_json(line)
            for line in records_path.read_text().splitlines()
            if line.strip()
        ]
        if records_path.exists()
        else []
    )
    expected = {(s.scenario_id, rep, arm) for s, rep, arm in runs}
    recorded = {_key(o) for o in observations}
    if len(recorded) != len(observations) or not recorded <= expected:
        raise ValueError("Duplicate or unexpected observations cannot be resumed.")
    attempts = (
        [
            json.loads(line)
            for line in attempts_path.read_text().splitlines()
            if line.strip()
        ]
        if attempts_path.exists()
        else []
    )
    attempted = {(a["scenario_id"], a["rep"], a["arm"]) for a in attempts}
    if len(attempted) != len(attempts) or not attempted <= expected:
        raise ValueError("Duplicate or unexpected paid attempts cannot be resumed.")
    unresolved = (attempted - recorded) | {
        _key(o) for o in observations if o.error is not None
    }
    if unresolved:
        raise ValueError(
            "Unresolved paid attempt: inspect and stop prior runtime work before "
            "explicit recovery in a new output directory. No call was retried."
        )
    if recorded - attempted:
        raise ValueError("Records without a paid-attempt ledger cannot be resumed.")
    for scenario, rep, arm in runs:
        identity = (scenario.scenario_id, rep, arm)
        if identity in recorded:
            continue
        # This must reach disk before the paid call, including cancellation or
        # process loss that skips our ordinary exception handler.
        _append_json(
            attempts_path,
            {
                "scenario_id": scenario.scenario_id,
                "rep": rep,
                "arm": arm,
            },
        )
        print(f"Measuring {scenario.scenario_id} / {rep} / {arm}", flush=True)
        interrupted = False
        try:
            observation = await asyncio.wait_for(
                runner(scenario, rep, arm), timeout=420
            )
            if _key(observation) != identity:
                raise ValueError("Runner returned a different observation identity.")
            record = latency_record(observation)
        except Exception:
            interrupted = True
            # Never put arbitrary exception strings (URLs, credentials) in evidence.
            record = LatencyRecord(
                arm=arm,
                scenario_id=scenario.scenario_id,
                rep=rep,
                completed=False,
                error="call_exception",
            )
        _append_json(records_path, record.model_dump(mode="json"))
        observations.append(record)
        recorded.add(identity)
        summary = summarize(observations, runs)
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(
            f"Recorded {arm}: complete={record.completed}, "
            f"latency_ms={record.telemetry.latency_ms}",
            flush=True,
        )
        if interrupted or record.error is not None:
            # Either arm may have swallowed a transport exception. Preserve
            # every returned error and require explicit recovery; do not guess
            # whether the provider or HTTP controller still owns live work.
            break
    summary = summarize(observations, runs)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


async def measure_latency(
    *,
    base_url: str,
    email: str,
    password: str,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    connection_id: uuid.UUID,
    out_dir: Path,
    reps: int = 3,
    report_reps: int = 2,
) -> dict[str, Any]:
    """Measure the real model on a caller-owned API matching settings' DB."""
    from backend.agents.model_config import config_fingerprint
    from backend.context.answer_context import load_answer_skill
    from backend.context.sql_instructions import answer_instructions
    from backend.evaluation.arms.control_arm import (
        build_control_dependencies,
        load_instructions,
        run_control_case,
    )
    from backend.evaluation.arms.etchbi_arm import (
        EtchBIApiDriver,
        EtchBIMetadataReader,
        run_etchbi_case,
    )
    from backend.storage.datasets import get as get_dataset

    settings = get_settings()
    validate_disposable_database_url(settings.database_url, purpose="acceptance")
    parsed_url = urlsplit(base_url)
    if (
        parsed_url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed_url.scheme not in {"http", "https"}
        or parsed_url.username
        or parsed_url.password
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.path not in {"", "/"}
    ):
        raise ValueError("Use an owned local acceptance API without URL credentials.")
    if settings.etchbi_model_fake:
        raise ValueError("Latency measurement requires a real model.")
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None or dataset.connection_id != connection_id:
        raise ValueError(
            "Dataset and Connection must belong to the acceptance workspace."
        )
    scenarios = scenarios_for(dataset)
    runs = schedule(scenarios, reps, report_reps)
    driver = EtchBIApiDriver(base_url, email, password)
    async with driver._get_client() as client:
        await driver.login(client)
        response = await client.get(f"{base_url.rstrip('/')}/api/auth/session")
        response.raise_for_status()
        if response.json().get("workspace_id") != str(workspace_id):
            raise ValueError("API session does not match the acceptance workspace.")
    knowledge, pool, chat, config = await build_control_dependencies(
        dataset_id, workspace_id
    )
    reader = EtchBIMetadataReader()
    root = Path(__file__).resolve().parents[2]
    instructions = answer_instructions(load_answer_skill(), knowledge.dialect)
    manifest = {
        "version": 1,
        "base_url": base_url,
        "model": config.model_id,
        "effort": config.reasoning_effort,
        "model_config": config_fingerprint(config),
        "source_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip(),
        "runtime_source_sha256": runtime_source_hash(root),
        "semantic_layer_sha256": hashlib.sha256(
            json.dumps(dataset.semantic_layer, sort_keys=True).encode()
        ).hexdigest(),
        "product_instructions_sha256": hashlib.sha256(
            instructions.encode()
        ).hexdigest(),
        "control_instructions": "control-v1",
        "control_instructions_sha256": hashlib.sha256(
            load_instructions("control-v1", dialect=knowledge.dialect).encode()
        ).hexdigest(),
        "scenarios": [s.model_dump(mode="json") for s in scenarios],
        "reps": reps,
        "report_reps": report_reps,
        "order": [[s.scenario_id, rep, arm] for s, rep, arm in runs],
        "limitations": OUTCOME_LIMIT,
    }

    async def runner(scenario: ArmScenario, rep: int, arm: Arm) -> ArmObservation:
        if arm == "control":
            return await run_control_case(
                scenario,
                chat=chat,
                pool=pool,
                knowledge=knowledge,
                rep=rep,
                instructions_version="control-v1",
                reasoning_effort=config.reasoning_effort,
            )
        return await run_etchbi_case(scenario, driver=driver, reader=reader, rep=rep)

    try:
        return await run_schedule(
            runs, out_dir=out_dir, manifest=manifest, runner=runner
        )
    finally:
        await pool.close()
