"""Keep: save an Answer on its own as a Kept Answer (ADR 0023 point 8).

Keep creates the Pin and nothing else. It does not place the Answer on a report,
create a report or record a Dashboard operation: putting an Answer on a report is
"Add to report", a chat request the model fulfils with `edit_report`.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agents.answer_loop import ANSWER_VISUAL_ID
from backend.kept_answers.visual_view import (
    select_answer_visuals,
    visual_keep_decision,
    visual_view,
)
from backend.models.schema import (
    DashboardVisibility,
    dashboards_table,
    kept_answer_groups_table,
    pins_table,
)
from backend.reports.persist import PinPersistError
from backend.shared.db import metadata_session
from backend.shared.errors import SampleDatasetRestriction
from backend.storage.conversations import (
    StoredConversation,
    StoredConversationTurn,
    get_conversation,
    get_turn,
    list_turns,
    question_for_assistant_turn,
)
from backend.storage.dashboards import (
    DashboardDraft,
    StoredDashboard,
    create_dashboard,
    get_dashboard,
    set_authoring_conversation,
    set_visibility,
)
from backend.storage.kept_answer_groups import (
    KeptAnswerGroupItemDraft,
    StoredKeptAnswerGroup,
    create_kept_answer_group_in_session,
    get_kept_answer_group_in_session,
)
from backend.storage.pins import StoredPin, get_pin

UNTITLED_REPORT_TITLE = "Untitled report"


class KeepRefused(Exception):
    """The turn cannot become a Kept Answer. ``message`` is shown verbatim."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class KeepResult:
    """The Kept Answer. `report_id`, `tile_id` and `operation_id` stay `None`:
    Keep places nothing, so there is no report, tile or operation."""

    pin_id: uuid.UUID
    title: str
    report_id: uuid.UUID | None = None
    tile_id: str | None = None
    operation_id: uuid.UUID | None = None
    created_report: bool = False
    run_continuation: bool = False
    kind: str = "visual"
    kept_answer_id: uuid.UUID | None = None
    visual_count: int = 1
    items: tuple[tuple[str, uuid.UUID, uuid.UUID], ...] = ()


async def dashboard_for_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> StoredDashboard | None:
    """The live report canvas of this conversation, if any."""
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dashboards_table.c.id)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.authoring_conversation_id == conversation_id,
                dashboards_table.c.soft_deleted_at.is_(None),
                dashboards_table.c.archived_at.is_(None),
            )
            .order_by(dashboards_table.c.created_at.asc())
            .limit(1)
        )
        dashboard_id = row.scalar_one_or_none()
    if dashboard_id is None:
        return None
    return await get_dashboard(workspace_id, dashboard_id)


async def ensure_conversation_report(
    workspace_id: uuid.UUID,
    *,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    created_by: uuid.UUID | None,
) -> tuple[StoredDashboard, bool]:
    """Return this conversation's report, creating an untitled private draft."""
    async with _conversation_report_lock(workspace_id, conversation_id):
        existing = await dashboard_for_conversation(workspace_id, conversation_id)
        if existing is not None:
            return existing, False

        try:
            dashboard = await create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id,
                    title=UNTITLED_REPORT_TITLE,
                    created_by=created_by,
                ),
            )
        except SampleDatasetRestriction as exc:
            raise KeepRefused(str(exc)) from exc
        except ValueError as exc:
            raise KeepRefused(str(exc)) from exc

        private = await set_visibility(
            workspace_id,
            dashboard.id,
            DashboardVisibility.PRIVATE,
        )
        if private is None:
            raise KeepRefused("Could not create a private report draft.")
        linked = await set_authoring_conversation(
            workspace_id,
            private.id,
            conversation_id,
        )
        if linked is None:
            # A live partial unique index protects against writers outside this
            # path. Re-read after the conflict so the losing writer converges.
            existing = await dashboard_for_conversation(workspace_id, conversation_id)
            if existing is not None:
                return existing, False
            raise KeepRefused("Could not link the report to this conversation.")
        return linked, True


@asynccontextmanager
async def _conversation_report_lock(
    workspace_id: uuid.UUID, conversation_id: uuid.UUID
):
    """Hold a PostgreSQL session lock across the existing multi-transaction path."""
    from backend.shared.db import metadata_session

    lock_key = f"etchbi:conversation-report:{workspace_id}:{conversation_id}"
    async with metadata_session() as session:
        await session.execute(
            sa.text("SELECT pg_advisory_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": lock_key},
        )
        try:
            yield
        finally:
            await session.execute(
                sa.text("SELECT pg_advisory_unlock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            )


async def keep_turn(
    workspace_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    visual_id: str | None = None,
    scope: str | None = None,
) -> KeepResult:
    """Pin one visual of a validated turn exactly once, on no report.

    ``visual_id=None`` keeps the answer visual.

    The conversation-keyed transaction advisory lock spans the idempotency
    check, child Pin versions and optional group rows, so concurrent requests
    converge on one saved item and a failed child rolls the whole Keep back.
    """
    async with metadata_session() as guard_session:
        lock_key = int.from_bytes(
            conversation_id.bytes[:8], byteorder="big", signed=True
        )
        await guard_session.execute(sa.select(sa.func.pg_advisory_xact_lock(lock_key)))
        result = await _keep_turn_under_conversation_lock(
            guard_session,
            workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            visual_id=visual_id,
            scope=scope,
        )
        await guard_session.commit()
        return result


async def _keep_turn_under_conversation_lock(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    visual_id: str | None = None,
    scope: str | None = None,
) -> KeepResult:
    turn = await get_turn(workspace_id, turn_id)
    if turn is None:
        raise KeepRefused("That answer is no longer available.")
    if turn.conversation_id != conversation_id:
        raise KeepRefused("That answer does not belong to this conversation.")

    whole_answer = scope == "answer"
    try:
        selected = select_answer_visuals(turn) if whole_answer else None
    except ValueError as exc:
        raise KeepRefused(str(exc)) from exc
    if selected is not None:
        if not selected:
            raise KeepRefused("This answer has no visuals to keep.")
        ineligible = next(
            (item for item in selected if not item.decision.eligible), None
        )
        if ineligible is not None:
            raise KeepRefused(
                ineligible.decision.reason or "This answer cannot be kept yet."
            )
        visual_ids = [item.visual_id for item in selected]
    else:
        visual_id = visual_id or ANSWER_VISUAL_ID
        view = visual_view(turn, visual_id)
        decision = visual_keep_decision(turn, visual_id)
        if view is None or decision is None:
            raise KeepRefused("That chart is no longer in this answer.")
        if not decision.eligible:
            raise KeepRefused(decision.reason or "This answer cannot be kept yet.")
        visual_ids = [visual_id]

    conversation = await get_conversation(workspace_id, conversation_id)
    if conversation is None:
        raise KeepRefused("This conversation is no longer available.")

    if whole_answer:
        # `scope == "answer"` selected the visuals above; `None` only otherwise.
        assert selected is not None
        existing_group_id = await session.scalar(
            sa.select(kept_answer_groups_table.c.id)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.turn_id == turn_id,
                kept_answer_groups_table.c.soft_deleted_at.is_(None),
            )
            .limit(1)
        )
        if existing_group_id is not None:
            existing_group = await get_kept_answer_group_in_session(
                session, workspace_id, existing_group_id
            )
            assert existing_group is not None
            return _group_keep_result(existing_group)

        turns = await list_turns(workspace_id, conversation_id)
        question = question_for_assistant_turn(turns, turn.id)
        if question is None:
            raise KeepRefused("Could not resolve the source question for this answer.")
        items: list[KeptAnswerGroupItemDraft] = []
        item_results = []
        source_queries = []
        for ordinal, selected_visual_id in enumerate(visual_ids):
            view = visual_view(turn, selected_visual_id)
            assert view is not None
            selected_visual = selected[ordinal]
            pin = await _create_child_pin(
                session,
                workspace_id,
                conversation,
                turn,
                view,
                selected_visual_id,
                user_id,
                "kept_answer_group",
            )
            assert pin.current_version_id is not None
            items.append(
                KeptAnswerGroupItemDraft(
                    visual_id=selected_visual_id,
                    ordinal=ordinal,
                    pin_id=pin.id,
                    saved_pin_version_id=pin.current_version_id,
                )
            )
            item_results.append((selected_visual_id, pin.id, pin.current_version_id))
            source_queries.append(
                {
                    "visual_id": selected_visual_id,
                    "title": selected_visual.title,
                    "query_id": selected_visual.query_id,
                    "sql": pin.sql,
                }
            )
        title = (
            " · ".join(item.title for item in selected if item.title) or "Kept Answer"
        )
        group = await create_kept_answer_group_in_session(
            session,
            workspace_id=workspace_id,
            dataset_id=conversation.dataset_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            title=title[:200],
            original_question=question,
            original_markdown=turn.content or "",
            source_provenance={
                "written_at": turn.created_at.isoformat(),
                "semantic_layer_version": turn.semantic_layer_version,
                "context_policy_version": turn.context_policy_version,
                "visual_ids": visual_ids,
                "source_queries": source_queries,
            },
            created_by=user_id,
            items=items,
        )
        return KeepResult(
            pin_id=item_results[0][1],
            title=group.title,
            kind="answer",
            kept_answer_id=group.id,
            visual_count=len(items),
            items=tuple(item_results),
        )

    visual_id = visual_ids[0]
    existing = await _find_kept_pin(workspace_id, turn_id, visual_id)
    if existing is not None:
        return KeepResult(pin_id=existing.id, title=existing.title)

    view = visual_view(turn, visual_id)
    assert view is not None
    pin = await _create_child_pin(
        session, workspace_id, conversation, turn, view, visual_id, user_id, "manual"
    )
    return KeepResult(
        pin_id=pin.id,
        title=pin.title,
    )


async def _create_child_pin(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    conversation: StoredConversation,
    turn: StoredConversationTurn,
    view: StoredConversationTurn,
    visual_id: str,
    user_id: uuid.UUID,
    origin: str,
) -> StoredPin:
    from backend.api.routes.dashboards import _create_pin_from_turn

    try:
        return await _create_pin_from_turn(
            workspace_id=workspace_id,
            dataset_id=conversation.dataset_id,
            dashboard_id=None,
            turn_id=turn.id,
            created_by=user_id,
            layout_hint=None,
            origin=origin,
            prefetched_turn=view,
            visual_id=visual_id,
            session=session,
        )
    except HTTPException as exc:
        detail = exc.detail
        raise KeepRefused(
            detail if isinstance(detail, str) else "This answer cannot be kept yet."
        ) from exc
    except (PinPersistError, ValueError) as exc:
        raise KeepRefused(str(exc)) from exc


def _group_keep_result(group: StoredKeptAnswerGroup) -> KeepResult:
    items = tuple(
        (item.visual_id, item.pin_id, item.saved_pin_version_id) for item in group.items
    )
    return KeepResult(
        pin_id=group.items[0].pin_id,
        title=group.title,
        kind="answer",
        kept_answer_id=group.id,
        visual_count=len(items),
        items=items,
    )


async def _find_kept_pin(
    workspace_id: uuid.UUID, turn_id: uuid.UUID, visual_id: str = ANSWER_VISUAL_ID
) -> StoredPin | None:
    """The live Pin Keep already made from this turn's visual, if any.

    A Pin with no `visual_id` was made before visuals and counts as the answer
    visual's.
    """
    if visual_id == ANSWER_VISUAL_ID:
        same_visual = sa.or_(
            pins_table.c.visual_id == ANSWER_VISUAL_ID,
            pins_table.c.visual_id.is_(None),
        )
    else:
        same_visual = pins_table.c.visual_id == visual_id
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(pins_table.c.id)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.turn_id == turn_id,
                same_visual,
                pins_table.c.origin == "manual",
                pins_table.c.soft_deleted_at.is_(None),
            )
            .order_by(pins_table.c.created_at.asc())
            .limit(1)
        )
        pin_id = row.scalar_one_or_none()
    if pin_id is None:
        return None
    return await get_pin(workspace_id, pin_id)
