from __future__ import annotations

import copy
import json
from typing import Any

from backend.agents.answer_loop import ANSWER_TOOLS
from backend.agents.configurator import TOOL_CONFIG as CONFIGURATOR_TOOL_CONFIG
from backend.agents.openai_compat_client import (
    CompatToolCall,
    completion_from_openai_payload,
    openai_messages_from_converse,
    openai_tool_choice_from_converse,
    openai_tools_from_converse,
    restore_omitted_optionals,
    strict_tool_schema,
    tokens_from_openai_usage,
)
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as TOOL_CONFIG

ANSWER_TOOL_CONFIG: dict[str, Any] = {"tools": list(ANSWER_TOOLS)}


def test_openai_tools_and_forced_choice_from_bedrock() -> None:
    tools = openai_tools_from_converse(TOOL_CONFIG)
    names = [tool["function"]["name"] for tool in tools]
    # What this asserts is that the translation preserves the catalogue in
    # order, not that the catalogue has a particular size. Spelling the four
    # names out meant adding a fifth tool failed here for no reason a reader
    # could act on, so the expectation is read from the source of truth.
    assert names == [tool["toolSpec"]["name"] for tool in TOOL_CONFIG["tools"]]
    assert "run_sql" in names
    assert openai_tool_choice_from_converse(TOOL_CONFIG) == "auto"
    forced = {**TOOL_CONFIG, "toolChoice": {"tool": {"name": "run_sql"}}}
    assert openai_tool_choice_from_converse(forced) == {
        "type": "function",
        "function": {"name": "run_sql"},
    }


def test_openai_messages_strip_cache_points_and_map_tools() -> None:
    system: list[dict[str, Any]] = [
        {"text": "You are Insight."},
        {"cachePoint": {"type": "default"}},
    ]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": "Revenue by region?"}]},
        {
            "role": "assistant",
            "content": [
                {"text": "Running SQL."},
                {
                    "toolUse": {
                        "toolUseId": "sql-1",
                        "name": "run_sql",
                        "input": {"sql": "SELECT 1", "purpose": "probe"},
                    }
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "sql-1",
                        "content": [{"text": '{"ok": true}'}],
                    }
                }
            ],
        },
    ]
    converted = openai_messages_from_converse(system, messages)
    assert converted[0] == {"role": "system", "content": "You are Insight."}
    assert converted[1]["role"] == "user"
    assert converted[2]["tool_calls"][0]["function"]["name"] == "run_sql"
    assert "reasoning_content" not in converted[2]
    assert converted[3]["role"] == "tool"
    assert converted[3]["tool_call_id"] == "sql-1"
    assert "cachePoint" not in json.dumps(converted)


def test_tokens_from_openai_usage_splits_cached_prefix() -> None:
    tokens = tokens_from_openai_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 9,
            "prompt_tokens_details": {"cached_tokens": 40},
        }
    )
    assert tokens == {
        "input": 60,
        "output": 9,
        "cache_read": 40,
        "cache_write": 0,
    }


def test_completion_parses_tool_calls() -> None:
    completion = completion_from_openai_payload(
        {
            "result": {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "function": {
                                        "name": "run_sql",
                                        "arguments": json.dumps(
                                            {"sql": "SELECT 1", "purpose": "x"}
                                        ),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 8, "completion_tokens": 3},
            }
        }
    )
    assert completion.stop_reason == "tool_use"
    assert completion.tool_calls[0].name == "run_sql"
    assert completion.tool_calls[0].input["sql"] == "SELECT 1"


def test_openai_tools_cover_configurator_verifier_and_text_only() -> None:
    tools = openai_tools_from_converse(CONFIGURATOR_TOOL_CONFIG)
    names = [tool["function"]["name"] for tool in tools]
    assert "run_profile_query" in names
    assert "ask_clarification" in names
    assert "finalize_semantic_layer" in names
    assert openai_tools_from_converse(None) == []
    assert openai_tool_choice_from_converse(None) is None


# --- strict-route schema adapter ----------------------------------------------


def _schema_of(tool_config: dict[str, Any], name: str) -> dict[str, Any]:
    for tool in tool_config["tools"]:
        if tool["toolSpec"]["name"] == name:
            schema: dict[str, Any] = tool["toolSpec"]["inputSchema"]["json"]
            return schema
    raise AssertionError(name)


def _wire_schema(tool_config: dict[str, Any], name: str) -> dict[str, Any]:
    for tool in openai_tools_from_converse(tool_config):
        if tool["function"]["name"] == name:
            parameters: dict[str, Any] = tool["function"]["parameters"]
            return parameters
    raise AssertionError(name)


def _tool_config(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "tools": [
            {
                "toolSpec": {
                    "name": "probe",
                    "description": "probe",
                    "inputSchema": {"json": schema},
                }
            }
        ]
    }


def test_submit_report_period_optionals_become_nullable_but_kind_does_not() -> None:
    wire = _wire_schema(ANSWER_TOOL_CONFIG, "submit_report")
    period = wire["properties"]["period"]
    assert period["required"] == ["kind"]
    assert period["properties"]["kind"]["type"] == "string"
    for optional in ("start", "end"):
        assert period["properties"][optional]["type"] == ["string", "null"]
    preset = period["properties"]["preset"]
    assert preset["type"] == ["string", "null"]
    assert None in preset["enum"] and "last_month" in preset["enum"]
    # The report-level required fields stay non-nullable.
    assert wire["required"] == ["markdown", "period", "views"]
    assert wire["properties"]["markdown"]["type"] == "string"
    assert wire["properties"]["title"]["type"] == ["string", "null"]


def test_nested_array_and_object_optionals_are_handled() -> None:
    wire = _wire_schema(ANSWER_TOOL_CONFIG, "submit_report")
    view = wire["properties"]["views"]["items"]
    assert view["required"] == ["title", "sql", "reading"]
    assert view["properties"]["title"]["type"] == "string"
    chart = view["properties"]["chart"]
    assert chart["type"] == ["object", "null"]
    for name in ("x", "detail", "detail_sign", "y"):
        prop = chart["properties"][name]
        assert "null" in prop["type"], name
    # An enum gains null so a strict route can pick it.
    assert None in chart["properties"]["type"]["enum"]
    assert "table" in chart["properties"]["type"]["enum"]
    # anyOf gets a null branch; the null already inside `items` is left alone.
    compare = chart["properties"]["compare"]
    assert {"type": "null"} in compare["anyOf"]
    assert compare["anyOf"][1]["items"] == {"type": ["string", "null"]}


def test_already_nullable_properties_are_untouched() -> None:
    schema = {
        "type": "object",
        "properties": {
            "a": {"type": ["string", "null"]},
            "b": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "c": {"type": "string", "enum": ["x", None]},
            "d": {"type": "string"},
        },
        "required": [],
    }
    wire = _wire_schema(_tool_config(schema), "probe")
    assert wire["properties"]["a"] == {"type": ["string", "null"]}
    assert wire["properties"]["b"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert wire["properties"]["c"] == {"type": "string", "enum": ["x", None]}
    assert wire["properties"]["d"] == {"type": ["string", "null"]}


def test_ref_oneof_and_defs_are_widened() -> None:
    schema = {
        "type": "object",
        "properties": {
            "r": {"$ref": "#/$defs/Thing", "description": "r"},
            "o": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
            "need": {"type": "string"},
        },
        "required": ["need"],
        "$defs": {
            "Thing": {
                "type": "object",
                "properties": {"inner": {"type": "string"}},
                "required": [],
            }
        },
    }
    wire = _wire_schema(_tool_config(schema), "probe")
    assert wire["properties"]["r"] == {
        "description": "r",
        "anyOf": [{"$ref": "#/$defs/Thing"}, {"type": "null"}],
    }
    assert wire["properties"]["o"]["oneOf"][-1] == {"type": "null"}
    assert wire["properties"]["need"] == {"type": "string"}
    assert wire["$defs"]["Thing"]["properties"]["inner"]["type"] == ["string", "null"]


def test_the_adapter_does_not_mutate_the_declared_schemas() -> None:
    before = copy.deepcopy(ANSWER_TOOL_CONFIG)
    openai_tools_from_converse(ANSWER_TOOL_CONFIG)
    assert ANSWER_TOOL_CONFIG == before
    schema = _schema_of(ANSWER_TOOL_CONFIG, "submit_report")
    assert schema["properties"]["period"]["properties"]["preset"]["type"] == "string"
    adapted = strict_tool_schema(schema)
    assert adapted is not schema
    assert schema["properties"]["period"]["properties"]["preset"]["type"] == "string"


def _call(name: str, arguments: dict[str, Any]) -> CompatToolCall:
    return CompatToolCall(tool_use_id="c1", name=name, input=arguments)


def test_nulled_optional_period_field_reaches_the_handler_absent() -> None:
    call = _call(
        "submit_report",
        {
            "markdown": "m",
            "period": {
                "kind": "fixed",
                "start": "2026-08-01",
                "end": "2026-09-01",
                "preset": None,
            },
            "views": [],
            "title": None,
        },
    )
    (restored,) = restore_omitted_optionals([call], ANSWER_TOOL_CONFIG)
    assert restored.input == {
        "markdown": "m",
        "period": {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
        "views": [],
    }
    # The call that came in is not edited in place.
    assert call.input["period"]["preset"] is None


def test_nested_chart_nulls_are_stripped_and_real_values_kept() -> None:
    call = _call(
        "submit_report",
        {
            "markdown": "m",
            "period": {"kind": "preset", "preset": "last_month", "start": None},
            "views": [
                {
                    "title": "t",
                    "sql": "s",
                    "reading": "r",
                    "chart": {
                        "type": "number",
                        "y": ["cur"],
                        "compare": None,
                        "detail": None,
                        "detail_sign": None,
                        # null INSIDE a list that allows it is real data.
                        "labels": ["A", None],
                    },
                },
                {"title": "u", "sql": "s", "reading": "r", "chart": None},
            ],
        },
    )
    (restored,) = restore_omitted_optionals([call], ANSWER_TOOL_CONFIG)
    assert restored.input["period"] == {"kind": "preset", "preset": "last_month"}
    first, second = restored.input["views"]
    assert first["chart"] == {"type": "number", "y": ["cur"], "labels": ["A", None]}
    assert "chart" not in second


def test_a_null_on_a_required_field_is_not_stripped() -> None:
    call = _call(
        "submit_report",
        {"markdown": None, "period": {"kind": None}, "views": [{"title": None}]},
    )
    (restored,) = restore_omitted_optionals([call], ANSWER_TOOL_CONFIG)
    assert restored.input["markdown"] is None
    assert restored.input["period"] == {"kind": None}
    assert restored.input["views"] == [{"title": None}]


def test_originally_nullable_fields_keep_their_null() -> None:
    schema = {
        "type": "object",
        "properties": {
            "keep": {"type": ["string", "null"]},
            "keep_any": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "free": {"description": "anything"},
            "drop": {"type": "string"},
            "unknown": {"type": "string"},
        },
    }
    call = _call(
        "probe",
        {
            "keep": None,
            "keep_any": None,
            "free": None,
            "drop": None,
            "not_in_schema": None,
        },
    )
    (restored,) = restore_omitted_optionals([call], _tool_config(schema))
    assert restored.input == {
        "keep": None,
        "keep_any": None,
        "free": None,
        "not_in_schema": None,
    }


def test_calls_to_unknown_tools_or_without_config_pass_through() -> None:
    call = _call("mystery", {"a": None})
    assert restore_omitted_optionals([call], ANSWER_TOOL_CONFIG) == (call,)
    assert restore_omitted_optionals([call], None) == (call,)


def test_payload_completion_strips_adapter_nulls() -> None:
    completion = completion_from_openai_payload(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "function": {
                                    "name": "submit_report",
                                    "arguments": json.dumps(
                                        {
                                            "markdown": "m",
                                            "period": {"kind": "fixed", "preset": None},
                                            "views": [],
                                        }
                                    ),
                                },
                            }
                        ]
                    },
                }
            ]
        },
        ANSWER_TOOL_CONFIG,
    )
    assert completion.tool_calls[0].input["period"] == {"kind": "fixed"}
