"""Tile and report headlines.

A view's title comes from the model (`submit_report` requires one). These
helpers only format: they derive a headline when a path has no authored one
(a Kept Answer saved from a chat turn) and never echo the raw question
(ADR 0010).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

__all__ = [
    "FALLBACK_REPORT_TITLE",
    "clean_dashboard_title",
    "declarative_headline",
    "resolve_tile_title",
    "title_override",
    "title_overrides",
]

FALLBACK_REPORT_TITLE = "Untitled dashboard"

_TITLE_MAX_LENGTH = 80


def title_override(item: Mapping[str, object]) -> str | None:
    """The Report's own headline, if it stopped inheriting the Kept Answer's."""
    value = item.get("pin_title_override")
    return value if isinstance(value, str) and value.strip() else None


def title_overrides(layout: Iterable[Mapping[str, object]]) -> dict[str, str]:
    return {
        str(item["i"]): title
        for item in layout
        if item.get("i") and (title := title_override(item)) is not None
    }


# Imperative lead-ins users type when asking for a dashboard. Stripped so the
# stored title reads as a noun phrase ("Daily conversion report") rather than a
# command ("build me a daily conversion report").
_LEAD_IN_PATTERN = re.compile(
    r"^(?:please\s+)?"
    r"(?:can you\s+|could you\s+|i(?:'d| would) like\s+|i want\s+)?"
    r"(?:please\s+)?"
    r"(?:build|create|make|generate|show|give|design|put together|"
    r"set up|draw up)"
    r"(?:\s+me)?(?:\s+(?:a|an|the))?\s+",
    flags=re.IGNORECASE,
)

_QUESTION_LEAD_IN_PATTERN = re.compile(
    r"^(?:what(?:'s|\s+(?:is|are|was|were))|"
    r"how\s+(?:many|much|does|did|do|has|have|is|are|was|were)|"
    r"which|who|where|when|why)\s+",
    flags=re.IGNORECASE,
)


def clean_dashboard_title(goal: str) -> str:
    """Derive a clean, concise title from a free-form goal.

    Deterministic so it is testable in isolation: collapses whitespace, drops
    an imperative lead-in ("build me a ..."), keeps the first clause, caps the
    length at a word boundary, and capitalizes. Never truncates mid-word.
    """
    collapsed = " ".join(goal.split())
    if not collapsed:
        return FALLBACK_REPORT_TITLE

    # Keep only the first clause/sentence so a long multi-part prompt does not
    # become a sprawling title. Split on sentence/clause boundaries and the
    # purpose-introducing "so ...", but NOT on "with"/"that", which introduce
    # the descriptive content we want to keep. The word-boundary length cap
    # below guards against sprawl.
    first_clause = re.split(r"[.;\n]| - | so ", collapsed, maxsplit=1)[0].strip()
    if not first_clause:
        first_clause = collapsed

    stripped = _LEAD_IN_PATTERN.sub("", first_clause).strip()
    if not stripped:
        stripped = first_clause

    capped = _cap_at_word_boundary(stripped, _TITLE_MAX_LENGTH)
    if not capped:
        return FALLBACK_REPORT_TITLE

    return capped[0].upper() + capped[1:]


def _cap_at_word_boundary(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    if " " in head:
        head = head[: head.rindex(" ")]
    return head.rstrip(" -,")


def _humanize_question_as_title(question: str) -> str:
    """Last-resort headline when neither the model nor the widget gave one.

    Never the raw question echo (ADR 0010): strip a trailing question mark,
    remove common interrogative lead-ins, then reuse the deterministic title
    cleaner so the fallback still reads like a tile headline rather than a
    prompt.
    """
    cleaned = " ".join(question.strip().rstrip("?").split())
    if not cleaned:
        return "Untitled tile"
    cleaned = _QUESTION_LEAD_IN_PATTERN.sub("", cleaned).strip()
    if not cleaned:
        return "Untitled tile"
    fallback = clean_dashboard_title(cleaned)
    if fallback == FALLBACK_REPORT_TITLE:
        return "Untitled tile"
    return fallback


def resolve_tile_title(
    *,
    widget_spec: dict[str, object],
    question: str,
) -> str:
    """Resolve the single tile headline (ADR 0010).

    Preference order: the widget's own title or label → a humanized question.
    The originating question is never used verbatim as the headline. Every path
    that persists a pin from a chat turn goes through this.
    """
    spec_title = widget_spec.get("title")
    if isinstance(spec_title, str) and spec_title.strip():
        return _declarative_tile_title(spec_title)
    spec_label = widget_spec.get("label")
    if isinstance(spec_label, str) and spec_label.strip():
        return _declarative_tile_title(spec_label)
    return _humanize_question_as_title(question)


def _declarative_tile_title(candidate: str) -> str:
    """Keep authored headlines, but turn authored questions into headlines."""
    cleaned = " ".join(candidate.split())
    if cleaned.endswith("?") or _QUESTION_LEAD_IN_PATTERN.match(cleaned):
        return _humanize_question_as_title(cleaned)
    return cleaned


def declarative_headline(text: str) -> str:
    """Turn a question-shaped prompt into a tile headline (ADR 0010)."""
    cleaned = " ".join(text.strip().rstrip(" ?!.").split())
    if not cleaned:
        return "Result"
    stripped = _QUESTION_LEAD_IN_PATTERN.sub("", cleaned).strip(" ,:-")
    headline = stripped or cleaned
    if headline[:1].islower():
        headline = headline[:1].upper() + headline[1:]
    return headline
