"""Optimistic report revision vs the stored dashboard version."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = ["RevisionDecision", "check_revision"]


@dataclass(frozen=True, slots=True)
class RevisionDecision:
    status: Literal["apply", "conflict"]
    expected_version: int
    current_version: int


def check_revision(*, expected_version: int, current_version: int) -> RevisionDecision:
    """Conflict-safe rebase: never apply when the caller is behind."""
    if expected_version == current_version:
        return RevisionDecision("apply", expected_version, current_version)
    return RevisionDecision("conflict", expected_version, current_version)
