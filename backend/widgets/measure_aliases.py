"""One way to tell that two names are the same measure.

The plan says ``c2d``. The SQL aliases ``c2d_rate``. The widget binds
``total_clicks``. Three spellings, two referents, and until this module they
were compared with suffix-only equality — so ``c2d`` did not cover
``c2d_rate``, conversion vanished from the ranking, and a click-valued bar
chart passed review.

This is the matcher every later seam uses: the plan compiler, rank rebinding,
omitted-measure detection, and dashboard review's realized widget bindings.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

MeasureFormat = Literal["integer", "number", "percent", "currency", "duration"]

_PREFIXES = ("total_", "sum_", "avg_", "daily_", "n_")
_SUFFIXES = ("_rate", "_pct", "_percent", "_ratio", "_fmt")

_RATE_TOKENS = (
    "rate",
    "pct",
    "percent",
    "percentage",
    "c2d",
    "s2d",
    "conversion",
    "cvr",
    "ctr",
    "ratio",
)

_KNOWN_TITLES: dict[str, str] = {
    "ftds": "FTDs",
    "c2d": "Conversion rate",
    "clicks": "Clicks",
    "signups": "Signups",
    "impressions": "Impressions",
    "conversion": "Conversion rate",
}


_EQUIVALENT_STEMS: dict[str, str] = {
    "ftd": "ftds",
    "sign_ups": "signups",
    "sign_up": "signups",
}


def measure_stem(name: str) -> str:
    """Strip the prefixes and suffixes that SQL aliases grow around a measure."""

    folded = name.casefold().strip().replace("-", "_").replace(" ", "_")
    for prefix in _PREFIXES:
        if folded.startswith(prefix) and len(folded) > len(prefix):
            folded = folded[len(prefix) :]
            break
    for suffix in _SUFFIXES:
        if folded.endswith(suffix) and len(folded) > len(suffix):
            folded = folded[: -len(suffix)]
            break
    return _EQUIVALENT_STEMS.get(folded, folded)


def names_refer_to_same_measure(left: str, right: str) -> bool:
    """Whether two spellings name the same measure, alias-aware."""

    a = left.casefold().strip()
    b = right.casefold().strip()
    if not a or not b:
        return False
    if a == b:
        return True
    stem_a = measure_stem(a)
    stem_b = measure_stem(b)
    return bool(stem_a) and stem_a == stem_b


def aliases_for(
    measure: str,
    identifiers: Mapping[str, Sequence[str]] | None = None,
) -> tuple[str, ...]:
    extra = identifiers.get(measure, ()) if identifiers else ()
    seen: set[str] = set()
    names: list[str] = []
    for alias in (measure, *extra):
        if not alias or not alias.strip():
            continue
        folded = alias.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        names.append(alias)
    return tuple(names)


def resolve_result_column(
    measure: str,
    columns: Sequence[str],
    identifiers: Mapping[str, Sequence[str]] | None = None,
) -> str | None:
    """The result column that holds ``measure``, or ``None`` if none does."""

    aliases = aliases_for(measure, identifiers)
    if not aliases:
        return None
    matches = [
        column
        for column in columns
        if column
        and any(names_refer_to_same_measure(column, alias) for alias in aliases)
    ]
    if not matches:
        return None
    alias_folded = {alias.casefold() for alias in aliases}

    def score(column: str) -> tuple[int, int]:
        return (0 if column.casefold() in alias_folded else 1, len(column))

    matches.sort(key=score)
    return matches[0]


def is_rate_like(name: str) -> bool:
    """A proportion or conversion, not a count that happens to sit beside one."""

    folded = name.casefold().replace("-", "_")
    return any(token in folded for token in _RATE_TOKENS)


def measure_title(name: str) -> str:
    """A scorecard / ranking headline derived from a measure name."""

    stem = measure_stem(name)
    if stem in _KNOWN_TITLES:
        return _KNOWN_TITLES[stem]
    pretty = (stem or name).replace("_", " ").strip()
    return pretty.title() if pretty else name


def format_hint_for_measure(measure: str) -> MeasureFormat:
    """The presentation the brief would declare for this measure name."""

    normalized = measure.casefold().replace("-", "_").replace(" ", "_")
    if any(
        token in normalized
        for token in (
            "percent",
            "percentage",
            "rate",
            "ratio",
            "conversion",
            "c2d",
            "s2d",
        )
    ):
        return "percent"
    if any(
        token in normalized
        for token in ("revenue", "sales", "cost", "spend", "amount", "price", "usd")
    ):
        return "currency"
    if any(
        token in normalized
        for token in ("duration", "latency", "elapsed", "time_to", "seconds", "minutes")
    ):
        return "duration"
    if any(token in normalized for token in ("count", "orders", "users", "customers")):
        return "integer"
    return "number"
