import pytest
from pglast import ast

from backend.query.safety import ParsedStatement, validate_select_only
from backend.shared.errors import SafetyHarnessError

ACCEPT_CASES = (
    pytest.param("SELECT 1", id="accepts_simple_select"),
    pytest.param("SELECT 1;", id="accepts_trailing_semicolon"),
    pytest.param(
        "SELECT * FROM users WHERE id = 1",
        id="accepts_where_clause",
    ),
    pytest.param(
        "WITH t AS (SELECT 1) SELECT * FROM t",
        id="accepts_single_cte",
    ),
    pytest.param(
        "WITH t AS (SELECT 1), u AS (SELECT * FROM t) SELECT * FROM u",
        id="accepts_multi_cte_chain",
    ),
    pytest.param(
        "WITH RECURSIVE t AS (SELECT 1 UNION ALL SELECT * FROM t) SELECT * FROM t",
        id="accepts_recursive_cte_select",
    ),
    pytest.param(
        "SELECT * FROM users WHERE id IN (SELECT user_id FROM memberships)",
        id="accepts_subquery_filter",
    ),
    pytest.param(
        "SELECT u.id FROM users u JOIN accounts a ON a.user_id = u.id",
        id="accepts_join_query",
    ),
    pytest.param(
        "SELECT id, row_number() OVER (ORDER BY created_at) FROM users",
        id="accepts_window_function",
    ),
    pytest.param(
        "SELECT org_id, count(*) FROM users GROUP BY org_id HAVING count(*) > 1",
        id="accepts_aggregate_having",
    ),
    pytest.param(
        "SELECT * FROM users ORDER BY created_at DESC LIMIT 10 OFFSET 5",
        id="accepts_order_limit_offset",
    ),
    pytest.param(
        "SELECT 1 UNION ALL SELECT 2",
        id="accepts_union_all",
    ),
)

REJECT_CASES = (
    pytest.param(
        "SELECT 1; DROP TABLE users",
        id="rejects_multiple_statements",
    ),
    pytest.param(
        "SELECT 1 \x00; DROP TABLE users",
        id="rejects_nul_truncated_payload",
    ),
    pytest.param(
        "INSERT INTO users(id) VALUES (1)",
        id="rejects_insert",
    ),
    pytest.param(
        "UPDATE users SET name = 'x'",
        id="rejects_update",
    ),
    pytest.param(
        "DELETE FROM users",
        id="rejects_delete",
    ),
    pytest.param(
        (
            "MERGE INTO users USING staging_users "
            "ON users.id = staging_users.id "
            "WHEN MATCHED THEN UPDATE SET name = staging_users.name"
        ),
        id="rejects_merge",
    ),
    pytest.param(
        "EXPLAIN ANALYZE SELECT 1",
        id="rejects_explain_analyze",
    ),
    pytest.param(
        "COPY users TO STDOUT",
        id="rejects_copy_to",
    ),
    pytest.param(
        "COPY users FROM STDIN",
        id="rejects_copy_from",
    ),
    pytest.param(
        "SET ROLE app_user",
        id="rejects_set_role",
    ),
    pytest.param(
        "SET SESSION statement_timeout = '5s'",
        id="rejects_set_session",
    ),
    pytest.param(
        "SELECT 1 /*; DROP TABLE users */",
        id="rejects_block_comment_hidden_statement_after_semicolon",
    ),
    pytest.param(
        "SELECT 1 /* DROP TABLE users */",
        id="rejects_block_comment_hidden_statement_without_semicolon",
    ),
    pytest.param(
        "SELECT 1 /* DROP TABLE users; harmless note */",
        id="rejects_block_comment_hidden_statement_before_semicolon",
    ),
    pytest.param(
        "SELECT 1 -- ; DROP TABLE users\n",
        id="rejects_line_comment_hidden_statement_after_semicolon",
    ),
    pytest.param(
        "SELECT 1 -- DROP TABLE users\n",
        id="rejects_line_comment_hidden_statement_without_semicolon",
    ),
    pytest.param(
        "WITH t AS (DELETE FROM users RETURNING id) SELECT * FROM t",
        id="rejects_cte_delete_returning",
    ),
    pytest.param(
        "WITH t AS (INSERT INTO users(id) VALUES (1) RETURNING id) SELECT * FROM t",
        id="rejects_cte_insert_returning",
    ),
    pytest.param(
        "CREATE TABLE users_archive(id int)",
        id="rejects_create_table",
    ),
    pytest.param(
        "ALTER TABLE users ADD COLUMN archived_at timestamptz",
        id="rejects_alter_table",
    ),
    pytest.param(
        "DROP TABLE users",
        id="rejects_drop_table",
    ),
    pytest.param(
        "CALL do_thing()",
        id="rejects_call_statement",
    ),
    pytest.param(
        "SELECT nextval('users_id_seq')",
        id="rejects_side_effect_function_nextval",
    ),
    pytest.param(
        "SELECT set_config('search_path', 'public', false)",
        id="rejects_side_effect_function_set_config",
    ),
    pytest.param(
        "SELECT dblink_connect('dbname=other')",
        id="rejects_side_effect_function_dblink_connect",
    ),
    pytest.param(
        "SELECT lo_unlink(123)",
        id="rejects_side_effect_function_lo_unlink",
    ),
    pytest.param(
        "SELECT pg_notify('channel', 'message')",
        id="rejects_side_effect_function_pg_notify",
    ),
    pytest.param(
        "SELECT pg_sleep(10)",
        id="rejects_resource_exhaustion_function_pg_sleep",
    ),
    pytest.param(
        "SELECT * INTO archive_users FROM users",
        id="rejects_select_into",
    ),
    pytest.param(
        "SELECT * FROM users FOR UPDATE",
        id="rejects_select_for_update",
    ),
    pytest.param(
        "SELEC 1",
        id="rejects_invalid_sql",
    ),
    pytest.param(
        "SELECT 1 /*",
        id="rejects_unterminated_block_comment_as_safety_error",
    ),
)


@pytest.mark.parametrize("sql", ACCEPT_CASES)
def test_accepts_safe_select_queries(sql: str) -> None:
    parsed = validate_select_only(sql)

    assert isinstance(parsed, ParsedStatement)
    assert isinstance(parsed.stmt, ast.SelectStmt)


@pytest.mark.parametrize("sql", REJECT_CASES)
def test_rejects_unsafe_queries(sql: str) -> None:
    with pytest.raises(SafetyHarnessError):
        validate_select_only(sql)
