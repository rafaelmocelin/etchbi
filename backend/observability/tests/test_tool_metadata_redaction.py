"""Defensive filtering of diagnostic outcomes with content persistence off."""

from backend.observability.cost_tracker import _redact_tool_outcome


def test_tool_outcome_redacts_feedback_recursively() -> None:
    raw = {
        "status": "repair_required",
        "issues": [
            {
                "path": "tiles[1].time_range",
                "code": "invalid_date",
                "problem": "secret",
                "repair": "Use a corrected date",
            }
        ],
        "model_text": "private customer sentence",
        "long_text": "x" * 65,
        "nested": {"message": "customer revenue", "token": "bounded"},
        "gave_up": True,
        "scope_repairs": 2,
        "notes": ["secret sentence", "bounded"],
    }
    assert _redact_tool_outcome(raw) == {
        "status": "repair_required",
        "issues": [{"path": "tiles[1].time_range", "code": "invalid_date"}],
        "nested": {"token": "bounded"},
        "gave_up": True,
        "scope_repairs": 2,
        "notes": ["bounded"],
    }


def test_server_authored_identifiers_are_allow_listed() -> None:
    raw = {
        "path": "tiles[1].time_range",
        "code": "invalid_date",
        "status": "safe status",
    }
    assert _redact_tool_outcome(raw) == raw


def test_record_and_stamp_apply_content_policy(monkeypatch) -> None:
    import asyncio
    import uuid
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from backend.observability import cost_tracker

    class Session:
        def __init__(self):
            self.call = None
            self.updated = None

        def add(self, call):
            self.call = call

        async def flush(self):
            pass

        async def commit(self):
            pass

        async def execute(self, statement):
            if statement.is_select:

                class Result:
                    def first(self):
                        return ([],)

                return Result()
            self.updated = statement.compile().params["tool_metadata"]

    session = Session()

    @asynccontextmanager
    async def metadata_session():
        yield session

    monkeypatch.setattr(cost_tracker, "metadata_session", metadata_session)
    monkeypatch.setattr(cost_tracker, "_increment_daily_cost", AsyncMock())

    async def scenario():
        outcome = {
            "status": "repair_required",
            "problem": "secret",
            "text": "private content",
        }
        kwargs = dict(
            workspace_id=uuid.uuid4(),
            conversation_id=uuid.uuid4(),
            purpose="plan_report",
            model_id=cost_tracker.FAKE_MODEL_ID,
            pricing_version=cost_tracker.FAKE_PRICING_VERSION,
            tokens={},
            system_prompt_hash="hash",
            tool_calls=[],
            output=None,
            started_at=datetime.now(UTC),
            completed_at=None,
            tool_metadata=[{"tool_use_id": "call", "outcome": outcome}],
        )
        for persist in (False, True):
            call = await cost_tracker.record_llm_call(**kwargs, persist_content=persist)
            expected = outcome if persist else {"status": "repair_required"}
            assert call.tool_metadata[0]["outcome"] == expected
            await cost_tracker.stamp_tool_outcome(
                uuid.uuid4(), "call", outcome, persist_content=persist
            )
            assert session.updated[0]["outcome"] == expected

    asyncio.run(scenario())
