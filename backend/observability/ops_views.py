from __future__ import annotations

OPS_SCHEMA = "etchbi_ops"


def _ratio_sql(numerator: str, denominator: str) -> str:
    return f"""
    CASE
        WHEN ({denominator}) = 0 THEN 0::numeric(12, 6)
        ELSE ROUND(({numerator})::numeric / ({denominator})::numeric, 6)
    END
    """.strip()


def _drift_count_sql(column_name: str) -> str:
    return f"""
    (
        jsonb_array_length(COALESCE({column_name} -> 'additive', '[]'::jsonb))
        + jsonb_array_length(COALESCE({column_name} -> 'modifying', '[]'::jsonb))
        + jsonb_array_length(COALESCE({column_name} -> 'destructive', '[]'::jsonb))
    )
    """.strip()


VIEWS: dict[str, str] = {
    "v_agent_cache_hit": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_agent_cache_hit AS
    SELECT
        llm_calls.workspace_id,
        workspaces.tagging AS workspace_tagging,
        COALESCE(llm_calls.skill_role, 'unknown') AS skill_role,
        COUNT(*)::integer AS llm_call_count,
        COUNT(*) FILTER (
            WHERE COALESCE(llm_calls.cache_read_token_count, 0) > 0
        )::integer AS cache_hit_call_count,
        COALESCE(SUM(llm_calls.prompt_token_count), 0)::bigint
            AS prompt_token_count,
        COALESCE(SUM(llm_calls.cache_read_token_count), 0)::bigint
            AS cache_read_token_count,
        /*
            cache_hit_ratio = cache_read_token_count
            / (cache_read_token_count + prompt_token_count).
        */
        {
        _ratio_sql(
            "COALESCE(SUM(llm_calls.cache_read_token_count), 0)",
            "COALESCE(SUM(llm_calls.cache_read_token_count), 0)"
            " + COALESCE(SUM(llm_calls.prompt_token_count), 0)",
        )
    } AS cache_hit_ratio
    FROM llm_calls
    JOIN workspaces ON workspaces.id = llm_calls.workspace_id
    GROUP BY
        llm_calls.workspace_id,
        workspaces.tagging,
        COALESCE(llm_calls.skill_role, 'unknown')
    """.strip(),
    "v_chat_turn_stats": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_chat_turn_stats AS
    WITH user_turns AS (
        SELECT
            conversations.workspace_id,
            conversations.dataset_id,
            turns.conversation_id,
            turns.id AS turn_id,
            turns.sequence,
            turns.created_at AS turn_created_at,
            (
                SELECT MIN(assistant_turns.created_at)
                FROM conversation_turns AS assistant_turns
                WHERE assistant_turns.conversation_id = turns.conversation_id
                  AND assistant_turns.sequence > turns.sequence
                  AND assistant_turns.role = 'assistant'
            ) AS turn_completed_at
        FROM conversation_turns AS turns
        JOIN conversations ON conversations.id = turns.conversation_id
        WHERE turns.role = 'user'
    )
    SELECT
        user_turns.workspace_id,
        workspaces.tagging AS workspace_tagging,
        user_turns.dataset_id,
        user_turns.conversation_id,
        user_turns.turn_id,
        user_turns.turn_created_at,
        user_turns.turn_completed_at,
        COALESCE(query_rollup.query_count, 0)::integer AS query_count,
        /*
            ttft_seconds proxies time-to-first-token as
            first llm_calls.completed_at - user_turn.created_at.
        */
        CASE
            WHEN llm_rollup.first_completed_at IS NULL THEN NULL
            ELSE ROUND(
                EXTRACT(
                    EPOCH FROM (
                        llm_rollup.first_completed_at - user_turns.turn_created_at
                    )
                )::numeric,
                6
            )::numeric(12, 6)
        END AS ttft_seconds,
        /* ttfa_seconds uses assistant turn completion time - user_turn.created_at. */
        CASE
            WHEN user_turns.turn_completed_at IS NULL THEN NULL
            ELSE ROUND(
                EXTRACT(
                    EPOCH FROM (
                        user_turns.turn_completed_at - user_turns.turn_created_at
                    )
                )::numeric,
                6
            )::numeric(12, 6)
        END AS ttfa_seconds
    FROM user_turns
    JOIN workspaces ON workspaces.id = user_turns.workspace_id
    LEFT JOIN LATERAL (
        SELECT COUNT(*)::integer AS query_count
        FROM query_executions
        WHERE query_executions.conversation_id = user_turns.conversation_id
          AND COALESCE(
              query_executions.completed_at,
              query_executions.started_at
          ) >= user_turns.turn_created_at
          AND (
              user_turns.turn_completed_at IS NULL
              OR COALESCE(
                  query_executions.completed_at,
                  query_executions.started_at
              ) <= user_turns.turn_completed_at
          )
    ) AS query_rollup ON TRUE
    LEFT JOIN LATERAL (
        SELECT MIN(llm_calls.completed_at) AS first_completed_at
        FROM llm_calls
        WHERE llm_calls.conversation_id = user_turns.conversation_id
          AND llm_calls.completed_at IS NOT NULL
          AND llm_calls.completed_at >= user_turns.turn_created_at
          AND (
              user_turns.turn_completed_at IS NULL
              OR llm_calls.completed_at <= user_turns.turn_completed_at
          )
    ) AS llm_rollup ON TRUE
    """.strip(),
    "v_configurator_completion": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_configurator_completion AS
    WITH dataset_counts AS (
        SELECT
            datasets.workspace_id,
            datasets.configurator_state,
            COUNT(*)::integer AS dataset_count
        FROM datasets
        WHERE datasets.soft_deleted_at IS NULL
        GROUP BY datasets.workspace_id, datasets.configurator_state
    ),
    workspace_totals AS (
        SELECT
            datasets.workspace_id,
            COUNT(*)::integer AS total_dataset_count,
            COUNT(*) FILTER (
                WHERE datasets.configurator_state = 'ready'
            )::integer AS ready_dataset_count
        FROM datasets
        WHERE datasets.soft_deleted_at IS NULL
        GROUP BY datasets.workspace_id
    )
    SELECT
        dataset_counts.workspace_id,
        workspaces.tagging AS workspace_tagging,
        dataset_counts.configurator_state,
        dataset_counts.dataset_count,
        workspace_totals.ready_dataset_count,
        workspace_totals.total_dataset_count,
        {
        _ratio_sql(
            "workspace_totals.ready_dataset_count",
            "workspace_totals.total_dataset_count",
        )
    } AS completion_rate
    FROM dataset_counts
    JOIN workspace_totals
        ON workspace_totals.workspace_id = dataset_counts.workspace_id
    JOIN workspaces ON workspaces.id = dataset_counts.workspace_id
    """.strip(),
    "v_cost_daily": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_cost_daily AS
    SELECT
        llm_calls.workspace_id,
        workspaces.tagging AS workspace_tagging,
        CAST(timezone('UTC', llm_calls.started_at) AS date) AS day,
        llm_calls.model_id,
        llm_calls.purpose,
        COUNT(*)::integer AS llm_call_count,
        COALESCE(SUM(llm_calls.prompt_token_count), 0)::bigint
            AS prompt_token_count,
        COALESCE(SUM(llm_calls.completion_token_count), 0)::bigint
            AS completion_token_count,
        COALESCE(SUM(llm_calls.cache_read_token_count), 0)::bigint
            AS cache_read_token_count,
        COALESCE(SUM(llm_calls.cache_write_token_count), 0)::bigint
            AS cache_write_token_count,
        COALESCE(
            SUM(
                llm_calls.prompt_token_count
                + llm_calls.completion_token_count
                + llm_calls.cache_read_token_count
                + llm_calls.cache_write_token_count
            ),
            0
        )::bigint AS total_tokens,
        COALESCE(SUM(llm_calls.cost_usd_estimated), 0)::numeric(18, 6)
            AS cost_usd_estimated,
        COUNT(*) FILTER (WHERE llm_calls.usage_unknown)::integer
            AS unknown_cost_call_count
    FROM llm_calls
    JOIN workspaces ON workspaces.id = llm_calls.workspace_id
    GROUP BY
        llm_calls.workspace_id,
        workspaces.tagging,
        CAST(timezone('UTC', llm_calls.started_at) AS date),
        llm_calls.model_id,
        llm_calls.purpose
    """.strip(),
    "v_drift_events": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_drift_events AS
    SELECT
        datasets.workspace_id,
        workspaces.tagging AS workspace_tagging,
        datasets.id AS dataset_id,
        datasets.schema_name,
        datasets.table_name,
        datasets.kind,
        datasets.configurator_state,
        datasets.drift_detected_at,
        datasets.drift_summary,
        {_drift_count_sql("datasets.drift_summary")}::integer AS drift_count
    FROM datasets
    JOIN workspaces ON workspaces.id = datasets.workspace_id
    WHERE datasets.soft_deleted_at IS NULL
      AND datasets.drift_detected_at IS NOT NULL
    """.strip(),
    "v_quality_by_dataset": f"""
    CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_quality_by_dataset AS
    WITH feedback_rollup AS (
        SELECT
            conversations.dataset_id,
            COUNT(feedback.id)::integer AS total_feedback,
            COUNT(*) FILTER (WHERE feedback.rating = -1)::integer
                AS thumbs_down_count
        FROM conversations
        JOIN feedback ON feedback.conversation_id = conversations.id
        GROUP BY conversations.dataset_id
    )
    SELECT
        datasets.workspace_id,
        workspaces.tagging AS workspace_tagging,
        datasets.id AS dataset_id,
        datasets.schema_name,
        datasets.table_name,
        datasets.kind,
        datasets.configurator_state,
        datasets.configurator_state = 'ready' AS configurator_complete,
        COALESCE(feedback_rollup.total_feedback, 0)::integer AS total_feedback,
        COALESCE(feedback_rollup.thumbs_down_count, 0)::integer
            AS thumbs_down_count,
        {
        _ratio_sql(
            "COALESCE(feedback_rollup.thumbs_down_count, 0)",
            "COALESCE(feedback_rollup.total_feedback, 0)",
        )
    } AS thumbs_down_rate,
        {_drift_count_sql("datasets.drift_summary")}::integer AS drift_count
    FROM datasets
    JOIN workspaces ON workspaces.id = datasets.workspace_id
    LEFT JOIN feedback_rollup ON feedback_rollup.dataset_id = datasets.id
    WHERE datasets.soft_deleted_at IS NULL
    """.strip(),
}


def create_all_sql() -> list[str]:
    return [VIEWS[name] for name in sorted(VIEWS)]


def drop_all_sql() -> list[str]:
    return [
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.{name}"
        for name in sorted(VIEWS, reverse=True)
    ]
