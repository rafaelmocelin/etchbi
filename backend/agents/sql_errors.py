"""What a failed `run_sql` says, to the user's trace and to the model.

Shared by every loop that runs customer SQL. A failed query is a mechanical
error: the model gets an instructive message and tries again, the trace gets a
short reason. Neither is a judgment about the model's analysis.
"""

from __future__ import annotations

from backend.query.dialect import Dialect
from backend.shared.errors import EtchBIError


def sql_failure_message(error: EtchBIError) -> str:
    """Short, user-facing reason for a failed run_sql (shown in the trace)."""
    name = type(error).__name__
    if name == "SafetyHarnessError":
        return "Query rejected before execution. Submit exactly one valid SELECT."
    if name == "StatementTimeout":
        return "Query timed out after 30s. Simplify it or aggregate more."
    if name == "RowLimitExceeded":
        return "Query returned over 10,000 rows. Aggregate or add a tighter LIMIT."
    if name in {"ConnectionRefused", "CustomerConnectionError"}:
        return (
            "The customer database connection is unavailable. The query failed, "
            "so no rows were obtained."
        )
    return "Customer database rejected the query. Re-check identifiers and simplify it."


def sql_tool_error(error: EtchBIError, *, dialect: Dialect = Dialect.POSTGRESQL) -> str:
    """Instructional error fed back to the model so it can self-correct the SQL."""
    name = type(error).__name__
    if name == "SafetyHarnessError":
        return (
            "RUN_SQL_ERROR: The SQL was rejected before execution. Submit exactly "
            f"one valid read-only {dialect.label} SELECT statement "
            "(a single statement, no semicolon-separated multiples), then try again."
        )
    if name == "StatementTimeout":
        return (
            "RUN_SQL_ERROR: The query exceeded the 30 second statement timeout. "
            "Retry with a simpler aggregate, narrower filters, or fewer columns."
        )
    if name == "RowLimitExceeded":
        return (
            "RUN_SQL_ERROR: The query returned more than 10,000 rows. Aggregate the "
            "results or add a tighter WHERE/LIMIT, then try again."
        )
    if name in {"ConnectionRefused", "CustomerConnectionError"}:
        return (
            "RUN_SQL_ERROR: The customer database connection is unavailable. "
            "The query failed and returned no rows. Changing the SQL will not "
            "fix this connection problem."
        )
    detail = error_detail(error)
    suffix = f" Database error: {detail}" if detail else ""
    return dialect.adapter.instructions.rejected_query(suffix)


def error_detail(error: EtchBIError) -> str:
    """The underlying database error text, if one was chained onto the EtchBIError."""
    cause = error.__cause__
    if cause is None:
        return ""
    return str(cause).strip()[:300]
