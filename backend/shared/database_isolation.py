"""Validate explicit disposable metadata targets without exposing credentials."""

from __future__ import annotations

import ipaddress
from typing import Literal

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def validate_disposable_database_url(
    value: str, *, purpose: Literal["test", "acceptance"]
) -> None:
    """Refuse shared databases, remote hosts, and connection query overrides.

    A database name is a guardrail, not a claim that a database is empty. Setup
    must still create a dedicated database; this function never resets one.
    """
    prefix = f"etchbi_{purpose}"
    error = ValueError(
        f"Disposable {purpose} database must use postgresql+asyncpg on a "
        f"loopback host, a database named {prefix} or {prefix}_*, and no "
        "connection query parameters. The configured URL was not printed."
    )
    try:
        url = make_url(value)
        host = (url.host or "").lower()
        local = host == "localhost"
        if not local:
            address = ipaddress.ip_address(host)
            local = address.is_loopback
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                local = address.ipv4_mapped.is_loopback
        name = url.database or ""
        if (
            url.drivername != "postgresql+asyncpg"
            or not local
            or url.query
            or not (name == prefix or name.startswith(prefix + "_"))
            or not all(
                char.isascii() and (char.isalnum() or char == "_") for char in name
            )
        ):
            raise error
    except (ArgumentError, TypeError, ValueError):
        raise error from None
