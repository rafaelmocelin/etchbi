from __future__ import annotations

import logging
import time
import uuid
from datetime import date
from typing import Any, Protocol

import httpx
import sqlalchemy as sa

from backend.evaluation.arms.observation import (
    asked_trailing_question,
)
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ArmTelemetry,
    ExecutedResult,
)
from backend.models.schema import (
    Dataset,
    conversation_turns_table,
    dashboards_table,
    datasets_table,
    llm_calls_table,
    pins_table,
)
from backend.query.breakdown_slots import fill_breakdown
from backend.query.dialect import Dialect
from backend.query.period_slots import (
    PeriodSlotError,
    fill_slots,
    parse_period_spec,
    resolve_window,
    slots_in,
)
from backend.shared.db import metadata_session

logger = logging.getLogger(__name__)


class EtchBIReader(Protocol):
    async def latest_turn(
        self, conversation_id: uuid.UUID
    ) -> dict[str, Any] | None: ...
    async def report_views(
        self, conversation_id: uuid.UUID
    ) -> list[dict[str, str]]: ...
    async def control_count(self, conversation_id: uuid.UUID) -> int: ...
    async def llm_totals(self, conversation_id: uuid.UUID) -> dict[str, Any]: ...


class EtchBIMetadataReader:
    """Live reader executing async read-only queries against the metadata database."""

    async def latest_turn(self, conversation_id: uuid.UUID) -> dict[str, Any] | None:
        async with metadata_session() as session:
            stmt = (
                sa.select(conversation_turns_table)
                .where(
                    conversation_turns_table.c.conversation_id == conversation_id,
                    conversation_turns_table.c.role == "assistant",
                )
                .order_by(conversation_turns_table.c.sequence.desc())
                .limit(1)
            )
            res = await session.execute(stmt)
            row = res.mappings().one_or_none()
            return dict(row) if row else None

    async def report_views(self, conversation_id: uuid.UUID) -> list[dict[str, str]]:
        """The conversation's report views in layout order (rows, then columns).

        `executed_sql` is the view's SQL as it runs for the report's default
        period: the slots filled by the same `period_slots` code the tile-data
        route uses. A view without slots runs as written. `reading` is the view's
        Reading.
        """
        async with metadata_session() as session:
            dash_row = (
                (
                    await session.execute(
                        sa.select(dashboards_table)
                        .where(
                            dashboards_table.c.authoring_conversation_id
                            == conversation_id,
                            dashboards_table.c.soft_deleted_at.is_(None),
                        )
                        .order_by(dashboards_table.c.created_at.desc())
                        .limit(1)
                    )
                )
                .mappings()
                .one_or_none()
            )
            if dash_row is None or not isinstance(dash_row.get("layout"), list):
                return []

            pin_ids: list[uuid.UUID] = []
            for tile in sorted(
                (t for t in dash_row["layout"] if isinstance(t, dict)),
                key=lambda t: (t.get("y", 0), t.get("x", 0)),
            ):
                try:
                    pin_ids.append(uuid.UUID(str(tile["i"])))
                except (KeyError, ValueError):
                    continue
            if not pin_ids:
                return []
            pin_res = await session.execute(
                sa.select(pins_table).where(
                    pins_table.c.id.in_(pin_ids),
                    pins_table.c.workspace_id == dash_row["workspace_id"],
                    pins_table.c.dataset_id == dash_row["dataset_id"],
                    pins_table.c.soft_deleted_at.is_(None),
                )
            )
            pins_by_id = {row["id"]: row for row in pin_res.mappings().all()}
            source = (
                await session.execute(
                    sa.select(
                        datasets_table.c.latest_data_date,
                        Dataset.engine.label("engine"),
                    ).where(
                        datasets_table.c.id == dash_row["dataset_id"],
                        datasets_table.c.workspace_id == dash_row["workspace_id"],
                    )
                )
            ).one()

        controls = dash_row.get("controls")
        controls_period = controls.get("period") if isinstance(controls, dict) else None
        views: list[dict[str, str]] = []
        for pid in pin_ids:
            pin = pins_by_id.get(pid)
            if pin is None:
                continue
            sql = str(pin.get("sql") or "")
            views.append(
                {
                    "title": str(pin.get("title") or ""),
                    "sql": sql,
                    "executed_sql": _executed_sql(
                        sql,
                        controls_period or pin.get("period_default"),
                        source.latest_data_date,
                        breakdown=pin.get("breakdown"),
                        dialect=Dialect.of(source),
                    ),
                    "reading": str(pin.get("prose") or ""),
                }
            )
        return views

    async def control_count(self, conversation_id: uuid.UUID) -> int:
        """Filters and parameters on the report. Its Period control is the default
        every report has, so it is never counted as an extra control."""
        async with metadata_session() as session:
            stmt = (
                sa.select(dashboards_table.c.controls)
                .where(
                    dashboards_table.c.authoring_conversation_id == conversation_id,
                    dashboards_table.c.soft_deleted_at.is_(None),
                )
                .order_by(dashboards_table.c.created_at.desc())
                .limit(1)
            )
            res = await session.execute(stmt)
            val = res.scalar_one_or_none()
            if isinstance(val, list):
                return len(val)
            if isinstance(val, dict):
                return sum(
                    len(val[key])
                    for key in ("filters", "parameters")
                    if isinstance(val.get(key), list)
                )
            return 0

    async def llm_totals(self, conversation_id: uuid.UUID) -> dict[str, Any]:
        async with metadata_session() as session:
            stmt = sa.select(
                sa.func.count(llm_calls_table.c.id).label("model_calls"),
                sa.func.coalesce(
                    sa.func.sum(llm_calls_table.c.cost_usd_reported), 0.0
                ).label("reported_cost_usd"),
                sa.func.coalesce(
                    sa.func.sum(llm_calls_table.c.prompt_token_count), 0
                ).label("input_tokens"),
                sa.func.coalesce(
                    sa.func.sum(llm_calls_table.c.completion_token_count), 0
                ).label("output_tokens"),
                sa.func.coalesce(
                    sa.func.sum(llm_calls_table.c.cache_read_token_count), 0
                ).label("cache_read_tokens"),
                sa.func.count(llm_calls_table.c.id)
                .filter(llm_calls_table.c.usage_unknown.is_(True))
                .label("unknown_cost_calls"),
            ).where(llm_calls_table.c.conversation_id == conversation_id)
            res = await session.execute(stmt)
            row = res.mappings().one_or_none()
            if not row:
                return {}
            return {
                "model_calls": int(row["model_calls"] or 0),
                "reported_cost_usd": float(row["reported_cost_usd"] or 0.0),
                "input_tokens": int(row["input_tokens"] or 0),
                "output_tokens": int(row["output_tokens"] or 0),
                "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                "unknown_cost_calls": int(row["unknown_cost_calls"] or 0),
            }


class EtchBIApiDriver:
    """HTTP client driver communicating with the running EtchBI backend."""

    def __init__(
        self,
        base_url: str,
        email: str,
        password: str,
        *,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.email = email
        self.password = password
        self._external_client = http

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        return httpx.AsyncClient(timeout=600.0)

    async def login(self, client: httpx.AsyncClient) -> None:
        resp = await client.post(
            f"{self.base_url}/api/auth/login",
            json={"email": self.email, "password": self.password},
        )
        resp.raise_for_status()

    async def create_conversation(
        self,
        client: httpx.AsyncClient,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> str:
        resp = await client.post(
            f"{self.base_url}/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            json={},
        )
        resp.raise_for_status()
        data = resp.json()
        return str(data.get("id") or data.get("conversation_id"))

    async def send(
        self,
        client: httpx.AsyncClient,
        workspace_id: uuid.UUID,
        conversation_id: str,
        content: str,
    ) -> None:
        async with client.stream(
            "POST",
            f"{self.base_url}/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
            json={"content": content},
            timeout=600.0,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line:
                    continue
                if line.startswith("event:"):
                    evt = line[len("event:") :].strip()
                    if evt in ("done", "error"):
                        break


def _executed_sql(
    sql: str,
    period: object,
    anchor: Any,
    *,
    breakdown: dict[str, Any] | None = None,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    """The view's SQL for the report's default period; as written without slots."""
    if not slots_in(sql):
        return sql
    try:
        grouped = fill_breakdown(sql, breakdown, dialect=dialect)
        if not slots_in(grouped):
            return grouped
        spec = parse_period_spec(period)
        anchor_date = anchor.date() if hasattr(anchor, "date") else anchor
        if spec.kind == "preset" and anchor_date is None:
            return sql
        return fill_slots(grouped, resolve_window(spec, anchor_date or date.min))
    except PeriodSlotError:
        return sql


def explored_from_runs(runs: list[Any]) -> list[ExecutedResult]:
    """Successful runs of the turn with the rows the model saw for each.

    The chat answer loop stores each run's `result_sample` as the rows its
    `run_sql` result showed the model (up to 200), so these are the rows prose
    numbers are grounded against, as in the direct-model arm.
    """
    explored: list[ExecutedResult] = []
    for run in runs:
        if not isinstance(run, dict) or run.get("error_code"):
            continue
        sql = str(run.get("sql") or "")
        rows = run.get("result_rows", run.get("result_sample"))
        if not sql or not isinstance(rows, list) or any(r.sql == sql for r in explored):
            continue
        sample = [dict(r) for r in rows if isinstance(r, dict)]
        total = run.get("row_count")
        row_count = total if isinstance(total, int) else len(sample)
        explored.append(
            ExecutedResult(
                sql=sql,
                rows=sample,
                row_count=row_count,
                truncated=row_count > len(sample),
            )
        )
    return explored


def designated_sql_from_runs(runs: list[Any]) -> list[str]:
    """The query the model stood behind: the run EtchBI marked `designated`.

    A turn stored before the mark existed has none; the last run that carries a
    contract validation (else the last successful run) is used, as it was, so
    older records still score.
    """
    successful = [
        run for run in runs if isinstance(run, dict) and not run.get("error_code")
    ]
    designated = [run for run in successful if run.get("designated") is True]
    if designated:
        return [str(designated[-1].get("sql") or "")]
    validated = [
        run for run in successful if run.get("contract_validation") is not None
    ]
    chosen = validated or successful
    return [str(chosen[-1].get("sql") or "")] if chosen else []


def stored_visuals(raw: Any) -> list[dict[str, Any]] | None:
    """A stored turn's visuals as an observation carries them.

    The keys are the direct model's blocks (`{id, title, sql, chart, spec}`), so
    one reader counts both. `None` for a turn with no visuals, including one
    written before visual blocks.
    """
    if not isinstance(raw, list):
        return None
    visuals = [
        {
            "id": visual.get("id"),
            "title": visual.get("title"),
            "sql": visual.get("sql"),
            "chart": visual.get("chart"),
            "spec": visual.get("widget_spec"),
        }
        for visual in raw
        if isinstance(visual, dict)
    ]
    return visuals or None


def _telemetry(
    totals: dict[str, Any], before: dict[str, Any], latency_ms: int
) -> ArmTelemetry:
    """One turn's telemetry: the conversation's running totals minus the last turn's."""

    def delta(key: str) -> Any:
        return (totals.get(key) or 0) - (before.get(key) or 0)

    return ArmTelemetry(
        latency_ms=latency_ms,
        model_calls=int(delta("model_calls")),
        input_tokens=int(delta("input_tokens")),
        output_tokens=int(delta("output_tokens")),
        cache_read_tokens=int(delta("cache_read_tokens")),
        reported_cost_usd=float(delta("reported_cost_usd")),
        unknown_cost_calls=int(delta("unknown_cost_calls")),
    )


async def run_etchbi_case(
    scenario: ArmScenario,
    driver: EtchBIApiDriver,
    reader: EtchBIReader,
    *,
    rep: int = 1,
) -> ArmObservation:
    ws_id = uuid.UUID(scenario.dataset.workspace_id)
    ds_id = uuid.UUID(scenario.dataset.dataset_id)

    client = driver._get_client()
    should_close = driver._external_client is None

    try:
        await driver.login(client)
        conv_id_str = await driver.create_conversation(client, ws_id, ds_id)
        conv_id = uuid.UUID(conv_id_str)

        # Every turn goes to the same conversation, so the later turns see the
        # earlier Answers exactly as a user would.
        prompts = scenario.all_turns
        turn_telemetry: list[ArmTelemetry] = []
        totals_before: dict[str, Any] = {}
        error_msg: str | None = None
        start_time = time.perf_counter()
        for index, prompt in enumerate(prompts[:-1]):
            turn_start = time.perf_counter()
            await driver.send(client, ws_id, conv_id_str, prompt)
            totals = await reader.llm_totals(conv_id)
            turn_telemetry.append(
                _telemetry(
                    totals,
                    totals_before,
                    int((time.perf_counter() - turn_start) * 1000),
                )
            )
            totals_before = totals
            earlier = await reader.latest_turn(conv_id)
            if not earlier or earlier.get("state") != "complete":
                error_msg = f"turn {index + 1} of {len(prompts)} did not complete"
                break

        answer_text: str | None = None
        designated_sql: list[str] = []
        explored_results: list[ExecutedResult] = []
        view_titles: list[str] = []
        asked_question = False
        controls_created: int | None = None
        widget_comparison: dict[str, Any] | None = None
        visuals: list[dict[str, Any]] | None = None
        completed = False
        final_start = time.perf_counter()
        if error_msg is None:
            await driver.send(client, ws_id, conv_id_str, prompts[-1])
            if scenario.kind == "question":
                turn = await reader.latest_turn(conv_id)
                if turn:
                    answer_text = str(turn.get("content") or "")
                    sql_runs = turn.get("sql_runs") or []
                    successful_runs = [
                        r
                        for r in sql_runs
                        if isinstance(r, dict) and not r.get("error_code")
                    ]
                    explored_results = explored_from_runs(successful_runs)
                    designated_sql = designated_sql_from_runs(successful_runs)
                    widget_spec = turn.get("widget_spec")
                    if isinstance(widget_spec, dict):
                        widget_comparison = widget_spec.get("comparison")
                    visuals = stored_visuals(turn.get("visuals"))
                    asked_question = asked_trailing_question(
                        answer_text, designated_sql
                    )
                    completed = bool(designated_sql)
                else:
                    completed = False

            else:
                # A report is built in the same turn. Read what it saved: each
                # view's executed SQL (its default-period run, slots filled), in
                # layout order, and the message plus every Reading as the text.
                views = await reader.report_views(conv_id)
                turn = await reader.latest_turn(conv_id)
                message = str(turn.get("content") or "") if turn else ""
                if views:
                    designated_sql = [
                        v.get("executed_sql") or v["sql"]
                        for v in views
                        if v.get("executed_sql") or v.get("sql")
                    ]
                    view_titles = [v["title"] for v in views if v.get("title")]
                    readings = [v["reading"] for v in views if v.get("reading")]
                    answer_text = "\n\n".join([message, *readings]).strip()
                    completed = turn is not None and turn.get("state") == "complete"
                    controls_created = await reader.control_count(conv_id)
                else:
                    answer_text = message
                    asked_question = message.strip().endswith("?")
                    completed = False

        latency_ms = int((time.perf_counter() - start_time) * 1000)
        llm_meta = await reader.llm_totals(conv_id)
        telemetry = ArmTelemetry(
            latency_ms=latency_ms,
            model_calls=int(llm_meta.get("model_calls") or 0),
            input_tokens=int(llm_meta.get("input_tokens") or 0),
            output_tokens=int(llm_meta.get("output_tokens") or 0),
            cache_read_tokens=int(llm_meta.get("cache_read_tokens") or 0),
            reported_cost_usd=float(llm_meta.get("reported_cost_usd") or 0.0),
            unknown_cost_calls=int(llm_meta.get("unknown_cost_calls") or 0),
        )
        if len(prompts) > 1 and error_msg is None:
            turn_telemetry.append(
                _telemetry(
                    llm_meta,
                    totals_before,
                    int((time.perf_counter() - final_start) * 1000),
                )
            )
        elif len(prompts) == 1:
            turn_telemetry = []

        return ArmObservation(
            arm="etchbi",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=completed,
            answer_text=answer_text,
            designated_sql=designated_sql,
            explored_results=explored_results,
            view_titles=view_titles,
            asked_question=asked_question,
            controls_created=controls_created,
            widget_comparison=widget_comparison,
            visuals=visuals,
            error=error_msg,
            conversation_id=conv_id_str,
            telemetry=telemetry,
            turn_telemetry=turn_telemetry,
        )

    finally:
        if should_close:
            await client.aclose()
