from __future__ import annotations

from backend.storage.conversations import StoredConversationTurn
from backend.storage.feedback import StoredFeedback


def compute_feedback_aggregate(
    rows: list[StoredFeedback],
) -> tuple[int, int]:
    """Count positive and negative ratings from a list of stored feedback rows.

    Returns (positive_count, negative_count).
    """
    positive = sum(1 for row in rows if row.rating == 1)
    negative = sum(1 for row in rows if row.rating == -1)
    return positive, negative


def linked_identifiers_for_turn(turn: StoredConversationTurn) -> dict[str, object]:
    """Bind wrong/unhelpful feedback to the turn and its trace."""
    return {
        "conversation_id": str(turn.conversation_id),
        "turn_id": str(turn.id),
        "semantic_layer_version": turn.semantic_layer_version,
        "artifact_id": None,
        "operation_id": None,
        "trace_turn_id": str(turn.id),
    }
