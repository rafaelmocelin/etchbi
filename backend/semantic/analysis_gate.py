"""ANA-006: Dataset readiness gates ordinary analysis.

Members cannot start ordinary analysis when the Dataset is empty or the stored
semantic validation stamp is blocked. Layers without a stamp stay allowed so
already-configured Datasets keep working. Administrators may continue in a
labeled test mode; that is not ordinary member analysis.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from backend.query.dialect import Dialect
from backend.semantic.migrations import SemanticLayerMigrationError
from backend.semantic.schema import normalize_semantic_layer

AnalysisGateDecision = Literal["allow", "allow_admin_test", "block"]
ReadinessKind = Literal["allow", "empty", "blocked"]

ADMIN_TEST_INSTRUCTIONS = (
    "Labeled test analysis. This Dataset is not ready for ordinary member "
    "analysis. Do not present results as production analysis. State that this "
    "is a test run when summarizing findings."
)

MEMBER_NOT_READY_MESSAGE = (
    "This Dataset is not ready for analysis until configuration is finished."
)
EMPTY_LAYER_MESSAGE = (
    "This Dataset has no semantic layer yet. Finish configuration before analysis."
)

_bound_test_instructions: ContextVar[str] = ContextVar(
    "ordinary_analysis_test_instructions",
    default="",
)

_STRUCTURAL_LAYER_KEYS = frozenset(
    {
        "version",
        "table",
        "columns",
        "metrics",
        "glossary",
        "notes_for_insight_agent",
        "stats_freshness",
        "semantic_validation",
    }
)
_TABLE_CONTENT_KEYS = (
    "purpose",
    "grain",
    "name",
    "canonical_timestamp",
    "timezone",
    "business_context",
    "date_range",
    "default_filters",
    "population_notes",
)


@dataclass(frozen=True, slots=True)
class AnalysisReadinessDecision:
    decision: AnalysisGateDecision
    kind: ReadinessKind
    message: str
    next_actions: tuple[str, ...]
    role_instructions_suffix: str = ""

    @property
    def test_mode(self) -> bool:
        return self.decision == "allow_admin_test"

    def public_payload(self) -> dict[str, object]:
        return {
            "decision": self.decision,
            "kind": self.kind,
            "message": self.message,
            "next_actions": list(self.next_actions),
            "test_mode": self.test_mode,
        }


def _has_value(value: object) -> bool:
    if value is None:
        return False
    if value == "" or value == [] or value == {}:
        return False
    return True


def _layer_has_semantic_content(layer: dict[str, object]) -> bool:
    """True when stored knowledge has facts, not only a SemanticLayerV1 skeleton.

    Reading a Dataset normalizes `{}` into `{version: 1, table: {}, ...}`. That
    skeleton is still an empty layer for ANA-006.
    """

    table = layer.get("table")
    if isinstance(table, dict) and any(
        _has_value(table.get(key)) for key in _TABLE_CONTENT_KEYS
    ):
        return True
    for key in ("columns", "metrics"):
        items = layer.get(key)
        if isinstance(items, list) and items:
            return True
    glossary = layer.get("glossary")
    if isinstance(glossary, dict) and glossary:
        return True
    notes = layer.get("notes_for_insight_agent")
    if isinstance(notes, str) and notes.strip():
        return True
    return any(
        key not in _STRUCTURAL_LAYER_KEYS and _has_value(value)
        for key, value in layer.items()
    )


def inspect_dataset_analysis_readiness(
    semantic_layer: object,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> AnalysisReadinessDecision:
    """Inspect stored Dataset knowledge without calling a model or database."""

    if not isinstance(semantic_layer, dict):
        return AnalysisReadinessDecision(
            decision="block",
            kind="empty",
            message=EMPTY_LAYER_MESSAGE,
            next_actions=("Open the Configurator and complete critical facts.",),
        )

    try:
        layer = normalize_semantic_layer(semantic_layer, dialect=dialect)
    except (SemanticLayerMigrationError, TypeError, ValueError):
        return AnalysisReadinessDecision(
            decision="block",
            kind="blocked",
            message=MEMBER_NOT_READY_MESSAGE,
            next_actions=("Repair the malformed semantic layer in the Configurator.",),
        )

    validation = layer.get("semantic_validation")
    status = validation.get("status") if isinstance(validation, dict) else None
    if status == "blocked":
        actions: list[str] = []
        findings = validation.get("findings") if isinstance(validation, dict) else None
        if isinstance(findings, list):
            for finding in findings:
                if not isinstance(finding, dict):
                    continue
                action = finding.get("next_action")
                if isinstance(action, str) and action.strip():
                    actions.append(action.strip())
                    continue
                if finding.get("severity") == "error":
                    message = finding.get("message")
                    if isinstance(message, str) and message.strip():
                        actions.append(message.strip())
        if not actions:
            actions.append("Resolve critical semantic readiness findings.")
        unique_actions = tuple(dict.fromkeys(actions))
        return AnalysisReadinessDecision(
            decision="block",
            kind="blocked",
            message=MEMBER_NOT_READY_MESSAGE,
            next_actions=unique_actions,
        )
    # A ready stamp cannot make an empty payload meaningful. A blocked stamp
    # remains authoritative above so its actionable findings are preserved.
    if not _layer_has_semantic_content(layer):
        return AnalysisReadinessDecision(
            decision="block",
            kind="empty",
            message=EMPTY_LAYER_MESSAGE,
            next_actions=("Open the Configurator and complete critical facts.",),
        )
    if status == "ready":
        return AnalysisReadinessDecision(
            decision="allow",
            kind="allow",
            message="",
            next_actions=(),
        )
    return AnalysisReadinessDecision(
        decision="allow",
        kind="allow",
        message="",
        next_actions=(),
    )


def decide_ordinary_analysis(
    semantic_layer: object,
    *,
    is_admin: bool,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> AnalysisReadinessDecision:
    inspection = inspect_dataset_analysis_readiness(semantic_layer, dialect=dialect)
    if inspection.decision == "allow":
        return inspection
    if is_admin:
        actions = " ".join(inspection.next_actions)
        suffix = ADMIN_TEST_INSTRUCTIONS
        if actions:
            suffix = suffix + " Outstanding readiness work: " + actions
        return AnalysisReadinessDecision(
            decision="allow_admin_test",
            kind=inspection.kind,
            message=inspection.message,
            next_actions=inspection.next_actions,
            role_instructions_suffix=suffix,
        )
    return inspection


def bind_analysis_test_instructions(suffix: str) -> None:
    """Attach labeled-test instructions to every compile in this request."""

    _bound_test_instructions.set(suffix)


def bound_analysis_test_instructions() -> str:
    return _bound_test_instructions.get()
