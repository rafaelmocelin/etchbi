"""Pre-written semantic layer for the sample e-commerce Dataset (PRD story 22).

The sample Dataset skips the Configurator entirely: an evaluating admin gets a
ready-to-chat Dataset against the hosted sample Postgres without connecting
their own database. The semantic layer below mirrors infra/sample-db/init.sql.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.semantic.schema import normalize_semantic_layer


@dataclass(frozen=True, slots=True)
class SampleDatasetFixture:
    schema_name: str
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


SAMPLE_ORDERS_FIXTURE = SampleDatasetFixture(
    schema_name="public",
    table_name="orders",
    semantic_layer=normalize_semantic_layer(
        {
            "version": 1,
            "table": {
                "name": "public.orders",
                "purpose": (
                    "Customer orders for a small e-commerce store, including "
                    "order status, value, and sales region."
                ),
                "grain": "One row per customer order.",
                "business_context": (
                    "This is EtchBI's hosted sample Dataset for product "
                    "evaluation. Revenue questions should usually exclude "
                    "cancelled and refunded orders unless asked otherwise."
                ),
                "canonical_timestamp": "ordered_at",
                "timezone": "UTC",
                "reporting_calendar_notes": "Calendar days in UTC.",
                "default_filters": [
                    {
                        "sql": "status NOT IN ('cancelled', 'refunded')",
                        "rationale": (
                            "Revenue and active-order questions exclude cancelled "
                            "and refunded orders unless the user asks otherwise."
                        ),
                    }
                ],
                "population_notes": (
                    "Default business population is pending and shipped orders."
                ),
                "metadata": {
                    "confidence": "high",
                    "freshness": "current",
                    "approved": True,
                    "provenance": [
                        {
                            "source": "validated_derivation",
                            "source_id": "sample-commerce-v1",
                            "evidence_summary": (
                                "Checked against the hosted sample schema and "
                                "deterministic fixture rows."
                            ),
                        }
                    ],
                },
            },
            "columns": [
                _column("id", "uuid", "Unique identifier for the order."),
                _column(
                    "customer_id",
                    "uuid",
                    "Identifier of the customer who placed the order.",
                ),
                _column(
                    "ordered_at",
                    "timestamptz",
                    "When the order was placed. Canonical timestamp for "
                    "time-based analysis.",
                ),
                _column(
                    "status",
                    "text",
                    "Order lifecycle status. One of: pending (placed, not yet "
                    "shipped), shipped (fulfilled), cancelled (stopped before "
                    "fulfillment), refunded (fulfilled then money returned).",
                ),
                _column(
                    "total_usd",
                    "numeric",
                    "Total order value in US dollars.",
                    unit="USD",
                ),
                _column(
                    "region",
                    "text",
                    "Sales region. One of: north-america, europe, latam, apac.",
                ),
            ],
            "glossary": {
                "revenue": (
                    "Sum of total_usd for orders that are not cancelled or "
                    "refunded."
                ),
                "active order": "An order with status pending or shipped.",
            },
        }
    ),
    starter_questions=[
        "What does total revenue look like by region?",
        "How many orders are in each status?",
        "What is the average order value?",
        "How has order volume trended over time?",
        "Which region has the highest-value orders?",
        "How much revenue have we lost to refunds and cancellations?",
    ],
    quality_score=8,
)
