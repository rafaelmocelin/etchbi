"""All PostgreSQL connections must honor the same tested TLS setting."""

from __future__ import annotations

import ssl
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from backend.query.adapters import postgresql_connection as pg
from backend.query.adapters.postgresql_pool import open_pool
from backend.query.adapters.reader import CustomerConnectionConfig
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    ValidationStatus,
)
from backend.shared.errors import ConnectionRefused, CustomerDBQueryError


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        "db.example.test", 5432, "sales", "reader", "fixture", tls=True
    )


def _saved(target: ConnectionTarget) -> CustomerConnectionConfig:
    return CustomerConnectionConfig(
        uuid.uuid4(),
        uuid.uuid4(),
        target.host,
        target.port,
        target.database_name,
        target.username,
        target.password,
        tls=target.tls,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("tls", [True, False])
async def test_probes_discovery_and_pool_share_the_tls_policy(tls: bool) -> None:
    target = replace(_target(), tls=tls)
    session = AsyncMock()
    session.fetchrow.side_effect = [
        {"is_superuser": False, "can_write": False, "has_select_privilege": True},
        {"server_version": "16"},
        {"table_count": 1, "schema_names": ["gold"]},
    ]
    session.fetch.return_value = []
    connect = AsyncMock(return_value=session)
    verdict = await pg.probe(target, ConnectionValidator(connector=connect), connect)
    assert verdict.ok
    await pg.list_relations(target, connect)
    await pg.list_columns(target, "gold", "orders", connect)
    factory = AsyncMock()
    await open_pool(_saved(target), factory=factory, min_size=1, max_size=2)
    assert connect.await_count == 4
    assert factory.await_count == 1
    for call in [*connect.await_args_list, *factory.await_args_list]:
        assert call.kwargs["host"] == target.host
        # True selects asyncpg's verified context. None keeps the existing
        # driver policy for a saved connection without the requirement.
        assert call.kwargs.get("ssl") is (True if tls else None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cause",
    [
        ssl.SSLCertVerificationError("operator-only"),
        ConnectionError("rejected SSL upgrade"),
    ],
)
async def test_failed_handshake_has_actionable_detail_without_retry(
    cause: OSError,
) -> None:
    connect = AsyncMock(side_effect=cause)
    result = await ConnectionValidator(connector=connect).validate(_target())
    assert result.status == ValidationStatus.NETWORK_ERROR
    assert result.error_detail and "TLS" in result.error_detail
    assert "operator-only" not in result.error_detail
    assert connect.await_count == 1
    assert connect.await_args is not None
    assert connect.await_args.kwargs["ssl"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["", "/var/run/postgresql"])
async def test_verified_tls_requires_a_network_host(host: str) -> None:
    # asyncpg can use a local socket for these inputs, skipping TLS.
    target = replace(_target(), host=host)
    connect = AsyncMock()
    result = await ConnectionValidator(connector=connect).validate(target)
    assert result.status == ValidationStatus.NETWORK_ERROR
    with pytest.raises(CustomerDBQueryError):
        await pg.list_relations(target, connect)
    with pytest.raises(ConnectionRefused):
        await open_pool(_saved(target), factory=connect, min_size=1, max_size=1)
    connect.assert_not_called()
