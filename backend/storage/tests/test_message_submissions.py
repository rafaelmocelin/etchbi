"""Submission IDs map retries to one durable pair of conversation turns."""

from __future__ import annotations

import asyncio
import uuid

from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.storage.conversations import (
    AssistantTurnDraft,
    UserTurnDraft,
    create_conversation,
    list_turns,
)
from backend.storage.message_submissions import (
    message_body_hash,
    message_execution_guard,
    reserve_message_submission,
)


def test_same_request_is_race_safe_and_rejects_a_different_body() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    request_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            body = {
                "content": "Add this Answer to the Report",
                "add_to_report": {"turn_id": "t1"},
            }
            digest = message_body_hash(body)

            async def reserve():
                return await reserve_message_submission(
                    workspace_id,
                    conversation.id,
                    request_id,
                    digest,
                    UserTurnDraft(content="Add this Answer to the Report"),
                    AssistantTurnDraft(
                        content=None,
                        sql_runs=[],
                        widget_spec=None,
                        thinking_trace=[],
                        state="streaming",
                    ),
                )

            first, replay = await asyncio.gather(reserve(), reserve())
            assert first is not None and replay is not None
            assert len({first.user_turn.id, replay.user_turn.id}) == 1
            assert len({first.assistant_turn.id, replay.assistant_turn.id}) == 1
            assert sorted((first.replayed, replay.replayed)) == [False, True]
            assert len(await list_turns(workspace_id, conversation.id)) == 2
            mismatch = await reserve_message_submission(
                workspace_id,
                conversation.id,
                request_id,
                message_body_hash({"content": "different"}),
                UserTurnDraft(content="different"),
                AssistantTurnDraft(
                    content=None,
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="streaming",
                ),
            )
            assert mismatch is None
        finally:
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


def test_execution_guard_try_fails_while_another_owner_holds_it() -> None:
    """A non-waiting guard reports False while another owner holds the same turn."""
    turn_id = uuid.uuid4()

    async def scenario() -> None:
        async with message_execution_guard(turn_id) as owned:
            assert owned is True
            async with message_execution_guard(turn_id, wait=False) as acquired:
                assert acquired is False

    run_db(scenario())


def test_execution_guard_is_released_when_the_owner_exits() -> None:
    """The turn's execution guard frees up once its owner's context exits."""
    turn_id = uuid.uuid4()

    async def scenario() -> None:
        async with message_execution_guard(turn_id):
            pass
        async with message_execution_guard(turn_id, wait=False) as acquired:
            assert acquired is True

    run_db(scenario())


def test_execution_guards_for_different_turns_do_not_block_each_other() -> None:
    """Holding one turn's guard leaves a different turn's guard available."""
    turn_a, turn_b = uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        async with message_execution_guard(turn_a):
            async with message_execution_guard(turn_b, wait=False) as acquired:
                assert acquired is True

    run_db(scenario())


def test_waiting_owner_acquires_after_the_holder_exits() -> None:
    """A waiting guard only enters after the holder has released the turn."""
    turn_id = uuid.uuid4()

    async def scenario() -> None:
        holding = asyncio.Event()
        released = asyncio.Event()

        async def holder() -> None:
            async with message_execution_guard(turn_id) as owned:
                assert owned is True
                holding.set()
                await asyncio.sleep(0.2)
                released.set()

        async def waiter() -> None:
            await holding.wait()
            async with message_execution_guard(turn_id) as owned:
                assert owned is True
                assert released.is_set()

        await asyncio.wait_for(asyncio.gather(holder(), waiter()), timeout=5)

    run_db(scenario())
