from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.agents.answer_loop import (
    ANSWER_VISUAL_ID,
    FAILED_TURN_MESSAGE,
    AnswerLoop,
    PublishedReport,
    ReportEditor,
    ReportPublisher,
)
from backend.agents.fake_runtime import fake_model_enabled, record_fake_llm_call
from backend.agents.model_client import SupportsInsightInvoke, build_insight_client
from backend.api.middleware.auth import require_workspace_scope
from backend.api.ordinary_analysis import require_ordinary_analysis
from backend.api.sse import event_stream
from backend.context.answer_context import (
    AnswerContextRequest,
    answer_dataset_knowledge,
    compile_answer,
)
from backend.context.history import history_turns_from_stored
from backend.kept_answers.continuation import (
    continuation_canvas_offer,
    is_keep_continuation,
)
from backend.kept_answers.visual_view import (
    select_answer_visuals,
    visual_keep_payload,
    visual_view,
)
from backend.observability.purposes import ANSWER_QUESTION
from backend.permissions import (
    DatasetAccess,
    require_capability,
    require_dataset_access,
    resolve_authorized_conversation,
    resolve_dataset_access,
)
from backend.permissions.resolver import Capability, resolve
from backend.query.dialect import Dialect
from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PeriodWindow,
    PresetPeriod,
    parse_period_spec,
)
from backend.query.pool import CustomerPool, shared_customer_pool
from backend.reports.add_to_report import (
    ANSWER_FROM_CONVERSATION,
    ReportSourceView,
    add_to_report_request,
    designated_sql,
    kept_answer_source,
)
from backend.reports.build import build_report
from backend.reports.context import load_editable_views, report_surface_block
from backend.reports.edit import apply_report_edit
from backend.reports.view_run import (
    EditableView,
    ReportEditToApply,
    ViewToPublish,
    anchor_date,
)
from backend.semantic.latest_data_date import ensure_latest_data_date
from backend.shared.errors import (
    EtchBIError,
    ReportBuildRefused,
    Surface,
)
from backend.shared.sse_events import (
    Done,
    Error,
    FollowUpItem,
    FollowUps,
    ProseChunk,
    QueryCompleted,
    QueryStarted,
    SSEEvent,
    ThinkingTraceEntry,
    TypedSSEEvent,
    Widget,
)
from backend.storage.conversation_memory import load_structured_memory
from backend.storage.conversations import (
    AssistantTurnDraft,
    StoredConversationTurn,
    UserTurnDraft,
    append_assistant_turn,
    append_user_turn,
    create_conversation,
    get_turn,
    list_turns,
    question_for_assistant_turn,
    set_title,
    update_streaming_assistant_turn,
)
from backend.storage.dashboards import StoredDashboard
from backend.storage.datasets import StoredDataset, build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.message_submissions import message_execution_guard
from backend.storage.pins import get_pin
from backend.widgets.from_result import widget_from_result

router = APIRouter(prefix="/api/workspaces/{workspace_id}")
logger = logging.getLogger(__name__)
_ACTIVE_CHAT_CONTROLLERS: set[asyncio.Task[None]] = set()
_STALE_CHAT_REPLAY_AFTER_SECONDS = 10 * 60


def _retain_chat_controller(task: asyncio.Task[None]) -> None:
    """Keep an accepted Answer alive after its HTTP/SSE subscriber leaves."""
    _ACTIVE_CHAT_CONTROLLERS.add(task)

    def discard_finished(finished: asyncio.Task[None]) -> None:
        _ACTIVE_CHAT_CONTROLLERS.discard(finished)
        try:
            finished.result()
        except asyncio.CancelledError:
            logger.warning("Chat controller was cancelled before it finished")
        except Exception:
            logger.exception("Chat controller task escaped its error handler")

    task.add_done_callback(discard_finished)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str | None


class AddToReportRef(BaseModel):
    """The Answer a chat request asks to add to the report: a turn of this
    conversation or a Kept Answer. Exactly one is set."""

    turn_id: uuid.UUID | None = None
    pin_id: uuid.UUID | None = None
    kept_answer_id: uuid.UUID | None = None
    #: Which visual of the turn to add; only with `turn_id`. None is the answer
    #: visual.
    visual_id: str | None = Field(default=None, max_length=64)
    #: Omitted keeps the original one-view behavior for old clients.
    scope: Literal["answer", "visual"] | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> AddToReportRef:
        if (
            sum(
                value is not None
                for value in (self.turn_id, self.pin_id, self.kept_answer_id)
            )
            != 1
        ):
            raise ValueError("Give exactly one of turn_id, pin_id, or kept_answer_id.")
        if self.visual_id is not None and self.pin_id is not None:
            raise ValueError(
                "visual_id goes with turn_id or kept_answer_id, not pin_id."
            )
        if self.scope == "answer" and self.visual_id is not None:
            raise ValueError("visual_id cannot be combined with answer scope.")
        if self.scope == "visual" and self.visual_id is None:
            raise ValueError("visual scope requires visual_id.")
        if self.scope is not None and (
            self.pin_id is not None or self.kept_answer_id is not None
        ):
            raise ValueError("scope goes with turn_id, not a saved answer reference.")
        return self


class MessageRequest(BaseModel):
    request_id: uuid.UUID | None = None
    content: str = Field(min_length=1, max_length=20_000)
    reasoning: bool = False
    selected_tile_id: str | None = None
    expected_version: int | None = None
    add_to_report: AddToReportRef | None = None

    @field_validator("content")
    @classmethod
    def _strip_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message content cannot be blank.")
        return stripped


def build_customer_pool() -> CustomerPool:
    return shared_customer_pool()


def _done_for_assistant_turn(stored_turn: StoredConversationTurn) -> Done:
    """Terminal chat `done` carrying the same Keep decision as POST /keep."""
    visual_keep = visual_keep_payload(stored_turn)
    answer = visual_keep.get(ANSWER_VISUAL_ID)
    eligible = answer.eligible if answer is not None else False
    return Done(
        turn_id=stored_turn.id,
        state="incomplete" if stored_turn.state == "incomplete" else "complete",
        keep_eligible=eligible,
        keep_ineligible_reason=answer.reason if answer is not None else None,
        visual_keep={
            visual_id: decision.model_dump()
            for visual_id, decision in visual_keep.items()
        },
        operation_ids=stored_turn.operation_ids or None,
    )


@router.post(
    "/datasets/{dataset_id}/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.CHAT_DATASET),
        require_dataset_access(DatasetAccess.CHAT),
    ],
)
async def create_dataset_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
) -> ConversationResponse:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    await require_ordinary_analysis(
        workspace_id,
        request.state.user_id,
        dataset.semantic_layer,
        dialect=Dialect.of(dataset),
    )
    conversation = await create_conversation(workspace_id, dataset_id)
    return ConversationResponse.model_validate(conversation)


@router.post(
    "/conversations/{conversation_id}/messages",
    dependencies=[
        require_workspace_scope(),
    ],
)
async def stream_conversation_message(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: MessageRequest,
    request: Request,
) -> StreamingResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="stream_message",
        required_capability=Capability.CHAT_DATASET,
    )
    conversation = authorized.conversation
    if conversation.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reopen this conversation before continuing it.",
        )

    dataset = await get_dataset(workspace_id, conversation.dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for conversation",
        )
    prior_turns = await list_turns(workspace_id, conversation_id)
    keep_continuation = is_keep_continuation(payload.content)
    semantic_layer_version = build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )
    if keep_continuation:
        # Old clients may still post the former continuation sentinel.  It is
        # prompt scaffolding, not a user message: never persist it and never
        # spend a model call on a speculative continuation.  Keep already has
        # its own receipt.
        return await _stream_plain_assistant(
            workspace_id,
            conversation_id,
            content="That answer is kept.",
            semantic_layer_version=semantic_layer_version,
        )
    await require_ordinary_analysis(
        workspace_id,
        request.state.user_id,
        dataset.semantic_layer,
        dialect=Dialect.of(dataset),
    )
    # "Add to report" is an ordinary chat request with the Answer to add after
    # it. Checked before the user turn is saved, so a bad reference stores nothing.
    current_request = payload.content
    if payload.add_to_report is not None:
        current_request, report_source_ids = await _add_to_report_current_request(
            workspace_id,
            request.state.user_id,
            dataset=dataset,
            prior_turns=prior_turns,
            payload=payload,
        )
    else:
        report_source_ids = ()
    is_first_user_message = len(prior_turns) == 0
    submission = None
    if payload.request_id is not None:
        from backend.storage.message_submissions import (
            message_body_hash,
            reserve_message_submission,
        )

        body = payload.model_dump(mode="json", exclude={"request_id"})
        submission = await reserve_message_submission(
            workspace_id,
            conversation_id,
            payload.request_id,
            message_body_hash(body),
            UserTurnDraft(content=payload.content),
            AssistantTurnDraft(
                content=None,
                sql_runs=[],
                widget_spec=None,
                visuals=None,
                thinking_trace=[],
                state="streaming",
            ),
        )
        if submission is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This request id was already used for a different message.",
            )
        user_turn = submission.user_turn
        assistant_turn = submission.assistant_turn
        if submission.replayed:

            async def replay() -> AsyncIterator[TypedSSEEvent]:
                stored = assistant_turn
                stale_after = _STALE_CHAT_REPLAY_AFTER_SECONDS
                while stored.state == "streaming":
                    age_seconds = (
                        datetime.now(UTC) - stored.created_at
                    ).total_seconds()
                    if age_seconds >= stale_after:
                        async with message_execution_guard(
                            stored.id, wait=False
                        ) as abandoned:
                            if abandoned:
                                recovered = await update_streaming_assistant_turn(
                                    workspace_id,
                                    conversation_id,
                                    stored.id,
                                    AssistantTurnDraft(
                                        content=FAILED_TURN_MESSAGE,
                                        sql_runs=[],
                                        widget_spec=None,
                                        thinking_trace=[],
                                        state="incomplete",
                                    ),
                                )
                                if recovered is not None:
                                    stored = recovered
                                else:
                                    turns = await list_turns(
                                        workspace_id, conversation_id
                                    )
                                    stored = next(
                                        (
                                            turn
                                            for turn in turns
                                            if turn.id == stored.id
                                        ),
                                        stored,
                                    )
                                break
                    await asyncio.sleep(0.2)
                    turns = await list_turns(workspace_id, conversation_id)
                    stored = next(
                        (turn for turn in turns if turn.id == assistant_turn.id),
                        stored,
                    )
                yield TypedSSEEvent(
                    event=SSEEvent.DONE,
                    # Omit Keep fields as the explicit replay marker. The chat
                    # client fetches the durable turn before displaying done.
                    payload=Done(
                        turn_id=stored.id,
                        state=(
                            "incomplete" if stored.state == "incomplete" else "complete"
                        ),
                        operation_ids=stored.operation_ids or None,
                    ),
                )

            return event_stream(replay())
    else:
        user_turn = await append_user_turn(
            workspace_id,
            conversation_id,
            UserTurnDraft(content=payload.content),
        )
    execution_stack = AsyncExitStack()
    try:
        if submission is not None:
            await execution_stack.enter_async_context(
                message_execution_guard(assistant_turn.id)
            )
            owned_turn = await get_turn(workspace_id, assistant_turn.id)
            if owned_turn is None or owned_turn.state != "streaming":
                raise HTTPException(
                    status_code=409,
                    detail="This submission was already recovered; send a new request.",
                )
        if is_first_user_message and not keep_continuation:
            derived_title = derive_title(payload.content)
            if derived_title is not None:
                await set_title(workspace_id, conversation_id, derived_title)

        dataset = await ensure_latest_data_date(dataset, pool=build_customer_pool())

        # Editing is not a separate route: `edit_report` joins the answer loop's own
        # set when a report is open, and the model picks between answering, building
        # a report and editing the way it picks between querying and replying.
        (
            canvas_tool_specs,
            canvas_tool_handler,
            canvas_surface_state,
        ) = await _canvas_tools_for_turn(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            user_id=request.state.user_id,
            payload=payload,
            dataset=dataset,
            user_turn_id=user_turn.id,
            user_turn_sequence=user_turn.sequence,
            semantic_layer_version=semantic_layer_version,
        )
        (
            canvas_tool_specs,
            canvas_tool_handler,
            canvas_surface_state,
        ) = continuation_canvas_offer(
            canvas_tool_specs,
            canvas_tool_handler,
            canvas_surface_state,
            continuation=keep_continuation,
        )
        from backend.canvas_edit.tools import role_docs_for_offered_tools

        offered = {
            str(spec.get("toolSpec", {}).get("name", "")) for spec in canvas_tool_specs
        }
        canvas_tool_docs = role_docs_for_offered_tools(offered)
        stored_memory = await load_structured_memory(
            workspace_id, conversation_id, actor_id=request.state.user_id
        )
        from backend.kept_answers.keep import dashboard_for_conversation

        open_report = await dashboard_for_conversation(workspace_id, conversation_id)
        compiled_context = compile_answer(
            AnswerContextRequest(
                workspace_id=str(workspace_id),
                dataset=answer_dataset_knowledge(
                    workspace_id, dataset, semantic_layer_version
                ),
                current_request=current_request,
                history=history_turns_from_stored(prior_turns),
                memory=stored_memory.memory if stored_memory is not None else None,
                conversation_id=str(conversation_id),
                report_id=str(open_report.id) if open_report is not None else None,
                actor_id=str(request.state.user_id),
                # The edit tools' docs and the surface they act on.
                role_instructions_suffix=canvas_tool_docs,
                surface_state=canvas_surface_state,
                selected_object=await _selected_object_block(
                    workspace_id, conversation_id, payload.selected_tile_id
                ),
            )
        )

        if submission is None:
            assistant_turn = await append_assistant_turn(
                workspace_id,
                conversation_id,
                AssistantTurnDraft(
                    content=None,
                    sql_runs=[],
                    widget_spec=None,
                    visuals=None,
                    operation_ids=[],
                    thinking_trace=[],
                    state="streaming",
                    semantic_layer_version=semantic_layer_version,
                    context_policy_version=compiled_context.manifest.policy_version,
                ),
            )

        if fake_model_enabled() and not keep_continuation:
            response = await _stream_fake_message(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                connection_id=dataset.connection_id,
                user_turn_id=user_turn.id,
                assistant_turn_id=assistant_turn.id,
                context_manifest=compiled_context.manifest.model_dump(mode="json"),
                semantic_layer_version=semantic_layer_version,
            )
            await execution_stack.aclose()
            return response

        event_queue: asyncio.Queue[TypedSSEEvent | None] = asyncio.Queue()

        async def sink(event: TypedSSEEvent) -> None:
            # `done` is the route's to send, after the turn is saved.
            if event.event == SSEEvent.DONE:
                return
            await event_queue.put(event)

        manifest_json = compiled_context.manifest.model_dump(mode="json")
        loop = AnswerLoop(
            workspace_id=workspace_id,
            connection_id=dataset.connection_id,
            dataset_id=dataset.id,
            conversation_id=conversation_id,
            client=await _build_insight_client_with_attribution(
                workspace_id=workspace_id,
                turn_id=user_turn.id,
                context_manifest=manifest_json,
                context_policy_version=compiled_context.manifest.policy_version,
            ),
            customer_pool=build_customer_pool(),
            event_sink=sink,
            compiled_context=compiled_context,
            reasoning=payload.reasoning,
            canvas_tool_specs=canvas_tool_specs,
            canvas_tool_handler=canvas_tool_handler,
            relation=(dataset.schema_name, dataset.table_name),
            dialect=Dialect.of(dataset),
            period_anchor=anchor_date(dataset.latest_data_date),
            report_publisher=_report_publisher(
                workspace_id=workspace_id,
                user_id=request.state.user_id,
                conversation_id=conversation_id,
                dataset_id=dataset.id,
                question=payload.content,
                semantic_layer_version=semantic_layer_version,
                initiating_request_id=user_turn.id,
                submission_request_id=payload.request_id,
                source_ids=report_source_ids,
            ),
            report_editor=(
                await _report_editor(
                    workspace_id=workspace_id,
                    user_id=request.state.user_id,
                    conversation_id=conversation_id,
                    dataset_id=dataset.id,
                    dashboard=open_report,
                    question=payload.content,
                    semantic_layer_version=semantic_layer_version,
                    initiating_request_id=user_turn.id,
                    submission_request_id=payload.request_id,
                    source_ids=report_source_ids,
                )
                if open_report is not None
                else None
            ),
            report_source_ids=report_source_ids,
            report_operation_required=payload.add_to_report is not None,
        )

        async def persist_failure() -> StoredConversationTurn | None:
            return await update_streaming_assistant_turn(
                workspace_id,
                conversation_id,
                assistant_turn.id,
                AssistantTurnDraft(
                    content=FAILED_TURN_MESSAGE,
                    sql_runs=[],
                    widget_spec=None,
                    visuals=None,
                    thinking_trace=[],
                    state="incomplete",
                    semantic_layer_version=semantic_layer_version,
                    context_policy_version=compiled_context.manifest.policy_version,
                ),
            )

        async def run_controller(
            event_queue: asyncio.Queue[TypedSSEEvent | None],
        ) -> None:
            try:
                result = await loop.run(payload.content, purpose=ANSWER_QUESTION)
                stored_turn = await update_streaming_assistant_turn(
                    workspace_id,
                    conversation_id,
                    assistant_turn.id,
                    AssistantTurnDraft(
                        content=result.content,
                        sql_runs=result.sql_runs,
                        widget_spec=result.widget_spec,
                        visuals=result.visuals or None,
                        operation_ids=result.operation_ids,
                        thinking_trace=result.thinking_trace,
                        state=result.state,
                        follow_ups=result.follow_ups,
                        semantic_layer_version=semantic_layer_version,
                        context_policy_version=compiled_context.manifest.policy_version,
                    ),
                )
                if stored_turn is None:
                    logger.error(
                        "Streaming assistant turn was not updated",
                        extra={
                            "conversation_id": str(conversation_id),
                            "turn_id": str(assistant_turn.id),
                        },
                    )
                    return
                await event_queue.put(
                    TypedSSEEvent(
                        event=SSEEvent.DONE,
                        payload=_done_for_assistant_turn(stored_turn),
                    )
                )
            except asyncio.CancelledError:
                current_task = asyncio.current_task()
                if current_task is not None:
                    current_task.uncancel()
                try:
                    stored_turn = await persist_failure()
                    if stored_turn is not None:
                        await event_queue.put(
                            TypedSSEEvent(
                                event=SSEEvent.DONE,
                                payload=_done_for_assistant_turn(stored_turn),
                            )
                        )
                except Exception:
                    logger.exception(
                        "Failed to persist interrupted chat turn",
                        extra={"conversation_id": str(conversation_id)},
                    )
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "Chat controller failed before persisting its Answer",
                    extra={"conversation_id": str(conversation_id)},
                )
                message = (
                    exc.user_message()
                    if isinstance(exc, EtchBIError)
                    else "Chat request failed."
                )
                surface = (
                    exc.behavior.surface
                    if isinstance(exc, EtchBIError)
                    else Surface.INLINE
                )
                try:
                    stored_turn = await persist_failure()
                    if stored_turn is not None:
                        await event_queue.put(
                            TypedSSEEvent(
                                event=SSEEvent.ERROR,
                                payload=Error(
                                    code=exc.__class__.__name__,
                                    message=message,
                                    surface=surface,
                                ),
                            )
                        )
                except Exception:
                    logger.exception(
                        "Failed to persist failed chat turn",
                        extra={"conversation_id": str(conversation_id)},
                    )
            finally:
                await execution_stack.aclose()
                await event_queue.put(None)

    except BaseException:
        if submission is not None:
            try:
                await update_streaming_assistant_turn(
                    workspace_id,
                    conversation_id,
                    submission.assistant_turn.id,
                    AssistantTurnDraft(
                        content=FAILED_TURN_MESSAGE,
                        sql_runs=[],
                        widget_spec=None,
                        thinking_trace=[],
                        state="incomplete",
                        semantic_layer_version=semantic_layer_version,
                    ),
                )
            except Exception:
                logger.exception(
                    "Failed to persist chat setup failure",
                    extra={"conversation_id": str(conversation_id)},
                )
        await execution_stack.aclose()
        raise

    # Start and retain the controller before handing the response to Starlette.
    # A client can disconnect before the streaming iterator is first advanced.
    task = asyncio.create_task(run_controller(event_queue))
    _retain_chat_controller(task)

    async def stream() -> AsyncIterator[TypedSSEEvent]:
        try:
            while True:
                item = await event_queue.get()
                if item is None:
                    break
                yield item
        finally:
            # The controller owns persistence; the SSE request is only a
            # subscriber. Await it only on normal completion so ASGI disconnect
            # cancellation cannot propagate into the provider call.
            if task.done():
                await task

    return event_stream(stream())


def derive_title(first_user_message: str) -> str | None:
    collapsed = " ".join(first_user_message.split())
    if not any(character.isalnum() for character in collapsed):
        return None
    # Preserve meaningful punctuation and acronym case.  Six-word truncation
    # turned parenthesized metric lists into fragments such as "cpa rs".
    title = collapsed.rstrip(" ?!.")
    if len(title) <= 80:
        return title
    shortened = title[:81].rsplit(" ", maxsplit=1)[0].rstrip(" ,;:-")
    return shortened or title[:80]


async def _build_insight_client_with_attribution(
    *,
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
    context_manifest: dict[str, object],
    context_policy_version: str,
) -> SupportsInsightInvoke:
    """Keep simple injected test/client factories backward compatible."""

    try:
        return await build_insight_client(
            workspace_id,
            turn_id=turn_id,
            context_manifest=context_manifest,
            context_policy_version=context_policy_version,
        )
    except TypeError as exc:
        if "unexpected keyword argument" not in str(exc):
            raise
        return await build_insight_client(workspace_id)


async def _stream_fake_message(
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    connection_id: uuid.UUID,
    user_turn_id: uuid.UUID,
    assistant_turn_id: uuid.UUID,
    context_manifest: dict[str, object],
    semantic_layer_version: str,
) -> StreamingResponse:
    """The hermetic/e2e turn, in the shape a real Answer has.

    Markdown with a small table, a chart drawn from the designated query's
    rows, and that run marked `designated` so Keep treats it like any other
    answer. No model is called.
    """
    query_id = str(uuid.uuid4())
    sql = "SELECT 1 AS smoke_test_ok"
    purpose = "Smoke-test the dataset"
    content = (
        "Sample smoke answer: the dataset is reachable and returned rows.\n\n"
        "| Check | Result |\n| --- | --- |\n| smoke_test_ok | 1 |"
    )
    thinking_text = "Running smoke-test query against the dataset."
    policy_version = str(context_manifest.get("policy_version", "answer-v1"))

    started = time.monotonic()
    result = await build_customer_pool().execute(
        workspace_id,
        connection_id,
        sql,
        purpose=purpose,
        conversation_id=conversation_id,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    widget = widget_from_result(result.rows, {"type": "table"}, "Smoke test")
    sql_runs: list[dict[str, object]] = [
        {
            "query_id": query_id,
            "timeline_seq": 1,
            "trace_timeline_seq": 0,
            "sql": sql,
            "purpose": purpose,
            "row_count": len(result.rows),
            "duration_ms": duration_ms,
            "result_sample": result.rows[:20],
            "result_rows": list(result.rows),
            "designated": True,
        }
    ]

    try:
        await record_fake_llm_call(
            workspace_id=workspace_id,
            system=[{"text": "fake-smoke-system"}],
            purpose=ANSWER_QUESTION,
            conversation_id=str(conversation_id),
            tool_calls=[
                {"name": "run_sql", "input": {"sql": sql, "purpose": purpose}},
                {
                    "name": "submit_answer",
                    "input": {"markdown": content, "sql": sql},
                },
            ],
            output=content,
            skill_role="answer",
            started_at=datetime.now(UTC),
            turn_id=user_turn_id,
            context_manifest=context_manifest,
            context_policy_version=policy_version,
        )
    except Exception:
        logger.exception(
            "Failed to persist fake model-call provenance",
            extra={"conversation_id": str(conversation_id)},
        )

    stored_turn = await update_streaming_assistant_turn(
        workspace_id,
        conversation_id,
        assistant_turn_id,
        AssistantTurnDraft(
            content=content,
            sql_runs=sql_runs,
            widget_spec=widget,
            thinking_trace=[{"text": thinking_text, "timeline_seq": 0}],
            state="complete",
            follow_ups=[],
            semantic_layer_version=semantic_layer_version,
            context_policy_version=policy_version,
        ),
    )
    if stored_turn is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The smoke-test Answer could not be saved.",
        )

    events = [
        TypedSSEEvent(
            event=SSEEvent.THINKING_TRACE_ENTRY,
            payload=ThinkingTraceEntry(text=thinking_text),
        ),
        TypedSSEEvent(
            event=SSEEvent.QUERY_STARTED,
            payload=QueryStarted(query_id=query_id, sql=sql, purpose=purpose),
        ),
        TypedSSEEvent(
            event=SSEEvent.QUERY_COMPLETED,
            payload=QueryCompleted(
                query_id=query_id,
                row_count=len(result.rows),
                duration_ms=duration_ms,
                result_sample=result.rows[:3],
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.PROSE_CHUNK,
            payload=ProseChunk(markdown=content),
        ),
    ]
    if widget is not None:
        events.append(TypedSSEEvent(event=SSEEvent.WIDGET, payload=Widget(spec=widget)))
    events.append(
        TypedSSEEvent(
            event=SSEEvent.DONE,
            payload=_done_for_assistant_turn(stored_turn),
        )
    )
    return event_stream(events)


async def _selected_object_block(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    selected_tile_id: str | None,
) -> str:
    if not selected_tile_id:
        return ""
    from backend.api.authoring_workspace import load_pin_tile_info
    from backend.kept_answers.keep import dashboard_for_conversation

    dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
    if dashboard is None:
        return ""
    pins = await load_pin_tile_info(workspace_id, dashboard)
    pin = pins.get(selected_tile_id)
    title = pin.title if pin is not None else selected_tile_id
    return f"Selected tile: {title} ({selected_tile_id})"


async def _canvas_tools_for_turn(
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MessageRequest,
    dataset: StoredDataset,
    user_turn_id: uuid.UUID | None = None,
    user_turn_sequence: int = 0,
    semantic_layer_version: str = "",
) -> tuple[list[dict[str, Any]], Any, str]:
    """The memory and undo tools this turn may offer the model, and the surface block.

    Memory tools are always offered: a preference does not require a report.
    `undo_last_operation` joins when the conversation has a report ("undo that"
    works by conversation). Everything else a person does directly on the
    canvas; the model changes a report with `edit_report`, which the answer loop
    adds itself, as it does `submit_report`.
    """
    from backend.canvas_edit.agent_tools import (
        build_canvas_tool_handler,
        build_memory_tool_handler,
    )
    from backend.canvas_edit.tools import (
        MEMORY_TOOL_NAMES,
        MEMORY_TOOL_SPECS,
        UNDO_TOOL_SPEC,
    )
    from backend.kept_answers.keep import dashboard_for_conversation
    from backend.permissions.dashboard_access import resolve_dashboard_edit_access

    dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
    memory_handler = build_memory_tool_handler(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        dataset_id=dataset.id,
        semantic_layer_version=semantic_layer_version,
        user_content=payload.content,
        user_turn_id=user_turn_id,
        user_turn_sequence=user_turn_sequence,
        report_id=dashboard.id if dashboard is not None else None,
    )
    if dashboard is None:
        return list(MEMORY_TOOL_SPECS), memory_handler, ""
    can_edit = await resolve_dashboard_edit_access(workspace_id, user_id, dashboard)
    edit_handler = build_canvas_tool_handler(
        workspace_id=workspace_id,
        dashboard=dashboard,
        conversation_id=conversation_id,
        can_edit=can_edit,
        selected_tile_id=payload.selected_tile_id,
        utterance=payload.content,
    )

    async def handler(tool: str, arguments: dict[str, Any]) -> Any:
        if tool in MEMORY_TOOL_NAMES:
            return await memory_handler(tool, arguments)
        return await edit_handler(tool, arguments)

    surface = await report_surface_block(workspace_id, dashboard)
    return [*MEMORY_TOOL_SPECS, UNDO_TOOL_SPEC], handler, surface


async def _add_to_report_current_request(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    dataset: StoredDataset,
    prior_turns: list[StoredConversationTurn],
    payload: MessageRequest,
) -> tuple[str, tuple[str, ...]]:
    """The model's request for an Add to report: the message plus the Answer.

    A turn must be an assistant turn of this conversation with a designated SQL
    run (400 otherwise); saved references must belong to this Dataset and be
    readable by the user (404 otherwise).
    """
    ref = payload.add_to_report
    assert ref is not None
    if ref.turn_id is not None:
        turn = next((item for item in prior_turns if item.id == ref.turn_id), None)
        if ref.scope == "answer":
            if turn is None or turn.role != "assistant":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This answer has no query to add.",
                )
            try:
                selections = select_answer_visuals(turn)
            except ValueError as error:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(error),
                ) from error
            if not selections:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This answer has no query to add.",
                )
            question = question_for_assistant_turn(prior_turns, turn.id) or ""
            sources: list[ReportSourceView] = []
            for selection in selections:
                view = visual_view(turn, selection.visual_id)
                sql = designated_sql(view.sql_runs) if view is not None else None
                if sql is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="This answer has no query to add.",
                    )
                sources.append(
                    ReportSourceView(
                        source_id=selection.visual_id,
                        title=selection.title,
                        question=question,
                        sql=sql,
                    )
                )
            return add_to_report_request(
                payload.content,
                source=ANSWER_FROM_CONVERSATION,
                sources=sources,
            ), tuple(source.source_id for source in sources)
        visual_id = ref.visual_id or ANSWER_VISUAL_ID
        view = visual_view(turn, visual_id) if turn is not None else None
        if turn is not None and view is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="That chart is no longer in this answer.",
            )
        sql = (
            designated_sql(view.sql_runs)
            if view is not None and view.role == "assistant"
            else None
        )
        if turn is None or sql is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This answer has no query to add.",
            )
        # A supporting visual stands in for the question with its own title.
        question = (
            (_visual_title(turn, visual_id) if visual_id != ANSWER_VISUAL_ID else None)
            or question_for_assistant_turn(prior_turns, turn.id)
            or ""
        )
        return add_to_report_request(
            payload.content,
            source=ANSWER_FROM_CONVERSATION,
            question=question,
            sql=sql,
        ), ()
    if ref.kept_answer_id is not None:
        from backend.storage.kept_answer_groups import get_kept_answer_group
        from backend.storage.kept_answer_versions import get_version

        group = await get_kept_answer_group(workspace_id, ref.kept_answer_id)
        if (
            group is None
            or group.dataset_id != dataset.id
            or group.archived_at is not None
            or not await resolve_dataset_access(
                workspace_id, user_id, group.dataset_id, DatasetAccess.VIEW
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Kept Answer not found for this dataset.",
            )
        items = group.items
        if ref.visual_id is not None:
            items = tuple(item for item in items if item.visual_id == ref.visual_id)
        if not items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="That visual is no longer in this Kept Answer.",
            )
        sources = []
        for item in items:
            pin = await get_pin(workspace_id, item.pin_id)
            version = await get_version(workspace_id, item.saved_pin_version_id)
            if (
                pin is None
                or pin.dataset_id != dataset.id
                or version is None
                or version.pin_id != pin.id
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Kept Answer not found for this dataset.",
                )
            sources.append(
                ReportSourceView(
                    source_id=item.visual_id,
                    title=pin.title,
                    question=group.original_question,
                    sql=version.sql,
                )
            )
        return add_to_report_request(
            payload.content,
            source=kept_answer_source(group.title),
            sources=sources,
        ), tuple(source.source_id for source in sources)
    assert ref.pin_id is not None
    pin = await get_pin(workspace_id, ref.pin_id)
    if (
        pin is None
        or pin.report_view
        or pin.origin == "kept_answer_group"
        or pin.dataset_id != dataset.id
        or not await resolve_dataset_access(
            workspace_id, user_id, pin.dataset_id, DatasetAccess.VIEW
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Kept Answer not found for this dataset.",
        )
    return add_to_report_request(
        payload.content,
        source=kept_answer_source(pin.title),
        question=pin.original_question,
        sql=pin.sql,
    ), ()


def _visual_title(turn: StoredConversationTurn, visual_id: str) -> str | None:
    for visual in turn.visuals or []:
        if visual.get("id") == visual_id:
            title = visual.get("title")
            return title.strip() if isinstance(title, str) and title.strip() else None
    return None


class _OpenReportEditor:
    """The loop's view of the open report: a snapshot, plus how to apply an edit."""

    def __init__(
        self,
        *,
        views: Mapping[str, EditableView],
        period: FixedPeriod | PresetPeriod | None,
        apply: Callable[[ReportEditToApply], Awaitable[PublishedReport]],
    ) -> None:
        self._views = views
        self._period = period
        self._apply = apply

    def views(self) -> Mapping[str, EditableView]:
        return self._views

    def current_period(self) -> FixedPeriod | PresetPeriod | None:
        return self._period

    async def apply(self, edit: ReportEditToApply) -> PublishedReport:
        return await self._apply(edit)


async def _report_editor(
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard: StoredDashboard,
    question: str,
    semantic_layer_version: str,
    initiating_request_id: uuid.UUID,
    submission_request_id: uuid.UUID | None = None,
    source_ids: tuple[str, ...] = (),
) -> ReportEditor:
    """The loop's way to edit the open report: access checks, then the edit."""
    controls = dashboard.controls if isinstance(dashboard.controls, dict) else {}
    period: FixedPeriod | PresetPeriod | None = None
    if controls.get("period"):
        try:
            period = parse_period_spec(controls["period"])
        except PeriodSlotError:
            period = None

    async def apply(edit: ReportEditToApply) -> PublishedReport:
        from backend.permissions.dashboard_access import (
            resolve_dashboard_edit_access,
        )

        can_edit = await resolve(
            workspace_id, user_id, Capability.DASHBOARD_EDIT
        ) and await resolve(workspace_id, user_id, Capability.PIN_CREATE)
        if not can_edit:
            raise ReportBuildRefused(
                "Changing a report requires dashboard and pin access."
            )
        if not await resolve_dashboard_edit_access(workspace_id, user_id, dashboard):
            raise ReportBuildRefused(
                "You can look at this report, but you cannot change it."
            )
        edited = await apply_report_edit(
            workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            dashboard_id=dashboard.id,
            dataset_id=dataset_id,
            question=question,
            edit=edit,
            semantic_layer_version=semantic_layer_version,
            initiating_request_id=initiating_request_id,
            submission_request_id=submission_request_id,
            source_ids=source_ids,
            expected_version=int(dashboard.version),
        )
        return PublishedReport(
            operation_id=edited.operation.id,
            summary=edited.operation.summary,
            undoable=edited.operation.undoable,
        )

    return _OpenReportEditor(
        views=await load_editable_views(workspace_id, dashboard),
        period=period,
        apply=apply,
    )


def _report_publisher(
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    question: str,
    semantic_layer_version: str,
    initiating_request_id: uuid.UUID,
    submission_request_id: uuid.UUID | None = None,
    source_ids: tuple[str, ...] = (),
) -> ReportPublisher:
    """The loop's way to save accepted views: checks access, then `build_report`."""

    async def publish(
        period: FixedPeriod | PresetPeriod,
        window: PeriodWindow,
        views: list[ViewToPublish],
        title: str | None = None,
    ) -> PublishedReport:
        from backend.kept_answers.keep import dashboard_for_conversation
        from backend.permissions.dashboard_access import (
            resolve_dashboard_edit_access,
        )

        can_build = await resolve(
            workspace_id, user_id, Capability.DASHBOARD_EDIT
        ) and await resolve(workspace_id, user_id, Capability.PIN_CREATE)
        if not can_build:
            raise ReportBuildRefused(
                "Building a report requires dashboard and pin access."
            )
        existing = await dashboard_for_conversation(workspace_id, conversation_id)
        if existing is not None and not await resolve_dashboard_edit_access(
            workspace_id, user_id, existing
        ):
            raise ReportBuildRefused(
                "You can look at this report, but you cannot change it."
            )
        built = await build_report(
            workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            dataset_id=dataset_id,
            question=question,
            period=period,
            window=window,
            views=views,
            semantic_layer_version=semantic_layer_version,
            title=title,
            initiating_request_id=initiating_request_id,
            submission_request_id=submission_request_id,
            source_ids=source_ids,
        )
        return PublishedReport(
            operation_id=built.operation.id,
            summary=built.operation.summary,
            undoable=built.operation.undoable,
        )

    return publish


async def _stream_plain_assistant(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    content: str,
    semantic_layer_version: str,
    follow_ups: list[FollowUpItem] | None = None,
) -> StreamingResponse:
    chips = follow_ups or []
    stored_turn = await append_assistant_turn(
        workspace_id,
        conversation_id,
        AssistantTurnDraft(
            content=content,
            sql_runs=[],
            widget_spec=None,
            thinking_trace=[],
            state="complete",
            follow_ups=[item.model_dump(exclude_none=True) for item in chips],
            semantic_layer_version=semantic_layer_version,
        ),
    )
    events = [
        TypedSSEEvent(
            event=SSEEvent.PROSE_CHUNK,
            payload=ProseChunk(markdown=content),
        )
    ]
    if chips:
        events.append(
            TypedSSEEvent(
                event=SSEEvent.FOLLOW_UPS,
                payload=FollowUps(items=chips),
            )
        )
    events.append(
        TypedSSEEvent(
            event=SSEEvent.DONE,
            payload=_done_for_assistant_turn(stored_turn),
        )
    )
    return event_stream(events)
