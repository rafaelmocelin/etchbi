"""Authorized, deterministic current values for the MCP tool layer.

A fetch re-runs the *stored* SQL of one Kept Answer or one published Report and
returns what that run produced. No model is called and nothing is rewritten: the
SQL, the publication and each visual's identity are exactly what was saved.

A value is labelled ``current`` only when it came from this refresh. A cached
value from an earlier run is never returned under that label; a visual whose
refresh did not complete carries a status and a short reason instead of rows.

The caller's live credential and Dataset grant are checked at dispatch, before
every customer statement, and again before anything is returned, so a grant
removed mid-refresh yields the same non-enumerating denial as an unknown object.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa

from backend.models.schema import (
    dashboards_table,
    kept_answer_groups_table,
    pins_table,
)
from backend.pin_refresh.engine import RecipeExecutionResult, refresh_pin
from backend.query.pool import shared_customer_pool
from backend.shared.db import metadata_session
from backend.storage.kept_answer_groups import get_kept_answer_group
from backend.storage.mcp_access import (
    McpAccessDenied,
    McpPrincipal,
    require_dataset_access,
)
from backend.storage.pins import standalone_pin_filter
from backend.storage.report_versions import refresh_published_report

VisualStatus = Literal[
    "current",  # produced by this refresh of the stored SQL, with rows
    "empty",  # produced by this refresh; the query returned no rows
    "failed",  # this refresh failed; no value is offered
    "not_refreshed",  # this refresh stopped before reaching it; no value is offered
    "superseded",  # a newer publication replaced the one refreshed; no value
    "unavailable",  # the visual no longer exists; no value is offered
]

#: What a caller is told on failure. Driver and query details stay in EtchBI.
_FAILED_REASON = "The stored query could not be refreshed."
_NOT_REFRESHED_REASON = "Refresh stopped before this visual was reached."
_SUPERSEDED_REASON = "A newer publication replaced the one that was refreshed."
_UNAVAILABLE_REASON = "This visual is no longer available."

#: A check that raises McpAccessDenied unless the caller may still read the item.
_Check = Callable[[], Awaitable[object]]


async def _resolve(
    principal: McpPrincipal,
    table: sa.Table,
    item_id: UUID,
    *conditions: sa.ColumnElement[bool],
    extra: tuple[sa.ColumnElement[Any], ...] = (),
) -> sa.Row[Any]:
    """Find a live item in the caller's workspace, then check the caller's grant.

    Missing, archived, deleted, cross-workspace and ungranted all raise the same
    ``McpAccessDenied``, so a denial reveals nothing about which one it was.
    """
    async with metadata_session() as session:
        row = (
            await session.execute(
                sa.select(table.c.dataset_id, *extra).where(
                    table.c.workspace_id == principal.workspace_id,
                    table.c.id == item_id,
                    table.c.soft_deleted_at.is_(None),
                    table.c.archived_at.is_(None),
                    *conditions,
                )
            )
        ).one_or_none()
        if row is None:
            raise McpAccessDenied()
        await require_dataset_access(session, principal, row.dataset_id)
        return row


class _AuthorizedPool:
    """The customer pool, behind a live access check before *each* statement."""

    def __init__(
        self, principal: McpPrincipal, dataset_id: UUID, check: _Check
    ) -> None:
        self._principal = principal
        self._dataset_id = dataset_id
        self._check = check

    async def execute(
        self,
        workspace_id: UUID,
        connection_id: UUID,
        sql: str,
        *,
        dataset_id: UUID,
        **kwargs: Any,
    ) -> Any:
        if (
            workspace_id != self._principal.workspace_id
            or dataset_id != self._dataset_id
        ):
            raise McpAccessDenied()
        await self._check()
        return await shared_customer_pool().execute(
            workspace_id, connection_id, sql, dataset_id=dataset_id, **kwargs
        )


def _from_execution(
    pin_id: UUID | str,
    visual_id: str,
    title: str | None,
    execution: RecipeExecutionResult,
) -> dict[str, Any]:
    """A visual whose value this refresh produced."""
    empty = not execution.rows
    detail: dict[str, Any] = {}
    if not empty and execution.detail_coverage:
        detail["detail_coverage"] = execution.detail_coverage
    if execution.window:
        # Match the inclusive bounds accepted by analyze_dataset.
        detail["date_range"] = {
            "start": execution.window.start.isoformat(),
            "end": (execution.window.end - timedelta(days=1)).isoformat(),
        }
    return {
        **detail,
        "pin_id": str(pin_id),
        "visual_id": visual_id,
        "title": title,
        "status": "empty" if empty else "current",
        "rows": execution.rows,
        # A no-row refresh keeps the saved picture, which still shows old
        # numbers: never offer it as a value.
        "widget_spec": None if empty else execution.widget_spec,
        "refreshed_at": _iso(execution.refreshed_at),
        "error": None,
    }


def _without_value(
    pin_id: UUID | str,
    visual_id: str,
    title: str | None,
    status: VisualStatus,
    error: str,
) -> dict[str, Any]:
    """A visual this refresh produced nothing for. Cached values are not offered."""
    return {
        "pin_id": str(pin_id),
        "visual_id": visual_id,
        "title": title,
        "status": status,
        "rows": None,
        "widget_spec": None,
        "refreshed_at": None,
        "error": error,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def fetch_answer(
    principal: McpPrincipal, kind: Literal["pin", "group"], item_id: UUID
) -> dict[str, Any]:
    """Refresh and return one single Kept Answer (``pin``) or grouped one (``group``).

    Every visual of a group is refreshed; one failing does not stop the rest.
    """
    conditions: tuple[sa.ColumnElement[bool], ...]
    if kind == "pin":
        table = pins_table
        conditions = (standalone_pin_filter(),)
    elif kind == "group":
        table = kept_answer_groups_table
        conditions = ()
    else:
        raise McpAccessDenied()

    async def check_item() -> sa.Row[Any]:
        return await _resolve(principal, table, item_id, *conditions)

    dataset_id: UUID = (await check_item()).dataset_id

    title: str | None = None
    question: str | None = None
    children: list[tuple[UUID, str | None]]
    if kind == "group":
        group = await get_kept_answer_group(principal.workspace_id, item_id)
        if group is None or group.archived_at is not None:
            raise McpAccessDenied()
        title, question = group.title, group.original_question
        children = [(item.pin_id, item.visual_id) for item in group.items]
    else:
        children = [(item_id, None)]

    visuals: list[dict[str, Any]] = []
    for pin_id, visual_id in children:

        async def check_child(pin_id: UUID = pin_id) -> None:
            await check_item()
            if pin_id != item_id:
                await _resolve(
                    principal,
                    pins_table,
                    pin_id,
                    pins_table.c.dataset_id == dataset_id,
                )

        await check_child()
        result = await refresh_pin(
            principal.workspace_id,
            pin_id,
            pool=_AuthorizedPool(principal, dataset_id, check_child),
            abort_on=(McpAccessDenied,),
        )
        pin = result.pin
        if kind == "pin" and pin is not None:
            title, question = pin.title, pin.original_question
        name = visual_id or (pin.visual_id if pin else None) or "answer"
        if result.status == "refreshed" and result.execution and pin is not None:
            visuals.append(_from_execution(pin_id, name, pin.title, result.execution))
        elif result.status == "not_found":
            visuals.append(
                _without_value(pin_id, name, None, "unavailable", _UNAVAILABLE_REASON)
            )
        else:
            visuals.append(
                _without_value(
                    pin_id, name, pin.title if pin else None, "failed", _FAILED_REASON
                )
            )

    # Nothing leaves this function for a caller who lost access while it ran.
    await check_item()
    return {
        "id": str(item_id),
        "kind": kind,
        "dataset_id": str(dataset_id),
        "title": title,
        "original_question": question,
        "visuals": visuals,
    }


async def fetch_report(principal: McpPrincipal, item_id: UUID) -> dict[str, Any]:
    """Refresh and return the *published* version of one Report.

    Unpublished edits to the draft are neither read nor refreshed. A Report that
    is not published is not found.
    """
    published = dashboards_table.c.published_version_id

    async def check_report() -> sa.Row[Any]:
        return await _resolve(
            principal,
            dashboards_table,
            item_id,
            published.is_not(None),
            extra=(published,),
        )

    start = await check_report()
    dataset_id: UUID = start.dataset_id
    result = await refresh_published_report(
        principal.workspace_id,
        item_id,
        pool=_AuthorizedPool(principal, dataset_id, check_report),
        requested_by=principal.user_id,
        abort_on=(McpAccessDenied,),
    )
    report = result.report
    if report is None:
        raise McpAccessDenied()

    # Nothing leaves this function for a caller who lost access while it ran. A
    # republish meanwhile means what was refreshed is no longer the publication.
    after = await check_report()
    replaced = after.published_version_id != report.id

    visuals: list[dict[str, Any]] = []
    for entry in report.layout:
        if entry.get("item_type") == "decoration":
            continue
        tile_id = str(entry["i"])
        title = report.tile_snapshots.get(tile_id, {}).get("pin_title")
        title = title if isinstance(title, str) else None
        execution = result.executions.get(tile_id)
        if replaced:
            visuals.append(
                _without_value(
                    tile_id, tile_id, title, "superseded", _SUPERSEDED_REASON
                )
            )
        elif execution is not None:
            visuals.append(_from_execution(tile_id, tile_id, title, execution))
        elif tile_id == result.failed_tile_id:
            visuals.append(
                _without_value(tile_id, tile_id, title, "failed", _FAILED_REASON)
            )
        else:
            visuals.append(
                _without_value(
                    tile_id, tile_id, title, "not_refreshed", _NOT_REFRESHED_REASON
                )
            )
    return {
        "id": str(item_id),
        "dataset_id": str(dataset_id),
        "title": report.title,
        "version": report.version,
        "published_version_id": str(report.id),
        "refresh_status": "superseded" if replaced else result.status,
        "visuals": visuals,
    }
