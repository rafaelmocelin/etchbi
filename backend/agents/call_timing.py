"""Transport timing recorder and allow-listed tool metadata projection.

Measures the lifecycle of a model stream (first byte, reasoning start, first
visible content, stream end) and reasoning token counts. Extracts typed planner
metadata for telemetry without recording free-text arguments or values.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

PLANNER_TOOLS: frozenset[str] = frozenset(
    {"propose_report", "revise_report_proposal", "revise_construction"}
)

VALID_FIELD_NAMES: frozenset[str] = frozenset(
    {"metrics", "population", "time", "comparison", "controls", "sections"}
)


@dataclass(slots=True)
class CallTiming:
    """Mutable timing recorder across transport attempts.

    The caller owns this object across the stream lifecycle. The marks describe
    the attempt that succeeded (or the last attempt when cancelled or failed).
    """

    clock: Callable[[], float] = field(default=time.monotonic)
    attempts: int = 0
    first_byte_ms: int | None = None
    first_reasoning_ms: int | None = None
    first_content_ms: int | None = None
    stream_end_ms: int | None = None
    reasoning_token_count: int | None = None
    _t0: float | None = field(default=None, init=False, repr=False)

    def start_attempt(self) -> None:
        """Begin a new attempt, resetting per-attempt marks."""
        self.attempts += 1
        self._t0 = self.clock()
        self.first_byte_ms = None
        self.first_reasoning_ms = None
        self.first_content_ms = None
        self.stream_end_ms = None
        self.reasoning_token_count = None

    def mark_byte(self) -> None:
        """Record timestamp of the first received stream byte/data line."""
        if self._t0 is None:
            self.start_attempt()
        if self.first_byte_ms is None and self._t0 is not None:
            self.first_byte_ms = max(0, round((self.clock() - self._t0) * 1000))

    def mark_reasoning(self) -> None:
        """Record timestamp when model reasoning started."""
        if self._t0 is None:
            self.start_attempt()
        if self.first_reasoning_ms is None and self._t0 is not None:
            self.first_reasoning_ms = max(0, round((self.clock() - self._t0) * 1000))

    def mark_content(self) -> None:
        """Record timestamp of first visible text or tool-call delta."""
        if self._t0 is None:
            self.start_attempt()
        if self.first_content_ms is None and self._t0 is not None:
            self.first_content_ms = max(0, round((self.clock() - self._t0) * 1000))

    def mark_end(self) -> None:
        """Record timestamp when the stream finished normally."""
        if self._t0 is None:
            self.start_attempt()
        if self.stream_end_ms is None and self._t0 is not None:
            self.stream_end_ms = max(0, round((self.clock() - self._t0) * 1000))

    def set_reasoning_tokens(self, n: int | None) -> None:
        """Record reasoning token count from provider usage details."""
        if n is not None:
            self.reasoning_token_count = int(n)

    def as_record(self) -> dict[str, int | None]:
        """Return timing dictionary suitable for database recording."""
        return {
            "first_byte_ms": self.first_byte_ms,
            "first_reasoning_ms": self.first_reasoning_ms,
            "first_content_ms": self.first_content_ms,
            "stream_end_ms": self.stream_end_ms,
        }


def tool_metadata_for(
    tool_use_id: str,
    name: str,
    arguments: Mapping[str, Any] | str | None,
) -> dict[str, Any]:
    """Extract allow-listed metadata for a tool call.

    For planner tools, extracts typed flags and scope enum values only; never
    stores user-visible text (values, goals, titles, questions).
    For other tools, records only tool_use_id and name.
    Survives malformed arguments without raising.
    """
    if name not in PLANNER_TOOLS:
        return {"tool_use_id": tool_use_id, "name": name}

    try:
        parsed_args: Any = arguments
        if isinstance(parsed_args, str):
            parsed_args = json.loads(parsed_args)
        if not isinstance(parsed_args, dict):
            return {"tool_use_id": tool_use_id, "name": name, "unreadable": True}

        projected_fields: list[dict[str, Any]] = []
        fields_raw = parsed_args.get("fields")
        if isinstance(fields_raw, list):
            for item in fields_raw:
                if not isinstance(item, dict):
                    continue
                field_name = item.get("name")
                if field_name not in VALID_FIELD_NAMES:
                    continue
                source = item.get("source")
                normalized_source = (
                    source if source in {"specified", "inferred"} else "invalid"
                )
                projected_fields.append(
                    {
                        "name": str(field_name),
                        "source": normalized_source,
                    }
                )
        elif fields_raw is not None:
            return {"tool_use_id": tool_use_id, "name": name, "unreadable": True}

        tiles_raw = parsed_args.get("tiles")
        if isinstance(tiles_raw, list):
            tile_count = len(tiles_raw)
        elif tiles_raw is None:
            tile_count = 0
        else:
            return {"tool_use_id": tool_use_id, "name": name, "unreadable": True}

        metadata: dict[str, Any] = {
            "tool_use_id": tool_use_id,
            "name": name,
            "fields": projected_fields,
            "tile_count": tile_count,
        }
        if "scope" in parsed_args:
            metadata["has_scope"] = True
            scope = parsed_args["scope"]
            if isinstance(scope, dict) and "time_range" in scope:
                metadata["scope_default_range"] = _has_scope_range(scope["time_range"])
        if "tiles" in parsed_args:
            metadata["tile_scope_overrides"] = sum(
                isinstance(tile, dict)
                and (
                    _has_scope_range(tile.get("time_range"))
                    or bool(tile.get("filters"))
                )
                for tile in (tiles_raw or [])
            )
        if isinstance(parsed_args.get("stylistic_ambiguity"), bool):
            metadata["stylistic_ambiguity"] = parsed_args["stylistic_ambiguity"]
        return metadata

    except Exception:
        return {"tool_use_id": tool_use_id, "name": name, "unreadable": True}


def _has_scope_range(value: object) -> bool:
    return isinstance(value, dict) and any(
        value.get(key) for key in ("start", "end", "rolling_amount")
    )
