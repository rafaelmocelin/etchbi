from __future__ import annotations

import pytest

from backend.shared.database_isolation import validate_disposable_database_url


@pytest.mark.parametrize(
    "host", ["localhost", "127.0.0.1", "[::1]", "[::ffff:127.0.0.1]"]
)
@pytest.mark.parametrize("name", ["etchbi_test", "etchbi_test_checkout_1"])
def test_accepts_local_disposable_test_database(host: str, name: str) -> None:
    validate_disposable_database_url(
        f"postgresql+asyncpg://tester:secret@{host}:5544/{name}", purpose="test"
    )


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://tester:secret@localhost/etchbi",
        "postgresql+asyncpg://tester:secret@localhost/etchbi_acceptance",
        "postgresql+asyncpg://tester:secret@remote.invalid/etchbi_test",
        "postgresql+asyncpg://tester:secret@169.254.169.254/etchbi_test",
        "postgresql+asyncpg://tester:secret@localhost/etchbi_test?host=remote.invalid",
        "postgresql+asyncpg://tester:secret@localhost/etchbi_test?database=etchbi",
        "postgresql+asyncpg://tester:secret@/etchbi_test",
        "postgresql+asyncpg://tester:secret@localhost/etchbi_test/etchbi",
        "postgresql+asyncpg://tester:secret@localhost/etchbi_test;DROP",
        "sqlite:///etchbi_test",
        "not a URL secret",
        "",
    ],
)
def test_rejects_unsafe_test_targets_without_printing_credentials(url: str) -> None:
    with pytest.raises(ValueError, match="Disposable test database") as error:
        validate_disposable_database_url(url, purpose="test")
    assert "secret" not in str(error.value)


def test_acceptance_database_is_distinct_from_hermetic_jobs() -> None:
    validate_disposable_database_url(
        "postgresql+asyncpg://tester:secret@localhost/etchbi_acceptance_p0",
        purpose="acceptance",
    )
    with pytest.raises(ValueError, match="Disposable acceptance database"):
        validate_disposable_database_url(
            "postgresql+asyncpg://tester:secret@localhost/etchbi_test",
            purpose="acceptance",
        )
