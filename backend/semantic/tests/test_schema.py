from __future__ import annotations

from typing import Any, cast


def test_normalize_semantic_layer_preserves_explicit_null_fields() -> None:
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "table": {"purpose": "Sales orders"},
            "columns": [
                {
                    "name": "status",
                    "description": "Order lifecycle state.",
                    "nullable_meaning": None,
                }
            ],
            "glossary": {},
        }
    )

    assert normalized["columns"] == [
        {
            "name": "status",
            "description": "Order lifecycle state.",
            "nullable_meaning": None,
        }
    ]


def test_normalize_semantic_layer_accepts_valid_named_metric() -> None:
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "table": {"purpose": "Daily acquisition report"},
            "columns": [
                {"name": "clicks"},
                {"name": "ftds"},
            ],
            "metrics": [
                {
                    "name": "C2D",
                    "expression_sql": "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)",
                    "format": "ratio",
                }
            ],
            "glossary": {},
        }
    )

    assert normalized["metrics"] == [
        {
            "name": "C2D",
            "expression_sql": "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)",
            "format": "ratio",
        }
    ]


def test_normalize_semantic_layer_rejects_unsafe_metric_expression() -> None:
    import pytest
    from pydantic import ValidationError

    from backend.semantic.schema import normalize_semantic_layer

    with pytest.raises(ValidationError):
        normalize_semantic_layer(
            {
                "version": 1,
                "columns": [{"name": "clicks"}],
                "metrics": [
                    {
                        "name": "Bad metric",
                        "expression_sql": "(SELECT COUNT(*) FROM other_table)",
                        "format": "integer",
                    }
                ],
                "glossary": {},
            }
        )


def test_normalize_semantic_layer_rejects_duplicate_metric_names() -> None:
    import pytest
    from pydantic import ValidationError

    from backend.semantic.schema import normalize_semantic_layer

    with pytest.raises(ValidationError):
        normalize_semantic_layer(
            {
                "version": 1,
                "columns": [{"name": "clicks"}],
                "metrics": [
                    {
                        "name": "C2D",
                        "expression_sql": "SUM(clicks)",
                        "format": "integer",
                    },
                    {
                        "name": "c2d",
                        "expression_sql": "COUNT(*)",
                        "format": "integer",
                    },
                ],
                "glossary": {},
            }
        )


def test_normalize_semantic_layer_preserves_time_population_and_provenance() -> None:
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "table": {
                "grain": "One row per order",
                "canonical_timestamp": "ordered_at",
                "timezone": "America/New_York",
                "reporting_calendar_notes": "Business day closes at 05:00 UTC.",
                "default_filters": [
                    {
                        "sql": "status <> 'test'",
                        "rationale": "Exclude test orders from business reporting.",
                    }
                ],
                "population_notes": "Active customer orders only.",
                "metadata": {
                    "confidence": "high",
                    "freshness": "current",
                    "provenance": [
                        {
                            "source": "administrator",
                            "source_id": "clarification-7",
                        }
                    ],
                },
                "unresolved_uncertainties": [
                    {
                        "question": "Do chargebacks count as refunds?",
                        "status": "unresolved",
                        "blocks_readiness": False,
                    }
                ],
            },
            "columns": [],
            "glossary": {},
        }
    )

    table = normalized["table"]
    assert isinstance(table, dict)
    assert table["timezone"] == "America/New_York"
    assert table["default_filters"] == [
        {
            "sql": "status <> 'test'",
            "rationale": "Exclude test orders from business reporting.",
        }
    ]
    assert table["metadata"]["provenance"][0]["source"] == "administrator"
    assert table["unresolved_uncertainties"][0]["status"] == "unresolved"


def test_normalize_semantic_layer_accepts_plain_string_uncertainties() -> None:
    """A free-text uncertainty is the natural way to write one.

    Rejecting `["Status ordering unconfirmed."]` raised an unhandled
    ValidationError out of the Configurator's finalize, discarding the whole
    profile and clarification conversation and stranding the Dataset with no
    semantic layer at all.
    """
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "table": {
                "name": "order_refunds",
                "metadata": {
                    "uncertainties": ["Status lifecycle ordering unconfirmed."]
                },
            },
            "columns": [
                {
                    "name": "status",
                    "type": "varchar",
                    "uncertainties": ["Whether approved and paid are distinct."],
                }
            ],
            "glossary": {},
        }
    )

    table = cast(dict[str, Any], normalized["table"])
    columns = cast(list[dict[str, Any]], normalized["columns"])
    assert table["metadata"]["uncertainties"] == [
        {"question": "Status lifecycle ordering unconfirmed."}
    ]
    assert columns[0]["uncertainties"] == [
        {"question": "Whether approved and paid are distinct."}
    ]


def test_normalize_semantic_layer_accepts_enum_values_as_a_list() -> None:
    """Observed values as a list are the natural way to write a low-cardinality column.

    Rejecting ``["Nordics", "DACH"]`` as ``dict_type`` aborted Configurator
    finalize after the admin asked to finish, and the agent spent another
    model turn rewriting the same layer.
    """
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "table": {"purpose": "Daily affiliate KPIs"},
            "columns": [
                {
                    "name": "region_main",
                    "type": "text",
                    "enum_values": ["Nordics", "DACH", "UKI"],
                }
            ],
            "glossary": {},
        }
    )

    columns = cast(list[dict[str, Any]], normalized["columns"])
    assert columns[0]["enum_values"] == {
        "Nordics": "Nordics",
        "DACH": "DACH",
        "UKI": "UKI",
    }


def test_normalize_semantic_layer_accepts_structured_total_over_total_metric() -> None:
    from backend.semantic.schema import normalize_semantic_layer

    normalized = normalize_semantic_layer(
        {
            "version": 1,
            "columns": [{"name": "ftds"}, {"name": "clicks"}],
            "metrics": [
                {
                    "name": "c2d",
                    "expression_sql": ("SUM(ftds)::numeric / NULLIF(SUM(clicks), 0)"),
                    "format": "percent",
                    "aggregation_behavior": "ratio",
                    "numerator": {
                        "expression_sql": "ftds",
                        "aggregation": "sum",
                    },
                    "denominator": {
                        "expression_sql": "clicks",
                        "aggregation": "sum",
                    },
                    "confidence": "high",
                    "provenance": [
                        {
                            "source": "validated_derivation",
                            "source_id": "metric-check-1",
                        }
                    ],
                }
            ],
        }
    )

    metric = cast(list[dict[str, object]], normalized["metrics"])[0]
    assert metric["aggregation_behavior"] == "ratio"
    assert metric["numerator"] == {
        "expression_sql": "ftds",
        "aggregation": "sum",
    }
    assert metric["denominator"] == {
        "expression_sql": "clicks",
        "aggregation": "sum",
    }


def test_normalize_semantic_layer_rejects_incomplete_ratio_contract() -> None:
    import pytest
    from pydantic import ValidationError

    from backend.semantic.schema import normalize_semantic_layer

    with pytest.raises(ValidationError, match="both numerator and denominator"):
        normalize_semantic_layer(
            {
                "version": 1,
                "metrics": [
                    {
                        "name": "broken_ratio",
                        "expression_sql": "SUM(ftds)",
                        "format": "percent",
                        "aggregation_behavior": "ratio",
                        "numerator": {
                            "expression_sql": "ftds",
                            "aggregation": "sum",
                        },
                    }
                ],
            }
        )


# --- summarize_semantic_layer(): pure, defensive, for connection detail -----


def test_summarize_semantic_layer_empty_dict_has_no_layer() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer({})

    assert summary.has_semantic_layer is False
    assert summary.described_column_count == 0


def test_summarize_semantic_layer_none_has_no_layer() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer(None)

    assert summary.has_semantic_layer is False
    assert summary.described_column_count == 0


def test_summarize_semantic_layer_counts_only_described_columns() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer(
        {
            "version": 1,
            "columns": [
                {"name": "status", "description": "Order lifecycle state."},
                {"name": "id", "description": ""},
                {"name": "created_at"},
                {"name": "total_usd", "description": "  "},
            ],
        }
    )

    assert summary.has_semantic_layer is True
    assert summary.described_column_count == 1


def test_summarize_semantic_layer_true_from_table_purpose_alone() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer(
        {"version": 1, "table": {"purpose": "Sales orders"}, "columns": []}
    )

    assert summary.has_semantic_layer is True
    assert summary.described_column_count == 0


def test_summarize_semantic_layer_true_from_table_business_context() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer(
        {
            "version": 1,
            "table": {"business_context": "Feeds the finance close."},
            "columns": [],
        }
    )

    assert summary.has_semantic_layer is True


def test_summarize_semantic_layer_blank_table_fields_do_not_count() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    summary = summarize_semantic_layer(
        {
            "version": 1,
            "table": {"purpose": "  ", "business_context": None},
            "columns": [],
        }
    )

    assert summary.has_semantic_layer is False


def test_summarize_semantic_layer_never_raises_on_malformed_shape() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    # Not a dataset's real semantic_layer shape at all — a bare list, a
    # numerator/denominator gone wrong, whatever. The connection detail page
    # has to keep rendering, so this must degrade to "no layer", not throw.
    assert (
        summarize_semantic_layer({"columns": "not-a-list"}).has_semantic_layer is False
    )
    assert summarize_semantic_layer({"columns": [1, 2, 3]}).described_column_count == 0
    assert summarize_semantic_layer({"table": "not-a-dict"}).has_semantic_layer is False


def test_summarize_semantic_layer_legacy_v0_shape() -> None:
    from backend.semantic.schema import summarize_semantic_layer

    # Legacy (pre-migration) shape — table_purpose at the top level rather
    # than nested under "table". summarize_semantic_layer works on the raw
    # dict, not the migrated one, so this legitimately reads as "no layer"
    # until something normalizes it — documenting that, not asserting it's
    # ideal.
    summary = summarize_semantic_layer({"table_purpose": "Sales orders"})

    assert summary.has_semantic_layer is False


def test_native_metric_parser_uses_only_the_authorized_dialect() -> None:
    import pytest
    from pydantic import ValidationError

    from backend.query.dialect import Dialect
    from backend.semantic.schema import normalize_semantic_layer

    metric = {
        "name": "sales",
        "expression_sql": "SUM(`Order Value`)",
        "format": "integer",
    }
    payload: dict[str, object] = {"engine": "starrocks", "metrics": [metric]}
    with pytest.raises(ValidationError):
        normalize_semantic_layer(payload)
    native = normalize_semantic_layer(payload, dialect=Dialect.STARROCKS)
    assert native["metrics"] == [metric]
    for expression in (
        "1, 2",
        "SUM(v) FROM t",
        "SUM(v) /* trailing */",
        "SUM(v); SELECT 1",
        "(SELECT MAX(v) FROM t)",
        "SUM(v) WHERE v > 0",
        "1 UNION ALL SELECT 2",
        "SLEEP(1)",
        "COUNT(*) AS other",
        "",
    ):
        metric["expression_sql"] = expression
        with pytest.raises(ValidationError):
            normalize_semantic_layer(payload, dialect=Dialect.STARROCKS)
