"""Operation/result summarization — a pure, I/O-free deep module.

Transforms structured operation outcomes (the typed ops from
``backend.storage.dashboard_operations``) plus tile-build results into

* **completion copy** — the user-facing message a refine/build turn ends with
  (``completion_copy``), and
* **compact timeline items** — one line per operation for the authoring
  timeline and for ``record_operation``'s ``summary`` column
  (``timeline_item`` / ``timeline_items``).

Copy is generated from what actually happened, never inferred from tile
build counts alone: a structural-only refinement says what changed
("Renamed 'Revenue' to 'Net revenue' and removed 1 control.") and never says
"Built 0 tiles"; failures explain why in plain language; a no-op says so
transparently instead of failing silently. Sentence case, no emoji, per the
design language.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from backend.shared.text import count_noun
from backend.storage.dashboard_operations import (
    AddControlOp,
    AddHeadingOp,
    AddTileOp,
    DashboardOperation,
    EditControlOp,
    FailedOp,
    MoveResizeTileOp,
    NoopOp,
    ReadingUpdatedOp,
    RemoveControlOp,
    RemoveHeadingOp,
    RemoveTileOp,
    ReorderTileColumnsOp,
    ReplaceTileOp,
    ReportBuiltOp,
    ReportEditedOp,
    RetitleDashboardOp,
    RetitleTileOp,
    SwapWidgetOp,
)

__all__ = [
    "TileBuildOutcome",
    "completion_copy",
    "timeline_item",
    "timeline_items",
]

NOOP_COPY = (
    "No change — I couldn't turn that into a dashboard edit. To change a tile, "
    "select it and describe the change, or switch to Explore to ask a data "
    "question."
)

# The default no-op reason a bare NoopOp (no explicit reason) renders on the
# timeline — actionable, telling the user how to get a change to land.
DEFAULT_NOOP_REASON = (
    "I couldn't turn that into a dashboard edit. To change a tile, select it "
    "and describe the change, or switch to Explore to ask a data question"
)

_WIDGET_LABELS = {
    "single_number": "single number",
    "time_trend": "time trend",
    "ranked_breakdown": "ranked breakdown",
    "tabular": "table",
    "pivot_table": "pivot table",
    "section_heading": "section heading",
    "prose": "prose",
}


@dataclass(frozen=True, slots=True)
class TileBuildOutcome:
    """Result of the generative half of a turn: tiles built and/or failed."""

    built: int = 0
    failed: int = 0
    failure_reasons: tuple[str, ...] = ()


# ── Timeline items ───────────────────────────────────────────────────────────


def timeline_item(operation: DashboardOperation) -> str:
    """One compact, sentence-case timeline line for an operation."""
    if isinstance(operation, NoopOp):
        reason = operation.reason or DEFAULT_NOOP_REASON
        return f"No change — {reason}"
    if isinstance(operation, FailedOp):
        if operation.attempted:
            return f"Failed to {operation.attempted} — {operation.reason}"
        return f"Failed — {operation.reason}"
    return _capitalize(_clause(operation))


def timeline_items(operations: Sequence[DashboardOperation]) -> list[str]:
    return [timeline_item(operation) for operation in operations]


# ── Completion copy ──────────────────────────────────────────────────────────


def completion_copy(
    operations: Sequence[DashboardOperation],
    tile_build: TileBuildOutcome | None = None,
) -> str:
    """The user-facing message summarizing what a turn actually did.

    Covers the five outcome classes: structural-only, tile-build-only, mixed,
    failed, and no-op. A tile-count phrase appears only when tiles were
    actually built — a rename never reports "Built 0 tiles".
    """
    build = tile_build or TileBuildOutcome()
    applied = [
        operation
        for operation in operations
        if not isinstance(operation, NoopOp | FailedOp)
    ]
    failed_ops = [
        operation for operation in operations if isinstance(operation, FailedOp)
    ]
    noop_ops = [
        operation for operation in operations if isinstance(operation, NoopOp)
    ]

    phrases = _applied_phrases(applied)
    if build.built > 0:
        phrases.append(f"built {_count(build.built, 'tile')}")

    if phrases:
        copy = _capitalize(_join_clauses(phrases)) + "."
        failure_sentence = _failure_sentence(failed_ops, build)
        if failure_sentence:
            copy += " " + failure_sentence
        return copy

    # Nothing was applied and nothing was built.
    failure_sentence = _failure_sentence(failed_ops, build)
    if failure_sentence:
        return "Nothing was changed. " + failure_sentence

    if noop_ops and noop_ops[0].reason:
        # A specific reason (e.g. "I understood this as removing the tile…")
        # leads and carries its own guidance — the generic fallback would only
        # be redundant, so it is not appended.
        return _capitalize(noop_ops[0].reason.rstrip(".")) + "."
    return NOOP_COPY


def _applied_phrases(applied: Sequence[DashboardOperation]) -> list[str]:
    """Clause-form phrases for applied ops, aggregating control edits.

    Control edits collapse into counts ("removed 1 control") while renames,
    swaps, and replacements keep their descriptive clauses.
    """
    phrases: list[str] = []
    control_counts = {"added": 0, "updated": 0, "removed": 0}
    for operation in applied:
        if isinstance(operation, AddControlOp):
            control_counts["added"] += 1
        elif isinstance(operation, EditControlOp):
            control_counts["updated"] += 1
        elif isinstance(operation, RemoveControlOp):
            control_counts["removed"] += 1
        else:
            phrases.append(_clause(operation))
    for verb in ("added", "updated", "removed"):
        if control_counts[verb]:
            phrases.append(f"{verb} {_count(control_counts[verb], 'control')}")
    return phrases


def _failure_sentence(
    failed_ops: Sequence[FailedOp], build: TileBuildOutcome
) -> str | None:
    """Plain-language explanation of what failed, or None."""
    reasons: list[str] = []
    for operation in failed_ops:
        if operation.attempted:
            reasons.append(f"could not {operation.attempted}: {operation.reason}")
        else:
            reasons.append(operation.reason)
    reasons.extend(build.failure_reasons[: max(build.failed, 0)])

    failed_tiles = build.failed
    parts: list[str] = []
    if failed_tiles > 0:
        parts.append(f"{_count(failed_tiles, 'tile')} failed to build")
    if reasons:
        parts.append("; ".join(reasons))
    if not parts:
        return None
    return _capitalize(" — ".join(parts).rstrip(".")) + "."


# ── Clause generation ────────────────────────────────────────────────────────


def _clause(operation: DashboardOperation) -> str:
    """Lowercase clause describing one applied operation."""
    if isinstance(operation, AddTileOp):
        if operation.tile_title:
            return f"added tile '{operation.tile_title}'"
        return "added a tile"
    if isinstance(operation, RemoveTileOp):
        if operation.tile_title:
            return f"removed tile '{operation.tile_title}'"
        return "removed a tile"
    if isinstance(operation, RetitleTileOp):
        return (
            f"renamed '{operation.previous_title}' to '{operation.new_title}'"
        )
    if isinstance(operation, ReorderTileColumnsOp):
        return f"reordered columns on {_tile_ref(operation.tile_title)}"
    if isinstance(operation, RetitleDashboardOp):
        return f"renamed the dashboard to '{operation.new_title}'"
    if isinstance(operation, SwapWidgetOp):
        widget = operation.new_widget_override.get("widget")
        label = (
            _WIDGET_LABELS.get(widget, widget.replace("_", " "))
            if isinstance(widget, str)
            else "a different view"
        )
        return f"swapped {_tile_ref(operation.tile_title)} to a {label}"
    if isinstance(operation, AddControlOp):
        return f"added {_control_ref(operation)}"
    if isinstance(operation, EditControlOp):
        return f"updated {_control_ref(operation)}"
    if isinstance(operation, RemoveControlOp):
        return f"removed {_control_ref(operation)}"
    if isinstance(operation, AddHeadingOp):
        return f"added heading '{operation.text}'"
    if isinstance(operation, RemoveHeadingOp):
        return f"removed heading '{operation.text}'"
    if isinstance(operation, MoveResizeTileOp):
        return f"{_move_verb(operation)} {_tile_ref(operation.tile_title)}"
    if isinstance(operation, ReplaceTileOp):
        if operation.previous_tile_title and operation.new_tile_title:
            return (
                f"replaced '{operation.previous_tile_title}' "
                f"with '{operation.new_tile_title}'"
            )
        if operation.new_tile_title:
            return f"replaced a tile with '{operation.new_tile_title}'"
        return "replaced a tile"
    if isinstance(operation, ReportBuiltOp):
        if operation.source_ids:
            return f"added {_count(len(operation.source_ids), 'view')}"
        views = _count(operation.view_count, "view")
        if operation.replaced_view_count:
            return f"replaced the report with {views}"
        return f"built the report with {views}"
    if isinstance(operation, ReportEditedOp):
        return _report_edited_clause(operation)
    if isinstance(operation, ReadingUpdatedOp):
        return f"updated the reading of {_tile_ref(operation.tile_title)}"
    # Noop/failed clauses are handled by timeline_item/completion_copy.
    return operation.op_type.replace("_", " ")


def _report_edited_clause(operation: ReportEditedOp) -> str:
    """One clause for an edit: what happened to views, then period, then title."""
    if operation.source_ids:
        return f"added {_count(len(operation.source_ids), 'view')}"
    parts: list[str] = []
    counts = [
        (verb, sum(1 for change in operation.changes if change.get("action") == action))
        for verb, action in (
            ("added", "add"),
            ("updated", "update"),
            ("removed", "remove"),
        )
    ]
    counts = [(verb, number) for verb, number in counts if number]
    if counts:
        first_verb, first_number = counts[0]
        rest = [f"{verb} {number}" for verb, number in counts[1:]]
        parts.append(
            "edited the report: "
            + ", ".join([f"{first_verb} {_count(first_number, 'view')}", *rest])
        )
    if operation.new_period is not None and (
        operation.new_period != operation.previous_period
    ):
        parts.append(
            f"changed the report's period to {_period_label(operation.new_period)}"
        )
    if operation.new_title is not None:
        parts.append(f"renamed the report to '{operation.new_title}'")
    return "; ".join(parts) or "edited the report"


def _period_label(period: dict[str, object]) -> str:
    """A period in words: "Jul 2026", "1 Aug 2026 to 15 Aug 2026", "last month"."""
    if period.get("kind") == "preset":
        return str(period.get("preset") or "").replace("_", " ") or "a preset"
    try:
        start = date.fromisoformat(str(period.get("start")))
        end = date.fromisoformat(str(period.get("end")))
    except ValueError:
        return "a new period"
    last = end - timedelta(days=1)
    next_month = date(start.year + start.month // 12, start.month % 12 + 1, 1)
    if start.day == 1 and end == next_month:
        return start.strftime("%b %Y")
    first_day = f"{start.day} {start.strftime('%b %Y')}"
    last_day = f"{last.day} {last.strftime('%b %Y')}"
    return f"{first_day} to {last_day}"


def _control_ref(
    operation: AddControlOp | EditControlOp | RemoveControlOp,
) -> str:
    if operation.control_type == "date_preset":
        return "the reporting period control"
    if operation.control_type == "parameter":
        if operation.param_name:
            return f"the '{operation.param_name}' parameter"
        return "a parameter control"
    if operation.column:
        return f"the filter on {operation.column}"
    return "a filter control"


def _move_verb(operation: MoveResizeTileOp) -> str:
    previous = operation.previous_geometry
    new = operation.new_geometry
    moved = any(previous.get(key) != new.get(key) for key in ("x", "y"))
    resized = any(previous.get(key) != new.get(key) for key in ("w", "h"))
    if moved and resized:
        return "moved and resized"
    if resized:
        return "resized"
    return "moved"


def _tile_ref(title: str | None) -> str:
    return f"'{title}'" if title else "a tile"


def _count(n: int, noun: str) -> str:
    return count_noun(n, noun)


def _join_clauses(clauses: list[str]) -> str:
    if len(clauses) == 1:
        return clauses[0]
    if len(clauses) == 2:
        return f"{clauses[0]} and {clauses[1]}"
    return ", ".join(clauses[:-1]) + f", and {clauses[-1]}"


def _capitalize(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text
