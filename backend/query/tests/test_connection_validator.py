from __future__ import annotations

from unittest.mock import AsyncMock

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy.engine import make_url

from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    ValidationStatus,
)
from backend.query.postgres_catalog import PRIVILEGE_SNAPSHOT_SQL
from backend.shared.config import get_settings


@pytest.mark.asyncio
async def test_validate_returns_ok_for_read_only_role_with_select_access() -> None:
    connection = AsyncMock()
    connection.fetchrow.return_value = {
        "is_superuser": False,
        "can_write": False,
        "has_select_privilege": True,
    }
    connector = AsyncMock(return_value=connection)
    validator = ConnectionValidator(connector=connector)

    result = await validator.validate(
        ConnectionTarget(
            host="warehouse.internal",
            port=5432,
            database_name="analytics",
            username="readonly",
            password="super-secret",
        )
    )

    assert result.status is ValidationStatus.OK


@pytest.mark.asyncio
async def test_validate_rejects_read_write_role() -> None:
    connection = AsyncMock()
    connection.fetchrow.return_value = {
        "is_superuser": False,
        "can_write": True,
        "has_select_privilege": True,
    }
    validator = ConnectionValidator(connector=AsyncMock(return_value=connection))

    result = await validator.validate(
        ConnectionTarget(
            host="warehouse.internal",
            port=5432,
            database_name="analytics",
            username="writer",
            password="super-secret",
        )
    )

    assert result.status is ValidationStatus.READ_WRITE_ROLE


@pytest.mark.asyncio
async def test_validate_rejects_role_without_select_access() -> None:
    connection = AsyncMock()
    connection.fetchrow.return_value = {
        "is_superuser": False,
        "can_write": False,
        "has_select_privilege": False,
    }
    validator = ConnectionValidator(connector=AsyncMock(return_value=connection))

    result = await validator.validate(
        ConnectionTarget(
            host="warehouse.internal",
            port=5432,
            database_name="analytics",
            username="readonly",
            password="super-secret",
        )
    )

    assert result.status is ValidationStatus.MISSING_SELECT_PRIVILEGE


@pytest.mark.asyncio
async def test_validate_classifies_invalid_password_as_auth_failed() -> None:
    validator = ConnectionValidator(
        connector=AsyncMock(side_effect=asyncpg.InvalidPasswordError())
    )

    result = await validator.validate(
        ConnectionTarget(
            host="warehouse.internal",
            port=5432,
            database_name="analytics",
            username="readonly",
            password="bad-password",
        )
    )

    assert result.status is ValidationStatus.AUTH_FAILED


@pytest.mark.asyncio
async def test_validate_classifies_network_errors() -> None:
    validator = ConnectionValidator(
        connector=AsyncMock(side_effect=OSError("connection refused"))
    )

    result = await validator.validate(
        ConnectionTarget(
            host="warehouse.internal",
            port=5432,
            database_name="analytics",
            username="readonly",
            password="super-secret",
        )
    )

    assert result.status is ValidationStatus.NETWORK_ERROR


@pytest.mark.asyncio
async def test_validate_returns_ok_for_ops_reader_role() -> None:
    settings = get_settings()
    database_url = make_url(settings.database_url)

    result = await ConnectionValidator().validate(
        ConnectionTarget(
            host=database_url.host or "localhost",
            port=database_url.port or 5432,
            database_name=database_url.database or "etchbi",
            username="etchbi_ops_reader",
            password=settings.etchbi_ops_reader_password,
        )
    )

    assert result.status is ValidationStatus.OK


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grant",
    [
        "INSERT (amount)",
        "UPDATE (amount)",
        "REFERENCES (amount)",
        "INSERT",
        "UPDATE",
        "REFERENCES",
        "DELETE",
        "TRUNCATE",
        "TRIGGER",
    ],
)
async def test_postgresql_rejects_column_and_table_write_grants(grant: str) -> None:
    import uuid

    from backend.shared.db import get_engine

    # PostgreSQL rolls back this entire role, schema and grant set on exit.
    role = "column_grant_" + uuid.uuid4().hex
    async with get_engine().connect() as db:
        execute = db.exec_driver_sql
        await execute(f"CREATE ROLE {role} NOLOGIN")
        await execute(f"CREATE SCHEMA {role}")
        await execute(f"CREATE TABLE {role}.sales (id int, amount int)")
        await execute(f"GRANT USAGE ON SCHEMA {role} TO {role}")
        await execute(f"GRANT SELECT, {grant} ON {role}.sales TO {role}")
        await execute(f"SET LOCAL ROLE {role}")
        row = (await execute(PRIVILEGE_SNAPSHOT_SQL)).mappings().one()
        assert row["has_select_privilege"] and row["can_write"]


@pytest.mark.asyncio
async def test_postgresql_discovery_and_health_agree_on_usable_relations() -> None:
    import uuid

    from backend.query.postgres_catalog import (
        LIST_COLUMNS_SQL,
        RELATIONS_SQL,
        TABLE_COUNT_SQL,
    )
    from backend.query.relation_preview import catalog_sql, columns_sql
    from backend.shared.db import get_engine

    role = "access_" + uuid.uuid4().hex
    async with get_engine().connect() as db:
        execute = db.exec_driver_sql
        await execute(f"CREATE ROLE {role} NOLOGIN")
        await execute(f"CREATE SCHEMA {role}")
        await execute(f"CREATE TABLE {role}.sales (id int)")
        await execute(f"CREATE VIEW {role}.summary AS SELECT 1 AS id")
        await execute(f"CREATE MATERIALIZED VIEW {role}.cached AS SELECT 1 AS id")
        await execute(f"CREATE TABLE {role}.parts (id int) PARTITION BY RANGE (id)")
        await execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA {role} TO {role}")
        for visible in (False, True):
            if visible:
                await execute("RESET ROLE")
                await execute(f"GRANT USAGE ON SCHEMA {role} TO {role}")
            await execute(f"SET LOCAL ROLE {role}")
            snapshot = (await execute(PRIVILEGE_SNAPSHOT_SQL)).mappings().one()
            assert not snapshot["can_write"]
            assert snapshot["has_select_privilege"] is visible
            counts = (await execute(TABLE_COUNT_SQL)).mappings().one()
            assert counts["table_count"] == (4 if visible else 0)
            picked = (await execute(RELATIONS_SQL)).mappings().all()
            expected = {
                "sales": "table",
                "summary": "view",
                "cached": "view",
                "parts": "table",
            }
            assert {r["table_name"]: r["kind"] for r in picked} == (
                expected if visible else {}
            )
            for name in expected:
                assert bool((await execute(catalog_sql(role, name))).all()) is visible
                assert bool((await execute(columns_sql(role, name))).all()) is visible
                browser = await execute(LIST_COLUMNS_SQL, (role, name))
                assert bool(browser.all()) is visible
