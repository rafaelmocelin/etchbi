from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from backend.kept_answers.continuation import (
    KEEP_CONTINUATION_TEXT,
    already_keep_continued,
    continuation_canvas_offer,
    is_keep_continuation,
)


def test_sentinel_matches_frontend_copy() -> None:
    shell = (
        Path(__file__).resolve().parents[3]
        / "frontend"
        / "src"
        / "features"
        / "conversations"
        / "conversationShell.ts"
    )
    source = shell.read_text()
    assert KEEP_CONTINUATION_TEXT in source


def test_is_keep_continuation_is_exact_after_trim() -> None:
    assert is_keep_continuation(KEEP_CONTINUATION_TEXT)
    assert is_keep_continuation(f"  {KEEP_CONTINUATION_TEXT}  ")
    assert not is_keep_continuation("How many orders?")
    assert not is_keep_continuation(None)


def test_already_keep_continued_looks_at_latest_user_turn() -> None:
    prior = [
        SimpleNamespace(role="user", content="What was total revenue last 30 days?"),
        SimpleNamespace(role="assistant", content="Revenue was $4.42M."),
    ]
    assert already_keep_continued(prior) is False

    continued = [
        *prior,
        SimpleNamespace(role="user", content=KEEP_CONTINUATION_TEXT),
        SimpleNamespace(role="assistant", content="Want a trend next?"),
    ]
    assert already_keep_continued(continued) is True


def test_continuation_keeps_surface_state_and_drops_mutating_tools() -> None:
    handler = object()
    surface = "Tiles:\n- Total revenue (kpi-1)"
    specs = [
        {"toolSpec": {"name": "retitle_tile"}},
        {"toolSpec": {"name": "propose_report"}},
    ]

    kept_specs, kept_handler, kept_state = continuation_canvas_offer(
        specs,
        handler,
        surface,
        continuation=False,
    )
    assert kept_specs == specs
    assert kept_handler is handler
    assert kept_state == surface

    stripped_specs, stripped_handler, stripped_state = continuation_canvas_offer(
        specs,
        handler,
        surface,
        continuation=True,
    )
    assert stripped_specs == []
    assert stripped_handler is None
    assert stripped_state == surface


def test_continuation_keeps_memory_tools() -> None:
    async def handler(tool: str, arguments: dict[str, object]) -> str:
        return f"{tool}:{arguments}"

    specs = [
        {"toolSpec": {"name": "retitle_tile"}},
        {"toolSpec": {"name": "record_memory"}},
        {"toolSpec": {"name": "forget_memory"}},
        {"toolSpec": {"name": "propose_report"}},
    ]
    kept_specs, kept_handler, kept_state = continuation_canvas_offer(
        specs,
        handler,
        "Tiles:\n- Total revenue (kpi-1)",
        continuation=True,
    )
    assert [item["toolSpec"]["name"] for item in kept_specs] == [
        "record_memory",
        "forget_memory",
    ]
    assert kept_handler is not handler
    assert kept_handler is not None
    assert kept_state == "Tiles:\n- Total revenue (kpi-1)"
