"""Member-scoped discovery for the MCP tools.

Every statement here carries the caller's workspace id and live grant in its own SQL:
the token must still exist, its owner must still be a member, and the Dataset must be
one that member can view (admin, or non-admin-only Dataset with a view grant, exactly
`evaluate_dataset_access`). Nothing is selected for a Dataset outside that set, so
unauthorized and missing items are the same empty result. Callers still run
`require_dataset_access` before using a result; this is the second layer, not the only
one.
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    Dataset,
    dashboards_table,
    dataset_members_table,
    datasets_table,
    kept_answer_groups_table,
    pins_table,
    report_versions_table,
    workspace_members_table,
)
from backend.permissions.dashboard_access import resolve_dashboard_view_access
from backend.query.dialect import Dialect
from backend.semantic.schema import normalize_semantic_layer
from backend.shared.config import get_settings
from backend.storage.dashboards import get_dashboard
from backend.storage.mcp_access import (
    McpAccessDenied,
    McpPrincipal,
    require_current_principal,
    require_dataset_access,
)
from backend.storage.pins import standalone_pin_filter
from backend.storage.report_visibility import report_visible

_TOKENS = sa.table(
    "mcp_tokens",
    sa.column("id", sa.Uuid()),
    sa.column("workspace_id", sa.Uuid()),
    sa.column("user_id", sa.Uuid()),
    sa.column("oauth_resource", sa.Text()),
    sa.column("oauth_client", sa.Text()),
    sa.column("expires_at", sa.DateTime(timezone=True)),
)

KINDS = ("pin", "group", "report")


def viewable_datasets(principal: McpPrincipal) -> sa.Select[Any]:
    """Ids of the Datasets this live token's owner may view, decided in SQL."""
    d, m, g, t = (
        datasets_table.c,
        workspace_members_table.c,
        dataset_members_table.c,
        _TOKENS.c,
    )
    return (
        sa.select(d.id)
        .select_from(
            _TOKENS.join(
                workspace_members_table,
                sa.and_(m.workspace_id == t.workspace_id, m.user_id == t.user_id),
            )
            .join(datasets_table, d.workspace_id == t.workspace_id)
            .outerjoin(
                dataset_members_table,
                sa.and_(
                    g.dataset_id == d.id,
                    g.user_id == t.user_id,
                    g.workspace_id == t.workspace_id,
                ),
            )
        )
        .where(
            t.id == principal.token_id,
            t.workspace_id == principal.workspace_id,
            t.user_id == principal.user_id,
            sa.or_(
                t.oauth_resource.is_(None),
                sa.and_(
                    t.oauth_resource == get_settings().mcp_oauth_resource,
                    t.oauth_client.in_(get_settings().enabled_mcp_clients),
                    t.expires_at > sa.func.clock_timestamp(),
                ),
            ),
            d.soft_deleted_at.is_(None),
            sa.or_(
                m.role == "admin",
                sa.and_(d.admin_only.is_(False), g.can_view.is_(True)),
            ),
        )
    )


def _live_items(principal: McpPrincipal, kind: str) -> tuple[Any, list[Any]]:
    """Columns and conditions for live, unarchived items in granted Datasets."""
    table = {
        "group": kept_answer_groups_table,
        "pin": pins_table,
        "report": dashboards_table,
    }[kind]
    c = table.c
    conditions = [
        c.workspace_id == principal.workspace_id,
        c.soft_deleted_at.is_(None),
        c.archived_at.is_(None),
        c.dataset_id.in_(viewable_datasets(principal)),
    ]
    if kind == "pin":
        conditions.append(standalone_pin_filter())
    elif kind == "report":
        conditions.extend(
            (
                c.published_version_id.is_not(None),
                report_visible(principal.workspace_id, principal.user_id),
            )
        )
    return c, conditions


def approved(value: object) -> bool:
    """Same rule as `backend.context.knowledge`: only an explicit `false` withholds."""
    return isinstance(value, dict) and value.get("approved", True) is not False


def _layer(raw: object, dialect: Dialect) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        return {}
    try:
        return normalize_semantic_layer(raw, dialect=dialect)
    except Exception:  # noqa: BLE001 - a grandfathered layer is read as stored
        return raw


def approved_metrics(layer: dict[str, Any]) -> list[dict[str, Any]]:
    """A Dataset's approved metric definitions, as its semantic layer states them."""
    result = []
    for metric in layer.get("metrics") or []:
        if not approved(metric) or not isinstance(metric.get("name"), str):
            continue
        entry = {"name": metric["name"]}
        for source, key in (
            ("description", "description"),
            ("expression_sql", "formula"),
            ("format", "format"),
            ("aggregation_behavior", "aggregation"),
        ):
            if isinstance(metric.get(source), str) and metric[source].strip():
                entry[key] = metric[source].strip()
        result.append(entry)
    return result


def units_by_name(layer: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Units the semantic layer defines, by result column name.

    Columns give `unit` and `currency`; a metric gives `format` (integer, percent or
    ratio). Unapproved facts are left out, and a name with no stated unit is absent.
    """
    units: dict[str, dict[str, str]] = {}
    for column in layer.get("columns") or []:
        if approved(column) and isinstance(column.get("name"), str):
            found = {
                key: column[key]
                for key in ("unit", "currency")
                if isinstance(column.get(key), str) and column[key].strip()
            }
            if found:
                units[column["name"]] = found
    for metric in layer.get("metrics") or []:
        if approved(metric) and isinstance(metric.get("name"), str):
            if isinstance(metric.get("format"), str):
                units.setdefault(metric["name"], {})["format"] = metric["format"]
    return units


async def list_datasets(
    session: AsyncSession, principal: McpPrincipal
) -> list[dict[str, Any]]:
    await require_current_principal(session, principal)
    d = datasets_table.c
    rows = (
        await session.execute(
            sa.select(
                d.id,
                d.schema_name,
                d.table_name,
                d.kind,
                d.semantic_layer,
                Dataset.engine.label("engine"),
            )
            .where(
                d.workspace_id == principal.workspace_id,
                d.id.in_(viewable_datasets(principal)),
            )
            .order_by(d.schema_name, d.table_name, d.id)
        )
    ).all()
    items = []
    for row in rows:
        await require_dataset_access(session, principal, row.id)
        items.append(
            {
                "dataset_id": str(row.id),
                "name": f"{row.schema_name}.{row.table_name}",
                "kind": row.kind,
                "metrics": approved_metrics(
                    _layer(row.semantic_layer, Dialect.of(row))
                ),
            }
        )
    return items


def _terms(query: str) -> list[str]:
    return query.split()[:8]


async def search(
    session: AsyncSession,
    principal: McpPrincipal,
    *,
    query: str,
    dataset_id: UUID | None,
    kinds: tuple[str, ...],
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int | None]:
    """Newest first; every word of `query` must be in the title or question."""
    await require_current_principal(session, principal)
    selects = []
    for kind in kinds:
        c, conditions = _live_items(principal, kind)
        question = (
            sa.cast(sa.null(), sa.Text()) if kind == "report" else c.original_question
        )
        source = c.id.table
        title = c.title
        if kind == "report":
            published = report_versions_table.c
            source = dashboards_table.join(
                report_versions_table,
                sa.and_(
                    published.id == c.published_version_id,
                    published.dashboard_id == c.id,
                    published.workspace_id == c.workspace_id,
                ),
            )
            title = published.title
        for word in _terms(query):
            fields = [title.icontains(word, autoescape=True)]
            if kind != "report":
                fields.append(c.original_question.icontains(word, autoescape=True))
            conditions.append(sa.or_(*fields))
        if dataset_id is not None:
            conditions.append(c.dataset_id == dataset_id)
        selects.append(
            sa.select(
                c.id,
                c.dataset_id,
                title.label("title"),
                question.label("original_question"),
                c.created_at,
                sa.literal(kind).label("kind"),
            )
            .select_from(source)
            .where(*conditions)
        )
    items = sa.union_all(*selects).subquery()
    d = datasets_table.c
    rows = (
        (
            await session.execute(
                sa.select(
                    items,
                    (d.schema_name + sa.literal(".") + d.table_name).label("dataset"),
                )
                .join(datasets_table, d.id == items.c.dataset_id)
                .where(d.workspace_id == principal.workspace_id)
                .order_by(items.c.created_at.desc(), items.c.id, items.c.kind)
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .mappings()
        .all()
    )
    for dataset in {row["dataset_id"] for row in rows[:limit]}:
        await require_dataset_access(session, principal, dataset)
    return [
        {
            "kind": row["kind"],
            "id": str(row["id"]),
            "title": row["title"],
            "original_question": row["original_question"],
            "dataset_id": str(row["dataset_id"]),
            "dataset": row["dataset"],
        }
        for row in rows[:limit]
    ], (offset + limit if len(rows) > limit else None)


async def resolve_item(
    session: AsyncSession, principal: McpPrincipal, kind: str, item_id: UUID
) -> dict[str, Any]:
    """The dataset of one live item the caller may read, or `McpAccessDenied`.

    Missing, archived, deleted, a draft Report, another workspace's and one in a
    Dataset the caller cannot view are all the same denial.
    """
    await require_current_principal(session, principal)
    c, conditions = _live_items(principal, kind)
    d = datasets_table.c
    row = (
        await session.execute(
            sa.select(
                c.dataset_id,
                (d.schema_name + sa.literal(".") + d.table_name).label("name"),
            )
            .join(
                datasets_table,
                sa.and_(d.id == c.dataset_id, d.workspace_id == c.workspace_id),
            )
            .where(*conditions, c.id == item_id)
        )
    ).one_or_none()
    if row is None:
        raise McpAccessDenied()
    await require_dataset_access(session, principal, row.dataset_id)
    if kind == "report":
        report = await get_dashboard(principal.workspace_id, item_id)
        if report is None or not await resolve_dashboard_view_access(
            principal.workspace_id, principal.user_id, report
        ):
            raise McpAccessDenied()
    return {"dataset_id": row.dataset_id, "dataset": row.name}


async def semantic_layer(
    session: AsyncSession, principal: McpPrincipal, dataset_id: UUID
) -> dict[str, Any]:
    d = datasets_table.c
    row = (
        await session.execute(
            sa.select(d.semantic_layer, Dataset.engine.label("engine")).where(
                d.workspace_id == principal.workspace_id,
                d.id == dataset_id,
                d.id.in_(viewable_datasets(principal)),
            )
        )
    ).one_or_none()
    return _layer(row.semantic_layer, Dialect.of(row)) if row else {}
