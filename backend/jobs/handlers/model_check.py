"""The ``model_check`` job (MP-6b): run one queued model check and record it.

The route creates the row (``queued``) and enqueues this job with ``max_attempts=1``: a
check costs money, so a failure is recorded, never retried. The handler:

1. loads the row; does nothing unless it is still ``queued``;
2. resolves the workspace's current model; if it is no longer the model the row was
   created for, cancels the row with a reason and stops;
3. moves the row to ``running`` (a cancel that landed first wins), runs the engine, and
   writes each case as it finishes;
4. records the final state, result and cost, and audits ``model_check.finished``.

Cancellation: the user's cancel sets the row ``cancelled``. The next case boundary
notices (a conditional progress write finds no running row) and the handler raises
``_CheckCancelled``. It is a ``BaseException`` so the engine's ``except Exception``
cannot turn it into an ``error`` state. A case already in flight runs to its end.

Nothing written to the row or the audit log carries a secret or a stack trace.
"""

from __future__ import annotations

import json
import logging
import uuid
from decimal import Decimal
from typing import Any

from backend.agents.model_config import (
    ModelConfig,
    config_fingerprint,
    resolve_model_config,
)
from backend.evaluation.model_check.run import CaseResult, run_model_check
from backend.storage import audit_log, model_checks
from backend.storage.model_checks import StoredModelCheck

logger = logging.getLogger(__name__)

CONFIG_CHANGED_REASON = "The workspace model changed before the check started."
STOPPED_REASON = "The check stopped unexpectedly. Start it again to retry."
REDACTED = "[redacted]"


class _CheckCancelled(BaseException):
    """The user cancelled the running check. Not an ``Exception``, on purpose."""


async def handle_model_check(payload: dict[str, object]) -> None:
    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    check_id = uuid.UUID(str(payload["check_id"]))
    try:
        await _run_check(workspace_id, check_id)
    except Exception as exc:
        # The class name only: messages can carry provider text, and the row must not.
        logger.error(
            "model check %s stopped unexpectedly (%s)", check_id, type(exc).__name__
        )
        row = await model_checks.get(workspace_id, check_id)
        if row is not None:
            reason = {**(row.result or {}), "reason": STOPPED_REASON}
            if await model_checks.fail(workspace_id, check_id, result=reason):
                await _audit_finished(row, state="error", verdict=None, total_cost=None)


async def _run_check(workspace_id: uuid.UUID, check_id: uuid.UUID) -> None:
    row = await model_checks.get(workspace_id, check_id)
    if row is None or row.state != "queued":
        return

    config = await resolve_model_config(workspace_id)
    if config_fingerprint(config) != row.config_fingerprint:
        cancelled = await model_checks.cancel(
            workspace_id,
            check_id,
            result={"reason": CONFIG_CHANGED_REASON},
        )
        if cancelled:
            await _audit_finished(row, state="cancelled", verdict=None, total_cost=None)
        return

    if not await model_checks.start(workspace_id, check_id):
        return  # cancelled between the read and the start

    secrets = _secret_strings(config)
    progress = _Progress(workspace_id, check_id, secrets)
    try:
        result = await run_model_check(config, on_case=progress.on_case)
    except _CheckCancelled:
        logger.info("model check %s cancelled by the user", check_id)
        await _audit_finished(
            row,
            state="cancelled",
            verdict=None,
            total_cost=_partial_cost(progress.cases),
        )
        return

    final = _scrub(result.to_json(), secrets)
    total_cost = None if result.total_cost is None else Decimal(str(result.total_cost))
    recorded = await model_checks.finish(
        workspace_id,
        check_id,
        state=result.state,
        result=final,
        total_cost=total_cost,
    )
    if not recorded:
        # Cancelled after the last case's progress write but before the finish.
        logger.info("model check %s was cancelled before it finished", check_id)
        return
    await _audit_finished(
        row,
        state=result.state,
        verdict=_scrub(result.verdict, secrets),
        total_cost=result.total_cost,
    )


class _Progress:
    """Writes each finished case to the row, keeping the cases in memory."""

    def __init__(
        self, workspace_id: uuid.UUID, check_id: uuid.UUID, secrets: list[str]
    ) -> None:
        self._workspace_id = workspace_id
        self._check_id = check_id
        self._secrets = secrets
        self.cases: list[dict[str, Any]] = []

    async def on_case(self, case: CaseResult) -> None:
        self.cases.append(_scrub(case.to_json(), self._secrets))
        saved = await model_checks.update_progress(
            self._workspace_id,
            self._check_id,
            result={"cases": list(self.cases)},
        )
        # Progress is only written to a running row. Anything else means the user
        # cancelled it, so stop before the next case starts.
        if not saved:
            raise _CheckCancelled()


async def _audit_finished(
    row: StoredModelCheck,
    *,
    state: str,
    verdict: str | None,
    total_cost: float | None,
) -> None:
    await audit_log.record(
        row.workspace_id,
        row.created_by,
        "model_check.finished",
        "model_check",
        str(row.id),
        {
            "state": state,
            "verdict": verdict,
            "total_cost": total_cost,
            "model_id": row.model_id,
        },
    )


def _secret_strings(config: ModelConfig) -> list[str]:
    """Every plaintext secret string in a config, so output can be scrubbed of them."""
    if not config.secret:
        return []
    values = [config.secret]
    if config.auth_mode == "aws_keys":
        try:
            parsed = json.loads(config.secret)
        except ValueError:
            return values
        if isinstance(parsed, dict):
            values.extend(str(value) for value in parsed.values() if value)
    return values


def _scrub(value: Any, secrets: list[str]) -> Any:
    """``value`` with every secret string replaced. Recurses through lists and dicts."""
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, REDACTED)
        return value
    if isinstance(value, list):
        return [_scrub(item, secrets) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, secrets) for key, item in value.items()}
    return value


def _partial_cost(cases: list[dict[str, Any]]) -> float | None:
    costs = [
        arm["cost_usd"]
        for case in cases
        for arm in case["arms"].values()
    ]
    return (
        round(sum(costs), 6)
        if costs and all(cost is not None for cost in costs)
        else None
    )
