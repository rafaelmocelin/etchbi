"""What native readers and SQL tools use from a database adapter."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from backend.query.adapters.postgresql_pool import SupportsPoolFactory
    from backend.query.adapters.profile import ProfilingResult, ReadRows
    from backend.query.adapters.reader import CustomerConnectionConfig, NativeReader
    from backend.query.connection_health import HealthVerdict
    from backend.query.connection_validator import (
        ConnectionTarget,
        ConnectionValidator,
        SupportsConnector,
        ValidationResult,
    )
    from backend.query.predicate_injector import InjectionResult, Predicate
    from backend.query.schema_browser import Column, Relation


@runtime_checkable
class SQLInstructions(Protocol):
    CONTROL_LANGUAGE: str

    def instruction_version(self, base: str) -> str: ...
    def answer_instructions(self, body: str) -> str: ...
    def configurator_instructions(self, body: str) -> str: ...
    def describe_tools(self, answer_tools: list[dict[str, Any]]) -> None: ...
    def rejected_query(self, suffix: str) -> str: ...


@runtime_checkable
class DatabaseAdapter(Protocol):
    """A package exports ADAPTER with these operations, bound and ready to call."""

    @property
    def instructions(self) -> SQLInstructions: ...

    numeric_cast: str
    count_cast: str
    null_order: str
    relations_sql: str

    async def open_pool(
        self,
        config: CustomerConnectionConfig,
        *,
        factory: SupportsPoolFactory | None,
        min_size: int,
        max_size: int,
    ) -> NativeReader: ...
    async def validate(
        self, target: ConnectionTarget, connector: SupportsConnector | None
    ) -> ValidationResult: ...
    async def probe(
        self,
        target: ConnectionTarget,
        validator: ConnectionValidator,
        connector: SupportsConnector | None,
    ) -> HealthVerdict: ...
    async def list_relations(
        self, target: ConnectionTarget, connector: SupportsConnector | None
    ) -> list[Relation]: ...
    async def list_columns(
        self,
        target: ConnectionTarget,
        schema_name: str,
        table_name: str,
        connector: SupportsConnector | None,
    ) -> list[Column]: ...
    def privilege_snippet(
        self, database_name: str, role_name: str, *, existing_reader: bool
    ) -> str: ...
    async def profile(
        self, schema: str, table: str, read: ReadRows
    ) -> ProfilingResult: ...
    def catalog_sql(self, schema: str, table: str, /) -> str: ...
    def columns_sql(self, schema: str, table: str, /) -> str: ...
    def identifier(self, name: str, /) -> str: ...
    def prepare(self, sql: str, /) -> str: ...
    def inspection_sql(self, sql: str) -> str: ...
    def check(self, sql: str, /) -> object: ...
    def check_scalar(self, expression: str, /) -> None: ...
    def reads_relation(
        self, sql: str, *, schema_name: str | None, table_name: str
    ) -> bool: ...
    def comparison_key(self, sql: str) -> object: ...
    def mixed_filters(self, sql: str) -> tuple[str | None, str | None]: ...
    def string_constants(self, sql: str) -> Iterable[str]: ...
    def references_wall_clock(self, sql: str) -> bool: ...
    def anchor(self, sql: str, anchor_date: date) -> str | None: ...
    def inject_predicates(
        self,
        sql: str,
        predicates: Sequence[Predicate],
        /,
        *,
        table_name: str,
        schema_name: str | None,
    ) -> InjectionResult: ...
    def restrict_reads(
        self,
        sql: str,
        predicates: Sequence[Predicate],
        /,
        *,
        table_name: str,
        schema_name: str,
    ) -> tuple[str, int]: ...
    def constrained_columns(
        self, sql: str, wanted: set[str], *, table_name: str, schema_name: str | None
    ) -> frozenset[str]: ...
