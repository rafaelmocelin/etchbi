"""Durable, public Configurator session state and append-only events.

Only resumable semantic artifacts are accepted here. Model thinking/reasoning is
deliberately absent from every public payload and rejected inside nested state.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import sqlalchemy as sa
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    field_validator,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from backend.models.schema import (
    configurator_session_events_table,
    configurator_sessions_table,
    datasets_table,
    llm_calls_table,
)
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe

SessionStatus = Literal["active", "waiting", "error", "finalized"]
EventType = Literal[
    "question",
    "answer",
    "decision",
    "unresolved",
    "progress",
    "error",
    "finalized",
    "model_call",
]

_PRIVATE_KEYS = frozenset(
    {
        "adaptive_thinking",
        "chain_of_thought",
        "private_reasoning",
        "reasoning",
        "thinking",
        "thinking_trace",
    }
)


class ConfiguratorSessionError(RuntimeError):
    """Base class for typed session conflicts."""


class ConfiguratorSessionNotFoundError(ConfiguratorSessionError):
    pass


class ConfiguratorSessionVersionConflictError(ConfiguratorSessionError):
    def __init__(self, *, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"Expected session version {expected}, found {actual}.")


class ConfiguratorSessionLeaseConflictError(ConfiguratorSessionError):
    pass


class ConfiguratorSessionIdempotencyConflictError(ConfiguratorSessionError):
    pass


class ConfiguratorSessionFinalizedError(ConfiguratorSessionError):
    pass


def _reject_private_keys(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key.casefold() in _PRIVATE_KEYS:
                raise ValueError(f"Private model field {key!r} cannot be persisted.")
            _reject_private_keys(nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_private_keys(nested)
    return value


class PublicConfiguratorState(BaseModel):
    """The complete checkpoint needed to continue after process interruption."""

    model_config = ConfigDict(extra="forbid")

    phase: Literal["profiling", "clarifying", "finalizing", "complete"]
    progress_percent: int = Field(ge=0, le=100)
    next_question_id: str | None = None
    decisions: dict[str, JsonValue] = Field(default_factory=dict)
    unresolved_questions: list[str] = Field(default_factory=list)
    draft_semantic_layer: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("decisions", "draft_semantic_layer")
    @classmethod
    def excludes_private_model_content(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        _reject_private_keys(value)
        return value


class _PublicEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuestionEvent(_PublicEvent):
    event_type: Literal["question"] = "question"
    question_id: str
    prompt: str
    options: list[str] = Field(default_factory=list)


class AnswerEvent(_PublicEvent):
    event_type: Literal["answer"] = "answer"
    question_id: str
    answer_id: str
    value: JsonValue

    @field_validator("value")
    @classmethod
    def excludes_private_answer_content(cls, value: JsonValue) -> JsonValue:
        return _reject_private_keys(value)


class DecisionEvent(_PublicEvent):
    event_type: Literal["decision"] = "decision"
    decision_key: str
    value: JsonValue
    source_question_id: str | None = None

    @field_validator("value")
    @classmethod
    def excludes_private_decision_content(cls, value: JsonValue) -> JsonValue:
        return _reject_private_keys(value)


class UnresolvedEvent(_PublicEvent):
    event_type: Literal["unresolved"] = "unresolved"
    question_id: str
    reason: str


class ProgressEvent(_PublicEvent):
    event_type: Literal["progress"] = "progress"
    step: str
    progress_percent: int = Field(ge=0, le=100)
    label: str


class ErrorEvent(_PublicEvent):
    event_type: Literal["error"] = "error"
    code: str
    message: str
    retryable: bool = True


class FinalizedEvent(_PublicEvent):
    event_type: Literal["finalized"] = "finalized"
    forced: bool = False
    semantic_layer_version: str | None = None


class ModelCallEvent(_PublicEvent):
    event_type: Literal["model_call"] = "model_call"
    llm_call_id: uuid.UUID
    purpose: str
    progress_label: str


PublicConfiguratorEvent = Annotated[
    QuestionEvent
    | AnswerEvent
    | DecisionEvent
    | UnresolvedEvent
    | ProgressEvent
    | ErrorEvent
    | FinalizedEvent
    | ModelCallEvent,
    Field(discriminator="event_type"),
]
_EVENT_ADAPTER: TypeAdapter[PublicConfiguratorEvent] = TypeAdapter(
    PublicConfiguratorEvent
)


class StoredConfiguratorSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    status: SessionStatus
    version: int
    resumable_state: PublicConfiguratorState
    last_error: str | None
    resume_owner: uuid.UUID | None
    resume_lease_expires_at: datetime | None
    finalized_at: datetime | None
    created_at: datetime
    updated_at: datetime


class StoredConfiguratorEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    session_id: uuid.UUID
    seq: int
    event: PublicConfiguratorEvent
    idempotency_key: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class AppendEventResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    session: StoredConfiguratorSession
    event: StoredConfiguratorEvent
    duplicate: bool = False


def _stored_session(row: RowMapping) -> StoredConfiguratorSession:
    return StoredConfiguratorSession.model_validate(dict(row))


def _stored_event(row: RowMapping) -> StoredConfiguratorEvent:
    values = dict(row)
    values["event"] = values.pop("payload")
    values.pop("event_type", None)
    return StoredConfiguratorEvent.model_validate(values)


async def create_or_resume_session(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    initial_state: PublicConfiguratorState,
) -> StoredConfiguratorSession | None:
    """Create the one open session for a Dataset, or return the existing one.

    ``None`` means the Dataset is absent, deleted, or outside the workspace.
    """

    session_id = uuid.uuid4()
    async with metadata_session() as db:
        dataset_exists = await db.scalar(
            sa.select(datasets_table.c.id).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
                datasets_table.c.soft_deleted_at.is_(None),
            )
        )
        if dataset_exists is None:
            return None

        statement = (
            pg_insert(configurator_sessions_table)
            .values(
                id=session_id,
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                resumable_state=json_safe(initial_state.model_dump(mode="json")),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    configurator_sessions_table.c.workspace_id,
                    configurator_sessions_table.c.dataset_id,
                ],
                index_where=configurator_sessions_table.c.status != "finalized",
            )
            .returning(*configurator_sessions_table.c)
        )
        created = (await db.execute(statement)).mappings().one_or_none()
        if created is None:
            existing = (
                await db.execute(
                    sa.select(configurator_sessions_table).where(
                        configurator_sessions_table.c.workspace_id == workspace_id,
                        configurator_sessions_table.c.dataset_id == dataset_id,
                        configurator_sessions_table.c.status != "finalized",
                    )
                )
            ).mappings().one()
            await db.commit()
            return _stored_session(existing)
        await db.commit()
    return _stored_session(created)


async def get_session(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
) -> StoredConfiguratorSession | None:
    async with metadata_session() as db:
        row = (
            await db.execute(
                sa.select(configurator_sessions_table).where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_sessions_table.c.id == session_id,
                )
            )
        ).mappings().one_or_none()
    return _stored_session(row) if row is not None else None


async def get_resumable_session(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> StoredConfiguratorSession | None:
    async with metadata_session() as db:
        row = (
            await db.execute(
                sa.select(configurator_sessions_table)
                .where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_sessions_table.c.dataset_id == dataset_id,
                    configurator_sessions_table.c.status != "finalized",
                )
                .order_by(configurator_sessions_table.c.updated_at.desc())
                .limit(1)
            )
        ).mappings().one_or_none()
    return _stored_session(row) if row is not None else None


async def list_events(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    *,
    after_seq: int = 0,
) -> list[StoredConfiguratorEvent]:
    async with metadata_session() as db:
        rows = (
            await db.execute(
                sa.select(configurator_session_events_table)
                .select_from(
                    configurator_session_events_table.join(
                        configurator_sessions_table,
                        configurator_session_events_table.c.session_id
                        == configurator_sessions_table.c.id,
                    )
                )
                .where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_session_events_table.c.session_id == session_id,
                    configurator_session_events_table.c.seq > after_seq,
                )
                .order_by(configurator_session_events_table.c.seq.asc())
            )
        ).mappings().all()
    return [_stored_event(row) for row in rows]


async def append_event(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    event: PublicConfiguratorEvent,
    *,
    next_state: PublicConfiguratorState,
    expected_version: int,
    idempotency_key: str | None = None,
    created_by: uuid.UUID | None = None,
) -> AppendEventResult:
    """Append one public event and checkpoint with optimistic concurrency."""

    event = _EVENT_ADAPTER.validate_python(event)
    payload = json_safe(event.model_dump(mode="json"))
    async with metadata_session() as db:
        row = (
            await db.execute(
                sa.select(configurator_sessions_table)
                .where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_sessions_table.c.id == session_id,
                )
                .with_for_update()
            )
        ).mappings().one_or_none()
        if row is None:
            raise ConfiguratorSessionNotFoundError(str(session_id))

        if idempotency_key is not None:
            duplicate_row = (
                await db.execute(
                    sa.select(configurator_session_events_table).where(
                        configurator_session_events_table.c.session_id == session_id,
                        configurator_session_events_table.c.idempotency_key
                        == idempotency_key,
                    )
                )
            ).mappings().one_or_none()
            if duplicate_row is not None:
                if (
                    duplicate_row["event_type"] != event.event_type
                    or duplicate_row["payload"] != payload
                ):
                    raise ConfiguratorSessionIdempotencyConflictError(
                        f"Idempotency key {idempotency_key!r} has different content."
                    )
                return AppendEventResult(
                    session=_stored_session(row),
                    event=_stored_event(duplicate_row),
                    duplicate=True,
                )

        actual_version = int(row["version"])
        if actual_version != expected_version:
            raise ConfiguratorSessionVersionConflictError(
                expected=expected_version, actual=actual_version
            )
        if row["status"] == "finalized":
            raise ConfiguratorSessionFinalizedError(str(session_id))

        next_seq = int(
            await db.scalar(
                sa.select(
                    sa.func.coalesce(
                        sa.func.max(configurator_session_events_table.c.seq), 0
                    )
                ).where(configurator_session_events_table.c.session_id == session_id)
            )
            or 0
        ) + 1
        event_row = (
            await db.execute(
                sa.insert(configurator_session_events_table)
                .values(
                    id=uuid.uuid4(),
                    session_id=session_id,
                    seq=next_seq,
                    event_type=event.event_type,
                    payload=payload,
                    idempotency_key=idempotency_key,
                    created_by=created_by,
                )
                .returning(*configurator_session_events_table.c)
            )
        ).mappings().one()

        status: SessionStatus = row["status"]
        values: dict[str, object] = {
            "version": actual_version + 1,
            "resumable_state": json_safe(next_state.model_dump(mode="json")),
            "updated_at": sa.func.now(),
        }
        if event.event_type == "question":
            status = "waiting"
        elif event.event_type == "answer":
            status = "active"
        elif event.event_type == "error":
            status = "error"
            values["last_error"] = event.message
        elif event.event_type == "finalized":
            status = "finalized"
            values["finalized_at"] = sa.func.now()
            values["resume_owner"] = None
            values["resume_lease_expires_at"] = None
        values["status"] = status

        updated = (
            await db.execute(
                sa.update(configurator_sessions_table)
                .where(configurator_sessions_table.c.id == session_id)
                .values(**values)
                .returning(*configurator_sessions_table.c)
            )
        ).mappings().one()
        await db.commit()
    return AppendEventResult(
        session=_stored_session(updated), event=_stored_event(event_row)
    )


async def append_answer(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    event: AnswerEvent,
    *,
    next_state: PublicConfiguratorState,
    expected_version: int,
    created_by: uuid.UUID | None,
) -> AppendEventResult:
    """Append an administrator answer idempotently by its stable answer id."""

    return await append_event(
        workspace_id,
        session_id,
        event,
        next_state=next_state,
        expected_version=expected_version,
        idempotency_key=f"answer:{event.answer_id}",
        created_by=created_by,
    )


async def acquire_resume_lease(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    owner: uuid.UUID,
    *,
    expected_version: int,
    lease_seconds: int = 60,
    steal: bool = False,
) -> StoredConfiguratorSession:
    """Claim one resumable session so concurrent workers cannot both advance it.

    ``steal=True`` takes a still-valid lease from another owner. The API uses
    this only after an orphaned restart: this process has no in-memory
    controller, so the previous holder is gone.
    """

    now = datetime.now(UTC)
    async with metadata_session() as db:
        row = (
            await db.execute(
                sa.select(configurator_sessions_table)
                .where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_sessions_table.c.id == session_id,
                )
                .with_for_update()
            )
        ).mappings().one_or_none()
        if row is None:
            raise ConfiguratorSessionNotFoundError(str(session_id))
        if row["status"] == "finalized":
            raise ConfiguratorSessionFinalizedError(str(session_id))
        actual_version = int(row["version"])
        if actual_version != expected_version:
            raise ConfiguratorSessionVersionConflictError(
                expected=expected_version, actual=actual_version
            )
        current_owner = row["resume_owner"]
        lease_expires_at = row["resume_lease_expires_at"]
        if (
            not steal
            and current_owner is not None
            and current_owner != owner
            and lease_expires_at is not None
            and lease_expires_at > now
        ):
            raise ConfiguratorSessionLeaseConflictError(str(session_id))

        updated = (
            await db.execute(
                sa.update(configurator_sessions_table)
                .where(configurator_sessions_table.c.id == session_id)
                .values(
                    resume_owner=owner,
                    resume_lease_expires_at=now + timedelta(seconds=lease_seconds),
                    status=("active" if row["status"] == "error" else row["status"]),
                    version=actual_version + 1,
                    updated_at=sa.func.now(),
                )
                .returning(*configurator_sessions_table.c)
            )
        ).mappings().one()
        await db.commit()
    return _stored_session(updated)


async def release_resume_lease(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    owner: uuid.UUID,
    *,
    expected_version: int,
) -> StoredConfiguratorSession:
    async with metadata_session() as db:
        row = (
            await db.execute(
                sa.select(configurator_sessions_table)
                .where(
                    configurator_sessions_table.c.workspace_id == workspace_id,
                    configurator_sessions_table.c.id == session_id,
                )
                .with_for_update()
            )
        ).mappings().one_or_none()
        if row is None:
            raise ConfiguratorSessionNotFoundError(str(session_id))
        actual_version = int(row["version"])
        if actual_version != expected_version:
            raise ConfiguratorSessionVersionConflictError(
                expected=expected_version, actual=actual_version
            )
        if row["resume_owner"] != owner:
            raise ConfiguratorSessionLeaseConflictError(str(session_id))
        updated = (
            await db.execute(
                sa.update(configurator_sessions_table)
                .where(configurator_sessions_table.c.id == session_id)
                .values(
                    resume_owner=None,
                    resume_lease_expires_at=None,
                    version=actual_version + 1,
                    updated_at=sa.func.now(),
                )
                .returning(*configurator_sessions_table.c)
            )
        ).mappings().one()
        await db.commit()
    return _stored_session(updated)


async def attribute_model_call(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    llm_call_id: uuid.UUID,
) -> bool:
    """Attach an existing scoped telemetry call to a Configurator session."""

    async with metadata_session() as db:
        session_exists = await db.scalar(
            sa.select(configurator_sessions_table.c.id).where(
                configurator_sessions_table.c.workspace_id == workspace_id,
                configurator_sessions_table.c.id == session_id,
            )
        )
        if session_exists is None:
            raise ConfiguratorSessionNotFoundError(str(session_id))
        result = await db.execute(
            sa.update(llm_calls_table)
            .where(
                llm_calls_table.c.workspace_id == workspace_id,
                llm_calls_table.c.id == llm_call_id,
            )
            .values(configurator_session_id=session_id)
            .returning(llm_calls_table.c.id)
        )
        linked = result.scalar_one_or_none() is not None
        await db.commit()
    return linked
