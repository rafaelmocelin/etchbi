"""The original skills and tool examples use PostgreSQL verbatim."""

from typing import Any

CONTROL_LANGUAGE = "standard PostgreSQL"


def instruction_version(base: str) -> str:
    return base


def answer_instructions(body: str) -> str:
    return body


def configurator_instructions(body: str) -> str:
    return body


def describe_tools(answer_tools: list[dict[str, Any]]) -> None:
    """Tool descriptions already use PostgreSQL syntax."""


def rejected_query(suffix: str) -> str:
    return (
        "RUN_SQL_ERROR: The customer database rejected the query." + suffix + " "
        "Use the exact relation reference from the Relation section of the prompt "
        "in your FROM clause, verbatim and still double-quoted (an unquoted name "
        "with a dot, space, or mixed case is misread by PostgreSQL). Re-check "
        "column identifiers against the semantic layer, fix the SQL, and try again."
    )
