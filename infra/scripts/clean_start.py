#!/usr/bin/env python
"""Clean start for the model-first rebuild (ADR 0024, point 8).

Deletes a workspace's reports and saved answers and keeps everything the rebuild
builds on: workspaces, users, connections, Datasets with their semantic layers
and profiling, conversations and their turns, lasting preferences, and the
cost, query and job history.

**Dry run by default.** Without `--execute` it only prints what it would delete
and what it keeps. Nothing is written. With `--execute` the deletes run in one
transaction, children before parents, and commit together or not at all.

**What goes, per workspace** (every dashboard, including archived and
soft-deleted ones):

- dashboards, and what hangs off each: published versions and their cached
  results, operations, share links, viewer grants, the audit log, and the
  report-scoped memory entries and cursors;
- pins, all of them including Kept Answers, and their versions (the recipes).

**What stays:** everything else. A conversation that built a report keeps its
turns; the report it pointed at is gone, and a turn's `seeded_from_pin_id` is
cleared by the foreign key. Memory scoped to a conversation or to a user and
Dataset is kept; only memory scoped to a deleted report goes with it. The jobs
table has no workspace column, so it is counted whole and never touched.

Hand-run, never wired into a Make target, and never run by the worker.

    python infra/scripts/clean_start.py --workspace <id>             # dry run
    python infra/scripts/clean_start.py --all-workspaces             # dry run
    python infra/scripts/clean_start.py --workspace <id> --execute   # delete
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

# Run from a checkout without installing the package, like its sibling scripts.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.models.schema import (  # noqa: E402
    connections_table,
    conversation_turns_table,
    conversations_table,
    dashboard_audit_table,
    dashboard_members_table,
    dashboard_operations_table,
    dashboard_share_links_table,
    dashboards_table,
    datasets_table,
    jobs_table,
    kept_answer_versions_table,
    llm_calls_table,
    memory_cursors_table,
    memory_entries_table,
    pins_table,
    query_executions_table,
    report_version_results_table,
    report_versions_table,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.db import get_engine, metadata_session  # noqa: E402

__all__ = [
    "CleanStartPlan",
    "TableCount",
    "clean_start",
    "main",
]

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


@dataclass(frozen=True, slots=True)
class TableCount:
    table: str
    rows: int
    #: Why these rows go, or why they stay.
    note: str = ""


@dataclass(frozen=True, slots=True)
class CleanStartPlan:
    workspace_ids: tuple[uuid.UUID, ...]
    executed: bool
    #: Rows deleted (or, on a dry run, that would be), in the order they are deleted.
    deleted: tuple[TableCount, ...]
    #: Rows kept, for context.
    kept: tuple[TableCount, ...]


async def clean_start(
    workspace_ids: Sequence[uuid.UUID],
    *,
    execute: bool,
) -> CleanStartPlan:
    """Count (and with `execute`, delete) the rows a clean start removes.

    `workspace_ids` must all exist. The counts and the deletes share one set of
    predicates, so a dry run reports exactly what `execute` removes.
    """
    ids = tuple(dict.fromkeys(workspace_ids))
    if not ids:
        raise ValueError("clean_start needs at least one workspace id.")

    async with metadata_session() as session:
        found = set(
            (
                await session.scalars(
                    sa.select(workspaces_table.c.id).where(
                        workspaces_table.c.id.in_(ids)
                    )
                )
            ).all()
        )
        missing = [str(item) for item in ids if item not in found]
        if missing:
            raise LookupError(f"Unknown workspace id(s): {', '.join(missing)}")

        steps = _steps(ids)
        deleted: list[TableCount] = []
        for step in steps:
            if execute:
                result = await session.execute(sa.delete(step.table).where(step.where))
                # `rowcount` is a column on CursorResult, which `execute` returns
                # for a DELETE; typeshed types it as the wider `Result`.
                rows = int(result.rowcount)  # type: ignore[attr-defined]
            else:
                rows = int(
                    await session.scalar(
                        sa.select(sa.func.count())
                        .select_from(step.table)
                        .where(step.where)
                    )
                    or 0
                )
            deleted.append(TableCount(step.table.name, rows, step.note))
        kept = await _kept_counts(session, ids)
        if execute:
            await session.commit()
        else:
            await session.rollback()
    return CleanStartPlan(
        workspace_ids=ids,
        executed=execute,
        deleted=tuple(deleted),
        kept=tuple(kept),
    )


@dataclass(frozen=True, slots=True)
class _Step:
    table: sa.Table
    where: sa.ColumnElement[bool]
    note: str = ""


def _steps(workspace_ids: Sequence[uuid.UUID]) -> list[_Step]:
    """Every delete, children before parents (so each one's subquery still holds)."""
    dashboard_ids = sa.select(dashboards_table.c.id).where(
        dashboards_table.c.workspace_id.in_(workspace_ids)
    )
    report_version_ids = sa.select(report_versions_table.c.id).where(
        report_versions_table.c.dashboard_id.in_(dashboard_ids)
    )
    pin_ids = sa.select(pins_table.c.id).where(
        pins_table.c.workspace_id.in_(workspace_ids)
    )
    return [
        _Step(
            memory_cursors_table,
            memory_cursors_table.c.report_id.in_(dashboard_ids),
            "scoped to a deleted report",
        ),
        _Step(
            memory_entries_table,
            memory_entries_table.c.report_id.in_(dashboard_ids),
            "scoped to a deleted report",
        ),
        _Step(
            report_version_results_table,
            report_version_results_table.c.report_version_id.in_(report_version_ids),
        ),
        _Step(
            report_versions_table,
            report_versions_table.c.dashboard_id.in_(dashboard_ids),
        ),
        _Step(
            dashboard_operations_table,
            dashboard_operations_table.c.dashboard_id.in_(dashboard_ids),
        ),
        _Step(
            dashboard_share_links_table,
            dashboard_share_links_table.c.dashboard_id.in_(dashboard_ids),
        ),
        _Step(
            dashboard_members_table,
            dashboard_members_table.c.dashboard_id.in_(dashboard_ids),
            "viewer grants",
        ),
        _Step(
            dashboard_audit_table,
            dashboard_audit_table.c.dashboard_id.in_(dashboard_ids),
        ),
        _Step(
            dashboards_table,
            dashboards_table.c.workspace_id.in_(workspace_ids),
            "including archived and soft-deleted",
        ),
        _Step(
            kept_answer_versions_table,
            kept_answer_versions_table.c.pin_id.in_(pin_ids),
            "pin versions and recipes",
        ),
        _Step(
            pins_table,
            pins_table.c.workspace_id.in_(workspace_ids),
            "including Kept Answers",
        ),
    ]


async def _kept_counts(
    session: AsyncSession,
    workspace_ids: Sequence[uuid.UUID],
) -> list[TableCount]:
    async def count(table: sa.Table, where: sa.ColumnElement[bool] | None) -> int:
        statement = sa.select(sa.func.count()).select_from(table)
        if where is not None:
            statement = statement.where(where)
        return int(await session.scalar(statement) or 0)

    conversation_ids = sa.select(conversations_table.c.id).where(
        conversations_table.c.workspace_id.in_(workspace_ids)
    )
    dashboard_ids = sa.select(dashboards_table.c.id).where(
        dashboards_table.c.workspace_id.in_(workspace_ids)
    )
    return [
        TableCount(
            "workspaces",
            await count(workspaces_table, workspaces_table.c.id.in_(workspace_ids)),
        ),
        TableCount(
            "workspace_members",
            await count(
                workspace_members_table,
                workspace_members_table.c.workspace_id.in_(workspace_ids),
            ),
            "with their users",
        ),
        TableCount(
            "connections",
            await count(
                connections_table, connections_table.c.workspace_id.in_(workspace_ids)
            ),
        ),
        TableCount(
            "datasets",
            await count(
                datasets_table, datasets_table.c.workspace_id.in_(workspace_ids)
            ),
            "semantic layers and profiling",
        ),
        TableCount(
            "conversations",
            await count(
                conversations_table,
                conversations_table.c.workspace_id.in_(workspace_ids),
            ),
        ),
        TableCount(
            "conversation_turns",
            await count(
                conversation_turns_table,
                conversation_turns_table.c.conversation_id.in_(conversation_ids),
            ),
        ),
        TableCount(
            "memory_entries",
            await count(
                memory_entries_table,
                sa.and_(
                    memory_entries_table.c.workspace_id.in_(workspace_ids),
                    sa.or_(
                        memory_entries_table.c.report_id.is_(None),
                        memory_entries_table.c.report_id.not_in(dashboard_ids),
                    ),
                ),
            ),
            "lasting preferences not scoped to a deleted report",
        ),
        TableCount(
            "llm_calls",
            await count(
                llm_calls_table, llm_calls_table.c.workspace_id.in_(workspace_ids)
            ),
        ),
        TableCount(
            "query_executions",
            await count(
                query_executions_table,
                query_executions_table.c.workspace_id.in_(workspace_ids),
            ),
        ),
        TableCount(
            "jobs",
            await count(jobs_table, None),
            "all workspaces: the table has no workspace column",
        ),
        TableCount(
            "users",
            await count(users_table, None),
            "all workspaces",
        ),
    ]


def _render(plan: CleanStartPlan) -> str:
    lines: list[str] = []
    scope = ", ".join(str(item) for item in plan.workspace_ids)
    lines.append(f"Workspace(s): {scope}")
    lines.append("")
    verb = "Deleted" if plan.executed else "Would delete"
    for item in plan.deleted:
        suffix = f"  ({item.note})" if item.note else ""
        lines.append(f"  {verb} {item.rows:>7}  {item.table}{suffix}")
    lines.append("")
    lines.append("Keeps:")
    for item in plan.kept:
        suffix = f"  ({item.note})" if item.note else ""
        lines.append(f"  {item.rows:>7}  {item.table}{suffix}")
    lines.append("")
    total = sum(item.rows for item in plan.deleted)
    if plan.executed:
        lines.append(f"Deleted {total} rows in one transaction.")
    else:
        lines.append(
            f"Dry run: nothing was deleted ({total} rows would be). "
            "Re-run with --execute to delete."
        )
    return "\n".join(lines)


async def _all_workspace_ids() -> list[uuid.UUID]:
    async with metadata_session() as session:
        return list(
            (
                await session.scalars(
                    sa.select(workspaces_table.c.id).order_by(
                        workspaces_table.c.created_at
                    )
                )
            ).all()
        )


async def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--workspace",
        type=uuid.UUID,
        action="append",
        help="A workspace id. Repeat to clean several.",
    )
    target.add_argument(
        "--all-workspaces",
        action="store_true",
        help="Every workspace in the metadata database.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete. Without this the script only prints counts.",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow a metadata database that is not on this machine.",
    )
    args = parser.parse_args(argv)

    url = get_engine().url
    print(f"Metadata database: {url.host}:{url.port}/{url.database}\n")
    if not args.allow_remote and (url.host or "localhost") not in _LOCAL_HOSTS:
        print(
            "Refusing to run against a database that is not on this machine. "
            "Pass --allow-remote if that is what you mean.",
            file=sys.stderr,
        )
        return 2

    workspace_ids = (
        await _all_workspace_ids() if args.all_workspaces else list(args.workspace)
    )
    if not workspace_ids:
        print("No workspaces. Nothing to do.")
        return 0
    try:
        plan = await clean_start(workspace_ids, execute=args.execute)
    except LookupError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(_render(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
