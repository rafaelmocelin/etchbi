"""Test doubles for the model and the customer pool, shared across suites."""

from __future__ import annotations

import uuid
from typing import Any

from backend.query.pool import QueryResult


class FakeInsightClient:
    """A model that replays a script of turns, repeating the last one."""

    def __init__(self, turns) -> None:
        self._turns = list(turns)
        self._cursor = 0
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]], str]] = []
        self.tool_config: dict[str, Any] | None = None

    def set_tool_config(self, tool_config: dict[str, Any]) -> None:
        self.tool_config = tool_config

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ):
        del conversation_id, on_text_delta
        self.calls.append((system, messages, purpose))
        index = min(self._cursor, len(self._turns) - 1)
        self._cursor += 1
        return self._turns[index]


class StubPool:
    """A customer pool that returns the same rows for every query."""

    def __init__(self, rows: list[dict[str, object]] | None = None) -> None:
        self._rows = rows or []
        self.calls: list[tuple[str, str]] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult:
        del workspace_id, connection_id, dataset_id, conversation_id
        self.calls.append((sql, purpose))
        return QueryResult(rows=self._rows)


#: A one-tool config for exercising the transport and wire translation.
SAMPLE_TOOL_CONFIG: dict[str, Any] = {
    "tools": [
        {
            "toolSpec": {
                "name": "run_sql",
                "description": "Run a read-only SQL query against the dataset.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "sql": {"type": "string"},
                            "purpose": {"type": "string"},
                        },
                        "required": ["sql", "purpose"],
                    }
                },
            }
        },
    ]
}
