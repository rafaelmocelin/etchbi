"""MP-6b: the ``model_check`` job handler, against the real engine with fake arms.

Hermetic: no model is called. The engine runs for real (``run_model_check``) with
``arm_runners`` that return fixed answers, so the cancellation signal has to cross the
engine's own ``except Exception`` to be tested honestly. The two cases that test engine
failure replace the engine with a fake that raises.
"""

from __future__ import annotations

import asyncio
import functools
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from backend.agents.model_config import ModelConfig, config_fingerprint
from backend.evaluation.model_check.run import (
    ArmResult,
    ModelCheckResult,
    run_model_check,
)
from backend.evaluation.model_check.scenarios import LADDER_CASES
from backend.jobs.handlers import model_check as handler
from backend.jobs.queue import build_job
from backend.models.schema import Job
from backend.shared.db import get_engine, metadata_session
from backend.storage import model_checks

SECRET = "sk-handler-secret-canary-4242"
CASES = tuple(LADDER_CASES[:2])


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _config(
    model_id: str = "openai/gpt-6.1-sol", secret: str | None = SECRET
) -> ModelConfig:
    return ModelConfig(
        source="workspace",
        kind="openai_compatible",
        preset="opper",
        base_url="https://api.opper.ai/v3/compat",
        region=None,
        auth_mode="api_key",
        model_id=model_id,
        reasoning_effort="low",
        max_output_tokens=32768,
        strict_tools=True,
        cache_points=False,
        extra_request_fields=None,
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
        version=1,
        secret=secret,
    )


@dataclass
class Tenant:
    workspace_id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID = field(default_factory=uuid.uuid4)


async def _seed(tenant: Tenant) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Check Handler', :slug, 'internal')"
            ),
            {"id": tenant.workspace_id, "slug": f"chk-{tenant.workspace_id.hex}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Admin', 'x')"
            ),
            {"id": tenant.user_id, "email": f"chk-{tenant.user_id.hex}@handler.test"},
        )
        await session.commit()


async def _cleanup(tenant: Tenant) -> None:
    async with metadata_session() as session:
        for table in ("audit_log_entries", "model_checks"):
            await session.execute(
                text(f"DELETE FROM {table} WHERE workspace_id = :ws"),
                {"ws": tenant.workspace_id},
            )
        await session.execute(
            text("DELETE FROM jobs WHERE payload->>'workspace_id' = :ws"),
            {"ws": str(tenant.workspace_id)},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": tenant.workspace_id}
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"), {"id": tenant.user_id}
        )
        await session.commit()


@pytest.fixture
def tenant() -> Iterator[Tenant]:
    value = Tenant()
    run_db(_seed(value))
    try:
        yield value
    finally:
        run_db(_cleanup(value))


async def _queue(
    tenant: Tenant,
    *,
    fingerprint: str | None = None,
    model_id: str = "openai/gpt-6.1-sol",
) -> uuid.UUID:
    async with metadata_session() as session:
        row = await model_checks.add_queued(
            session,
            tenant.workspace_id,
            config_fingerprint=fingerprint or config_fingerprint(_config()),
            model_id=model_id,
            created_by=tenant.user_id,
        )
        await session.commit()
    return row.id


async def _audit(
    tenant: Tenant, check_id: uuid.UUID
) -> list[tuple[str, dict[str, Any]]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT event_type, payload FROM audit_log_entries"
                " WHERE workspace_id = :ws AND target_id = :id ORDER BY created_at"
            ),
            {"ws": tenant.workspace_id, "id": str(check_id)},
        )
        return [(event, payload) for event, payload in rows.all()]


def _arm(
    arm: str, answer: str = "The answer is 42.", *, failed: tuple[str, ...] = ()
) -> ArmResult:
    return ArmResult(
        arm=arm,  # type: ignore[arg-type]
        completed=True,
        passed_checks=("row_count",) if not failed else (),
        failed_checks=failed,
        answer_text=answer,
        seconds=2.0,
        cost_usd=0.5,
        error=None,
    )


def _runners(
    answer: str = "The answer is 42.",
    before: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    async def etchbi(case: str) -> ArmResult:
        if before is not None:
            await before(case)
        return _arm("etchbi", answer)

    async def control(case: str) -> ArmResult:
        return _arm("control", "control answer")

    return {"etchbi": etchbi, "control": control}


def _engine(**runners: Any) -> Callable[..., Awaitable[ModelCheckResult]]:
    """The real engine, on the two test cases, with fake arms."""
    return functools.partial(run_model_check, cases=CASES, arm_runners=runners)


def _install(
    monkeypatch: pytest.MonkeyPatch,
    engine: Callable[..., Awaitable[ModelCheckResult]],
    *,
    config: ModelConfig | None = None,
) -> None:
    resolved = config or _config()

    async def resolve(workspace_id: uuid.UUID) -> ModelConfig:
        del workspace_id
        return resolved

    monkeypatch.setattr(handler, "resolve_model_config", resolve)
    monkeypatch.setattr(handler, "run_model_check", engine)


async def _run(tenant: Tenant, check_id: uuid.UUID) -> None:
    await handler.handle_model_check(
        {"workspace_id": str(tenant.workspace_id), "check_id": str(check_id)}
    )


async def _row(tenant: Tenant, check_id: uuid.UUID):  # type: ignore[no-untyped-def]
    row = await model_checks.get(tenant.workspace_id, check_id)
    assert row is not None
    return row


def test_progress_is_written_per_case_and_the_final_result_is_stored(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_before_second_case: list[int] = []
    check_ids: list[uuid.UUID] = []

    async def before(case: str) -> None:
        if case == CASES[1]:
            row = await _row(tenant, check_ids[0])
            seen_before_second_case.append(len(row.result["cases"]))

    _install(monkeypatch, _engine(**_runners(before=before)))

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        check_ids.append(check_id)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())

    row = run_db(_row(tenant, check_id))
    assert seen_before_second_case == [1]
    assert row.state == "passed"
    assert row.started_at is not None and row.finished_at is not None
    assert row.total_cost == Decimal("2.000000")
    assert row.result is not None
    assert row.result["verdict"] == "passed"
    assert [case["case"] for case in row.result["cases"]] == list(CASES)
    events = run_db(_audit(tenant, check_id))
    assert events == [
        (
            "model_check.finished",
            {
                "state": "passed",
                "verdict": "passed",
                "total_cost": 2.0,
                "model_id": "openai/gpt-6.1-sol",
            },
        )
    ]


def test_a_failed_check_is_stored_as_failed(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def etchbi(case: str) -> ArmResult:
        return _arm("etchbi", failed=("result_matches_reference",))

    _install(
        monkeypatch,
        _engine(etchbi=etchbi, control=_runners()["control"]),
    )

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    row = run_db(_row(tenant, check_id))
    assert row.state == "failed"
    assert row.result is not None and "wrong numbers" in row.result["verdict"]


def test_cancelled_when_the_workspace_model_changed_before_the_start(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def engine(config: ModelConfig, **_: Any) -> ModelCheckResult:
        called.append(config.model_id)
        raise AssertionError("the engine must not run for a changed model")

    _install(monkeypatch, engine, config=_config(model_id="openai/other-model"))

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)  # created for the Sol configuration
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    row = run_db(_row(tenant, check_id))
    assert called == []
    assert row.state == "cancelled"
    assert row.result == {
        "reason": "The workspace model changed before the check started."
    }
    assert row.finished_at is not None
    assert run_db(_audit(tenant, check_id))[0][1]["state"] == "cancelled"


def test_stopped_when_the_user_cancels_mid_run(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    check_ids: list[uuid.UUID] = []

    async def cancel_before_second_case(case: str) -> None:
        if case == CASES[1]:
            # What the cancel route does while the check runs.
            assert await model_checks.cancel(tenant.workspace_id, check_ids[0])

    _install(monkeypatch, _engine(**_runners(before=cancel_before_second_case)))

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        check_ids.append(check_id)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())

    row = run_db(_row(tenant, check_id))
    # The engine's own ``except Exception`` did not turn the stop into ``error``.
    assert row.state == "cancelled"
    # The first case was written before the cancel; the second was never saved.
    assert row.result is not None
    assert [case["case"] for case in row.result["cases"]] == [CASES[0]]
    assert run_db(_audit(tenant, check_id))[0][1]["state"] == "cancelled"


def test_a_check_cancelled_before_the_worker_starts_it_is_not_run(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def engine(config: ModelConfig, **_: Any) -> ModelCheckResult:
        called.append("run")
        raise AssertionError("a cancelled check must not run")

    _install(monkeypatch, engine)

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        assert await model_checks.cancel(tenant.workspace_id, check_id)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    assert called == []
    assert run_db(_row(tenant, check_id)).state == "cancelled"


def test_a_check_that_is_not_queued_does_nothing(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def engine(config: ModelConfig, **_: Any) -> ModelCheckResult:
        called.append("run")
        raise AssertionError("a running check must not start again")

    _install(monkeypatch, engine)

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        assert await model_checks.start(tenant.workspace_id, check_id)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    assert called == []
    assert run_db(_row(tenant, check_id)).state == "running"


def test_an_unexpected_exception_records_a_plain_error_and_does_not_raise(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def engine(config: ModelConfig, **_: Any) -> ModelCheckResult:
        raise RuntimeError(f"provider said no for {SECRET}")

    _install(monkeypatch, engine)

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        await _run(tenant, check_id)  # must return: a failure is recorded, not raised
        return check_id

    check_id = run_db(scenario())
    row = run_db(_row(tenant, check_id))
    assert row.state == "error"
    assert row.result == {"reason": handler.STOPPED_REASON}
    assert SECRET not in str(row.result)
    assert "provider said no" not in str(row.result)
    assert run_db(_audit(tenant, check_id))[0][1]["state"] == "error"


def test_an_arm_that_raises_fails_the_check_with_its_error(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def etchbi(case: str) -> ArmResult:
        raise RuntimeError("the arm itself broke")

    # An arm that raises is that arm's own error inside the engine, and the check fails
    # on it. The engine's ``except Exception`` never sees it.
    _install(monkeypatch, _engine(etchbi=etchbi, control=_runners()["control"]))

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    row = run_db(_row(tenant, check_id))
    assert row.state == "failed"
    assert row.result is not None
    assert row.result["cases"][0]["arms"]["etchbi"]["error"] == "the arm itself broke"


def test_the_stored_result_and_audit_carry_no_secret(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _engine(**_runners(answer=f"leaked {SECRET} here")))

    async def scenario() -> uuid.UUID:
        check_id = await _queue(tenant)
        await _run(tenant, check_id)
        return check_id

    check_id = run_db(scenario())
    row = run_db(_row(tenant, check_id))
    assert SECRET not in str(row.result)
    assert handler.REDACTED in str(row.result)
    assert SECRET not in str(run_db(_audit(tenant, check_id)))


def test_the_handler_registers_for_the_model_check_kind() -> None:
    from backend.jobs.worker import HANDLERS

    assert HANDLERS["model_check"] is handler.handle_model_check


def test_a_model_check_job_is_enqueued_with_one_attempt() -> None:
    job = build_job("model_check", {"check_id": "x"}, max_attempts=1)
    assert isinstance(job, Job)
    assert job.max_attempts == 1
    assert job.state == "pending"
