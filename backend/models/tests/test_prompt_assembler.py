from __future__ import annotations

from backend.models.prompt_assembler import (
    MAX_CACHE_POINTS_PER_REQUEST,
    MESSAGE_CACHE_POINT_BUDGET,
    SYSTEM_CACHE_POINT_BUDGET,
    Conversation,
    ConversationTurn,
    Dataset,
    RollingMessageCache,
    apply_message_cache_points,
    assemble,
    cache_point_block,
    count_cache_points,
    is_cache_point,
)


def test_same_dataset_keeps_first_two_layers_byte_stable_across_conversations() -> None:
    dataset = Dataset(
        dataset_id="sales.orders",
        semantic_layer="Orders with one row per purchase.",
        profiling="1.2M rows; canonical timestamp: ordered_at.",
        business_context="Net revenue excludes refunded orders.",
    )
    first_conversation = Conversation(
        turns=(
            ConversationTurn(role="user", text="Show revenue by month."),
            ConversationTurn(
                role="assistant",
                text="Here is the trend.",
                sql="SELECT ordered_at, revenue FROM sales.orders",
                sql_results='[{"ordered_at": "2026-01-01", "revenue": 42}]',
            ),
        )
    )
    second_conversation = Conversation(
        turns=(ConversationTurn(role="user", text="Show top customers instead."),)
    )

    first_prompt = assemble("configurator", dataset, first_conversation)
    second_prompt = assemble("configurator", dataset, second_conversation)

    assert first_prompt.layer_1.content.encode("utf-8") == (
        second_prompt.layer_1.content.encode("utf-8")
    )
    assert first_prompt.layer_2.content.encode("utf-8") == (
        second_prompt.layer_2.content.encode("utf-8")
    )
    assert first_prompt.layer_3.content != second_prompt.layer_3.content


def test_cache_breakpoints_land_between_stable_layers() -> None:
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows; canonical timestamp: ordered_at.",
            business_context="Net revenue excludes refunded orders.",
        ),
        Conversation(
            turns=(ConversationTurn(role="user", text="Show revenue by month."),)
        ),
    )

    assert prompt.cache_breakpoint_after_layer_1 is True
    assert prompt.cache_breakpoint_after_layer_2 is True
    assert prompt.system_blocks() == [
        {"text": prompt.layer_1.content},
        {"cachePoint": {"type": "default"}},
        {"text": prompt.layer_2.content},
        {"cachePoint": {"type": "default"}},
    ]


def test_configurator_prompt_advertises_full_widget_catalog() -> None:
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows; canonical timestamp: ordered_at.",
            business_context="Net revenue excludes refunded orders.",
        ),
        Conversation(turns=()),
    )

    assert "# Widget Catalog" in prompt.layer_1.content
    assert "- prose@1" in prompt.layer_1.content
    assert "- single_number@1" in prompt.layer_1.content
    assert "- time_trend@1" in prompt.layer_1.content
    assert "- ranked_breakdown@1" in prompt.layer_1.content
    assert "- tabular@1" in prompt.layer_1.content
    assert "- pivot_table@1" in prompt.layer_1.content


def test_conversation_history_becomes_bedrock_messages_with_sql_memory() -> None:
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows; canonical timestamp: ordered_at.",
            business_context="Net revenue excludes refunded orders.",
        ),
        Conversation(
            turns=(
                ConversationTurn(role="user", text="Show revenue by month."),
                ConversationTurn(
                    role="assistant",
                    text="Here is the trend.",
                    sql="SELECT ordered_at, revenue FROM sales.orders",
                    sql_results='[{"ordered_at": "2026-01-01", "revenue": 42}]',
                ),
            )
        ),
    )

    assert prompt.messages() == [
        {"role": "user", "content": [{"text": "Show revenue by month."}]},
        {
            "role": "assistant",
            "content": [
                {
                    "text": "\n".join(
                        (
                            "Here is the trend.",
                            "",
                            "SQL:",
                            "SELECT ordered_at, revenue FROM sales.orders",
                            "",
                            "SQL Results:",
                            '[{"ordered_at": "2026-01-01", "revenue": 42}]',
                        )
                    )
                }
            ],
        },
    ]


def test_relation_reference_is_injected_into_dataset_stable_layer() -> None:
    # A table literally named gold.daily_conversion living in public must reach
    # the agent already quoted, so it is never reconstructed from labels.
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="conv-dataset-id",
            semantic_layer='{"table": {"name": "Daily conversion"}}',
            profiling="104 columns profiled.",
            business_context="",
            relation_ref='"public"."gold.daily_conversion"',
        ),
        Conversation(turns=(ConversationTurn(role="user", text="Top operators?"),)),
    )

    layer_2 = prompt.layer_2.content
    assert "# Relation" in layer_2
    assert '"public"."gold.daily_conversion"' in layer_2
    # The relation lives in the cached, dataset-stable layer — not in history.
    assert '"public"."gold.daily_conversion"' not in prompt.layer_3.content
    assert prompt.cache_breakpoint_after_layer_2 is True


def test_relation_block_is_omitted_when_no_relation_ref() -> None:
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows.",
            business_context="Net revenue excludes refunds.",
        ),
        Conversation(turns=()),
    )

    assert "# Relation" not in prompt.layer_2.content


def test_dataset_identifier_is_in_dataset_stable_layer() -> None:
    conversation = Conversation(
        turns=(ConversationTurn(role="user", text="Show revenue by month."),)
    )
    first_prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Same semantic layer.",
            profiling="Same profiling.",
            business_context="Same business context.",
        ),
        conversation,
    )
    second_prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.refunds",
            semantic_layer="Same semantic layer.",
            profiling="Same profiling.",
            business_context="Same business context.",
        ),
        conversation,
    )

    assert "sales.orders" in first_prompt.layer_2.content
    assert first_prompt.layer_2.content != second_prompt.layer_2.content


def test_different_datasets_only_change_the_dataset_stable_layer() -> None:
    conversation = Conversation(
        turns=(ConversationTurn(role="user", text="Show revenue by month."),)
    )
    first_prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows; canonical timestamp: ordered_at.",
            business_context="Net revenue excludes refunded orders.",
        ),
        conversation,
    )
    second_prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.refunds",
            semantic_layer="Refund requests with one row per refund.",
            profiling="12k rows; canonical timestamp: refunded_at.",
            business_context="Refund reasons are assigned after approval.",
        ),
        conversation,
    )

    assert first_prompt.layer_1.content.encode("utf-8") == (
        second_prompt.layer_1.content.encode("utf-8")
    )
    assert first_prompt.layer_2.content != second_prompt.layer_2.content
    assert first_prompt.layer_3.content == second_prompt.layer_3.content


def test_named_metric_definition_appears_in_dataset_stable_layer() -> None:
    """Slice 6 tracer: a C2D metric defined once in the semantic layer reaches
    the agent's system prompt, so every tile built from that prompt references
    the same expression_sql and produces agreeing values."""
    import json

    semantic_layer = json.dumps(
        {
            "version": 1,
            "table": {"name": "daily_conversion", "canonical_timestamp": "report_date"},
            "columns": [
                {"name": "operator", "role": "dimension"},
                {"name": "clicks", "role": "measure"},
                {"name": "ftds", "role": "measure"},
            ],
            "metrics": [
                {
                    "name": "C2D",
                    "expression_sql": "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)",
                    "format": "ratio",
                }
            ],
        },
        sort_keys=True,
    )

    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="conv-dataset-id",
            semantic_layer=semantic_layer,
            profiling="1.2M rows; canonical timestamp: report_date.",
            business_context="Daily conversion report.",
            relation_ref='"public"."daily_conversion"',
        ),
        Conversation(turns=()),
    )

    layer_2 = prompt.layer_2.content
    # The metric name and its expression both appear in the cached,
    # dataset-stable layer — not just in conversation history.
    assert "C2D" in layer_2
    assert "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)" in layer_2
    assert '"metrics"' in layer_2


def test_two_tile_builds_share_byte_identical_metric_definition() -> None:
    """Slice 6 tracer: two tile builds (different conversations) share the same
    layer-2, so the agent sees the identical C2D expression both times."""
    import json

    semantic_layer = json.dumps(
        {
            "version": 1,
            "metrics": [
                {
                    "name": "C2D",
                    "expression_sql": "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)",
                    "format": "ratio",
                }
            ],
        },
        sort_keys=True,
    )
    dataset = Dataset(
        dataset_id="conv-dataset-id",
        semantic_layer=semantic_layer,
        profiling="1.2M rows.",
        business_context="Daily conversion report.",
    )

    tile_a_prompt = assemble(
        "configurator",
        dataset,
        Conversation(turns=(ConversationTurn(role="user", text="C2D by operator"),)),
    )
    tile_b_prompt = assemble(
        "configurator",
        dataset,
        Conversation(turns=(ConversationTurn(role="user", text="C2D by sitemap"),)),
    )

    # Layer 2 (dataset-stable) is byte-identical across both tile builds —
    # the agent sees the same C2D expression both times, so the two tiles agree.
    assert tile_a_prompt.layer_2.content.encode("utf-8") == (
        tile_b_prompt.layer_2.content.encode("utf-8")
    )
    assert "C2D" in tile_a_prompt.layer_2.content


# --- Rolling `messages` cache points (Bedrock Converse) --------------------
#
# Two of Bedrock's four cachePoints are spent on the system layers above. The
# remaining two roll forward over the growing `messages` array so an agent loop
# reads its accumulated tail at cache-read price instead of re-sending it as
# fresh input on every iteration.


def _user(text: str) -> dict[str, object]:
    return {"role": "user", "content": [{"text": text}]}


def _assistant(text: str) -> dict[str, object]:
    return {"role": "assistant", "content": [{"text": text}]}


def _tool_result(tool_use_id: str, text: str) -> dict[str, object]:
    return {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": tool_use_id,
                    "content": [{"text": text}],
                }
            }
        ],
    }


def _strip_cache_points(
    messages: list[dict[str, object]],
) -> list[dict[str, object]]:
    stripped: list[dict[str, object]] = []
    for message in messages:
        content = message.get("content")
        assert isinstance(content, list)
        stripped.append(
            {
                **message,
                "content": [block for block in content if not is_cache_point(block)],
            }
        )
    return stripped


def _marked_indices(messages: list[dict[str, object]]) -> list[int]:
    marked: list[int] = []
    for index, message in enumerate(messages):
        content = message.get("content")
        assert isinstance(content, list)
        if any(is_cache_point(block) for block in content):
            marked.append(index)
    return marked


def test_message_cache_budget_is_what_the_system_layers_leave_over() -> None:
    assert MAX_CACHE_POINTS_PER_REQUEST == 4
    assert SYSTEM_CACHE_POINT_BUDGET == 2
    assert MESSAGE_CACHE_POINT_BUDGET == 2


def test_cache_point_block_is_never_aliased_between_positions() -> None:
    first = cache_point_block()
    second = cache_point_block()

    assert first == second == {"cachePoint": {"type": "default"}}
    assert first is not second


def test_apply_message_cache_points_appends_after_existing_content() -> None:
    messages = [_user("question"), _assistant("thinking"), _tool_result("t1", "rows")]

    decorated = apply_message_cache_points(messages, [0, 2])

    assert decorated[0]["content"] == [
        {"text": "question"},
        {"cachePoint": {"type": "default"}},
    ]
    assert decorated[1]["content"] == [{"text": "thinking"}]
    # A toolResult block must stay first in its message; the cachePoint goes last.
    tool_content = decorated[2]["content"]
    assert isinstance(tool_content, list)
    assert "toolResult" in tool_content[0]
    assert tool_content[-1] == {"cachePoint": {"type": "default"}}


def test_apply_message_cache_points_does_not_mutate_the_caller_list() -> None:
    messages = [_user("question"), _assistant("thinking")]

    apply_message_cache_points(messages, [0, 1])

    # The agent loop keeps appending to this exact list and re-sends it, so a
    # mutating decorator would stack duplicate cachePoints on every iteration.
    assert messages == [_user("question"), _assistant("thinking")]


def test_apply_message_cache_points_is_idempotent() -> None:
    messages = [_user("question")]

    once = apply_message_cache_points(messages, [0])
    twice = apply_message_cache_points(once, [0])

    assert once == twice
    assert count_cache_points(messages=twice) == 1


def test_apply_message_cache_points_clamps_an_over_budget_plan() -> None:
    messages = [_user("a"), _user("b"), _user("c"), _user("d")]

    decorated = apply_message_cache_points(messages, [0, 1, 2, 3])

    # Clamped, not raised: an over-budget plan is a caching regression, never a
    # reason to fail a turn with a Bedrock ValidationException.
    assert count_cache_points(messages=decorated) == MESSAGE_CACHE_POINT_BUDGET
    assert _marked_indices(decorated) == [2, 3]


def test_apply_message_cache_points_ignores_out_of_range_indices() -> None:
    messages = [_user("only")]

    decorated = apply_message_cache_points(messages, [-1, 0, 7])

    assert _marked_indices(decorated) == [0]


def test_rolling_message_cache_leapfrogs_two_breakpoints_forward() -> None:
    cache = RollingMessageCache()

    # Iteration 1: seed only. One breakpoint — nothing older to read yet.
    assert cache.plan(1) == (0,)
    # Iteration 2: assistant + toolResult appended. The head moves to the new
    # end; the trail stays where iteration 1's head was, so that prefix is an
    # explicitly marked read point rather than one found by implicit lookback.
    assert cache.plan(3) == (0, 2)
    # Iteration 3+: the pair keeps leapfrogging, so each request reads the whole
    # accumulated prefix and writes only the delta the last iteration added.
    assert cache.plan(5) == (2, 4)
    assert cache.plan(7) == (4, 6)


def test_rolling_message_cache_holds_position_when_the_array_has_not_grown() -> None:
    cache = RollingMessageCache()

    cache.plan(3)
    first = cache.plan(5)
    retry = cache.plan(5)

    # A transport retry re-sends identical bytes; moving the breakpoint would
    # pay a second write for the same prefix.
    assert first == retry == (2, 4)


def test_rolling_message_cache_resets_when_the_conversation_restarts() -> None:
    cache = RollingMessageCache()

    cache.plan(3)
    cache.plan(7)
    restarted = cache.plan(2)

    # A reused client starting a fresh conversation: stale indices would point
    # at unrelated messages.
    assert restarted == (1,)


def test_rolling_message_cache_never_exceeds_the_message_budget() -> None:
    cache = RollingMessageCache()

    for message_count in range(1, 40):
        assert len(cache.plan(message_count)) <= MESSAGE_CACHE_POINT_BUDGET


def test_rolling_message_cache_ignores_an_empty_array() -> None:
    assert RollingMessageCache().plan(0) == ()


def test_rolling_cache_keeps_the_content_prefix_byte_stable_across_iterations() -> None:
    cache = RollingMessageCache()
    messages: list[dict[str, object]] = [_user("Total conversions last month?")]
    snapshots: list[list[dict[str, object]]] = []

    for step in range(4):
        snapshots.append(cache.decorate(messages))
        messages.append(_assistant(f"step {step}"))
        messages.append(_tool_result(f"tool-{step}", f'{{"rows": {step}}}'))

    for earlier, later in zip(snapshots, snapshots[1:], strict=False):
        earlier_content = _strip_cache_points(earlier)
        later_content = _strip_cache_points(later)
        # Ignoring the moving markers, every request's messages are a byte-exact
        # prefix of the next request's. That is the whole basis of the cache hit.
        assert later_content[: len(earlier_content)] == earlier_content
        assert len(later_content) > len(earlier_content)

    # And the read point is explicit: each request re-marks the position the
    # previous request wrote, then adds one new write at the head.
    marked = [_marked_indices(snapshot) for snapshot in snapshots]
    assert marked == [[0], [0, 2], [2, 4], [4, 6]]
    for snapshot in snapshots:
        assert count_cache_points(messages=snapshot) <= MESSAGE_CACHE_POINT_BUDGET


def test_full_request_never_exceeds_the_bedrock_cache_point_limit() -> None:
    prompt = assemble(
        "configurator",
        Dataset(
            dataset_id="sales.orders",
            semantic_layer="Orders with one row per purchase.",
            profiling="1.2M rows; canonical timestamp: ordered_at.",
            business_context="Net revenue excludes refunded orders.",
        ),
        Conversation(turns=()),
    )
    cache = RollingMessageCache()
    messages: list[dict[str, object]] = [_user("Total conversions last month?")]

    for step in range(12):
        total = count_cache_points(
            system=prompt.system_blocks(),
            messages=cache.decorate(messages),
            tool_config={"tools": []},
        )
        assert total <= MAX_CACHE_POINTS_PER_REQUEST, f"step {step}"
        messages.append(_assistant(f"step {step}"))
        messages.append(_tool_result(f"tool-{step}", "{}"))
