"""Pure checks of authenticator codes, backup codes and seed encryption."""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.exceptions import InvalidTag

from backend.auth import totp
from backend.shared.config import get_settings
from backend.storage import mfa

RFC_SEED = b"12345678901234567890"


def at(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


@pytest.mark.parametrize(
    ("seconds", "code"),
    [
        # RFC 6238 appendix B (SHA1), keeping the low six digits.
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ],
)
def test_codes_match_rfc_6238_vectors(seconds: int, code: str) -> None:
    assert totp.code_at(RFC_SEED, totp.time_step(at(seconds))) == code


def test_one_step_of_skew_either_way_and_no_more() -> None:
    now = at(1_700_000_000)
    step = totp.time_step(now)
    for offset in (-1, 0, 1):
        code = totp.code_at(RFC_SEED, step + offset)
        assert totp.matching_step(RFC_SEED, code, now, after_step=None) == step + offset
    for offset in (-2, 2):
        code = totp.code_at(RFC_SEED, step + offset)
        assert totp.matching_step(RFC_SEED, code, now, after_step=None) is None


def test_used_and_older_steps_are_refused() -> None:
    now = at(1_700_000_000)
    step = totp.time_step(now)
    current = totp.code_at(RFC_SEED, step)
    previous = totp.code_at(RFC_SEED, step - 1)
    assert totp.matching_step(RFC_SEED, current, now, after_step=step) is None
    assert totp.matching_step(RFC_SEED, previous, now, after_step=step) is None
    later = now + timedelta(seconds=totp.STEP_SECONDS)
    assert (
        totp.matching_step(
            RFC_SEED, totp.code_at(RFC_SEED, step + 1), later, after_step=step
        )
        == step + 1
    )


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "١٢٣٤٥٦"])
def test_malformed_codes_never_match(code: str) -> None:
    assert totp.matching_step(RFC_SEED, code, at(59), after_step=None) is None


def test_spaces_in_a_typed_code_are_ignored() -> None:
    assert totp.matching_step(RFC_SEED, "287 082", at(59), after_step=None) == 1


def test_provisioning_uri_is_standard_and_carries_the_secret() -> None:
    seed = totp.new_seed()
    uri = urlparse(totp.provisioning_uri(seed, "ana@example.test"))
    query = parse_qs(uri.query)
    assert uri.scheme == "otpauth" and uri.netloc == "totp"
    assert uri.path == "/EtchBI:ana@example.test"
    assert query["algorithm"] == ["SHA1"]
    assert query["digits"] == ["6"] and query["period"] == ["30"]
    secret = query["secret"][0]
    assert base64.b32decode(secret + "=" * (-len(secret) % 8)) == seed
    assert len(seed) == 20


def test_backup_codes_are_distinct_strong_and_recognised() -> None:
    codes = totp.new_backup_codes()
    assert len(codes) == totp.BACKUP_CODE_COUNT == len(set(codes))
    for code in codes:
        normalized = totp.normalize_code(code)
        assert totp.looks_like_backup_code(normalized)
        assert not totp.looks_like_authenticator_code(normalized)
        assert len(normalized) == 16  # 16 symbols of 5 bits each
    assert totp.looks_like_backup_code(totp.normalize_code(codes[0].upper()))


@pytest.fixture
def master_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KMS_MASTER_KEY", "11" * 32)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_seed_is_bound_to_its_user(master_key: None) -> None:
    owner, other = uuid.uuid4(), uuid.uuid4()
    seed = totp.new_seed()
    ciphertext, nonce = mfa.encrypt_seed(owner, seed)
    assert seed not in ciphertext
    assert mfa.decrypt_seed(owner, ciphertext, nonce) == seed
    with pytest.raises(InvalidTag):
        mfa.decrypt_seed(other, ciphertext, nonce)


def test_backup_digests_are_keyed_per_user_and_normalized(master_key: None) -> None:
    owner, other = uuid.uuid4(), uuid.uuid4()
    code = totp.new_backup_codes()[0]
    digest = mfa.backup_code_digest(owner, code)
    assert digest == mfa.backup_code_digest(owner, code.upper().replace("-", " "))
    assert digest != mfa.backup_code_digest(other, code)
    assert code.encode() not in digest
