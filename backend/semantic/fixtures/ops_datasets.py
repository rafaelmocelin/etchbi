from __future__ import annotations

from dataclasses import dataclass

from backend.semantic.schema import normalize_semantic_layer


@dataclass(frozen=True, slots=True)
class OperationsDatasetFixture:
    table_name: str
    semantic_layer: dict[str, object]
    starter_questions: list[str]
    quality_score: int


def _column(
    name: str,
    type_: str,
    description: str,
    *,
    unit: str | None = None,
) -> dict[str, object]:
    column: dict[str, object] = {
        "name": name,
        "type": type_,
        "description": description,
    }
    if unit is not None:
        column["unit"] = unit
    return column


def _fixture(
    *,
    table_name: str,
    purpose: str,
    grain: str,
    business_context: str,
    canonical_timestamp: str | None,
    columns: list[dict[str, object]],
    starter_questions: list[str],
    quality_score: int = 9,
) -> OperationsDatasetFixture:
    semantic_layer = normalize_semantic_layer(
        {
            "version": 1,
            "table": {
                "name": f"etchbi_ops.{table_name}",
                "purpose": purpose,
                "grain": grain,
                "business_context": business_context,
                "canonical_timestamp": canonical_timestamp,
            },
            "columns": columns,
            "glossary": {
                "workspace_tagging": (
                    "Internal workspaces are EtchBI-operated; external workspaces "
                    "represent customer-facing usage."
                )
            },
        }
    )
    return OperationsDatasetFixture(
        table_name=table_name,
        semantic_layer=semantic_layer,
        starter_questions=starter_questions,
        quality_score=quality_score,
    )


V_AGENT_CACHE_HIT = _fixture(
    table_name="v_agent_cache_hit",
    purpose=(
        "LLM cache effectiveness by workspace and agent role, including call "
        "counts and cache hit ratio."
    ),
    grain="One row per workspace and skill_role.",
    business_context=(
        "Use this view to understand whether prompt caching is reducing repeated "
        "token costs for each internal agent role."
    ),
    canonical_timestamp=None,
    columns=[
        _column("workspace_id", "uuid", "Workspace that generated the LLM calls."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column("skill_role", "text", "Agent role attached to the LLM calls."),
        _column("llm_call_count", "integer", "Number of LLM calls in the group."),
        _column(
            "cache_hit_call_count",
            "integer",
            "Number of calls that read at least one cached token.",
        ),
        _column(
            "prompt_token_count",
            "integer",
            "Summed prompt tokens for the role and workspace.",
        ),
        _column(
            "cache_read_token_count",
            "integer",
            "Summed cache-read tokens for the role and workspace.",
        ),
        _column(
            "cache_hit_ratio",
            "numeric",
            "Cache-read tokens divided by cache-read plus prompt tokens.",
        ),
    ],
    starter_questions=[
        "Which agent roles have the highest cache hit ratio this week?",
        "Which internal roles make the most LLM calls?",
        "Where are cache-read tokens concentrated by agent role?",
        "How does cache hit ratio differ between internal and external workspaces?",
        "Which roles should we optimize for better prompt reuse?",
    ],
)

V_CHAT_TURN_STATS = _fixture(
    table_name="v_chat_turn_stats",
    purpose=(
        "Per chat turn execution stats, including query count, time-to-first-token "
        "proxy, and time-to-final-answer."
    ),
    grain="One row per user chat turn.",
    business_context=(
        "Use this view to quantify how much backend work each question requires "
        "and how quickly users receive an answer."
    ),
    canonical_timestamp="turn_created_at",
    columns=[
        _column("workspace_id", "uuid", "Workspace that owns the conversation."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column("dataset_id", "uuid", "Dataset used by the conversation."),
        _column("conversation_id", "uuid", "Conversation that owns the turn."),
        _column("turn_id", "uuid", "User turn identifier."),
        _column(
            "turn_created_at",
            "timestamp",
            "Timestamp when the user turn started.",
        ),
        _column(
            "turn_completed_at",
            "timestamp",
            "Timestamp when the first assistant turn completed for the user turn.",
        ),
        _column(
            "query_count",
            "integer",
            "Number of SQL queries executed while answering the turn.",
        ),
        _column(
            "ttft_seconds",
            "numeric",
            "Proxy seconds from user turn creation to first completed LLM call.",
            unit="seconds",
        ),
        _column(
            "ttfa_seconds",
            "numeric",
            "Seconds from user turn creation to assistant completion.",
            unit="seconds",
        ),
    ],
    starter_questions=[
        "What is the average query count per turn for internal workspaces?",
        "Which datasets have the slowest time to final answer?",
        "How does TTFT compare between internal and external workspaces?",
        "Which conversations required the most SQL queries per answer?",
        "How often do fast answers still require multiple queries?",
    ],
)

V_CONFIGURATOR_COMPLETION = _fixture(
    table_name="v_configurator_completion",
    purpose=(
        "Dataset configurator completion progress by workspace and "
        "configurator_state."
    ),
    grain="One row per workspace and configurator_state.",
    business_context=(
        "Use this view to track how many datasets are stuck in each setup stage "
        "and what share are fully ready."
    ),
    canonical_timestamp=None,
    columns=[
        _column("workspace_id", "uuid", "Workspace that owns the datasets."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column(
            "configurator_state",
            "text",
            "Dataset setup state captured in the metadata database.",
        ),
        _column(
            "dataset_count",
            "integer",
            "Number of datasets in the workspace for this state.",
        ),
        _column(
            "ready_dataset_count",
            "integer",
            "Number of ready datasets in the workspace overall.",
        ),
        _column(
            "total_dataset_count",
            "integer",
            "Total number of non-deleted datasets in the workspace.",
        ),
        _column(
            "completion_rate",
            "numeric",
            "Ready datasets divided by total datasets for the workspace.",
        ),
    ],
    starter_questions=[
        "Which internal workspaces have the lowest configurator completion rate?",
        "How many datasets are still in clarifying or profiling?",
        "What share of datasets are ready across customer workspaces?",
        "Which workspaces are blocked with the most pending datasets?",
        "How does completion rate differ between internal and external workspaces?",
    ],
)

V_COST_DAILY = _fixture(
    table_name="v_cost_daily",
    purpose=(
        "Daily EtchBI metadata costs and token usage by workspace, model, and purpose."
    ),
    grain="One row per workspace, UTC day, model, and purpose.",
    business_context=(
        "Use this view to understand internal and external AI spend patterns "
        "without exposing raw metadata tables."
    ),
    canonical_timestamp="day",
    columns=[
        _column("workspace_id", "uuid", "Workspace that incurred the recorded usage."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column("day", "date", "UTC day for the aggregated usage."),
        _column("model_id", "text", "Bedrock model identifier used for the calls."),
        _column(
            "purpose",
            "text",
            "Product purpose associated with the LLM calls.",
        ),
        _column("llm_call_count", "integer", "Number of LLM calls in the group."),
        _column(
            "total_tokens",
            "integer",
            "Combined prompt, completion, and cache tokens.",
        ),
        _column(
            "cost_usd_estimated",
            "numeric",
            "Estimated USD cost for the grouped calls.",
            unit="usd",
        ),
    ],
    starter_questions=[
        "How much estimated cost did internal workspaces incur each day?",
        "Which model drove the most estimated cost last week?",
        "How do internal and external token totals compare over time?",
        "Which product purposes generate the highest daily call counts?",
        "Which workspaces had the largest cost spikes yesterday?",
    ],
)

V_DRIFT_EVENTS = _fixture(
    table_name="v_drift_events",
    purpose=(
        "Active dataset drift events, including detection timestamp, summary, "
        "and affected-column count."
    ),
    grain="One row per dataset with a non-null drift event.",
    business_context=(
        "Use this view to monitor schema changes that require semantic-layer or "
        "query regeneration work."
    ),
    canonical_timestamp="drift_detected_at",
    columns=[
        _column("workspace_id", "uuid", "Workspace that owns the dataset."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column("dataset_id", "uuid", "Dataset that drifted."),
        _column("schema_name", "text", "Schema that contains the dataset."),
        _column("table_name", "text", "Dataset table or view name."),
        _column("kind", "text", "Whether the dataset is a table or view."),
        _column(
            "configurator_state",
            "text",
            "Current dataset configurator state.",
        ),
        _column(
            "drift_detected_at",
            "timestamp",
            "Timestamp when schema drift was last detected.",
        ),
        _column(
            "drift_summary",
            "json",
            "JSON summary of additive, modifying, and destructive changes.",
        ),
        _column(
            "drift_count",
            "integer",
            "Total number of additive, modifying, and destructive drift markers.",
        ),
    ],
    starter_questions=[
        "Which datasets currently have drift events?",
        "How many destructive drift markers are active by workspace?",
        "Which internal datasets need the fastest semantic-layer refresh?",
        "How does drift volume compare between internal and external workspaces?",
        "Which datasets have repeated drift but are still not ready?",
    ],
)

V_QUALITY_BY_DATASET = _fixture(
    table_name="v_quality_by_dataset",
    purpose=(
        "Dataset quality metrics combining user feedback, drift count, and "
        "configurator completion state."
    ),
    grain="One row per dataset.",
    business_context=(
        "Use this view to identify datasets producing poor answers or requiring "
        "configuration work before they are reliable."
    ),
    canonical_timestamp=None,
    columns=[
        _column("workspace_id", "uuid", "Workspace that owns the dataset."),
        _column(
            "workspace_tagging",
            "text",
            "Whether the workspace is tagged internal or external.",
        ),
        _column("dataset_id", "uuid", "Dataset being evaluated."),
        _column("schema_name", "text", "Schema that contains the dataset."),
        _column("table_name", "text", "Dataset table or view name."),
        _column("kind", "text", "Whether the dataset is a table or view."),
        _column(
            "configurator_state",
            "text",
            "Current dataset configurator state.",
        ),
        _column(
            "configurator_complete",
            "boolean",
            "Whether the dataset is fully ready for use.",
        ),
        _column(
            "total_feedback",
            "integer",
            "Total feedback events collected across conversations for the dataset.",
        ),
        _column(
            "thumbs_down_count",
            "integer",
            "Count of negative feedback submissions for the dataset.",
        ),
        _column(
            "thumbs_down_rate",
            "numeric",
            "Negative feedback count divided by total feedback count.",
        ),
        _column(
            "drift_count",
            "integer",
            "Total number of additive, modifying, and destructive drift markers.",
        ),
    ],
    starter_questions=[
        "Which datasets have the worst thumbs-down rate?",
        "How does drift count relate to thumbs-down rate?",
        "Which internal datasets are not ready but already collect feedback?",
        "Which datasets have a lot of feedback volume but low quality?",
        "Where should we focus semantic-layer cleanup first?",
    ],
)

OPERATIONS_DATASET_FIXTURES = {
    fixture.table_name: fixture
    for fixture in (
        V_AGENT_CACHE_HIT,
        V_CHAT_TURN_STATS,
        V_CONFIGURATOR_COMPLETION,
        V_COST_DAILY,
        V_DRIFT_EVENTS,
        V_QUALITY_BY_DATASET,
    )
}
