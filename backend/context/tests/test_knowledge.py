"""The Dataset knowledge capsule lists every approved column and metric."""

from __future__ import annotations

import json
from typing import Any

from backend.context.knowledge import (
    AuthorizedDatasetKnowledge,
    compile_dataset_knowledge,
)
from backend.evaluation.model_check.fixture import DEFAULT_FIXTURE_PATH

DEPOSITORS_QUESTION = "Which operators drove most depositors in August 2026?"


def _layer() -> dict[str, Any]:
    return {
        "version": 1,
        "table": {"grain": "One row per order"},
        "columns": [
            {"name": "order_id", "type": "text", "description": "Order identifier."},
            {
                "name": "total_usd",
                "type": "numeric",
                "description": "Order value, USD.",
                "synonyms": ["order value", "amount"],
            },
            {
                "name": "ftd",
                "type": "bigint",
                "description": "First-time deposits attributed to each site and day.",
                "synonyms": ["first-time deposits", "FTDs"],
            },
            {
                "name": "status",
                "type": "text",
                "description": "Order status.\nOne of: paid, refunded.",
            },
            {
                "name": "long_note",
                "type": "text",
                "description": "word " * 80,
            },
            {
                "name": "secret_note",
                "type": "text",
                "description": "Internal only.",
                "approved": False,
            },
        ],
        "metrics": [
            {
                "name": "revenue",
                "expression_sql": "SUM(total_usd)",
                "format": "integer",
                "description": "Total order value.",
            },
            {
                "name": "orders_count",
                "expression_sql": "COUNT(*)",
                "format": "integer",
                "description": "Number of orders.",
            },
            {
                "name": "hidden_metric",
                "expression_sql": "SUM(total_usd)",
                "format": "integer",
                "approved": False,
            },
        ],
    }


def _knowledge(layer: dict[str, Any]) -> AuthorizedDatasetKnowledge:
    return AuthorizedDatasetKnowledge(
        workspace_id="ws-1",
        dataset_id="ds-1",
        relation_ref='"public"."orders"',
        semantic_layer=layer,
        semantic_version="etag-1",
        profiling={},
        authorized_workspace_id="ws-1",
        authorized_dataset_id="ds-1",
    )


def _section(content: str, title: str) -> list[str]:
    """The lines under one heading, up to the next blank line or heading."""
    lines = content.split("\n")
    if title not in lines:
        return []
    body: list[str] = []
    for line in lines[lines.index(title) + 1 :]:
        if line == "" or line.startswith("## "):
            break
        body.append(line)
    return body


def _other_column_names(content: str) -> list[str]:
    return [
        line[2:].split(" ", 1)[0]
        for line in _section(content, "## Other columns")
        if line.startswith("- ")
    ]


def test_a_column_no_question_word_touches_is_listed_under_other_columns() -> None:
    capsule = compile_dataset_knowledge(DEPOSITORS_QUESTION, _knowledge(_layer()))

    assert _other_column_names(capsule.content) == [
        "order_id",
        "total_usd",
        "ftd",
        "status",
        "long_note",
    ]
    assert (
        "- ftd (bigint, synonyms: first-time deposits, FTDs): "
        "First-time deposits attributed to each site and day."
    ) in _section(capsule.content, "## Other columns")
    assert '"name":"ftd"' not in capsule.content


def test_an_unapproved_column_or_metric_never_appears_even_when_asked_about() -> None:
    capsule = compile_dataset_knowledge(
        "What is the secret note and hidden metric for each order?",
        _knowledge(_layer()),
    )

    assert "secret_note" not in capsule.content
    assert "Internal only" not in capsule.content
    assert "hidden_metric" not in capsule.content
    assert "column_index.secret_note" not in capsule.selected_fact_ids
    assert "metric_index.hidden_metric" not in capsule.selected_fact_ids
    assert "column.secret_note" in capsule.omitted_fact_ids
    assert "metric.hidden_metric" in capsule.omitted_fact_ids


def test_a_relevant_column_is_full_json_once_and_not_in_the_index() -> None:
    capsule = compile_dataset_knowledge("What is the status?", _knowledge(_layer()))

    assert capsule.content.count('"name":"status"') == 1
    assert "status" not in _other_column_names(capsule.content)
    assert "ftd" in _other_column_names(capsule.content)
    assert "column.status" in capsule.selected_fact_ids
    assert "column_index.status" not in capsule.selected_fact_ids
    assert "column_index.status" not in capsule.omitted_fact_ids


def test_index_ids_land_in_selected_and_unapproved_facts_stay_omitted() -> None:
    capsule = compile_dataset_knowledge(DEPOSITORS_QUESTION, _knowledge(_layer()))

    for name in ("order_id", "total_usd", "ftd", "status", "long_note"):
        assert f"column_index.{name}" in capsule.selected_fact_ids
        assert f"column.{name}" not in capsule.omitted_fact_ids
    assert "metric_index.orders_count" in capsule.selected_fact_ids
    assert "metric_index.revenue" in capsule.selected_fact_ids
    assert capsule.omitted_fact_ids == (
        "column.secret_note",
        "metric.hidden_metric",
    )


def test_metric_index_line_has_description_and_formula() -> None:
    capsule = compile_dataset_knowledge(DEPOSITORS_QUESTION, _knowledge(_layer()))

    assert "## Other metrics" in capsule.content
    assert "- orders_count: Number of orders. [formula: COUNT(*)]" in _section(
        capsule.content, "## Other metrics"
    )


def test_index_descriptions_are_one_line_and_truncated_at_160_characters() -> None:
    capsule = compile_dataset_knowledge(DEPOSITORS_QUESTION, _knowledge(_layer()))
    lines = _section(capsule.content, "## Other columns")

    status_line = next(line for line in lines if line.startswith("- status "))
    assert status_line == "- status (text): Order status. One of: paid, refunded."

    long_line = next(line for line in lines if line.startswith("- long_note "))
    description = long_line.split(": ", 1)[1]
    assert len(description) == 160
    assert description.endswith("...")


def test_fixture_depositors_question_lists_ftd_in_the_capsule() -> None:
    payload = json.loads(DEFAULT_FIXTURE_PATH.read_text(encoding="utf-8"))
    dataset = payload["dataset"]
    knowledge = AuthorizedDatasetKnowledge(
        workspace_id="ws-1",
        dataset_id="ds-1",
        relation_ref='"public"."daily_kpis"',
        semantic_layer=dataset["semantic_layer"],
        semantic_version="fixture",
        profiling=dataset["profiling"],
        authorized_workspace_id="ws-1",
        authorized_dataset_id="ds-1",
        latest_data_date=dataset["latest_data_date"][:10],
    )

    capsule = compile_dataset_knowledge(
        "Which operators drove the most depositors in August 2026? Top 5.",
        knowledge,
    )

    assert (
        "- ftd (bigint, synonyms: first-time deposits, FTDs): "
        "First-time deposits attributed to this site × operator × sitemap on this day."
    ) in _section(capsule.content, "## Other columns")
    assert "column_index.ftd" in capsule.selected_fact_ids
    assert "column.ftd" not in capsule.omitted_fact_ids
