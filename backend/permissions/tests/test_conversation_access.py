from __future__ import annotations

import uuid
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from backend.permissions.conversation_access import (
    resolve_authorized_conversation,
)
from backend.permissions.dataset_access import DatasetAccess
from backend.permissions.tests.test_dataset_access import (
    _cleanup_scenario,
    _seed_scenario,
    run_dataset_access_test,
)
from backend.storage.conversations import (
    AssistantTurnDraft,
    append_assistant_turn,
    create_conversation,
)


def test_resolver_returns_typed_conversation_and_required_turn() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role="member",
            grant=(True, True),
        )
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Authorized answer",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )

            authorized = await resolve_authorized_conversation(
                workspace_id,
                user_id,
                None,
                DatasetAccess.CHAT,
                action="feedback",
                turn_id=turn.id,
                required_turn_role="assistant",
                route_category="turn",
            )

            assert authorized.conversation.id == conversation.id
            assert authorized.conversation.dataset_id == dataset_id
            assert authorized.turn is not None
            assert authorized.turn.id == turn.id
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)


def test_resolver_denial_is_non_enumerating_and_privacy_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        missing_turn_id = uuid.uuid4()
        protected_content = "private quarterly forecast"
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role="member",
            grant=None,
        )
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            protected_turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content=protected_content,
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
            errors: list[HTTPException] = []
            denial_log = Mock()
            monkeypatch.setattr(
                "backend.permissions.conversation_access.logger.info",
                denial_log,
            )
            for turn_id in (protected_turn.id, missing_turn_id):
                with pytest.raises(HTTPException) as caught:
                    await resolve_authorized_conversation(
                        workspace_id,
                        user_id,
                        None,
                        DatasetAccess.CHAT,
                        action="feedback",
                        turn_id=turn_id,
                        required_turn_role="assistant",
                        route_category="turn",
                    )
                errors.append(caught.value)

            assert [(error.status_code, error.detail) for error in errors] == [
                (404, "Assistant turn not found for workspace"),
                (404, "Assistant turn not found for workspace"),
            ]
            assert denial_log.call_count == 2
            for call in denial_log.call_args_list:
                assert call.args == ("conversation_authorization_denied",)
                record_values = call.kwargs["extra"]
                assert record_values == {
                    "authorization_action": "feedback",
                    "required_dataset_access": "chat",
                    "required_workspace_capability": None,
                    "route_category": "turn",
                }
                serialized_record = " ".join(
                    str(value)
                    for value in (*call.args, *record_values.values())
                )
                assert str(workspace_id) not in serialized_record
                assert str(user_id) not in serialized_record
                assert str(conversation.id) not in serialized_record
                assert str(protected_turn.id) not in serialized_record
                assert str(missing_turn_id) not in serialized_record
                assert protected_content not in serialized_record
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)


def test_resolver_rejects_granted_conversation_outside_required_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        required_dataset_id = uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role="member",
            grant=(True, True),
        )
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            denial_log = Mock()
            monkeypatch.setattr(
                "backend.permissions.conversation_access.logger.info",
                denial_log,
            )

            with pytest.raises(HTTPException) as caught:
                await resolve_authorized_conversation(
                    workspace_id,
                    user_id,
                    conversation.id,
                    DatasetAccess.CHAT,
                    action="dashboard_authoring",
                    required_dataset_id=required_dataset_id,
                )

            assert caught.value.status_code == 404
            assert caught.value.detail == "Conversation not found for workspace"
            denial_log.assert_called_once_with(
                "conversation_authorization_denied",
                extra={
                    "authorization_action": "dashboard_authoring",
                    "required_dataset_access": "chat",
                    "required_workspace_capability": None,
                    "route_category": "conversation",
                },
            )
            serialized_log = str(denial_log.call_args)
            assert str(workspace_id) not in serialized_log
            assert str(user_id) not in serialized_log
            assert str(dataset_id) not in serialized_log
            assert str(required_dataset_id) not in serialized_log
            assert str(conversation.id) not in serialized_log
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)
