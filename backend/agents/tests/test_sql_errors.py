from backend.agents.sql_errors import sql_failure_message, sql_tool_error
from backend.shared.errors import ConnectionRefused, CustomerConnectionError


def test_connection_failure_messages_do_not_suggest_sql_repair_or_expose_cause() -> (
    None
):
    for error_type in (ConnectionRefused, CustomerConnectionError):
        error = error_type("Customer database connection is unavailable.")
        error.__cause__ = RuntimeError("host=secret.internal password=do-not-leak")

        trace = sql_failure_message(error)
        tool_error = sql_tool_error(error)

        assert "connection is unavailable" in trace
        assert "no rows" in trace
        assert "connection is unavailable" in tool_error
        assert "no rows" in tool_error
        assert "SQL will not" in tool_error
        assert "password" not in trace + tool_error
        assert "secret.internal" not in trace + tool_error
        assert "identifiers" not in tool_error
        assert "try again" not in tool_error


def test_starrocks_sql_errors_reference_the_dataset_dialect() -> None:
    from backend.query.dialect import Dialect
    from backend.shared.errors import CustomerDBQueryError, SafetyHarnessError

    for error in (CustomerDBQueryError("unavailable column"), SafetyHarnessError()):
        message = sql_tool_error(error, dialect=Dialect.STARROCKS)
        assert "StarRocks" in message and "PostgreSQL" not in message
        assert "PostgreSQL" in sql_tool_error(error)
