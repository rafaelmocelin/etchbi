"""Shared result types for native Dataset profiling."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

type ReadRows = Callable[[str], Awaitable[list[dict[str, object]]]]

SAMPLE_LIMIT = 10


@dataclass(frozen=True, slots=True)
class ColumnProfile:
    name: str
    data_type: str
    nullable_fraction: float
    n_distinct: float
    top_values: list[str]
    min_value: str | None
    max_value: str | None


@dataclass(frozen=True, slots=True)
class ProfilingResult:
    row_count: int
    column_count: int
    columns: list[ColumnProfile]
    sample_rows: list[dict[str, object]]
    profiled_at: str  # ISO 8601
