"""Personal MCP tools and dispatch, independent of the transport.

The default four tools discover Datasets and saved work or re-run saved SQL.
Opt-in access adds bounded analysis and, separately, private Report creation.
None of these operations invokes a model in EtchBI.

Access is the caller's own: the principal's live token and Dataset grant are checked
here and again inside every query and refresh (`backend.storage.mcp_discovery`,
`backend.storage.mcp_refresh`). A missing item and one the caller may not see are the
same `McpAccessDenied`.

Both MCP and direct callers use the same argument parser. Its errors explain
the allowed fields without echoing unexpected keys or submitted values.
"""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_core import to_jsonable_python

from backend.mcp_server import analysis, rates
from backend.mcp_server.links import kept_answer_link, report_link
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import mcp_discovery as discovery
from backend.storage.mcp_access import McpPrincipal, require_analysis_access

#: Most rows of one visual returned to a client. `row_count` and `rows_truncated`
#: say so when a result is longer, so a cut is never mistaken for the whole result.
MAX_ROWS = 200
MAX_LIMIT = 50
MAX_OFFSET = 10_000
MAX_QUERY_LENGTH = 200

_UUID = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class InvalidToolArguments(ValueError):
    """The call's arguments broke the tool's schema. The message is safe to show."""


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ListDatasets(_Arguments):
    pass


class _Search(_Arguments):
    query: str = Field(default="", max_length=MAX_QUERY_LENGTH)
    kind: Literal["pin", "group", "report"] | None = None
    dataset_id: UUID | None = None
    limit: int = Field(default=20, ge=1, le=MAX_LIMIT, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_OFFSET, strict=True)


class _FetchAnswer(_Arguments):
    kind: Literal["pin", "group"]
    id: UUID


class _FetchReport(_Arguments):
    id: UUID
    rate: rates.Rate | None = None


def _uuid(description: str) -> dict[str, Any]:
    return {"type": "string", "pattern": _UUID, "description": description}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_DATASET_ID = (
    "Only items in this Dataset. Use a `dataset_id` returned by list_datasets."
)

_TOOL_LIST: list[tuple[str, type[_Arguments], str, dict[str, Any]]] = [
    (
        "list_datasets",
        _ListDatasets,
        "List the Datasets you can read, each with its approved metric definitions. "
        "A Dataset is one table or view of a business database that EtchBI has "
        "described. Each metric has a `name`, and where the Dataset states them a "
        "`description`, a `formula` (how it is computed), a `format` (integer, "
        "percent or ratio) and an `aggregation` behaviour. Use this first to learn "
        "what a Dataset measures and to get `dataset_id` values for search_library. "
        "Only approved definitions appear. Takes no arguments.",
        _schema({}, []),
    ),
    (
        "search_library",
        _Search,
        "Find saved work you can read: Kept Answers (an Answer a member kept, either "
        "one visual, kind `pin`, or a complete multi-visual Answer, kind `group`) "
        "and published Reports (kind `report`). Matches the words of `query` "
        "against titles and, for Kept Answers, the original question; every word "
        "must match. Leave `query` empty to list the newest items. Returns "
        "`items` newest first, each with `kind`, `id`, `title`, `original_question` "
        "(null for a Report), `dataset_id`, `dataset` and a `link` that opens it "
        "in EtchBI, plus `next_offset` (pass it as `offset` for the next page, null "
        "when there are no more). It returns references only, not numbers: pass an "
        "item's `kind` and `id` to fetch_kept_answer or fetch_report to get its "
        "current values. Draft, archived and deleted items are never listed.",
        _schema(
            {
                "query": {
                    "type": "string",
                    "maxLength": MAX_QUERY_LENGTH,
                    "description": "Words to look for, e.g. `signups last quarter`. "
                    "Optional; empty lists everything newest first.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["pin", "group", "report"],
                    "description": "Only this kind: `pin` is a single-visual Kept "
                    "Answer, `group` a complete Kept Answer, `report` a published "
                    "Report. Omit for all kinds.",
                },
                "dataset_id": _uuid(_DATASET_ID),
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_LIMIT,
                    "default": 20,
                    "description": f"Items per page, 1 to {MAX_LIMIT}.",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": MAX_OFFSET,
                    "default": 0,
                    "description": "Items to skip: `next_offset` of the previous page.",
                },
            },
            [],
        ),
    ),
    (
        "fetch_kept_answer",
        _FetchAnswer,
        "Get the current values of one Kept Answer. EtchBI re-runs the SQL that was "
        "saved with it on the live data (no model is involved) and returns `visuals`: "
        "one per visual of the Answer, each with its `visual_id`, `title`, `status`, "
        "`rows` (up to 200; `row_count` and `rows_truncated` say if there were more), "
        "`widget_spec` (how EtchBI draws it), `units` for columns whose unit the "
        "Dataset defines, `refreshed_at` and a `link` that opens that visual in "
        "EtchBI. `status` is `current` (rows come from this run), `empty` (the query "
        "returned no rows), `failed`, `not_refreshed` or `unavailable`: only "
        "`current` rows are today's numbers, and a visual without a value says "
        "why in `error`. Also returns `title`, `original_question`, `dataset_id`, "
        "`dataset` and a `link` to the whole Answer. Use the `kind` and `id` of a "
        "search_library result: `pin` for a single visual, `group` for a complete "
        "Answer. Fails with `Not found` if the item does not exist or you cannot "
        "read it.",
        _schema(
            {
                "kind": {
                    "type": "string",
                    "enum": ["pin", "group"],
                    "description": "The `kind` of the search_library result: `pin` "
                    "(single visual) or `group` (complete Answer).",
                },
                "id": _uuid("The `id` of the search_library result."),
            },
            ["kind", "id"],
        ),
    ),
    (
        "fetch_report",
        _FetchReport,
        "Refresh and read a published Report by id from search_library. Returns "
        "the publication, link and visuals with visual_id, status, widget_spec, "
        "units, rows (up to 200), row_count, rows_truncated and view link. Use "
        "only current rows. Never total a preview. For percentages, request rate "
        "on a complete detail table using its numeric numerator and denominator "
        "columns. Set group_by to compare groups, split_by for separate periods "
        "and visual_id if several tables exist. Returns rates with the two sums, "
        "weighted percentages, highest_numerator and highest_rate separately. "
        "Only reads saved work. Unpublished, missing and inaccessible Reports "
        "return Not found.",
        _schema(
            {
                "id": _uuid("The id of a report from search_library."),
                "rate": rates.Rate.model_json_schema(),
            },
            ["id"],
        ),
    ),
]

_ARGUMENTS = {name: model for name, model, _, _ in _TOOL_LIST}

TOOLS: list[dict[str, Any]] = [
    {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "title": name.replace("_", " ").capitalize(),
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }
    for name, _, description, schema in _TOOL_LIST
]

_ANALYZE = {"describe_dataset", "analyze_dataset"}
_EXTRA = {
    "read": set(),
    "analyze": _ANALYZE,
    "draft": _ANALYZE | {"create_private_report"},
}
_SCOPE = {
    "read": "This connection can only read saved work. It cannot create Reports or "
    "run new queries. There is no Save As action. Editors with Dataset chat "
    "and a workspace model can choose Reports > New report in EtchBI. For a "
    "supported personal client, Connect an assistant offers eligible editors "
    "a separate token with private Report creation. Ask before switching connections.",
    "analyze": "This connection can also run new analyses with describe_dataset "
    "and analyze_dataset. It cannot save Reports.",
    "draft": "This connection can also analyze Datasets and create private Reports "
    "on request. It cannot publish, share or edit existing Reports.",
}


def catalog(principal: McpPrincipal) -> list[dict[str, Any]]:
    """Display only actions available on this connection, independent of SDK caches."""
    allowed = _EXTRA[principal.access]
    return [
        {**tool, "description": f"{_SCOPE[principal.access]} {tool['description']}"}
        if tool["name"] in {"list_datasets", "fetch_report"}
        else tool
        for tool in TOOLS
    ] + [tool for tool in analysis.TOOLS if tool["name"] in allowed]


_ARGUMENT_HELP = {
    "limit": f"Choose a whole-number limit from 1 to {MAX_LIMIT}.",
    "offset": f"Choose a whole-number offset from 0 to {MAX_OFFSET}.",
    "query": f"Use a text query of at most {MAX_QUERY_LENGTH} characters.",
    "kind": "Use a kind listed by this tool.",
    "dataset_id": "Copy the dataset_id from list_datasets.",
    "id": "Copy the id from search_library.",
    "rate": "Choose numerator and denominator columns from the detail table.",
}


def _parse(name: str, arguments: dict[str, Any] | None) -> _Arguments:
    args = arguments or {}
    prefix = f"Invalid arguments for {name}: "
    if not args.keys() <= _ARGUMENTS[name].model_fields.keys():
        raise InvalidToolArguments(prefix + "Use only the listed fields.")
    # The wire format requires omitted optional arguments and hyphenated IDs.
    # Pydantic also accepts explicit nulls and compact UUIDs by default.
    if None in args.values():
        raise InvalidToolArguments(
            prefix + "Omit unused fields instead of sending null."
        )
    for key in ("id", "dataset_id"):
        if key in args and (
            not isinstance(args[key], str) or not re.fullmatch(_UUID, args[key])
        ):
            raise InvalidToolArguments(prefix + _ARGUMENT_HELP[key])
    try:
        return _ARGUMENTS[name].model_validate(args)
    except ValidationError as exc:
        rules = {
            _ARGUMENT_HELP.get(str(issue["loc"][0]), "Use only the listed fields.")
            for issue in exc.errors(include_input=False)
            if issue["loc"]
        }
        raise InvalidToolArguments(prefix + " ".join(sorted(rules))) from None


def _visual(
    base: str,
    kind: str,
    dataset_id: str,
    item_id: str,
    visual: dict[str, Any],
    units: dict[str, dict[str, str]],
) -> dict[str, Any]:
    rows = visual.get("rows")
    shown = rows[:MAX_ROWS] if isinstance(rows, list) else rows
    columns = (
        list(rows[0])
        if isinstance(rows, list) and rows and isinstance(rows[0], dict)
        else []
    )
    if visual["status"] == "unavailable":
        link = None
    elif kind == "report":
        link = report_link(base, dataset_id, item_id, visual["visual_id"])
    else:
        link = kept_answer_link(base, dataset_id, kind, item_id, visual["visual_id"])
    return {
        **visual,
        "rows": shown,
        "row_count": len(rows) if isinstance(rows, list) else None,
        "rows_truncated": isinstance(rows, list) and len(rows) > MAX_ROWS,
        "units": {name: units[name] for name in columns if name in units},
        "link": link,
    }


async def dispatch(
    principal: McpPrincipal, name: str, arguments: dict[str, Any]
) -> dict:
    if name not in _ARGUMENTS:
        if name not in _EXTRA[principal.access]:
            raise InvalidToolArguments("Unknown tool")
        try:
            return await analysis.dispatch(
                principal, name, arguments, authorize=require_analysis_access
            )
        except analysis.AnalysisError as exc:
            raise InvalidToolArguments(str(exc)) from None
    args = _parse(name, arguments)
    base = get_settings().etchbi_public_app_url

    if isinstance(args, _ListDatasets):
        async with metadata_session() as session:
            return {"datasets": await discovery.list_datasets(session, principal)}

    if isinstance(args, _Search):
        async with metadata_session() as session:
            items, next_offset = await discovery.search(
                session,
                principal,
                query=args.query,
                dataset_id=args.dataset_id,
                kinds=(args.kind,) if args.kind else discovery.KINDS,
                limit=args.limit,
                offset=args.offset,
            )
        for item in items:
            item["link"] = (
                report_link(base, item["dataset_id"], item["id"])
                if item["kind"] == "report"
                else kept_answer_link(
                    base, item["dataset_id"], item["kind"], item["id"]
                )
            )
        return {"items": items, "next_offset": next_offset}

    if isinstance(args, _FetchAnswer):
        kind: str = args.kind
    elif isinstance(args, _FetchReport):
        kind = "report"
    else:
        raise InvalidToolArguments("Unknown tool")
    async with metadata_session() as session:
        item = await discovery.resolve_item(session, principal, kind, args.id)
        layer = await discovery.semantic_layer(session, principal, item["dataset_id"])

    from backend.storage import mcp_refresh

    if isinstance(args, _FetchAnswer):
        result = await mcp_refresh.fetch_answer(principal, args.kind, args.id)
    else:
        result = await mcp_refresh.fetch_report(principal, args.id)
    units = discovery.units_by_name(layer)
    dataset_id, item_id = result["dataset_id"], result["id"]
    visuals = [
        _visual(base, kind, dataset_id, item_id, v, units) for v in result["visuals"]
    ]
    if isinstance(args, _FetchReport) and args.rate is not None:
        try:
            result["rates"] = [rates.from_report(visuals, args.rate)]
        except rates.RateUnavailable as exc:
            raise InvalidToolArguments(str(exc)) from None
    return to_jsonable_python(
        {
            **result,
            "kind": kind,
            "dataset": item["dataset"],
            "link": (
                report_link(base, dataset_id, item_id)
                if kind == "report"
                else kept_answer_link(base, dataset_id, kind, item_id)
            ),
            "visuals": visuals,
        }
    )
