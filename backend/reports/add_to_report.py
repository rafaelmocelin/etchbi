"""Add to report: the block of a chat request that carries the Answer to add.

"Add to report" is a chat request, not a route that places a Pin: the user's
message goes to the model as usual, with this block after it naming the Answer
(from the conversation or a Kept Answer) so the model can rewrite its SQL
against the period slots and add it with `edit_report`, or build a report with
`submit_report` when there is none yet. Pure: no I/O.

The block carries the question and the SQL, never the Answer's text: the view's
Reading is written from the view's own rows for the report's period, which may
differ from the Answer's, and the Answer's text is an anchor for numbers that
are not the view's (RB-8).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

__all__ = [
    "ANSWER_FROM_CONVERSATION",
    "add_to_report_request",
    "ReportSourceView",
    "serialize_answer_sources",
    "designated_sql",
    "kept_answer_source",
]

ANSWER_FROM_CONVERSATION = "from this conversation"


class ReportSourceView(BaseModel):
    """One ordered visual source for a multi-view Report addition."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    title: str
    question: str
    sql: str


def serialize_answer_sources(sources: list[ReportSourceView]) -> str:
    """Serialize the explicit source set without carrying the original prose."""
    lines = [
        "Add one Report view for each source below, in this order, in one edit or "
        "build.",
        "Adapt each SQL to the Report Period using period slots and write each "
        "view's Reading from that view's own rows.",
        "Sources:",
    ]
    for index, source in enumerate(sources, start=1):
        lines.extend(
            [
                f"{index}. Source id: {source.source_id}",
                f"   Title: {source.title.strip()}",
                f"   Question: {source.question.strip()}",
                f"   SQL: {source.sql.strip()}",
            ]
        )
    return "\n".join(lines)


def add_to_report_request(
    content: str,
    *,
    source: str,
    question: str | None = None,
    sql: str | None = None,
    sources: list[ReportSourceView] | None = None,
) -> str:
    """The model's current request: the user's message plus the Answer to add.

    `source` says where the Answer is from: `ANSWER_FROM_CONVERSATION` or
    `kept_answer_source(title)`. For one visual of an answer that is not the
    answer visual, the visual's title stands in for the question.
    """
    if sources is not None:
        return (
            f"{content}\n\n"
            f"The answer to add ({source}):\n"
            f"{serialize_answer_sources(sources)}"
        )
    if question is None or sql is None:
        raise ValueError("A single-source request requires its question and SQL.")
    return (
        f"{content}\n\n"
        f"The answer to add ({source}):\n"
        f"Question: {question.strip()}\n"
        f"SQL: {sql.strip()}"
    )


def kept_answer_source(title: str) -> str:
    return f'the Kept Answer "{title.strip()}"'


def designated_sql(sql_runs: list[dict[str, object]]) -> str | None:
    """The SQL of the run an Answer stands behind (the latest designated one)."""
    for run in reversed(sql_runs):
        if run.get("designated") is True:
            sql = run.get("sql")
            if isinstance(sql, str) and sql.strip():
                return sql.strip()
    return None
