"""Isolation helpers for the hermetic (non-live) test suite.

Live GLM/Opper runs must set ``ETCHBI_LIVE_SUITE=1`` via the live-gate runner.
They keep repository ``.env`` loading, real credentials, and network access.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import subprocess
import sys
from collections.abc import Iterable, MutableMapping
from pathlib import Path
from typing import Any

from backend.shared.database_isolation import validate_disposable_database_url

LIVE_SUITE_ENV = "ETCHBI_LIVE_SUITE"
IGNORE_DOTENV_ENV = "ETCHBI_IGNORE_DOTENV"
TEST_DATABASE_URL_ENV = "ETCHBI_TEST_DATABASE_URL"
DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://postgres:postgres@localhost:5432/etchbi_test"
)

PROVIDER_SECRET_ENV = (
    "OPPER_API_KEY",
    "CLOUDFLARE_API_TOKEN",
    "FIREWORKS_API_KEY",
    "BEDROCK_ACCESS_KEY_ID",
    "BEDROCK_SECRET_ACCESS_KEY",
    "BEDROCK_SESSION_TOKEN",
    "ETCHBI_QUALITY_HARNESS_TOKEN",
    "LIVE_CUSTOMER_DB_PASSWORD",
)

_TRUTHY = {"1", "true", "yes", "on"}

_original_connect = socket.socket.connect
_original_create_connection = socket.create_connection
_guard_installed = False


def env_flag(name: str, env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return (source.get(name) or "").strip().lower() in _TRUTHY


def is_live_suite(env: dict[str, str] | None = None) -> bool:
    return env_flag(LIVE_SUITE_ENV, env)


def strip_provider_secrets(names: Iterable[str] = PROVIDER_SECRET_ENV) -> None:
    for name in names:
        os.environ.pop(name, None)


def configure_test_database(env: MutableMapping[str, str] | None = None) -> str:
    """Select a disposable database, never inheriting development DATABASE_URL.

    This also supplies child CLI/migration processes with the same target.
    Provisioning and migrating it is an explicit setup step, not a test reset.
    """
    target = os.environ if env is None else env
    url = target.get(TEST_DATABASE_URL_ENV, DEFAULT_TEST_DATABASE_URL)
    validate_disposable_database_url(url, purpose="test")
    target["DATABASE_URL"] = url
    return url


def migrate_test_database() -> None:
    """Migrate an already provisioned disposable DB, without creating/resetting it."""
    env = dict(os.environ)
    configure_test_database(env)
    env[IGNORE_DOTENV_ENV] = "1"
    for name in PROVIDER_SECRET_ENV:
        env.pop(name, None)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "backend/alembic.ini",
            "upgrade",
            "head",
        ],
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        check=True,
    )


def install_hermetic_isolation() -> None:
    """Isolate metadata, ignore ``.env``, strip secrets, and guard sockets."""

    configure_test_database()
    os.environ[IGNORE_DOTENV_ENV] = "1"
    strip_provider_secrets()
    install_network_guard()


def _host_of(address: object) -> str | None:
    if isinstance(address, str):
        # Unix socket path.
        return None
    if isinstance(address, tuple) and address:
        host = address[0]
        if isinstance(host, (bytes, bytearray)):
            host = host.decode("ascii", "replace")
        return str(host)
    return None


def is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    if normalized in {"localhost", "127.0.0.1", "::1"}:
        return True
    if normalized.startswith("::ffff:"):
        normalized = normalized[7:]
    try:
        ip = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return ip.is_loopback


class HermeticNetworkError(RuntimeError):
    """Raised when a hermetic test tries to reach a non-loopback host."""


def _reject_non_loopback(address: object) -> None:
    host = _host_of(address)
    if host is None:
        return
    if is_loopback_host(host):
        return
    raise HermeticNetworkError(
        f"hermetic tests cannot open a network connection to {host!r}"
    )


def _guarded_connect(
    self: socket.socket,
    address: Any,
    *args: Any,
    **kwargs: Any,
) -> Any:
    _reject_non_loopback(address)
    return _original_connect(self, address, *args, **kwargs)


def _guarded_create_connection(
    address: Any,
    *args: Any,
    **kwargs: Any,
) -> socket.socket:
    _reject_non_loopback(address)
    return _original_create_connection(address, *args, **kwargs)


def install_network_guard() -> None:
    global _guard_installed
    if _guard_installed:
        return
    socket.socket.connect = _guarded_connect  # type: ignore[method-assign,assignment]
    socket.create_connection = _guarded_create_connection  # type: ignore[assignment]
    _guard_installed = True


def uninstall_network_guard() -> None:
    global _guard_installed
    if not _guard_installed:
        return
    socket.socket.connect = _original_connect  # type: ignore[method-assign]
    socket.create_connection = _original_create_connection
    _guard_installed = False


if __name__ == "__main__":
    migrate_test_database()
