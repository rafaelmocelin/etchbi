"""Configurator agent API routes (Phase 1, Slice 6).

Endpoints:
  POST /start    — start a configurator session for a dataset
  GET  /messages — SSE stream of agent events
  POST /answer   — deliver an admin answer to the waiting agent
  POST /finalize — signal the agent to finalize immediately
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, JsonValue

from backend.agents.configurator import (
    FINALIZE_SIGNAL,
    ConfiguratorLoopController,
    build_configurator_client,
)
from backend.api.middleware.auth import require_workspace_scope
from backend.api.model_setup import require_configurator_model
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.query.pool import CustomerPool, shared_customer_pool
from backend.shared.config import get_settings
from backend.shared.sse_events import (
    AskClarificationStarted,
    Heartbeat,
    SSEEvent,
    TypedSSEEvent,
)
from backend.storage.configurator_sessions import (
    AnswerEvent,
    ConfiguratorSessionFinalizedError,
    ConfiguratorSessionIdempotencyConflictError,
    ConfiguratorSessionLeaseConflictError,
    ConfiguratorSessionVersionConflictError,
    DecisionEvent,
    FinalizedEvent,
    ProgressEvent,
    PublicConfiguratorEvent,
    PublicConfiguratorState,
    QuestionEvent,
    StoredConfiguratorEvent,
    StoredConfiguratorSession,
    acquire_resume_lease,
    append_answer,
    append_event,
    create_or_resume_session,
    get_resumable_session,
    list_events,
    release_resume_lease,
)
from backend.storage.configurator_sessions import (
    ErrorEvent as DurableErrorEvent,
)
from backend.storage.datasets import StoredDataset
from backend.storage.datasets import get as get_dataset

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/datasets/{dataset_id}")

# ── In-memory session registry ─────────────────────────────────────────────────
# Maps (workspace_id, dataset_id) → _Session.
# Sessions are created on /start and kept while the controller task is active.


@dataclass
class _Session:
    event_queue: asyncio.Queue[TypedSSEEvent | None]
    answer_queue: asyncio.Queue[str]
    task: asyncio.Task[None] | None = None
    pending_clarification: TypedSSEEvent | None = None
    durable_session: StoredConfiguratorSession | None = None
    resume_owner: uuid.UUID | None = None
    durable_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    lease_renewal_task: asyncio.Task[None] | None = None
    sse_attached: bool = False


_sessions: dict[tuple[uuid.UUID, uuid.UUID], _Session] = {}
_start_locks: dict[tuple[uuid.UUID, uuid.UUID], asyncio.Lock] = {}
_customer_pool: CustomerPool | None = None
HEARTBEAT_INTERVAL_SECONDS = 15.0
RESUME_LEASE_SECONDS = 60
RESUME_LEASE_RENEW_INTERVAL_SECONDS = 20.0
MAX_CONSECUTIVE_LEASE_RENEWAL_FAILURES = 2


def _get_session(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> _Session | None:
    return _sessions.get((workspace_id, dataset_id))


def _put_session(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, session: _Session
) -> None:
    _sessions[(workspace_id, dataset_id)] = session


def _drop_session(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> None:
    _sessions.pop((workspace_id, dataset_id), None)


def _dataset_start_lock(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> asyncio.Lock:
    key = (workspace_id, dataset_id)
    lock = _start_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _start_locks[key] = lock
    return lock


# ── Response models ────────────────────────────────────────────────────────────


class StartResponse(BaseModel):
    dataset_id: uuid.UUID
    status: str
    session_id: uuid.UUID


class AnswerRequest(BaseModel):
    answer: str
    answer_id: str | None = None
    question_id: str


class ConfiguratorSessionResponse(BaseModel):
    session: StoredConfiguratorSession
    events: list[StoredConfiguratorEvent]


# ── Routes ─────────────────────────────────────────────────────────────────────


@router.post(
    "/configurator/start",
    response_model=StartResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.RUN_CONFIGURATOR),
    ],
)
async def start_configurator(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> StartResponse:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found",
        )

    async with _dataset_start_lock(workspace_id, dataset_id):
        return await _start_configurator_locked(workspace_id, dataset_id, dataset)


async def _start_configurator_locked(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dataset: StoredDataset,
) -> StartResponse:
    existing_session = _get_session(workspace_id, dataset_id)
    if existing_session is not None:
        if existing_session.task is not None and not existing_session.task.done():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configurator session already running for this dataset",
            )
        _drop_session(workspace_id, dataset_id)

    # Allow attachment to a running session above, but never acquire a
    # new durable lease if the workspace has no model to run it with.
    await require_configurator_model(workspace_id)
    durable_candidate = await create_or_resume_session(
        workspace_id,
        dataset_id,
        PublicConfiguratorState.model_validate(
            {
                "phase": "clarifying",
                "progress_percent": 0,
                "draft_semantic_layer": dataset.semantic_layer,
            }
        ),
    )
    if durable_candidate is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    was_resumed = durable_candidate.version > 0
    durable_events = (
        await list_events(workspace_id, durable_candidate.id) if was_resumed else []
    )
    resume_question = _pending_question(durable_candidate, durable_events)
    resume_owner = uuid.uuid4()
    try:
        durable_session = await acquire_resume_lease(
            workspace_id,
            durable_candidate.id,
            resume_owner,
            expected_version=durable_candidate.version,
            lease_seconds=RESUME_LEASE_SECONDS,
        )
    except ConfiguratorSessionLeaseConflictError:
        # A killed API process can leave an unexpired lease with no local
        # controller. Concurrent starts on this process are serialized above.
        if _get_session(workspace_id, dataset_id) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configurator session already running for this dataset",
            ) from None
        logger.warning(
            "Stealing Configurator resume lease with no local session",
            extra={"session_id": str(durable_candidate.id)},
        )
        try:
            durable_session = await acquire_resume_lease(
                workspace_id,
                durable_candidate.id,
                resume_owner,
                expected_version=durable_candidate.version,
                lease_seconds=RESUME_LEASE_SECONDS,
                steal=True,
            )
        except ConfiguratorSessionVersionConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configurator session is already resuming",
            ) from exc
    except ConfiguratorSessionVersionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Configurator session is already resuming",
        ) from exc

    event_queue: asyncio.Queue[TypedSSEEvent | None] = asyncio.Queue()
    answer_queue: asyncio.Queue[str] = asyncio.Queue()

    session = _Session(
        event_queue=event_queue,
        answer_queue=answer_queue,
        durable_session=durable_session,
        resume_owner=resume_owner,
        pending_clarification=(
            _question_sse(resume_question) if resume_question is not None else None
        ),
    )
    _put_session(workspace_id, dataset_id, session)

    async def event_sink(event: TypedSSEEvent) -> None:
        if event.event == SSEEvent.ASK_CLARIFICATION_STARTED:
            session.pending_clarification = event
        elif event.event in (SSEEvent.DONE, SSEEvent.ERROR):
            session.pending_clarification = None

        async with session.durable_lock:
            current_durable = session.durable_session
            if current_durable is None:
                raise RuntimeError("Configurator session lost its durable checkpoint.")
            persisted = await _durable_event_for_sse(current_durable, event)
            if persisted is not None:
                session.durable_session = persisted
                if event.event == SSEEvent.ASK_CLARIFICATION_STARTED:
                    event = TypedSSEEvent(
                        event=SSEEvent.ASK_CLARIFICATION_STARTED,
                        payload=AskClarificationStarted.model_validate(
                            {
                                **event.payload.model_dump(mode="json"),
                                "question_id": (
                                    persisted.resumable_state.next_question_id
                                ),
                            }
                        ),
                    )
                    session.pending_clarification = event

        await session.event_queue.put(event)
        if event.event in (SSEEvent.DONE, SSEEvent.ERROR):
            await session.event_queue.put(None)  # end-of-stream sentinel

    async def checkpoint_sink(layer: dict[str, JsonValue]) -> None:
        async with session.durable_lock:
            current_durable = session.durable_session
            if current_durable is None:
                raise RuntimeError("Configurator session lost its durable checkpoint.")
            fingerprint = hashlib.sha256(
                json.dumps(layer, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
            result = await append_event(
                workspace_id,
                current_durable.id,
                DecisionEvent(
                    decision_key="draft_semantic_layer",
                    value=layer,
                ),
                next_state=current_durable.resumable_state.model_copy(
                    update={"draft_semantic_layer": layer}
                ),
                expected_version=current_durable.version,
                idempotency_key=f"semantic-progress:{fingerprint}",
            )
            session.durable_session = result.session

    configurator_client = await build_configurator_client(
        workspace_id, durable_session.id
    )

    controller = ConfiguratorLoopController(
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        client=configurator_client,
        customer_pool=_get_pool(),
        event_sink=event_sink,
        answer_queue=answer_queue,
        resume_state=(durable_session.resumable_state if was_resumed else None),
        resume_question=(
            resume_question.prompt if resume_question is not None else None
        ),
        resume_answers=(
            _answered_clarifications(durable_events) if was_resumed else ()
        ),
        checkpoint_sink=checkpoint_sink,
        max_turns=get_settings().configurator_max_turns,
    )

    renewal_task = asyncio.create_task(
        _renew_resume_lease(
            workspace_id,
            session,
            interval_seconds=RESUME_LEASE_RENEW_INTERVAL_SECONDS,
            lease_seconds=RESUME_LEASE_SECONDS,
        )
    )
    session.lease_renewal_task = renewal_task

    async def run_and_release() -> None:
        try:
            await controller.run()
        finally:
            renewal_task.cancel()
            with suppress(asyncio.CancelledError):
                await renewal_task
            session.lease_renewal_task = None
            async with session.durable_lock:
                current = session.durable_session
                owner = session.resume_owner
                if (
                    current is not None
                    and owner is not None
                    and current.status != "finalized"
                ):
                    try:
                        session.durable_session = await release_resume_lease(
                            workspace_id,
                            current.id,
                            owner,
                            expected_version=current.version,
                        )
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            "Failed to release Configurator resume lease",
                            extra={"session_id": str(current.id)},
                        )

    task = asyncio.create_task(run_and_release())
    task.add_done_callback(_make_task_done_callback(session))
    session.task = task

    return StartResponse(
        dataset_id=dataset_id,
        status="resumed" if was_resumed else "started",
        session_id=durable_session.id,
    )


@router.get(
    "/configurator/session",
    response_model=ConfiguratorSessionResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.RUN_CONFIGURATOR),
    ],
)
async def get_configurator_session(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> ConfiguratorSessionResponse:
    durable = await get_resumable_session(workspace_id, dataset_id)
    if durable is None:
        raise HTTPException(status_code=404, detail="No resumable session")
    return ConfiguratorSessionResponse(
        session=durable,
        events=await list_events(workspace_id, durable.id),
    )


@router.get(
    "/configurator/messages",
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.RUN_CONFIGURATOR),
    ],
)
async def stream_messages(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> StreamingResponse:
    session = _get_session(workspace_id, dataset_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active configurator session for this dataset",
        )

    async def _generate() -> AsyncGenerator[str, None]:
        # A second /messages subscriber (reconnect, HMR, a lingering fetch)
        # must not share the live queue: the stale generator would steal the
        # next ask_clarification_started and the new client would never see it.
        if session.sse_attached:
            live_queue: asyncio.Queue[TypedSSEEvent | None] = asyncio.Queue()
            session.event_queue = live_queue
        else:
            live_queue = session.event_queue
        session.sse_attached = True
        try:
            if session.pending_clarification is not None:
                yield _format_sse(session.pending_clarification)

            while True:
                try:
                    item = await asyncio.wait_for(
                        live_queue.get(),
                        timeout=HEARTBEAT_INTERVAL_SECONDS,
                    )
                except TimeoutError:
                    yield _format_sse(
                        TypedSSEEvent(
                            event=SSEEvent.HEARTBEAT,
                            payload=Heartbeat(),
                        )
                    )
                    continue
                if item is None:
                    break
                yield _format_sse(item)
                if item.event in (SSEEvent.DONE, SSEEvent.ERROR):
                    break
        finally:
            if session.event_queue is live_queue:
                session.sse_attached = False
            if session.task is None or session.task.done():
                _drop_session(workspace_id, dataset_id)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/configurator/answer",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.RUN_CONFIGURATOR),
    ],
)
async def post_answer(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    body: AnswerRequest,
    request: Request,
) -> dict[str, str]:
    session = _get_session(workspace_id, dataset_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active configurator session for this dataset",
        )
    duplicate = False
    async with session.durable_lock:
        durable = session.durable_session
        if durable is None:
            durable = await get_resumable_session(workspace_id, dataset_id)
        if durable is not None:
            question_id = body.question_id
            answer_id = body.answer_id or str(
                uuid.uuid5(
                    durable.id,
                    f"{question_id}:{' '.join(body.answer.split())}",
                )
            )
            answer_event = AnswerEvent(
                question_id=question_id,
                answer_id=answer_id,
                value=body.answer,
            )
            prior_events = await list_events(workspace_id, durable.id)
            prior_answer = next(
                (
                    stored.event
                    for stored in reversed(prior_events)
                    if isinstance(stored.event, AnswerEvent)
                    and stored.event.answer_id == answer_id
                ),
                None,
            )
            if prior_answer is not None:
                if prior_answer != answer_event:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Answer id was already used with different content",
                    )
                return {"status": "duplicate"}

            pending_question_id = durable.resumable_state.next_question_id
            if pending_question_id is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Configurator is not waiting for an answer",
                )
            if question_id != pending_question_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Answer does not match the pending question",
                )
            next_state = durable.resumable_state.model_copy(
                update={"next_question_id": None}
            )
            appended = await append_answer(
                workspace_id,
                durable.id,
                answer_event,
                next_state=next_state,
                expected_version=durable.version,
                created_by=getattr(getattr(request, "state", None), "user_id", None),
            )
            session.durable_session = appended.session
            duplicate = appended.duplicate
    if duplicate:
        return {"status": "duplicate"}
    session.pending_clarification = None
    await session.answer_queue.put(body.answer)
    return {"status": "queued"}


@router.post(
    "/configurator/finalize",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.RUN_CONFIGURATOR),
    ],
)
async def request_finalize(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> dict[str, str]:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is not None and dataset.configurator_state == "ready":
        return {"status": "already_finalized"}

    async with _dataset_start_lock(workspace_id, dataset_id):
        session = _get_session(workspace_id, dataset_id)
        if session is not None and (session.task is None or session.task.done()):
            # A crashed run leaves the in-memory session registered with a
            # finished task. Finish now used to 202 without restarting, so the
            # UI sat on "Finishing…" / the last error with no way forward.
            _drop_session(workspace_id, dataset_id)
            session = None
        if session is None:
            if dataset is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dataset not found",
                )
            await _start_configurator_locked(workspace_id, dataset_id, dataset)
            session = _get_session(workspace_id, dataset_id)
            if session is None:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to resume configurator session",
                )

    durable_in_memory = session.durable_session
    if durable_in_memory is not None and durable_in_memory.status == "finalized":
        return {"status": "already_finalized"}
    session.pending_clarification = None
    async with session.durable_lock:
        durable = session.durable_session
        if durable is None:
            durable = await get_resumable_session(workspace_id, dataset_id)
        if durable is not None:
            if durable.status == "finalized":
                session.durable_session = durable
                return {"status": "already_finalized"}
            progress = max(90, durable.resumable_state.progress_percent)
            try:
                appended = await append_event(
                    workspace_id,
                    durable.id,
                    ProgressEvent(
                        step="forced_finalize",
                        progress_percent=90,
                        label="Administrator requested finalization.",
                    ),
                    next_state=durable.resumable_state.model_copy(
                        update={
                            "phase": "finalizing",
                            "progress_percent": progress,
                            "next_question_id": None,
                        }
                    ),
                    expected_version=durable.version,
                    idempotency_key="forced_finalize",
                )
                session.durable_session = appended.session
            except (
                ConfiguratorSessionIdempotencyConflictError,
                ConfiguratorSessionFinalizedError,
                ConfiguratorSessionVersionConflictError,
            ):
                refreshed = await get_resumable_session(workspace_id, dataset_id)
                if refreshed is not None:
                    session.durable_session = refreshed
    if session.task is not None and not session.task.done():
        await session.answer_queue.put(FINALIZE_SIGNAL)
    return {"status": "finalize_requested"}


# ── helpers ────────────────────────────────────────────────────────────────────


async def _renew_resume_lease(
    workspace_id: uuid.UUID,
    session: _Session,
    *,
    interval_seconds: float,
    lease_seconds: int,
) -> None:
    """Renew while the controller is active; stop it if ownership cannot be kept."""

    consecutive_failures = 0
    while True:
        await asyncio.sleep(interval_seconds)
        task = session.task
        if task is not None and task.done():
            return
        try:
            async with session.durable_lock:
                durable = session.durable_session
                owner = session.resume_owner
                if durable is None or owner is None or durable.status == "finalized":
                    return
                # Cancellation may arrive after PostgreSQL commits the version
                # bump but before ``acquire_resume_lease`` returns. If we let it
                # cut through that boundary, the durable row advances while the
                # in-memory snapshot stays one version behind; the next writer
                # (including cleanup) then conflicts with our own renewal. Keep
                # the database mutation alive and publish its returned snapshot
                # before propagating cancellation.
                renewal = asyncio.create_task(
                    acquire_resume_lease(
                        workspace_id,
                        durable.id,
                        owner,
                        expected_version=durable.version,
                        lease_seconds=lease_seconds,
                    )
                )
                try:
                    renewed = await asyncio.shield(renewal)
                except asyncio.CancelledError:
                    renewed = await renewal
                    session.durable_session = renewed
                    raise
                session.durable_session = renewed
            consecutive_failures = 0
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            consecutive_failures += 1
            logger.warning(
                "Failed to renew Configurator resume lease",
                extra={
                    "session_id": (
                        str(session.durable_session.id)
                        if session.durable_session is not None
                        else None
                    ),
                    "consecutive_failures": consecutive_failures,
                },
            )
            if consecutive_failures >= MAX_CONSECUTIVE_LEASE_RENEWAL_FAILURES:
                active_task = session.task
                if active_task is not None and not active_task.done():
                    active_task.cancel()
                return


def _pending_question(
    durable: StoredConfiguratorSession,
    events: list[StoredConfiguratorEvent],
) -> QuestionEvent | None:
    question_id = durable.resumable_state.next_question_id
    if question_id is None:
        return None
    for stored in reversed(events):
        if (
            isinstance(stored.event, QuestionEvent)
            and stored.event.question_id == question_id
        ):
            return stored.event
    return None


def _answered_clarifications(
    events: list[StoredConfiguratorEvent],
) -> tuple[tuple[str, str], ...]:
    prompts: dict[str, str] = {}
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for stored in events:
        event = stored.event
        if isinstance(event, QuestionEvent):
            prompts[event.question_id] = event.prompt
            continue
        if not isinstance(event, AnswerEvent) or event.question_id in seen:
            continue
        prompt = prompts.get(event.question_id)
        if prompt is None:
            continue
        value = event.value
        answer = value if isinstance(value, str) else str(value)
        pairs.append((prompt, answer))
        seen.add(event.question_id)
    return tuple(pairs)


def _question_sse(question: QuestionEvent) -> TypedSSEEvent:
    return TypedSSEEvent(
        event=SSEEvent.ASK_CLARIFICATION_STARTED,
        payload=AskClarificationStarted(
            question_id=question.question_id,
            question=question.prompt,
            options=question.options,
        ),
    )


async def _durable_event_for_sse(
    durable: StoredConfiguratorSession,
    event: TypedSSEEvent,
) -> StoredConfiguratorSession | None:
    payload = event.payload.model_dump(mode="json")
    state = durable.resumable_state
    public_event: PublicConfiguratorEvent
    if event.event == SSEEvent.ASK_CLARIFICATION_STARTED:
        question = str(payload.get("question", "")).strip()
        question_id = str(uuid.uuid5(durable.id, question))
        public_event = QuestionEvent(
            question_id=question_id,
            prompt=question,
            options=[str(value) for value in payload.get("options", [])],
        )
        next_state = state.model_copy(
            update={
                "phase": "clarifying",
                "next_question_id": question_id,
                "progress_percent": max(50, state.progress_percent),
            }
        )
        idempotency_key = f"question:{question_id}"
    elif event.event == SSEEvent.QUERY_STARTED:
        public_event = ProgressEvent(
            step="profiling",
            progress_percent=max(10, state.progress_percent),
            label=str(payload.get("purpose", "Profiling Dataset")),
        )
        next_state = state.model_copy(
            update={
                "phase": "profiling",
                "progress_percent": public_event.progress_percent,
            }
        )
        idempotency_key = f"query:{payload.get('query_id', durable.version)}"
    elif event.event == SSEEvent.QUERY_COMPLETED:
        public_event = ProgressEvent(
            step="profile_complete",
            progress_percent=max(40, state.progress_percent),
            label="Profile evidence collected.",
        )
        next_state = state.model_copy(
            update={"progress_percent": public_event.progress_percent}
        )
        idempotency_key = f"query-complete:{payload.get('query_id', durable.version)}"
    elif event.event == SSEEvent.ERROR:
        public_event = DurableErrorEvent(
            code=str(payload.get("code", "ConfiguratorError")),
            message=str(payload.get("message", "Configuration failed.")),
        )
        next_state = state
        idempotency_key = f"error:{durable.version}"
    elif event.event == SSEEvent.DONE:
        public_event = FinalizedEvent(
            forced=state.phase == "finalizing",
        )
        next_state = state.model_copy(
            update={
                "phase": "complete",
                "progress_percent": 100,
                "next_question_id": None,
            }
        )
        idempotency_key = "finalized"
    else:
        return None

    result = await append_event(
        durable.workspace_id,
        durable.id,
        public_event,
        next_state=next_state,
        expected_version=durable.version,
        idempotency_key=idempotency_key,
    )
    return result.session


def _format_sse(event: TypedSSEEvent) -> str:
    data = event.payload.model_dump_json()
    return f"event: {event.event.value}\ndata: {data}\n\n"


def _make_task_done_callback(
    session: _Session,
) -> Callable[[asyncio.Task[None]], None]:
    """Return a done-callback that guarantees _generate() is never left hanging.

    The controller's except Exception: block emits an error SSE event and puts a
    sentinel in event_queue for regular exceptions.  But asyncio.CancelledError is
    a BaseException — it bypasses that handler, leaving event_queue empty and
    _generate() blocked indefinitely.  This callback always puts a sentinel so
    _generate() can exit cleanly regardless of how the task ended.
    """

    def _callback(task: asyncio.Task[None]) -> None:
        try:
            task.result()
        except BaseException as exc:  # noqa: BLE001
            if not isinstance(exc, asyncio.CancelledError):
                # Regular exceptions are already logged by the controller;
                # log cancellations here so they're visible in server logs.
                logger.warning(
                    "Configurator task ended with unexpected BaseException: %r",
                    exc,
                )
            # Ensure _generate() is unblocked.  If the error event already put a
            # sentinel, this extra None is harmless — _generate() breaks on the
            # first None it receives. Put on the *live* queue in case a
            # reconnect replaced the original one.
            try:
                session.event_queue.put_nowait(None)
            except Exception:  # noqa: BLE001
                pass

    return _callback


def _get_pool() -> CustomerPool:
    global _customer_pool
    if _customer_pool is None:
        _customer_pool = shared_customer_pool()
    return _customer_pool
