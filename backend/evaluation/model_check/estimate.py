"""
The model check's estimate, before a run: its cost and how long it takes (MP-6a).

The token table is the mean per case of each arm over the two most recent full GPT-6.1
Sol (low) benchmark runs that ran both arms, three reps each, on 2026-10-12 and
2026-10-13. The run records are not published; the second run's checklist counts are
summarised in ``shared/model-evidence/gpt-6.1-sol-low-2026-10-13.json``.

Per case and arm: ``input`` is the uncached prompt tokens, ``cached`` the cache-read
tokens, ``output`` the completion tokens and ``seconds`` the mean latency. The table
describes Sol's profile, so the estimate uses it for every model. The estimate prices
input, cached input and output only; the telemetry does not carry cache-write tokens.
Against the recorded full-ladder cost of those runs it comes out about 9% low.

Cost comes from the config's admin prices when all three are set, else from the cost
tracker's price table for ``(model_id, pricing_version_for(config))``, else it is
unknown (``None``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import NamedTuple

from backend.agents.chat_clients import pricing_version_for
from backend.agents.model_config import ModelConfig
from backend.evaluation.model_check.scenarios import LADDER_CASES
from backend.observability.cost_tracker import PRICING_TABLE, PricingRates


class ArmProfile(NamedTuple):
    input: int
    cached: int
    output: int
    seconds: float


#: case -> (EtchBI arm, control arm), from the two runs above.
SOL_LOW_PROFILE: dict[str, tuple[ArmProfile, ArmProfile]] = {
    "s2d-by-squad-aug-overall": (
        ArmProfile(900, 28942, 800, 23.5),
        ArmProfile(887, 5286, 541, 17.4),
    ),
    "weekly-revenue-aug-total": (
        ArmProfile(2145, 42942, 1313, 47.9),
        ArmProfile(505, 5873, 466, 14.3),
    ),
    "top10-sites-aug-revenue": (
        ArmProfile(5518, 40798, 1488, 51.5),
        ArmProfile(1206, 4568, 458, 15.5),
    ),
    "c2d-by-region-ex-brazil": (
        ArmProfile(5471, 28345, 1002, 27.4),
        ArmProfile(1587, 4758, 546, 17.1),
    ),
    "squad-share-of-signups-aug": (
        ArmProfile(4530, 23955, 885, 25.4),
        ArmProfile(1324, 4702, 526, 15.8),
    ),
    "report-comparison-filtered-squads": (
        ArmProfile(2111, 40605, 2274, 56.6),
        ArmProfile(1000, 7110, 1203, 29.6),
    ),
    "report-edit-weekly-and-drop": (
        ArmProfile(15556, 50108, 2043, 61.6),
        ArmProfile(5547, 15634, 1740, 49.0),
    ),
    "add-to-report-then-july": (
        ArmProfile(22132, 61172, 2191, 62.1),
        ArmProfile(5142, 15365, 1366, 45.2),
    ),
}


def _rates(config: ModelConfig) -> tuple[float, float, float] | None:
    """(input, cached input, output) dollars per million tokens, or None when
    unknown."""
    if (
        config.price_input_per_mtok is not None
        and config.price_cached_input_per_mtok is not None
        and config.price_output_per_mtok is not None
    ):
        return (
            float(config.price_input_per_mtok),
            float(config.price_cached_input_per_mtok),
            float(config.price_output_per_mtok),
        )
    table: PricingRates | None = PRICING_TABLE.get(
        (config.model_id, pricing_version_for(config))
    )
    if table is None:
        return None
    return (
        float(table.input_per_million),
        float(table.cache_read_per_million),
        float(table.output_per_million),
    )


def estimate_model_check_cost(
    config: ModelConfig,
    *,
    cases: Sequence[str] = LADDER_CASES,
) -> tuple[float | None, int]:
    """
    ``(cost in USD or None when the price is unknown, minutes)`` for a full model check.

    The estimate assumes every listed case runs to the end of both arms. A run that
    stops
    early costs less and takes less time.
    """
    try:
        profiles = [SOL_LOW_PROFILE[case] for case in cases]
    except KeyError as exc:
        raise ValueError(f"No estimate for model-check case {exc.args[0]!r}") from None

    input_tokens = cached_tokens = output_tokens = 0
    seconds = 0.0
    for etchbi, control in profiles:
        for profile in (etchbi, control):
            input_tokens += profile.input
            cached_tokens += profile.cached
            output_tokens += profile.output
            seconds += profile.seconds
    minutes = math.ceil(seconds / 60) if profiles else 0

    rates = _rates(config)
    if rates is None:
        return None, minutes
    input_rate, cached_rate, output_rate = rates
    cost = (
        input_tokens * input_rate
        + cached_tokens * cached_rate
        + output_tokens * output_rate
    ) / 1_000_000
    return round(cost, 6), minutes
