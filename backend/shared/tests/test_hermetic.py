from __future__ import annotations

import socket
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from backend.shared.config import Settings, get_settings
from backend.shared.hermetic import (
    DEFAULT_TEST_DATABASE_URL,
    IGNORE_DOTENV_ENV,
    TEST_DATABASE_URL_ENV,
    HermeticNetworkError,
    configure_test_database,
    is_loopback_host,
    migrate_test_database,
)


def test_hermetic_database_does_not_inherit_development_target() -> None:
    env = {"DATABASE_URL": "postgresql+asyncpg://dev:secret@localhost:5432/etchbi"}
    assert configure_test_database(env) == DEFAULT_TEST_DATABASE_URL
    assert env["DATABASE_URL"] == DEFAULT_TEST_DATABASE_URL


def test_hermetic_database_preserves_explicit_test_connection() -> None:
    url = "postgresql+asyncpg://tester:secret@127.0.0.1:5544/etchbi_test_checkout"
    env = {TEST_DATABASE_URL_ENV: url, "DATABASE_URL": "development"}
    assert configure_test_database(env) == url
    assert env["DATABASE_URL"] == url


def test_hermetic_database_rejects_shared_target_before_changing_environment() -> None:
    env = {
        TEST_DATABASE_URL_ENV: "postgresql+asyncpg://dev:secret@localhost/etchbi",
        "DATABASE_URL": "development",
    }
    with pytest.raises(ValueError, match="Disposable test database") as error:
        configure_test_database(env)
    assert "secret" not in str(error.value)
    assert env["DATABASE_URL"] == "development"


def test_test_migrations_use_same_isolated_target_without_dotenv_or_provider_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "postgresql+asyncpg://tester:secret@localhost/etchbi_test_migrate"
    monkeypatch.setenv(TEST_DATABASE_URL_ENV, url)
    monkeypatch.setenv("DATABASE_URL", "development")
    monkeypatch.setenv("OPPER_API_KEY", "live-secret")
    with patch("backend.shared.hermetic.subprocess.run") as run:
        migrate_test_database()
    args, kwargs = run.call_args
    assert args[0][1:] == [
        "-m",
        "alembic",
        "-c",
        "backend/alembic.ini",
        "upgrade",
        "head",
    ]
    assert kwargs["env"]["DATABASE_URL"] == url
    assert kwargs["env"][IGNORE_DOTENV_ENV] == "1"
    assert "OPPER_API_KEY" not in kwargs["env"]
    assert kwargs["check"] is True


def test_test_migrations_refuse_shared_database_before_spawning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        TEST_DATABASE_URL_ENV, "postgresql+asyncpg://dev:secret@localhost/etchbi"
    )
    with patch("backend.shared.hermetic.subprocess.run") as run:
        with pytest.raises(ValueError, match="Disposable test database"):
            migrate_test_database()
    run.assert_not_called()


def test_hermetic_settings_ignore_a_planted_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planted = tmp_path / ".env"
    planted.write_text("OPPER_API_KEY=planted-live-key\n", encoding="utf-8")
    monkeypatch.setenv(IGNORE_DOTENV_ENV, "1")
    monkeypatch.delenv("OPPER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    settings = Settings()
    assert settings.opper_api_key is None


def test_explicit_env_file_still_loads_when_ignore_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planted = tmp_path / ".env"
    planted.write_text("OPPER_API_KEY=planted-live-key\n", encoding="utf-8")
    monkeypatch.delenv(IGNORE_DOTENV_ENV, raising=False)
    monkeypatch.delenv("OPPER_API_KEY", raising=False)
    get_settings.cache_clear()
    settings = Settings(_env_file=str(planted))
    assert settings.opper_api_key == "planted-live-key"
    get_settings.cache_clear()


def test_loopback_hosts_are_allowed() -> None:
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert is_loopback_host("::1")
    assert is_loopback_host("::ffff:127.0.0.1")
    assert not is_loopback_host("169.254.169.254")
    assert not is_loopback_host("api.opper.ai")
    assert not is_loopback_host("1.1.1.1")


def test_hermetic_network_guard_blocks_opper_before_a_socket_opens() -> None:
    with pytest.raises(HermeticNetworkError, match="api.opper.ai"):
        socket.create_connection(("api.opper.ai", 443), timeout=1)


def test_hermetic_network_guard_allows_local_postgres() -> None:
    database = urlsplit(configure_test_database())
    assert database.hostname and is_loopback_host(database.hostname)
    address = (database.hostname, database.port or 5432)
    socket.create_connection(address, timeout=2).close()
