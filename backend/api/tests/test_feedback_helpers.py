import uuid
from datetime import UTC, datetime

from backend.api.routes.feedback_helpers import linked_identifiers_for_turn
from backend.storage.conversations import StoredConversationTurn


def test_linked_identifiers_include_the_turn_and_its_trace() -> None:
    turn_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn = StoredConversationTurn(
        id=turn_id,
        conversation_id=conversation_id,
        sequence=1,
        role="assistant",
        content="There were 42 orders.",
        sql_runs=[{"sql": "SELECT 1", "designated": True}],
        widget_spec=None,
        semantic_layer_version="semantic-v1",
        context_policy_version="quality-v1",
        seeded_from_pin_id=None,
        seeded_mode=None,
        thinking_trace=[],
        follow_ups=[],
        state="complete",
        origin=None,
        created_at=datetime.now(UTC),
    )
    linked = linked_identifiers_for_turn(turn)
    assert linked["turn_id"] == str(turn_id)
    assert linked["conversation_id"] == str(conversation_id)
    assert linked["trace_turn_id"] == str(turn_id)
    assert linked["semantic_layer_version"] == "semantic-v1"
