from __future__ import annotations

import copy
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.agents.answer_loop import ANSWER_VISUAL_SCHEMA, VISUALS_GUIDE
from backend.agents.answer_loop import CHART_SCHEMA as CHART_REQUEST_PROPERTY
from backend.agents.chat_clients import build_chat_client_for
from backend.agents.model_config import ModelConfig, resolve_model_config
from backend.agents.openai_compat_client import OpenAICompatChatClient
from backend.agents.runtime import AgentRole
from backend.context.answer_context import answer_dataset_knowledge
from backend.context.history import (
    HistorySql,
    HistoryTurn,
    render_history_messages,
)
from backend.context.knowledge import (
    AuthorizedDatasetKnowledge,
    compile_dataset_knowledge,
)
from backend.context.sql_instructions import answer_instructions
from backend.evaluation.arms.observation import (
    asked_trailing_question,
)
from backend.evaluation.arms.references import SupportsQueryExecutor, _json_safe_rows
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ArmTelemetry,
    ExecutedResult,
    TurnKind,
)
from backend.models.skill_loader import ANSWER_INSTRUCTIONS_VERSIONS
from backend.query.dialect import Dialect
from backend.query.pool import CustomerPool
from backend.shared.config import get_settings
from backend.shared.errors import CustomerDBQueryError
from backend.shared.jsonable import json_safe
from backend.storage import datasets as storage_datasets
from backend.widgets.from_result import widget_from_result

logger = logging.getLogger(__name__)


CONTROL_PROMPT_VERSION = "control-v1"
#: The direct model with only the table's column names and types, no semantic
#: layer (Phase B evidence): what a bare Postgres connector gives the model.
BARE_PROMPT_VERSION = "bare-v1"
#: The control prompt plus a request for one self-contained HTML visual: the
#: direct model as a reader would meet it, for the blind proof-set review
#: (AV-1). Only this version offers `visual_html` on the submit tools.
PRESENT_PROMPT_VERSION = "present-v1"
#: EtchBI's own answer instructions (`answer-v2`) plus the same visual request:
#: separates what EtchBI's instructions do to an answer from what its rendering
#: does (AV-1 follow-up).
PRESENT_ANSWER_PROMPT_VERSION = "present-answer-v2"
#: The candidate answer instructions (`answer-v3`, a narrative with visuals
#: placed in it) with visuals the model places inside its text, not one page
#: under it.
PRESENT_INLINE_PROMPT_VERSION = "present-answer-v3"
#: The architecture spike (A2): the same answer-v3 narrative, but each visual is
#: a query plus EtchBI's chart request, drawn by EtchBI's own widget builder and
#: renderers instead of model-written HTML.
PRESENT_BLOCKS_PROMPT_VERSION = "present-answer-v3-blocks"
#: Version 4 introduced visual evidence for each analytical explanation.
PRESENT_EXPLANATION_BLOCKS_PROMPT_VERSION = "present-answer-v4-blocks"
#: Every presentation version, and the instructions it adds the visual to.
PRESENT_BASES = {
    PRESENT_PROMPT_VERSION: "control-v1",
    PRESENT_ANSWER_PROMPT_VERSION: "answer-v2",
    PRESENT_INLINE_PROMPT_VERSION: "answer-v3",
    PRESENT_BLOCKS_PROMPT_VERSION: "answer-v3",
    PRESENT_EXPLANATION_BLOCKS_PROMPT_VERSION: "answer-v4",
}
#: The presentation versions whose visuals sit inside the answer's text.
INLINE_VISUAL_VERSIONS = frozenset(
    {
        PRESENT_INLINE_PROMPT_VERSION,
        PRESENT_BLOCKS_PROMPT_VERSION,
        PRESENT_EXPLANATION_BLOCKS_PROMPT_VERSION,
    }
)
#: The inline versions whose visuals are EtchBI chart requests, not HTML.
BLOCK_VISUAL_VERSIONS = frozenset(
    {PRESENT_BLOCKS_PROMPT_VERSION, PRESENT_EXPLANATION_BLOCKS_PROMPT_VERSION}
)
INSTRUCTIONS_VERSIONS = (
    CONTROL_PROMPT_VERSION,
    BARE_PROMPT_VERSION,
    *PRESENT_BASES,
    *ANSWER_INSTRUCTIONS_VERSIONS,
)
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"

CONTROL_PROMPT = """You are a data analyst with read-only SQL access to one \
PostgreSQL table, described below.
Your task is to answer the user's analytical question accurately and concisely, \
backed by SQL queries executed against the dataset.

Guidelines:
1. Query with run_sql as many times as you need to inspect schema, verify values, \
and compute the requested metrics.
2. Always write standard PostgreSQL queries. Use the table exactly as named in the \
dataset description.
3. For question tasks, when you have computed the answer, call submit_answer with \
your answer in markdown and the single SQL query whose result supports it.
4. For report tasks, call submit_report with one entry per requested view, including \
the view title, the SQL for that view, and a one-sentence reading of the findings.
5. Base all numerical claims strictly on the results returned by your SQL queries. \
Do not extrapolate, invent numbers, or guess unobserved metrics."""

PRESENT_ADDENDUM = """Presenting your answer:
With your answer, return `visual_html`: one self-contained HTML page that \
presents the answer visually for a business reader. Build it only from the rows \
your queries returned, with the data written into the page. You may load \
Chart.js 4 from https://cdnjs.cloudflare.com and nothing else: no other network \
requests, no external images or fonts. For a report, one page presents all of \
its views."""

INLINE_PRESENT_ADDENDUM = """Presenting your answer:
Your answer is shown as a page: your markdown, with your visuals drawn exactly \
where you place them. To place a visual, put `[[visual:<id>]]` on a line of its \
own in `answer_markdown`, right after the sentence it supports, and return the \
visual in `visuals` with the same id and the query whose rows it shows. Ids \
are short lowercase words with no digits ("trend", "by-site"). Every answer \
has its answer visual, with the id `answer` and your main query as its query, \
placed right after the finding; add others only where the story needs them.
Each visual is one self-contained HTML document built only from rows your \
queries returned, with the data written into it. You may load Chart.js 4 from \
https://cdnjs.cloudflare.com and nothing else: no other network requests, no \
external images or fonts. A visual sits inside the text, so it has no page \
title, background, card frame or summary sentence of its own: at most a short \
label saying what it shows, then the chart, in the system sans-serif font. Let \
it fill the width and keep it about 240 to 360 pixels tall.
For a report, return each view's chart in that view's `visual_html`."""

#: The product's own visual instructions (`answer_loop.VISUALS_GUIDE`), so the
#: direct setup is offered what EtchBI's `submit_answer` offers.
BLOCKS_PRESENT_ADDENDUM = (
    "Presenting your answer:\n"
    "Your answer is shown as your markdown, with your visuals drawn by EtchBI "
    "exactly where you place them.\n"
    f"{VISUALS_GUIDE}\n"
    "For a report, give each view a `chart` request for its query."
)

# Freeze the old guide for repeatable v3 comparisons as the product evolves.
V3_VISUALS_GUIDE = (
    (Path(__file__).parent / "prompts" / "answer-v3-visuals.md")
    .read_text(encoding="utf-8")
    .strip()
)
V3_BLOCKS_PRESENT_ADDENDUM = (
    "Presenting your answer:\n"
    "Your answer is shown as your markdown, with your visuals drawn by EtchBI "
    "exactly where you place them.\n"
    f"{V3_VISUALS_GUIDE}\n"
    "For a report, give each view a `chart` request for its query."
)


class InstructionsError(ValueError):
    """The requested instructions version cannot be loaded."""


def _column_pairs(
    columns: object, *, type_keys: tuple[str, ...]
) -> list[tuple[str, str]]:
    """The `(name, type)` of each usable column; nothing else is read from it."""
    if not isinstance(columns, list):
        return []
    pairs: list[tuple[str, str]] = []
    for column in columns:
        if not isinstance(column, dict):
            continue
        name = column.get("name")
        data_type = next(
            (column.get(key) for key in type_keys if column.get(key)), None
        )
        if isinstance(name, str) and name and isinstance(data_type, str) and data_type:
            pairs.append((name, data_type))
    return pairs


def bare_dataset_section(knowledge: AuthorizedDatasetKnowledge) -> str:
    """The table and its column names and types, and nothing else.

    Profiling supplies the columns; the semantic layer's names and types are
    the fallback. Descriptions, profile values and every other fact stay out.
    """
    pairs = _column_pairs(
        knowledge.profiling.get("columns"), type_keys=("data_type",)
    ) or _column_pairs(
        knowledge.semantic_layer.get("columns"), type_keys=("type", "data_type")
    )
    if not pairs:
        raise ValueError(
            f"Dataset {knowledge.dataset_id} has no column names and types "
            "for the bare arm"
        )
    lines = [f"Table: {knowledge.relation_ref}", "Columns:"]
    lines.extend(f"- {name} ({data_type})" for name, data_type in pairs)
    return "\n".join(lines)


def instructions_path(version: str, *, skills_dir: Path | None = None) -> Path:
    base = skills_dir if skills_dir is not None else SKILLS_DIR
    # answer-v2 -> skills/answer/v2.md
    role, _, number = version.rpartition("-")
    return base / role / f"{number}.md"


def load_instructions(
    version: str,
    *,
    skills_dir: Path | None = None,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    """The instructions text for `--instructions <version>`.

    `control-v1` is the 1 KB prompt in this module; `answer-v1` and `answer-v2`
    are the skill files `backend/skills/answer/v1.md` and `v2.md`, which must
    exist.
    """
    if version in (CONTROL_PROMPT_VERSION, BARE_PROMPT_VERSION):
        return CONTROL_PROMPT.replace(
            "standard PostgreSQL", dialect.adapter.instructions.CONTROL_LANGUAGE
        ).replace("PostgreSQL table", f"{dialect.label} table")
    if version in PRESENT_BASES:
        base = load_instructions(
            PRESENT_BASES[version], skills_dir=skills_dir, dialect=dialect
        )
        if version == PRESENT_BLOCKS_PROMPT_VERSION:
            addendum = V3_BLOCKS_PRESENT_ADDENDUM
        elif version in BLOCK_VISUAL_VERSIONS:
            addendum = BLOCKS_PRESENT_ADDENDUM
        elif version in INLINE_VISUAL_VERSIONS:
            addendum = INLINE_PRESENT_ADDENDUM
        else:
            addendum = PRESENT_ADDENDUM
        return f"{base}\n\n{addendum}"
    if version not in ANSWER_INSTRUCTIONS_VERSIONS:
        raise InstructionsError(
            f"Unknown instructions version {version!r}; "
            f"expected one of {', '.join(INSTRUCTIONS_VERSIONS)}."
        )
    path = instructions_path(version, skills_dir=skills_dir)
    if not path.is_file():
        raise InstructionsError(
            f"Instructions {version!r} need {path}, which does not exist. "
            "Write the answer instructions file first or run with "
            f"--instructions {CONTROL_PROMPT_VERSION}."
        )
    text = path.read_text(encoding="utf-8").strip()
    if text.startswith("---"):
        # The YAML front matter describes the file; the model needs the body.
        _, _, body = text[3:].partition("\n---")
        text = body.strip()
    if not text:
        raise InstructionsError(f"Instructions file {path} is empty.")
    return answer_instructions(text, dialect)


RUN_SQL_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "run_sql",
        "description": "Run a read-only SQL query against the customer dataset.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "The PostgreSQL query to execute.",
                    },
                    "purpose": {
                        "type": "string",
                        "description": "Brief explanation of the query's purpose.",
                    },
                },
                "required": ["sql", "purpose"],
            }
        },
    }
}


def _run_sql_tool(dialect: Dialect) -> dict[str, Any]:
    tool = copy.deepcopy(RUN_SQL_TOOL)
    sql = tool["toolSpec"]["inputSchema"]["json"]["properties"]["sql"]
    sql["description"] = f"The {dialect.label} query to execute."
    return tool


SUBMIT_ANSWER_TOOL = {
    "toolSpec": {
        "name": "submit_answer",
        "description": "Submit your final analytical answer and supporting SQL query.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "answer_markdown": {
                        "type": "string",
                        "description": "Your markdown answer.",
                    },
                    "sql": {
                        "type": "string",
                        "description": (
                            "The primary SQL query that supports this answer."
                        ),
                    },
                },
                "required": ["answer_markdown", "sql"],
            }
        },
    }
}

SUBMIT_REPORT_TOOL = {
    "toolSpec": {
        "name": "submit_report",
        "description": "Submit the views for a requested report.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "views": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "sql": {"type": "string"},
                                "reading": {"type": "string"},
                            },
                            "required": ["title", "sql", "reading"],
                        },
                    }
                },
                "required": ["views"],
            }
        },
    }
}


VISUAL_HTML_PROPERTY: dict[str, Any] = {
    "type": "string",
    "description": (
        "One self-contained HTML page presenting the answer visually, built only "
        "from the rows your queries returned."
    ),
}


def _present_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """A copy of a submit tool that also requires `visual_html`."""
    copied = copy.deepcopy(tool)
    schema = copied["toolSpec"]["inputSchema"]["json"]
    schema["properties"]["visual_html"] = dict(VISUAL_HTML_PROPERTY)
    schema["required"] = [*schema["required"], "visual_html"]
    return copied


VISUALS_PROPERTY: dict[str, Any] = {
    "type": "array",
    "description": (
        "The visuals placed in answer_markdown with [[visual:<id>]], each one "
        "self-contained HTML document. The first is the answer visual, id `answer`."
    ),
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "sql": {
                "type": "string",
                "description": "The query whose rows this visual shows.",
            },
            "html": {"type": "string"},
        },
        "required": ["id", "sql", "html"],
    },
}

VIEW_VISUAL_PROPERTY: dict[str, Any] = {
    "type": "string",
    "description": "The view's chart: one self-contained HTML document.",
}


REPORT_TITLE_PROPERTY: dict[str, Any] = {
    "type": "string",
    "description": "The report's name, shown above its views.",
}


def _inline_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """A copy of a submit tool whose visuals sit inside the answer.

    An answer takes its `visuals`, placed by id in its markdown; a report
    takes an optional name, and each view its own required `visual_html`.
    """
    copied = copy.deepcopy(tool)
    schema = copied["toolSpec"]["inputSchema"]["json"]
    if "views" in schema["properties"]:
        schema["properties"]["title"] = dict(REPORT_TITLE_PROPERTY)
        view = schema["properties"]["views"]["items"]
        view["properties"]["visual_html"] = dict(VIEW_VISUAL_PROPERTY)
        view["required"] = [*view["required"], "visual_html"]
    else:
        schema["properties"]["visuals"] = copy.deepcopy(VISUALS_PROPERTY)
        schema["required"] = [*schema["required"], "visuals"]
    return copied


BLOCKS_PROPERTY: dict[str, Any] = {
    "type": "array",
    "description": (
        "The visuals placed in answer_markdown with [[visual:<id>]]: each a query "
        "and a chart request. The visual with id `answer` is the answer visual."
    ),
    "items": copy.deepcopy(ANSWER_VISUAL_SCHEMA),
}


def _blocks_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """A copy of a submit tool whose visuals are queries with chart requests.

    An answer takes its required `visuals`; a report takes an optional name,
    and each view a `chart` request for its own query.
    """
    copied = copy.deepcopy(tool)
    schema = copied["toolSpec"]["inputSchema"]["json"]
    if "views" in schema["properties"]:
        schema["properties"]["title"] = dict(REPORT_TITLE_PROPERTY)
        view = schema["properties"]["views"]["items"]
        view["properties"]["chart"] = copy.deepcopy(CHART_REQUEST_PROPERTY)
    else:
        schema["properties"]["visuals"] = copy.deepcopy(BLOCKS_PROPERTY)
        schema["required"] = [*schema["required"], "visuals"]
    return copied


def _answer_blocks(raw: Any) -> list[dict[str, Any]]:
    """The well-formed `{id, sql, title, chart}` visuals of a submitted answer."""
    if not isinstance(raw, list):
        return []
    blocks = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        visual_id, sql = item.get("id"), item.get("sql")
        if isinstance(visual_id, str) and isinstance(sql, str) and sql.strip():
            title = item.get("title")
            chart = item.get("chart")
            blocks.append(
                {
                    "id": visual_id.strip(),
                    "sql": sql,
                    "title": title if isinstance(title, str) else None,
                    "chart": chart if isinstance(chart, dict) else None,
                }
            )
    return blocks


async def _draw_blocks(
    blocks: list[dict[str, Any]],
    *,
    pool: SupportsQueryExecutor,
    ws_id: uuid.UUID,
    conn_id: uuid.UUID,
    ds_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Run each visual's query and build its widget as the product would.

    Each block gains `spec` (the widget `widget_from_result` builds, or `None`),
    `rows` (the result, capped, for the renderer's never-blank fallback) and
    `error` (the query's failure, if any).
    """
    drawn = []
    for block in blocks:
        entry = dict(block)
        try:
            res = await pool.execute(
                ws_id, conn_id, block["sql"], purpose=BLOCK_PURPOSE, dataset_id=ds_id
            )
        except Exception as exc:  # noqa: BLE001 - recorded on the block, never raised
            entry.update(spec=None, rows=[], error=str(exc))
        else:
            spec = widget_from_result(res.rows, block.get("chart"), block.get("title"))
            entry.update(
                spec=json_safe(spec) if spec is not None else None,
                rows=_json_safe_rows(res.rows[:500]),
                error=None,
            )
        drawn.append(entry)
    return drawn


def _view_visual_id(index: int) -> str:
    """`view-a`, `view-b`…: no digits, so no number checker reads one."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("a") + rest) + letters
    return f"view-{letters}"


def _answer_visuals(raw: Any) -> list[dict[str, str]]:
    """The well-formed `{id, sql, html}` visuals of a submitted answer."""
    if not isinstance(raw, list):
        return []
    visuals = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        visual_id, html = item.get("id"), item.get("html")
        if isinstance(visual_id, str) and isinstance(html, str) and html.strip():
            sql = item.get("sql")
            visuals.append(
                {
                    "id": visual_id.strip(),
                    "sql": sql if isinstance(sql, str) else "",
                    "html": html,
                }
            )
    return visuals


async def build_control_dependencies(
    dataset_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> tuple[
    AuthorizedDatasetKnowledge, CustomerPool, OpenAICompatChatClient, ModelConfig
]:
    """Knowledge, pool, chat and resolved model config for one workspace's dataset."""
    stored = await storage_datasets.get(workspace_id, dataset_id)
    if not stored:
        raise ValueError(f"Dataset {dataset_id} not found in workspace {workspace_id}")

    knowledge = answer_dataset_knowledge(
        workspace_id,
        stored,
        storage_datasets.build_semantic_layer_etag(
            schema_version=stored.schema_version,
            semantic_layer=stored.semantic_layer,
        ),
    )
    pool = CustomerPool()
    config = await resolve_model_config(workspace_id)
    chat = build_chat_client_for(config, AgentRole.INSIGHT)
    return knowledge, pool, chat, config


HISTORY_PURPOSE = "control_arm_history"
BLOCK_PURPOSE = "control_arm_visual"


@dataclass
class _TurnResult:
    kind: TurnKind
    completed: bool = False
    answer_text: str | None = None
    designated_sql: list[str] = field(default_factory=list)
    view_titles: list[str] = field(default_factory=list)
    readings: list[str] = field(default_factory=list)
    explored: list[ExecutedResult] = field(default_factory=list)
    visual_html: str | None = None
    visuals: list[dict[str, Any]] | None = None
    error: str | None = None
    telemetry: ArmTelemetry = field(default_factory=ArmTelemetry)


async def _run_turn(
    *,
    kind: TurnKind,
    system: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    chat: OpenAICompatChatClient,
    pool: SupportsQueryExecutor,
    ws_id: uuid.UUID,
    conn_id: uuid.UUID,
    ds_id: uuid.UUID,
    session_id: str,
    max_calls: int,
    reasoning_effort: str,
    dialect: Dialect,
    present: bool = False,
    inline: bool = False,
    blocks: bool = False,
) -> _TurnResult:
    submit = SUBMIT_REPORT_TOOL if kind == "report" else SUBMIT_ANSWER_TOOL
    if blocks:
        submit = _blocks_tool(submit)
    elif inline:
        submit = _inline_tool(submit)
    elif present:
        submit = _present_tool(submit)
    tools = [_run_sql_tool(dialect), submit]
    tool_config = {"tools": tools}

    result = _TurnResult(kind=kind)
    telemetry = result.telemetry
    start_time = time.perf_counter()
    successful_queries: list[str] = []

    for _call_idx in range(max_calls):
        try:
            completion = await chat.complete(
                system=system,
                messages=messages,
                tool_config=tool_config,
                # The same effort EtchBI runs at, so the arms stay comparable.
                reasoning_effort=reasoning_effort,
                session_id=session_id,
            )
        except Exception as exc:
            logger.exception("Control arm chat completion failed: %s", exc)
            result.error = str(exc)
            break

        # Accumulate telemetry
        telemetry.model_calls += 1
        toks = completion.tokens if isinstance(completion.tokens, dict) else {}
        telemetry.input_tokens += int(toks.get("input", toks.get("input_tokens")) or 0)
        telemetry.output_tokens += int(
            toks.get("output", toks.get("output_tokens")) or 0
        )
        telemetry.cache_read_tokens += int(
            toks.get("cache_read", toks.get("cache_read_tokens")) or 0
        )

        if completion.cost_usd is not None:
            telemetry.reported_cost_usd += float(completion.cost_usd)
        else:
            telemetry.unknown_cost_calls += 1

        # Check for tool calls
        if not completion.tool_calls:
            # Model ended turn without tool calls
            result.answer_text = completion.text
            result.designated_sql = (
                [successful_queries[-1]] if successful_queries else []
            )
            result.completed = False
            break

        # Check for submit tool calls
        submit_call = next(
            (
                tc
                for tc in completion.tool_calls
                if tc.name in ("submit_answer", "submit_report")
            ),
            None,
        )

        if submit_call is not None:
            visual = submit_call.input.get("visual_html")
            if present and isinstance(visual, str) and visual.strip():
                result.visual_html = visual
            if submit_call.name == "submit_answer":
                result.answer_text = str(submit_call.input.get("answer_markdown") or "")
                if blocks:
                    result.visuals = await _draw_blocks(
                        _answer_blocks(submit_call.input.get("visuals")),
                        pool=pool,
                        ws_id=ws_id,
                        conn_id=conn_id,
                        ds_id=ds_id,
                    )
                elif inline:
                    result.visuals = _answer_visuals(submit_call.input.get("visuals"))
                sql = str(submit_call.input.get("sql") or "")
                result.designated_sql = [sql] if sql else []
                result.completed = True
            elif submit_call.name == "submit_report":
                views = submit_call.input.get("views") or []
                result.designated_sql = [str(v.get("sql") or "") for v in views]
                result.view_titles = [str(v.get("title") or "") for v in views]
                result.readings = [str(v.get("reading") or "") for v in views]
                readings = [
                    f"### {v.get('title', '')}\n{v.get('reading', '')}" for v in views
                ]
                if blocks:
                    # Each view is drawn from its own query and chart request.
                    view_blocks = []
                    for index, view in enumerate(views):
                        sql = str(view.get("sql") or "")
                        if not sql.strip():
                            continue
                        visual_id = _view_visual_id(index)
                        chart = view.get("chart")
                        view_blocks.append(
                            {
                                "id": visual_id,
                                "sql": sql,
                                "title": str(view.get("title") or "") or None,
                                "chart": chart if isinstance(chart, dict) else None,
                            }
                        )
                        readings[index] += f"\n\n[[visual:{visual_id}]]"
                    result.visuals = await _draw_blocks(
                        view_blocks,
                        pool=pool,
                        ws_id=ws_id,
                        conn_id=conn_id,
                        ds_id=ds_id,
                    )
                    title = submit_call.input.get("title")
                    if isinstance(title, str) and title.strip():
                        readings.insert(0, f"## {title.strip()}")
                elif inline:
                    # Each view's chart goes under its Reading, as on a report.
                    result.visuals = []
                    for index, view in enumerate(views):
                        html = view.get("visual_html")
                        if isinstance(html, str) and html.strip():
                            visual_id = _view_visual_id(index)
                            result.visuals.append({"id": visual_id, "html": html})
                            readings[index] += f"\n\n[[visual:{visual_id}]]"
                    title = submit_call.input.get("title")
                    if isinstance(title, str) and title.strip():
                        readings.insert(0, f"## {title.strip()}")
                result.answer_text = "\n\n".join(readings)
                result.completed = True
            break

        # Otherwise assistant turn
        assistant_blocks: list[dict[str, Any]] = []
        if completion.text:
            assistant_blocks.append({"text": completion.text})
        for tc in completion.tool_calls:
            assistant_blocks.append(
                {
                    "toolUse": {
                        "toolUseId": tc.tool_use_id,
                        "name": tc.name,
                        "input": tc.input,
                    }
                }
            )
        messages.append({"role": "assistant", "content": assistant_blocks})

        # Process user tool results
        user_blocks: list[dict[str, Any]] = []
        for tc in completion.tool_calls:
            if tc.name == "run_sql":
                sql = str(tc.input.get("sql") or "")
                purpose = "control_arm"
                try:
                    res = await pool.execute(
                        ws_id, conn_id, sql, purpose=purpose, dataset_id=ds_id
                    )
                    successful_queries.append(sql)
                    capped_rows = _json_safe_rows(res.rows[:200])
                    if all(seen.sql != sql for seen in result.explored):
                        result.explored.append(
                            ExecutedResult(
                                sql=sql,
                                rows=capped_rows,
                                row_count=len(res.rows),
                                truncated=len(res.rows) > 200,
                            )
                        )
                    result_json = {
                        "row_count": len(res.rows),
                        "truncated": len(res.rows) > 200,
                        "rows": capped_rows,
                    }
                except CustomerDBQueryError as exc:
                    result_json = {"error": str(exc)}
                except Exception as exc:
                    result_json = {"error": str(exc)}

                user_blocks.append(
                    {
                        "toolResult": {
                            "toolUseId": tc.tool_use_id,
                            "content": [{"json": result_json}],
                        }
                    }
                )
            else:
                user_blocks.append(
                    {
                        "toolResult": {
                            "toolUseId": tc.tool_use_id,
                            "content": [
                                {"json": {"error": f"Unknown tool: {tc.name}"}}
                            ],
                        }
                    }
                )

        messages.append({"role": "user", "content": user_blocks})

    telemetry.latency_ms = int((time.perf_counter() - start_time) * 1000)

    # Fallback if loop exhausted without submit
    if not result.completed and not result.answer_text and successful_queries:
        result.designated_sql = [successful_queries[-1]]
    return result


async def _history_turn(
    question: str,
    turn: _TurnResult,
    *,
    pool: SupportsQueryExecutor,
    ws_id: uuid.UUID,
    conn_id: uuid.UUID,
    ds_id: uuid.UUID,
) -> HistoryTurn:
    """The finished turn as history: the answer, its SQL, and the SQL's rows.

    The designated SQL is re-run through the same pool to get the rows; the
    turn's tool calls and intermediate results are not carried over.
    """
    queries: list[HistorySql] = []
    for index, sql in enumerate(turn.designated_sql):
        if not sql:
            continue
        title = reading = None
        if turn.kind == "report":
            title = turn.view_titles[index] if index < len(turn.view_titles) else ""
            reading = turn.readings[index] if index < len(turn.readings) else ""
        try:
            res = await pool.execute(
                ws_id, conn_id, sql, purpose=HISTORY_PURPOSE, dataset_id=ds_id
            )
            queries.append(
                HistorySql(
                    sql=sql,
                    rows=_json_safe_rows(res.rows[:50]),
                    row_count=len(res.rows),
                    title=title,
                    reading=reading,
                )
            )
        except Exception as exc:
            queries.append(
                HistorySql(sql=sql, title=title, reading=reading, error=str(exc))
            )
    return HistoryTurn(
        question=question,
        answer_markdown="" if turn.kind == "report" else (turn.answer_text or ""),
        queries=queries,
    )


async def run_control_case(
    scenario: ArmScenario,
    *,
    chat: OpenAICompatChatClient,
    pool: SupportsQueryExecutor,
    knowledge: AuthorizedDatasetKnowledge | None = None,
    rep: int = 1,
    max_calls: int = 20,
    instructions_version: str = CONTROL_PROMPT_VERSION,
    skills_dir: Path | None = None,
    reasoning_effort: str | None = None,
) -> ArmObservation:
    ws_id = uuid.UUID(scenario.dataset.workspace_id)
    conn_id = uuid.UUID(scenario.dataset.connection_id)
    ds_id = uuid.UUID(scenario.dataset.dataset_id)

    if knowledge is None:
        knowledge, _, _, _ = await build_control_dependencies(ds_id, ws_id)
    knowledge.assert_scope()
    if knowledge.workspace_id != str(ws_id) or knowledge.dataset_id != str(ds_id):
        raise ValueError("Control knowledge does not match the scenario Dataset.")
    if knowledge.connection_id is not None and knowledge.connection_id != conn_id:
        raise ValueError("Scenario connection does not match the stored Dataset.")
    dialect = knowledge.dialect
    if dialect is not scenario.dataset.engine:
        raise ValueError("Scenario engine does not match the stored Dataset.")

    instructions = load_instructions(
        instructions_version, skills_dir=skills_dir, dialect=dialect
    )
    # None keeps the install effort; the benchmark passes the workspace's own.
    effort = (
        reasoning_effort
        if reasoning_effort is not None
        else get_settings().etchbi_opper_reasoning_effort
    )

    questions = scenario.all_turns
    kinds = scenario.kinds_by_turn
    session_id = str(uuid.uuid4())

    history: list[HistoryTurn] = []
    turn_results: list[_TurnResult] = []
    error_msg: str | None = None

    for index, (question, kind) in enumerate(zip(questions, kinds, strict=True)):
        if instructions_version == BARE_PROMPT_VERSION:
            dataset_text = bare_dataset_section(knowledge)
        else:
            capsule = compile_dataset_knowledge(
                question, knowledge, allow_incomplete=True
            )
            dataset_text = f"{capsule.content}\nTable: {knowledge.relation_ref}"
        system = [{"text": f"{instructions}\n\n# Dataset\n{dataset_text}"}]
        messages = [
            *render_history_messages(history),
            {"role": "user", "content": [{"text": question}]},
        ]
        turn = await _run_turn(
            kind=kind,
            system=system,
            messages=messages,
            chat=chat,
            pool=pool,
            ws_id=ws_id,
            conn_id=conn_id,
            ds_id=ds_id,
            session_id=session_id,
            max_calls=max_calls,
            reasoning_effort=effort,
            dialect=dialect,
            present=instructions_version in PRESENT_BASES,
            inline=instructions_version in INLINE_VISUAL_VERSIONS,
            blocks=instructions_version in BLOCK_VISUAL_VERSIONS,
        )
        turn_results.append(turn)
        is_final = index == len(questions) - 1
        if is_final:
            break
        if not turn.completed:
            error_msg = turn.error or (
                f"turn {index + 1} of {len(questions)} did not complete"
            )
            break
        history.append(
            await _history_turn(
                question, turn, pool=pool, ws_id=ws_id, conn_id=conn_id, ds_id=ds_id
            )
        )

    last = turn_results[-1]
    telemetry = ArmTelemetry()
    for turn in turn_results:
        telemetry.latency_ms += turn.telemetry.latency_ms
        telemetry.model_calls += turn.telemetry.model_calls
        telemetry.input_tokens += turn.telemetry.input_tokens
        telemetry.output_tokens += turn.telemetry.output_tokens
        telemetry.cache_read_tokens += turn.telemetry.cache_read_tokens
        telemetry.reported_cost_usd += turn.telemetry.reported_cost_usd
        telemetry.unknown_cost_calls += turn.telemetry.unknown_cost_calls

    completed = last.completed and len(turn_results) == len(questions)
    return ArmObservation(
        arm="control",
        instructions_version=instructions_version,
        scenario_id=scenario.scenario_id,
        rep=rep,
        completed=completed,
        answer_text=last.answer_text,
        designated_sql=last.designated_sql,
        explored_results=last.explored,
        view_titles=last.view_titles,
        asked_question=asked_trailing_question(last.answer_text, last.designated_sql),
        waited_for_agreement=False,
        controls_created=None,
        widget_comparison=None,
        error=error_msg or last.error,
        conversation_id=None,
        visual_html=last.visual_html,
        visuals=last.visuals,
        telemetry=telemetry,
        turn_telemetry=(
            [turn.telemetry for turn in turn_results] if len(questions) > 1 else []
        ),
    )
