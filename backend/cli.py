from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import click
import uvicorn

from backend.agents.runtime import AgentRole
from backend.jobs.worker import run_worker
from backend.models.skill_loader import ANSWER_INSTRUCTIONS_VERSIONS
from backend.shared.config import get_settings
from backend.shared.logging import configure_logging
from backend.shared.runtime_preflight import runtime_identity

if TYPE_CHECKING:
    from backend.agents.model_config import ModelConfig
    from backend.evaluation.model_check.run import CaseResult


@click.group()
def cli() -> None:
    """EtchBI development commands."""


@cli.command("api")
@click.option("--host", default="0.0.0.0", show_default=True)
@click.option("--port", default=8000, type=int, show_default=True)
@click.option("--reload/--no-reload", default=False, show_default=True)
def api(host: str, port: int, reload: bool) -> None:
    os.environ["ETCHBI_RUNTIME_API_PORT"] = str(port)
    settings = get_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "backend.api.app:create_app",
        factory=True,
        # The default server log includes credentials in paths and queries.
        # create_app records only the matched template and request outcome.
        access_log=False,
        host=host,
        port=port,
        reload=reload,
    )


@cli.command("issue-password-reset")
def issue_password_reset() -> None:
    """Issue a single-use code after independently verifying the account owner."""
    from backend.storage.password_recovery import RESET_MINUTES, issue_reset_code

    if not click.get_text_stream("stdout").isatty():
        raise click.ClickException("Use a private terminal without output redirection.")
    email = click.prompt("Account email").strip()
    click.confirm(
        "Have you verified this person's identity through a trusted channel?",
        abort=True,
    )
    code = asyncio.run(issue_reset_code(email))
    if not code:
        raise click.ClickException("No unique, claimed account matches that email.")
    click.echo(
        f"Share this code privately. It expires in {RESET_MINUTES} minutes."
    )
    click.echo(code)


@cli.command("worker")
@click.option("--once", is_flag=True, default=False)
def worker(once: bool) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    with runtime_identity("worker", settings):
        asyncio.run(run_worker(once=once))


@cli.command("runtime-preflight")
@click.option(
    "--acceptance", is_flag=True, help="Require an isolated acceptance database."
)
def runtime_preflight_command(acceptance: bool) -> None:
    """Inspect local API/frontend/worker startup identity without exposing secrets."""
    import subprocess

    from backend.shared.runtime_preflight import preflight

    settings = get_settings()
    if acceptance:
        from backend.shared.database_isolation import validate_disposable_database_url

        try:
            validate_disposable_database_url(
                settings.database_url, purpose="acceptance"
            )
        except ValueError:
            raise click.ClickException(
                "Use a local etchbi_acceptance database"
            ) from None
    try:
        report = preflight(settings)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise click.ClickException(
            "DID_NOT_RUN: local runtime inventory unavailable"
        ) from None
    click.echo(json.dumps(report, indent=2))
    if report["status"] != "PASSED":
        raise click.ClickException("Runtime identity is not verified; see findings")


@cli.command("route-capabilities")
def route_capabilities() -> None:
    """Regenerate `shared/route-capabilities.json` from the live app.

    UX-006 Slice D. The artifact is a generated inventory of the capability
    every API endpoint declares; the frontend's development-time guard reads it
    to flag a request issued for a capability the session lacks.
    `backend/api/tests/test_route_capability_contract.py` fails whenever the
    artifact and the app disagree, so run this after adding or re-gating a
    route.
    """
    from backend.api.route_capabilities import collect_route_capabilities

    target = Path(__file__).resolve().parents[1] / "shared" / "route-capabilities.json"
    payload = {
        "_comment": (
            "GENERATED — do not edit by hand. Run "
            "`python -m backend.cli route-capabilities`. UX-006 Slice D: the "
            "Workspace capability each API endpoint declares via "
            "require_capability(...), read by frontend/src/lib/capabilityGuard.ts. "
            "Per-Dataset and per-Dashboard grants are entity decisions and are "
            "deliberately not listed here."
        ),
        "routes": collect_route_capabilities(),
    }
    target.write_text(json.dumps(payload, indent=2) + "\n")
    click.echo(f"Wrote {len(payload['routes'])} routes to {target}")


@cli.group("ux-fixture")
def ux_fixture() -> None:
    """Create and clear synthetic acceptance-test data in safe environments."""


@ux_fixture.command("create")
def create_ux_fixture_command() -> None:
    """Print a disposable cross-role fixture as JSON."""
    from backend.ux_fixtures import create_ux_fixture

    click.echo(json.dumps(asyncio.run(create_ux_fixture())))


@ux_fixture.command("clear")
@click.argument("fixture_id")
def clear_ux_fixture_command(fixture_id: str) -> None:
    """Remove the fixture identified by the JSON output from create."""
    from backend.ux_fixtures import clear_ux_fixture

    deleted_users = asyncio.run(clear_ux_fixture(fixture_id))
    click.echo(json.dumps({"fixture_id": fixture_id, "deleted_users": deleted_users}))


@cli.command("opper-smoke")
def opper_smoke() -> None:
    """POST one Opper quality-model ping (OpenAI-compat gateway).

    Fake model must be off. Uses ETCHBI_OPPER_MODEL_ID (default GPT-6.1 Sol).
    """
    from backend.agents.chat_clients import build_chat_client
    from backend.agents.fake_runtime import fake_model_enabled

    if fake_model_enabled():
        raise click.ClickException("ETCHBI_MODEL_FAKE is on; refuse to call Opper")
    try:
        client = build_chat_client(AgentRole.INSIGHT)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    async def _ping() -> None:
        completion = await client.complete(
            system=[{"text": "You are a smoke-test probe."}],
            messages=[
                {
                    "role": "user",
                    "content": [{"text": "Reply with the single word pong."}],
                }
            ],
            tool_config=None,
            reasoning_effort=get_settings().etchbi_opper_reasoning_effort,
            session_id="etchbi-opper-smoke",
        )
        click.echo(f"model={client.model_id}")
        click.echo(f"text={completion.text!r}")
        click.echo(f"tokens={completion.tokens}")

    try:
        asyncio.run(_ping())
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc


@cli.group("bedrock")
def bedrock_group() -> None:
    """Amazon Bedrock helpers (read-only)."""


@bedrock_group.command("models")
def bedrock_models() -> None:
    """List Anthropic models and inference profiles visible to these credentials."""
    import boto3  # type: ignore[import-untyped]
    from botocore.exceptions import (  # type: ignore[import-untyped]
        ClientError,
        ConnectTimeoutError,
        EndpointConnectionError,
        NoCredentialsError,
        PartialCredentialsError,
        ReadTimeoutError,
    )

    from backend.agents.bedrock_client import client_kwargs

    settings = get_settings()
    kwargs = client_kwargs(settings, read_timeout=30)
    try:
        client = boto3.client("bedrock", **kwargs)
        models = client.list_foundation_models(byProvider="Anthropic").get(
            "modelSummaries", []
        )
        profiles: list[dict[str, object]] = []
        token: str | None = None
        while True:
            request: dict[str, object] = {}
            if token:
                request["nextToken"] = token
            page = client.list_inference_profiles(**request)
            profiles.extend(page.get("inferenceProfileSummaries", []))
            token = page.get("nextToken")
            if not token:
                break
    except ClientError as exc:
        error = exc.response.get("Error", {})
        raise click.ClickException(
            f"{error.get('Code', 'ClientError')}: {error.get('Message', exc)}"
        ) from exc
    except (NoCredentialsError, PartialCredentialsError) as exc:
        raise click.ClickException(f"NoCredentials: {exc}") from exc
    except (
        ConnectTimeoutError,
        ReadTimeoutError,
        EndpointConnectionError,
        ConnectionError,
    ) as exc:
        raise click.ClickException(f"ConnectionError: {exc}") from exc

    click.echo("Anthropic foundation models:")
    for model in models:
        lifecycle = model.get("modelLifecycle", {}) or {}
        click.echo(
            f"  {model.get('modelId')}\t{model.get('modelName')}\t"
            f"{lifecycle.get('status', '')}"
        )
    click.echo("Inference profiles:")
    for profile in profiles:
        click.echo(
            f"  {profile.get('inferenceProfileId')}\t"
            f"{profile.get('inferenceProfileName')}\t{profile.get('status', '')}"
        )


@cli.command("metadata-export")
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Archive path. Defaults to var/backups/etchbi-metadata-<timestamp>.json.gz",
)
def metadata_export(output: Path | None) -> None:
    """Export metadata Postgres to a gitignored archive (developer-only)."""
    from backend.storage.metadata_backup import export_metadata

    path = asyncio.run(export_metadata(output))
    click.echo(f"Wrote metadata archive {path}")


@cli.command("metadata-restore-verify")
@click.option(
    "--archive",
    "archive_path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    required=True,
)
@click.option("--database", default=None, help="Must match etchbi_restore_<id>")
@click.option("--keep", is_flag=True, default=False, help="Keep the restore database")
def metadata_restore_verify(
    archive_path: Path, database: str | None, keep: bool
) -> None:
    """Restore a metadata archive into an isolated database and verify primary keys."""
    from backend.storage.metadata_backup import MetadataBackupError, restore_and_verify

    try:
        proof = asyncio.run(
            restore_and_verify(archive_path, database=database, keep_database=keep)
        )
    except MetadataBackupError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(proof, indent=2, default=str))


@cli.command("opper-zdr-preflight")
@click.option(
    "--attestation",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
)
def opper_zdr_preflight(attestation: Path | None) -> None:
    """Classify Opper ZDR attestation as PASSED, FAILED, or DID NOT RUN."""
    from backend.shared.opper_zdr import (
        announce,
        classify_attestation,
        load_attestation,
    )

    loaded = load_attestation(attestation)
    result = classify_attestation(
        loaded,
        expected_project_id=get_settings().opper_project_id,
        path=attestation,
    )
    click.echo(announce(result))
    if result.verdict.value != "PASSED":
        raise click.ClickException(result.detail)


@cli.command("canvas-manual")
@click.option("--reset", is_flag=True, default=False)
@click.option("--prepare", is_flag=True, default=False)
def canvas_manual(reset: bool, prepare: bool) -> None:
    """Seed or reset the local conversational-canvas manual kit."""
    import subprocess

    from backend.shared.database_isolation import validate_disposable_database_url
    from backend.ux_fixtures import clear_ux_fixture, create_ux_fixture

    try:
        validate_disposable_database_url(
            get_settings().database_url, purpose="acceptance"
        )
    except ValueError:
        raise click.ClickException(
            "Manual kit requires an isolated acceptance database"
        ) from None
    if prepare and reset:
        raise click.ClickException("Choose either --prepare or --reset")
    os.environ["ETCHBI_UX_FIXTURE_MUTATIONS"] = "1"
    get_settings.cache_clear()
    if prepare:
        subprocess.run(
            [
                "uv",
                "run",
                "--project",
                "backend",
                "alembic",
                "-c",
                "backend/alembic.ini",
                "upgrade",
                "head",
            ],
            check=True,
        )
        subprocess.run(
            [
                "uv",
                "run",
                "--project",
                "backend",
                "python",
                "infra/scripts/seed_sample_db.py",
            ],
            check=True,
        )
    if reset:
        fixture_id = os.environ.get("ETCHBI_CANVAS_MANUAL_FIXTURE_ID")
        if not fixture_id:
            raise click.ClickException(
                "set ETCHBI_CANVAS_MANUAL_FIXTURE_ID to the fixture_id from create"
            )
        deleted = asyncio.run(clear_ux_fixture(fixture_id))
        click.echo(json.dumps({"reset": True, "deleted_users": deleted}))
        return
    click.echo(json.dumps(asyncio.run(create_ux_fixture()), indent=2, default=str))


@cli.group("control-arm")
def control_arm() -> None:
    """Control arm and baseline evaluation harness (MF-2)."""


@control_arm.command("verify-references")
@click.option(
    "--write",
    is_flag=True,
    default=False,
    help="Rewrite reference rows in scenario JSONs.",
)
@click.option(
    "--scenarios-dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    default=Path("backend/evaluation/scenarios/daily_kpis"),
    show_default=True,
)
def control_arm_verify_references(write: bool, scenarios_dir: Path) -> None:
    """Verify that reference SQL produces the exact frozen reference rows."""
    from backend.evaluation.arms.references import (
        load_scenarios_from_dir,
        verify_references,
    )
    from backend.query.pool import CustomerPool

    scenarios, paths = load_scenarios_from_dir(scenarios_dir)
    click.echo(f"Loaded {len(scenarios)} scenarios from {scenarios_dir}")

    pool = CustomerPool()
    mismatches = asyncio.run(
        verify_references(scenarios, pool, write=write, scenario_paths=paths)
    )

    if write:
        click.echo("Reference rows frozen and written to scenario files.")
        return

    if mismatches:
        for m in mismatches:
            click.echo(f"MISMATCH: {m}", err=True)
        raise click.ClickException(f"{len(mismatches)} reference mismatches found.")

    click.echo("All reference results verified successfully.")


def _require_etchbi_api(base_url: str) -> None:
    """Fail loudly unless the EtchBI API answers and one build-worker runs."""
    import subprocess

    import httpx

    # Check health/degraded
    try:
        with httpx.Client(timeout=5.0) as client:
            res = client.get(f"{base_url.rstrip('/')}/health/degraded")
            if res.status_code != 200:
                code = res.status_code
                raise click.ClickException(
                    f"EtchBI API at {base_url} returned HTTP {code} on "
                    "/health/degraded. Ensure backend is running."
                )
    except httpx.HTTPError as exc:
        raise click.ClickException(
            f"EtchBI API is not reachable at {base_url}/health/degraded ({exc}). "
            "Start the backend before running the EtchBI arm."
        ) from None

    # Check build worker count
    try:
        raw_pids = (
            subprocess.check_output(["pgrep", "-f", "backend.cli build-worker"])
            .decode()
            .strip()
            .split("\n")
        )
        pids = [int(p.strip()) for p in raw_pids if p.strip()]
        ppids: dict[int, int] = {}
        for p in pids:
            try:
                ppids[p] = int(
                    subprocess.check_output(["ps", "-o", "ppid=", "-p", str(p)])
                    .decode()
                    .strip()
                )
            except Exception:
                pass
        worker_pids = [
            p for p in pids if not any(ppids.get(other) == p for other in pids)
        ]
        if len(worker_pids) > 1:
            raise click.ClickException(
                f"Multiple build-worker processes detected (PIDs: {worker_pids}). "
                "Only one build-worker must run during evaluation to prevent "
                "run corruption."
            )
    except subprocess.CalledProcessError:
        pass


@control_arm.command("run")
@click.option(
    "--arms",
    default="control,etchbi",
    show_default=True,
    help="Comma-separated arms: control,control-bare,etchbi",
)
@click.option(
    "--reps",
    default=3,
    type=int,
    show_default=True,
    help="Number of repetitions per arm",
)
@click.option(
    "--cases",
    default=None,
    help="Comma-separated scenario IDs to run (default: all)",
)
@click.option(
    "--baseline",
    "baseline_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    default=None,
    help="Directory containing baseline records.jsonl to merge into comparison",
)
@click.option(
    "--out",
    "output_dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=None,
    help="Output directory (defaults to quality-reports/control-arm/<YYYY-MM-DD>)",
)
@click.option(
    "--base-url",
    default="http://127.0.0.1:8002",
    show_default=True,
    help="Base URL for EtchBI API",
)
@click.option(
    "--scenarios-dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    default=Path("backend/evaluation/scenarios/daily_kpis"),
    show_default=True,
)
@click.option(
    "--instructions",
    "instructions",
    type=click.Choice(
        [
            "control-v1",
            "bare-v1",
            "present-v1",
            "present-answer-v2",
            "present-answer-v3",
            "present-answer-v3-blocks",
            "present-answer-v4-blocks",
            *ANSWER_INSTRUCTIONS_VERSIONS,
        ]
    ),
    default="control-v1",
    show_default=True,
    help=(
        "Instructions for the direct-model arm: the 1 KB control prompt, or "
        "a registered answer version from backend/skills/answer/."
    ),
)
def control_arm_run(
    arms: str,
    reps: int,
    cases: str | None,
    baseline_dir: Path | None,
    output_dir: Path | None,
    base_url: str,
    scenarios_dir: Path,
    instructions: str,
) -> None:
    """Run sequential comparison between control arm and EtchBI product."""

    import uuid
    from typing import Any

    from backend.agents.model_config import install_model_config, resolve_model_config
    from backend.evaluation.arms.control_arm import (
        InstructionsError,
        build_control_dependencies,
        load_instructions,
        run_control_case,
    )
    from backend.evaluation.arms.etchbi_arm import (
        EtchBIApiDriver,
        EtchBIMetadataReader,
        run_etchbi_case,
    )
    from backend.evaluation.arms.observation import arm_label
    from backend.evaluation.arms.references import load_scenarios_from_dir
    from backend.evaluation.arms.runner import run_comparison
    from backend.evaluation.arms.schema import ArmObservation, ArmScenario
    from backend.query.pool import CustomerPool

    arm_list = [a.strip() for a in arms.split(",") if a.strip()]
    valid_arms = ("control", "control-bare", "etchbi")
    unknown_arms = [a for a in arm_list if a not in valid_arms]
    if unknown_arms:
        raise click.ClickException(
            f"Unknown arm(s) {', '.join(unknown_arms)}; "
            f"valid arms are {', '.join(valid_arms)}."
        )

    try:
        load_instructions(instructions)
    except InstructionsError as exc:
        raise click.ClickException(str(exc)) from None

    if "etchbi" in arm_list:
        _require_etchbi_api(base_url)

    date_str = datetime.now(UTC).strftime("%Y-%m-%d")
    out_dir = output_dir or Path(f"quality-reports/control-arm/{date_str}")

    scenarios, _ = load_scenarios_from_dir(scenarios_dir)
    if cases:
        case_set = {c.strip() for c in cases.split(",") if c.strip()}
        scenarios = [s for s in scenarios if s.scenario_id in case_set]

    # The header reports the model the control arm runs on: the resolved config
    # for the scenarios' workspace (the first one, when they span several).
    workspace_ids = list(
        dict.fromkeys(uuid.UUID(s.dataset.workspace_id) for s in scenarios)
    )
    config = (
        asyncio.run(resolve_model_config(workspace_ids[0]))
        if workspace_ids
        else install_model_config()
    )

    click.echo("=== Control Arm & Baseline Comparison Runner ===")
    click.echo(f"Model ID: {config.model_id}")
    click.echo(
        f"Provider: {config.kind} ({config.preset or 'custom'}, {config.source} config)"
    )
    click.echo(f"Reasoning Effort: {config.reasoning_effort or 'none'}")
    if len(workspace_ids) > 1:
        click.echo(
            f"Scenarios span {len(workspace_ids)} workspaces; "
            "the model above is the first workspace's."
        )
    click.echo(f"Control Instructions: {instructions}")
    click.echo(f"Base URL: {base_url}")
    click.echo(f"Arms: {arm_list}")
    click.echo(f"Reps: {reps}")
    click.echo(f"Output Directory: {out_dir}")
    click.echo("===============================================")

    click.echo(f"Running {len(scenarios)} scenarios.")

    pool = CustomerPool()

    from dotenv import load_dotenv

    load_dotenv()
    email = os.environ.get("ETCHBI_E2E_EMAIL", "e2e@etchbi.local")
    password = os.environ.get("ETCHBI_E2E_PASSWORD", "")
    if "etchbi" in arm_list and not password:
        raise click.ClickException(
            "ETCHBI_E2E_PASSWORD must be set for the EtchBI arm."
        )
    driver = EtchBIApiDriver(base_url, email, password)
    reader = EtchBIMetadataReader()

    # Per dataset: its knowledge, and the chat and effort its workspace resolved to.
    knowledge_cache: dict[str, Any] = {}

    async def _control_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        ds_id_str = scenario.dataset.dataset_id
        if ds_id_str not in knowledge_cache:
            knowledge, _, chat, resolved = await build_control_dependencies(
                uuid.UUID(ds_id_str),
                uuid.UUID(scenario.dataset.workspace_id),
            )
            knowledge_cache[ds_id_str] = (knowledge, chat, resolved)
        knowledge, chat, resolved = knowledge_cache[ds_id_str]
        return await run_control_case(
            scenario,
            chat=chat,
            pool=pool,
            knowledge=knowledge,
            rep=rep,
            instructions_version=instructions,
            reasoning_effort=resolved.reasoning_effort or "none",
        )

    async def _bare_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        ds_id_str = scenario.dataset.dataset_id
        if ds_id_str not in knowledge_cache:
            knowledge, _, chat, resolved = await build_control_dependencies(
                uuid.UUID(ds_id_str),
                uuid.UUID(scenario.dataset.workspace_id),
            )
            knowledge_cache[ds_id_str] = (knowledge, chat, resolved)
        knowledge, chat, resolved = knowledge_cache[ds_id_str]
        return await run_control_case(
            scenario,
            chat=chat,
            pool=pool,
            knowledge=knowledge,
            rep=rep,
            instructions_version="bare-v1",
            reasoning_effort=resolved.reasoning_effort or "none",
        )

    async def _etchbi_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        return await run_etchbi_case(
            scenario,
            driver=driver,
            reader=reader,
            rep=rep,
        )

    async def _execute() -> None:
        await run_comparison(
            scenarios,
            arms=arm_list,  # type: ignore[arg-type]
            reps=reps,
            out_dir=out_dir,
            control_runner=_control_runner,
            etchbi_runner=_etchbi_runner,
            arm_runners={"control-bare": _bare_runner},
            baseline_dir=baseline_dir,
            executor_pool=pool,
            model_id=config.model_id,
            effort=config.reasoning_effort or "none",
            control_prompt_version=instructions,
            arm_labels={
                "control": arm_label("control", instructions),
                "control-bare": "control[bare-v1]",
            },
        )
        click.echo("Comparison complete.")
        click.echo(f"Report JSON: {out_dir / 'comparison.json'}")
        click.echo(f"Report Markdown: {out_dir / 'comparison.md'}")
        click.echo(f"Review Sheet: {out_dir / 'review-sheet.md'}")

    asyncio.run(_execute())


@control_arm.command("rescore")
@click.option(
    "--in",
    "input_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
)
@click.option(
    "--scenarios-dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    default=Path("backend/evaluation/scenarios/daily_kpis"),
)
@click.option(
    "--out",
    "output_dir",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
)
def control_arm_rescore(input_dir: Path, scenarios_dir: Path, output_dir: Path) -> None:
    """Re-score stored observations and results without changing the original run."""
    from typing import Any

    from backend.evaluation.arms.checks import score_case
    from backend.evaluation.arms.references import load_scenarios_from_dir
    from backend.evaluation.arms.report import (
        rebuild_report,
        record_label,
        write_reports,
    )
    from backend.evaluation.arms.schema import ArmRunRecord

    if input_dir.resolve() == output_dir.resolve():
        raise click.ClickException("The output directory must differ from the input.")
    source = input_dir / "records.jsonl"
    if not source.exists():
        raise click.ClickException(f"{source} not found.")
    scenarios, _ = load_scenarios_from_dir(scenarios_dir)
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    def _keyed(items: list[Any]) -> dict[tuple[str, int], Any]:
        """Pair score items by (type, occurrence), not position.

        A scenario's checklist may have changed since the run; a check it no
        longer has is reported as removed instead of aborting the rescore.
        """
        seen: dict[str, int] = {}
        keyed: dict[tuple[str, int], Any] = {}
        for item in items:
            seen[item.type] = seen.get(item.type, 0) + 1
            keyed[(item.type, seen[item.type])] = item
        return keyed

    records = []
    changes = ["# Scorer verdict changes", ""]
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = ArmRunRecord.model_validate_json(line)
        scenario = by_id.get(record.observation.scenario_id)
        if scenario is None:
            raise click.ClickException(
                f"Unknown scenario: {record.observation.scenario_id}"
            )
        previous = record.score
        record.score = score_case(
            scenario,
            record.observation,
            record.executed_results,
            record.windowed_results,
        )
        # Items are paired by (type, occurrence) because the checklist may have
        # changed since the run.
        previous_items = _keyed(previous.items)
        rescored_items = _keyed(record.score.items)
        label = (
            f"- {scenario.scenario_id} / {record_label(record)} / "
            f"rep {record.observation.rep}"
        )
        for key, before in previous_items.items():
            if key not in rescored_items:
                changes.append(
                    f"{label}: {before.type}: "
                    f"removed from the scenario checklist (was {before.passed})."
                )
        for key, after in rescored_items.items():
            before = previous_items.get(key)
            if before is not None and before.passed != after.passed:
                changes.append(
                    f"{label}: {after.type}: "
                    f"{before.passed} → {after.passed}. {'; '.join(after.evidence)}"
                )
        if previous.numeric_correct != record.score.numeric_correct:
            changes.append(
                f"{label}: numeric_correct: "
                f"{previous.numeric_correct} → {record.score.numeric_correct}."
            )
        records.append(record)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "records.rescored.jsonl").write_text(
        "".join(record.model_dump_json() + "\n" for record in records), encoding="utf-8"
    )
    (output_dir / "verdict-changes.md").write_text(
        "\n".join(changes) + "\n", encoding="utf-8"
    )
    report = rebuild_report(input_dir, records, rescore=True)
    write_reports(report, output_dir)
    click.echo(f"Re-scored {len(records)} records into {output_dir}")


@control_arm.command("report")
@click.option(
    "--in",
    "input_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
    help="Directory containing records.jsonl to summarize into report and review sheet",
)
def control_arm_report(input_dir: Path) -> None:
    """Generate comparison markdown and review sheet from an existing records.jsonl."""
    from backend.evaluation.arms.report import rebuild_report, write_reports
    from backend.evaluation.arms.schema import ArmRunRecord

    records_file = input_dir / "records.jsonl"
    if not records_file.exists():
        raise click.ClickException(f"{records_file} not found.")

    records: list[ArmRunRecord] = []
    with records_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(ArmRunRecord.model_validate_json(line))

    report = rebuild_report(input_dir, records)
    json_path, md_path, review_path = write_reports(report, input_dir)
    click.echo(f"Report JSON: {json_path}")
    click.echo(f"Report Markdown: {md_path}")
    click.echo(f"Review Sheet: {review_path}")


@control_arm.command("consistency")
@click.option(
    "--in",
    "input_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
    help="Run directory containing records.jsonl",
)
@click.option(
    "--scenarios-dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=Path("backend/evaluation/scenarios/daily_kpis_wordings"),
    show_default=True,
)
def control_arm_consistency(input_dir: Path, scenarios_dir: Path) -> None:
    """Report whether reworded questions in each family get the same answer."""
    from backend.evaluation.arms.consistency import (
        RECORD_FILES,
        load_families,
        load_records,
        records_path,
        summarize,
        write_consistency,
    )

    if records_path(input_dir) is None:
        raise click.ClickException(
            f"No {' or '.join(RECORD_FILES)} found in {input_dir}."
        )
    if not scenarios_dir.is_dir():
        raise click.ClickException(f"Scenarios directory not found: {scenarios_dir}")

    report = summarize(load_records(input_dir), load_families(scenarios_dir))
    json_path, md_path = write_consistency(report, input_dir)
    click.echo(f"Consistency JSON: {json_path}")
    click.echo(f"Consistency Markdown: {md_path}")
    for total in report.totals:
        click.echo(
            f"{total.arm}: {total.families} families, {total.runs} runs, "
            f"{total.official} official, {total.families_agreed} agreed on one answer, "
            f"{total.families_agreed_on_official} agreed on the official answer"
        )


@cli.group("model-check")
def model_check() -> None:
    """The built-in model-check data and its setup (MP-6a)."""


@model_check.command("setup")
def model_check_setup() -> None:
    """Create or refresh the built-in model-check data and its Connection and Dataset.

    Idempotent. Runs against DATABASE_URL, the metadata database. Prints what it did,
    never a secret.
    """
    from backend.evaluation.model_check.setup import setup_model_check

    report = asyncio.run(setup_model_check())
    click.echo(json.dumps(report.as_dict(), indent=2, sort_keys=True))


@cli.group("sample-data")
def sample_data() -> None:
    """The sample daily_kpis Connection and Dataset for a workspace (C-4)."""


@sample_data.command("setup")
@click.option(
    "--workspace",
    "workspace",
    required=True,
    help="The workspace to give the sample Connection and Dataset to.",
)
def sample_data_setup(workspace: str) -> None:
    """Create or refresh a workspace's sample Connection and Dataset.

    Idempotent. Runs against DATABASE_URL, the metadata database. Rotates the sample
    reader's password and rewrites every sample Connection on that database. Prints what
    it did, never a secret.
    """
    from backend.storage.sample_daily_kpis import provision_sample_daily_kpis

    workspace_id = _uuid_option(workspace, "--workspace")
    report = asyncio.run(provision_sample_daily_kpis(workspace_id))
    click.echo(json.dumps(report.as_dict(), indent=2, sort_keys=True))


@model_check.command("export-fixture")
@click.option("--dataset", "dataset_id", required=True, help="Source Dataset id.")
@click.option(
    "--out",
    type=click.Path(path_type=Path, dir_okay=False),
    required=True,
    help="Where to write the fixture JSON.",
)
def model_check_export_fixture(dataset_id: str, out: Path) -> None:
    """Export a Dataset's semantic layer and metadata as the model-check fixture."""
    import uuid

    from backend.evaluation.model_check.fixture import (
        export_dataset_fixture,
        write_fixture,
    )

    try:
        parsed = uuid.UUID(dataset_id)
    except ValueError:
        raise click.BadParameter("must be a UUID", param_hint="--dataset") from None
    payload = asyncio.run(export_dataset_fixture(parsed))
    write_fixture(out, payload)
    click.echo(f"Wrote model-check fixture for {dataset_id} to {out}")


@model_check.command("run")
@click.option(
    "--workspace",
    "workspace",
    required=True,
    help="The workspace whose model configuration is checked.",
)
@click.option(
    "--cases",
    default=None,
    help=(
        "Comma-separated ladder cases to run, in ladder order. "
        "Default: the whole ladder."
    ),
)
def model_check_run(workspace: str, cases: str | None) -> None:
    """Run the model check for a workspace's model configuration.

    Runs in process against the built-in test data, one case at a time, and prints
    each case as it finishes. Stores a model_checks row with the progress and the
    final result.
    """
    workspace_id = _uuid_option(workspace, "--workspace")
    selected = _ladder_selection(cases)
    asyncio.run(_model_check_run(workspace_id, selected))


@model_check.command("estimate")
@click.option(
    "--workspace",
    "workspace",
    required=True,
    help="The workspace whose model configuration is estimated.",
)
def model_check_estimate(workspace: str) -> None:
    """Estimate the cost and time of a model check for a workspace's model."""
    workspace_id = _uuid_option(workspace, "--workspace")
    asyncio.run(_model_check_estimate(workspace_id))


def _uuid_option(value: str, param: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise click.BadParameter("must be a UUID", param_hint=param) from None


def _ladder_selection(cases: str | None) -> tuple[str, ...]:
    from backend.evaluation.model_check.scenarios import LADDER_CASES

    if cases is None:
        return LADDER_CASES
    wanted = {case.strip() for case in cases.split(",") if case.strip()}
    if not wanted:
        raise click.BadParameter("name at least one case", param_hint="--cases")
    unknown = sorted(wanted - set(LADDER_CASES))
    if unknown:
        raise click.BadParameter(
            f"unknown case(s): {', '.join(unknown)}", param_hint="--cases"
        )
    return tuple(case for case in LADDER_CASES if case in wanted)


def _describe_config(config: ModelConfig) -> str:
    return (
        f"{config.model_id} ({config.kind}, {config.preset or 'custom'}, "
        f"{config.source} config), effort {config.reasoning_effort or 'none'}"
    )


def _estimate_text(cost: float | None, minutes: int) -> str:
    cost_text = (
        f"${cost:.2f}" if cost is not None else "cost unknown (no price for this model)"
    )
    return f"about {minutes} min, {cost_text}"


async def _model_check_estimate(workspace_id: uuid.UUID) -> None:
    from backend.agents.model_config import resolve_model_config
    from backend.evaluation.model_check.estimate import estimate_model_check_cost

    config = await resolve_model_config(workspace_id)
    cost, minutes = estimate_model_check_cost(config)
    click.echo(f"Model: {_describe_config(config)}")
    click.echo(f"Estimate for the full ladder: {_estimate_text(cost, minutes)}")


async def _model_check_run(workspace_id: uuid.UUID, cases: tuple[str, ...]) -> None:
    from decimal import Decimal

    from backend.agents.model_config import config_fingerprint, resolve_model_config
    from backend.evaluation.model_check.estimate import estimate_model_check_cost
    from backend.evaluation.model_check.run import run_model_check
    from backend.storage import model_checks as model_checks_storage

    config = await resolve_model_config(workspace_id)
    fingerprint = config_fingerprint(config)
    row = await model_checks_storage.create(
        workspace_id,
        config_fingerprint=fingerprint,
        model_id=config.model_id,
        created_by=None,
    )
    cost, minutes = estimate_model_check_cost(config, cases=cases)
    click.echo(f"Model check {row.id}")
    click.echo(f"Model: {_describe_config(config)}")
    click.echo(f"Fingerprint: {fingerprint[:12]}")
    click.echo(f"Cases: {', '.join(cases)}")
    click.echo(f"Estimate: {_estimate_text(cost, minutes)}")
    click.echo("")

    finished: list[dict[str, object]] = []

    async def on_case(case_result: CaseResult) -> None:
        click.echo(_case_text(case_result))
        finished.append(case_result.to_json())
        await model_checks_storage.update_progress(
            workspace_id,
            row.id,
            result={"state": "running", "cases": finished},
        )

    result = await run_model_check(config, cases=cases, on_case=on_case)
    total = Decimal(str(result.total_cost)) if result.total_cost is not None else None
    await model_checks_storage.finish(
        workspace_id,
        row.id,
        state=result.state,
        result=result.to_json(),
        total_cost=total,
    )
    total_text = (
        f"${result.total_cost:.4f}" if result.total_cost is not None else "unknown"
    )
    click.echo("")
    click.echo(f"Verdict: {result.verdict}")
    click.echo(
        f"Passed {result.passed} of {result.runs} case run(s); total cost {total_text}"
    )
    click.echo(f"Model check id: {row.id}")


def _case_text(case_result: CaseResult) -> str:
    lines = [case_result.case]
    for arm in (case_result.etchbi, case_result.control):
        failed = (
            f", failed {len(arm.failed_checks)} ({', '.join(arm.failed_checks)})"
            if arm.failed_checks
            else f", failed {len(arm.failed_checks)}"
        )
        cost = f"${arm.cost_usd:.4f}" if arm.cost_usd is not None else "cost unknown"
        status = f"  error: {arm.error}" if arm.error else ""
        lines.append(
            f"  {arm.arm:<8} passed {len(arm.passed_checks)}{failed}  "
            f"{arm.seconds:.1f}s  {cost}{status}"
        )
    if case_result.failure:
        lines.append(f"  stopped: {case_result.failure}")
    return "\n".join(lines)


PROOF_SCENARIOS_DIR = Path("backend/evaluation/scenarios/proof_visuals")
REPO_ROOT = Path(__file__).resolve().parents[1]


@cli.group("proof")
def proof() -> None:
    """The proof set: EtchBI against direct Sol, judged blind (AV-1)."""


def _require_app(app_url: str) -> None:
    """Fail loudly unless the frontend answers (it proxies `/health` to its API)."""
    import httpx

    try:
        with httpx.Client(timeout=5.0) as client:
            res = client.get(f"{app_url.rstrip('/')}/health")
    except httpx.HTTPError as exc:
        raise click.ClickException(
            f"The app is not reachable at {app_url} ({exc}). Start the frontend "
            "pointed at the same API as --base-url."
        ) from None
    if res.status_code != 200:
        raise click.ClickException(
            f"The app at {app_url} returned HTTP {res.status_code} on /health. "
            "Is its API running?"
        )


def _proof_capture(run_dir: Path, app_url: str) -> None:
    """Screenshot every item of `run_dir`'s manifest (Playwright)."""
    import subprocess

    env = {
        **os.environ,
        "ETCHBI_PROOF_RUN_DIR": str(run_dir.resolve()),
        "ETCHBI_E2E_BASE_URL": app_url,
    }
    command = [
        "pnpm",
        "--dir",
        str(REPO_ROOT / "frontend"),
        "exec",
        "playwright",
        "test",
        "-c",
        "playwright.proof-capture.config.ts",
    ]
    result = subprocess.run(command, env=env, check=False)
    if not (run_dir / "capture.json").is_file():
        raise click.ClickException(
            f"The capture wrote nothing (exit {result.returncode}). Check the "
            "Playwright output above: sign-in and the app URL are the usual causes."
        )
    if result.returncode != 0:
        click.echo(
            f"Playwright exited with {result.returncode}; per-item problems are in "
            f"{run_dir / 'capture.json'}.",
            err=True,
        )


def _write_proof_manifest(run_dir: Path, scenarios_dir: Path) -> dict[str, object]:
    from backend.evaluation.arms.references import load_scenarios_from_dir
    from backend.evaluation.arms.schema import ArmRunRecord
    from backend.evaluation.proof.manifest import build_manifest, write_sol_pages
    from backend.evaluation.proof.review_server import write_json_atomic

    scenarios, _ = load_scenarios_from_dir(scenarios_dir)
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}
    records_path = run_dir / "records.jsonl"
    records = [
        ArmRunRecord.model_validate_json(line)
        for line in records_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ran = {record.observation.scenario_id for record in records}
    dataset_id = next(iter(by_id.values())).dataset.dataset_id
    manifest = build_manifest(
        records,
        {item_id: by_id[item_id] for item_id in sorted(ran & set(by_id))},
        dataset_id=dataset_id,
    )
    write_json_atomic(run_dir / "manifest.json", manifest)
    write_sol_pages(records, run_dir)
    return manifest


@proof.command("run")
@click.option(
    "--out",
    "output_dir",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Run directory, e.g. quality-reports/visuals/baseline.",
)
@click.option("--base-url", default="http://127.0.0.1:8002", show_default=True)
@click.option(
    "--app-url",
    default="http://localhost:5175",
    show_default=True,
    help="The frontend, pointed at the same API as --base-url.",
)
@click.option("--cases", default=None, help="Comma-separated item ids (default: all).")
@click.option(
    "--seed", default=None, type=int, help="A/B order seed (default: random)."
)
@click.option("--capture/--no-capture", default=True, show_default=True)
@click.option(
    "--instructions",
    type=click.Choice(
        [
            "present-v1",
            "present-answer-v2",
            "present-answer-v3",
            "present-answer-v3-blocks",
            "present-answer-v4-blocks",
        ]
    ),
    default="present-v1",
    show_default=True,
    help=(
        "The direct setup's instructions: the plain prompt or EtchBI's answer-v2, "
        "each plus one HTML visual, or answer-v3/v4 with visuals placed inside "
        "its text, as HTML (v3) or chart requests EtchBI draws (blocks)."
    ),
)
@click.option(
    "--direct-only",
    is_flag=True,
    default=False,
    help="Run only the direct setup (EtchBI's side is not run or captured).",
)
def proof_run(
    output_dir: Path,
    base_url: str,
    app_url: str,
    cases: str | None,
    seed: int | None,
    capture: bool,
    instructions: str,
    direct_only: bool,
) -> None:
    """Run every proof item on EtchBI and direct Sol, then capture both."""
    import random
    import subprocess
    import uuid
    from typing import Any

    from dotenv import load_dotenv

    from backend.evaluation.arms.control_arm import (
        build_control_dependencies,
        run_control_case,
    )
    from backend.evaluation.arms.etchbi_arm import (
        EtchBIApiDriver,
        EtchBIMetadataReader,
        run_etchbi_case,
    )
    from backend.evaluation.arms.observation import arm_label
    from backend.evaluation.arms.references import load_scenarios_from_dir
    from backend.evaluation.arms.runner import run_comparison
    from backend.evaluation.arms.schema import ArmObservation, ArmScenario
    from backend.evaluation.proof.review_server import (
        load_or_make_pairs,
        write_json_atomic,
    )
    from backend.query.pool import CustomerPool
    from backend.shared.config import get_settings

    if not direct_only:
        _require_etchbi_api(base_url)
    if capture:
        _require_app(app_url)
    load_dotenv()
    email = os.environ.get("ETCHBI_E2E_EMAIL", "e2e@etchbi.local")
    password = os.environ.get("ETCHBI_E2E_PASSWORD", "")
    if not password and not direct_only:
        raise click.ClickException(
            "ETCHBI_E2E_PASSWORD must be set for the EtchBI arm."
        )

    scenarios, _ = load_scenarios_from_dir(PROOF_SCENARIOS_DIR)
    if cases:
        wanted = {case.strip() for case in cases.split(",") if case.strip()}
        unknown = wanted - {scenario.scenario_id for scenario in scenarios}
        if unknown:
            raise click.ClickException(f"Unknown proof items: {sorted(unknown)}")
        scenarios = [s for s in scenarios if s.scenario_id in wanted]

    settings = get_settings()
    chosen_seed = seed if seed is not None else random.SystemRandom().randrange(10**6)
    try:
        commit = (
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT)
            .decode()
            .strip()
        )
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(
        output_dir / "run.json",
        {
            "label": output_dir.name,
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "model": settings.etchbi_opper_model_id,
            "effort": settings.etchbi_opper_reasoning_effort,
            "harness_commit": commit,
            "seed": chosen_seed,
            "instructions": instructions,
            "direct_only": direct_only,
            "base_url": base_url,
            "app_url": app_url,
            "items": [scenario.scenario_id for scenario in scenarios],
        },
    )
    click.echo(
        f"Proof run: {len(scenarios)} items, {settings.etchbi_opper_model_id} "
        f"({settings.etchbi_opper_reasoning_effort}), into {output_dir}"
    )

    pool = CustomerPool()
    driver = EtchBIApiDriver(base_url, email, password)
    reader = EtchBIMetadataReader()
    # Per dataset: its knowledge, and the chat and effort its workspace resolved to.
    knowledge_cache: dict[str, tuple[Any, Any, Any]] = {}

    async def _control_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        dataset_id = scenario.dataset.dataset_id
        if dataset_id not in knowledge_cache:
            knowledge, _, chat, resolved = await build_control_dependencies(
                uuid.UUID(dataset_id), uuid.UUID(scenario.dataset.workspace_id)
            )
            knowledge_cache[dataset_id] = (knowledge, chat, resolved)
        knowledge, chat, resolved = knowledge_cache[dataset_id]
        return await run_control_case(
            scenario,
            chat=chat,
            pool=pool,
            knowledge=knowledge,
            rep=rep,
            instructions_version=instructions,
            reasoning_effort=resolved.reasoning_effort or "none",
        )

    async def _etchbi_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        return await run_etchbi_case(scenario, driver=driver, reader=reader, rep=rep)

    asyncio.run(
        run_comparison(
            scenarios,
            arms=("control",) if direct_only else ("control", "etchbi"),
            reps=1,
            out_dir=output_dir,
            control_runner=_control_runner,
            etchbi_runner=_etchbi_runner,
            executor_pool=pool,
            model_id=settings.etchbi_opper_model_id,
            effort=settings.etchbi_opper_reasoning_effort,
            control_prompt_version=instructions,
            arm_labels={"control": arm_label("control", instructions)},
        )
    )

    manifest = _write_proof_manifest(output_dir, PROOF_SCENARIOS_DIR)
    items = manifest["items"]
    assert isinstance(items, list)
    load_or_make_pairs(output_dir, [item["id"] for item in items], seed=chosen_seed)
    if capture:
        _proof_capture(output_dir, app_url)
    click.echo(
        f"Done. Review with: python -m backend.cli proof review --run {output_dir}"
    )


@proof.command("capture")
@click.option(
    "--run",
    "run_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
)
@click.option("--app-url", default="http://localhost:5175", show_default=True)
def proof_capture(run_dir: Path, app_url: str) -> None:
    """Capture (again) every item of a proof run."""
    _require_app(app_url)
    if not (run_dir / "manifest.json").is_file():
        raise click.ClickException(f"No manifest.json in {run_dir}; run `proof run`.")
    _proof_capture(run_dir, app_url)


@proof.command("redraw")
@click.option(
    "--run",
    "run_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
    help="A proof run whose visuals are drawn from blocks/.",
)
@click.option(
    "--out",
    "out_dir",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Where the redrawn copy is written (never the run itself).",
)
def proof_redraw(run_dir: Path, out_dir: Path) -> None:
    """Rebuild a run's visuals with the current builder (no model, no database)."""
    from backend.evaluation.proof.redraw import redraw_run

    try:
        report = redraw_run(run_dir, out_dir)
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(
        f"Redrawn into {out_dir}: {report.items} items, {report.rebuilt} of "
        f"{report.visuals} visuals rebuilt, {report.skipped} skipped (no result), "
        f"{len(report.failures)} failed."
    )
    for failure in report.failures:
        click.echo(f"  {failure.item} / {failure.visual}: {failure.error}", err=True)
    if report.failures:
        raise click.exceptions.Exit(1)


@proof.command("review")
@click.option(
    "--run",
    "run_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
)
@click.option("--port", default=8765, type=int, show_default=True)
def proof_review(run_dir: Path, port: int) -> None:
    """Open the blind review of a proof run (local only)."""
    from backend.evaluation.proof.review_server import read_json, serve

    run = read_json(run_dir / "run.json", {})
    seed = run.get("seed", 0) if isinstance(run, dict) else 0
    try:
        serve(
            run_dir,
            port=port,
            seed=int(seed),
            announce=lambda url: click.echo(f"Review {run_dir} at {url}"),
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from None


@proof.command("summarize")
@click.option(
    "--run",
    "run_dir",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
)
def proof_summarize(run_dir: Path) -> None:
    """Write the run's unblinded summary.md."""
    from backend.evaluation.proof.pairs import summarize
    from backend.evaluation.proof.review_server import read_json

    manifest = read_json(run_dir / "manifest.json", None)
    pairs = read_json(run_dir / "pairs.json", None)
    if not isinstance(manifest, dict) or not isinstance(pairs, dict):
        raise click.ClickException(f"{run_dir} needs manifest.json and pairs.json.")
    text = summarize(
        manifest=manifest,
        pairs=pairs,
        verdicts=read_json(run_dir / "verdicts.json", {}),
        takeaways=read_json(run_dir / "takeaways.json", {}),
        capture=read_json(run_dir / "capture.json", {}),
        run=read_json(run_dir / "run.json", {}),
    )
    records_path = run_dir / "records.jsonl"
    if records_path.exists():
        from backend.evaluation.arms.schema import ArmRunRecord
        from backend.evaluation.proof.drawn import drawn_counts, drawn_section

        recorded = []
        for line in records_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                recorded.append(ArmRunRecord.model_validate_json(line))
            except ValueError:
                continue
        section = drawn_section(drawn_counts(recorded))
        if section:
            text += "\n".join(section) + "\n"
    path = run_dir / "summary.md"
    path.write_text(text, encoding="utf-8")
    click.echo(f"Summary: {path}")


if __name__ == "__main__":
    cli()
