"""Conversational report editing: target, policy, apply, revision."""

from backend.canvas_edit.filter_scope import (
    FilterScopeDecision,
    incompatible_tiles,
    resolve_filter_scope,
)
from backend.canvas_edit.recompose import recompose_layout
from backend.canvas_edit.revision import RevisionDecision, check_revision
from backend.canvas_edit.target import (
    ArtifactCandidate,
    TargetResolution,
    resolve_target,
)

__all__ = [
    "ArtifactCandidate",
    "FilterScopeDecision",
    "RevisionDecision",
    "TargetResolution",
    "check_revision",
    "incompatible_tiles",
    "recompose_layout",
    "resolve_filter_scope",
    "resolve_target",
]
