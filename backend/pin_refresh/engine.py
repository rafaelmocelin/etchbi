from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol, cast

from backend.imports import FILE_REPORT_VERSION
from backend.observability import purposes
from backend.pin_refresh.pin_recipe import DEGRADED_NO_BASELINE
from backend.pin_refresh.shape_validator import without_comparison
from backend.pin_refresh.time_anchor import anchor_sql
from backend.pin_refresh.widget_data_mapper import (
    PRIMARY_STATEMENT,
    remap_widget_bundle,
)
from backend.query.dialect import Dialect
from backend.query.period_slots import PeriodWindow
from backend.reports.result_cache import bounded_rows
from backend.reports.view_run import anchor_date, run_view, view_statements
from backend.shared.errors import (
    PinDataShapeMismatchError,
    PinNotFoundError,
    PinResultEmptyError,
    PinSafetyRejectedError,
    SafetyHarnessError,
)
from backend.shared.jsonable import json_safe_rows
from backend.storage.datasets import get as get_dataset
from backend.storage.pins import StoredPin, get_pin, update_pin
from backend.widgets.period_claim import drop_unsupported_period_claim


class SupportsRows(Protocol):
    rows: list[dict[str, object]]


class SupportsPinRefreshPool(Protocol):
    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> SupportsRows: ...


@dataclass(frozen=True, slots=True)
class PinRefreshResult:
    status: Literal["refreshed", "failed", "not_found"]
    pin: StoredPin | None
    error: str | None
    #: What this refresh just executed; ``None`` unless ``status`` is "refreshed".
    execution: RecipeExecutionResult | None = None


@dataclass(frozen=True, slots=True)
class RecipeExecutionResult:
    """One deterministic recipe execution, with no cache mutation."""

    rows: list[dict[str, object]]
    widget_spec: dict[str, object]
    refreshed_at: datetime
    comparison_unavailable_reason: str | None
    #: The window a report view's slots were filled for; `None` for any other Pin.
    window: PeriodWindow | None = None
    detail_coverage: Literal["complete", "preview"] | None = None


REFRESH_SUPERSEDED_ERROR = (
    "Refresh result was discarded because the Kept Answer changed while it ran."
)


def pin_statements(pin: StoredPin) -> list[tuple[str, str]]:
    """The named SQL this Pin re-runs, as `(name, sql)` in execution order.

    A Pin with no recorded recipe is a single-statement Pin over `sql` — every
    Pin created before migration 0037, and still the common case. A recorded
    recipe always keeps `sql` as its primary, so a legacy read of that column
    remains correct whichever shape the Pin has. For a report view the SQL still
    carries its period slots; `run_view` fills them.
    """
    return view_statements(pin)


async def refresh_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    pool: object,
    abort_on: tuple[type[Exception], ...] = (),
) -> PinRefreshResult:
    """Re-run a Pin's stored recipe and cache the outcome on it.

    ``abort_on`` names exceptions that mean the *caller* stopped the run (a
    revoked credential), not that the recipe failed: they propagate and nothing
    is recorded against the Pin.
    """
    pin = await get_pin(workspace_id, pin_id)
    if pin is None:
        return PinRefreshResult(
            status="not_found",
            pin=None,
            error=str(PinNotFoundError("Pin not found.")),
        )

    try:
        execution = await execute_pin_recipe(workspace_id, pin, pool=pool)
        refreshed_pin = await update_pin(
            workspace_id,
            pin.id,
            widget_spec=execution.widget_spec,
            last_result_rows=execution.rows,
            last_refreshed_at=execution.refreshed_at,
            last_refresh_started_at=None,
            last_refresh_error=None,
            consecutive_failures=0,
            # Written on every successful refresh, so a pill that comes *back*
            # clears the note instead of explaining an absence that has ended.
            comparison_unavailable_reason=execution.comparison_unavailable_reason,
            expected_current_version_id=pin.current_version_id,
            expected_file_revision=pin.file_revision,
        )
        if (
            refreshed_pin is None
            or refreshed_pin.current_version_id != pin.current_version_id
        ):
            return await _discarded_refresh(pin)
        return PinRefreshResult(
            status="refreshed", pin=refreshed_pin, error=None, execution=execution
        )
    except abort_on:
        raise
    except Exception as exc:
        return await _record_failure(pin, exc)


async def execute_pin_recipe(
    workspace_id: uuid.UUID,
    pin: StoredPin,
    *,
    pool: object,
    purpose: str = purposes.PIN_REFRESH,
    window: PeriodWindow | None = None,
) -> RecipeExecutionResult:
    """Execute one frozen recipe without updating its mutable Pin cache.

    A report view (a Pin with a `period_default`) goes through `run_view`: its
    slots are filled for `window`, else for its default period on the Dataset's
    latest data date, and nothing the model wrote is re-anchored or rewritten.
    Any other Pin keeps the Kept Answer path: its fixed SQL re-runs with
    wall-clock references re-anchored to the data.
    """
    refresh_pool = cast(SupportsPinRefreshPool, pool)
    dataset = await get_dataset(workspace_id, pin.dataset_id)
    if dataset is None:
        raise PinNotFoundError("Dataset not found for pin.")

    dialect = Dialect.of(dataset)
    rows_by_statement: dict[str, list[dict[str, object]]] = {}
    executed_sql: dict[str, str] = {}
    ran_window: PeriodWindow | None = None
    detail_coverage = None
    # Generated file views can be undated and still use the same detail
    # preview as filtered and published reads.
    if pin.period_default is not None or pin.skill_version == FILE_REPORT_VERSION:
        try:
            ran = await run_view(
                pin,
                workspace_id=workspace_id,
                connection_id=dataset.connection_id,
                dataset_id=pin.dataset_id,
                pool=refresh_pool,
                dialect=dialect,
                anchor=anchor_date(dataset.latest_data_date),
                purpose=purpose,
                window=window,
                conversation_id=pin.conversation_id,
            )
        except SafetyHarnessError as exc:
            raise PinSafetyRejectedError(
                "Pin SQL failed refresh safety validation."
            ) from exc
        rows_by_statement = ran.rows_by_statement
        executed_sql = ran.executed_statements
        ran_window = ran.window
        detail_coverage = ran.detail_coverage
    else:
        statements = pin_statements(pin)
        try:
            for _name, sql in statements:
                dialect.check(sql)
        except SafetyHarnessError as exc:
            raise PinSafetyRejectedError(
                "Pin SQL failed refresh safety validation."
            ) from exc

        anchor = dataset.latest_data_date
        for name, sql in statements:
            anchored = anchor_sql(sql, anchor, dialect=dialect).sql
            executed_sql[name] = anchored
            query_result = await refresh_pool.execute(
                workspace_id,
                dataset.connection_id,
                anchored,
                purpose=purpose,
                dataset_id=pin.dataset_id,
                conversation_id=pin.conversation_id,
            )
            rows_by_statement[name] = list(query_result.rows)

    rows = rows_by_statement[PRIMARY_STATEMENT]
    comparison_note: str | None = None
    try:
        refreshed_spec = remap_widget_bundle(pin.widget_spec, rows_by_statement)
    except PinDataShapeMismatchError:
        reduced = without_comparison(pin.widget_spec)
        if reduced is None:
            raise
        refreshed_spec = remap_widget_bundle(reduced, rows_by_statement)
        comparison_note = DEGRADED_NO_BASELINE
    except PinResultEmptyError:
        return RecipeExecutionResult(
            rows=[],
            widget_spec=pin.widget_spec,
            refreshed_at=datetime.now(UTC),
            comparison_unavailable_reason=None,
            window=ran_window,
        )
    refreshed_spec = drop_unsupported_period_claim(
        refreshed_spec, sql=executed_sql[PRIMARY_STATEMENT]
    )
    return RecipeExecutionResult(
        rows=json_safe_rows(bounded_rows(rows)),
        widget_spec=refreshed_spec,
        refreshed_at=datetime.now(UTC),
        comparison_unavailable_reason=comparison_note,
        window=ran_window,
        detail_coverage=detail_coverage,
    )


async def _record_empty(pin: StoredPin) -> PinRefreshResult:
    """Persist a successful refresh that found no rows.

    The widget keeps the picture it was pinned with — there is nothing to
    re-project it from — and `last_result_rows = []` is what tells the surface
    to render "no rows in this window" instead of numbers that are no longer
    supported by data.
    """
    refreshed_pin = await update_pin(
        pin.workspace_id,
        pin.id,
        last_result_rows=[],
        last_refreshed_at=datetime.now(UTC),
        last_refresh_started_at=None,
        last_refresh_error=None,
        consecutive_failures=0,
        expected_current_version_id=pin.current_version_id,
        expected_file_revision=pin.file_revision,
    )
    if refreshed_pin is None:
        return await _discarded_refresh(pin)
    return PinRefreshResult(status="refreshed", pin=refreshed_pin, error=None)


async def _record_failure(
    pin: StoredPin,
    error: Exception,
    *,
    cause: Exception | None = None,
) -> PinRefreshResult:
    del cause
    next_failures = pin.consecutive_failures + 1
    # `refresh_paused` is deliberately not written here. It records that a person
    # paused this Pin; the scheduler's give-up threshold is derived from
    # `consecutive_failures` in `get_pins_due_for_refresh` instead. Sharing the
    # column meant one successful manual retry silently resumed a Pin its owner
    # had stopped on purpose.
    failed_pin = await update_pin(
        pin.workspace_id,
        pin.id,
        last_refresh_started_at=None,
        last_refresh_error=str(error),
        consecutive_failures=next_failures,
        expected_current_version_id=pin.current_version_id,
        expected_file_revision=pin.file_revision,
    )
    if failed_pin is None:
        return await _discarded_refresh(pin)
    return PinRefreshResult(
        status="failed",
        pin=failed_pin,
        error=str(error),
    )


async def _discarded_refresh(pin: StoredPin) -> PinRefreshResult:
    """A concurrent recipe/lifecycle change won the refresh CAS.

    Do not stamp an error or failure count onto the new version: the query did
    not run for that recipe. Returning the current row gives callers the state
    that superseded this work while making the discarded outcome explicit.
    """
    current = await get_pin(pin.workspace_id, pin.id, include_deleted=True)
    return PinRefreshResult(
        status="failed",
        pin=current,
        error=REFRESH_SUPERSEDED_ERROR,
    )
