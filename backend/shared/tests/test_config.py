from __future__ import annotations

import pytest

from backend.shared.config import (
    DEFAULT_KMS_MASTER_KEY,
    DEFAULT_SESSION_SECRET,
    Settings,
)


def test_default_session_secret_allowed_in_dev(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.delenv("ETCHBI_SESSION_SECRET", raising=False)

    settings = Settings()

    assert settings.etchbi_session_secret == DEFAULT_SESSION_SECRET
    assert settings.etchbi_session_cookie_secure is False


def test_default_session_secret_rejected_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.delenv("ETCHBI_SESSION_SECRET", raising=False)

    with pytest.raises(ValueError, match="ETCHBI_SESSION_SECRET"):
        Settings()


def test_default_kms_master_key_rejected_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "a-real-unique-secret")
    monkeypatch.delenv("KMS_MASTER_KEY", raising=False)

    with pytest.raises(ValueError, match="KMS_MASTER_KEY"):
        Settings()


def test_custom_secrets_allowed_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "a-real-unique-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)

    settings = Settings()

    assert settings.etchbi_session_secret == "a-real-unique-secret"
    assert settings.kms_master_key != DEFAULT_KMS_MASTER_KEY
    assert settings.etchbi_session_cookie_secure is True


def test_invalid_llm_provider_is_rejected(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "openai")

    with pytest.raises(ValueError, match="must be opper"):
        Settings()


def test_invalid_provider_error_lists_both_providers(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "azure")

    with pytest.raises(ValueError, match="must be opper or bedrock"):
        Settings()


def test_bedrock_provider_is_selectable(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", " Bedrock ")
    monkeypatch.setenv("ETCHBI_BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-5-5")

    settings = Settings()

    assert settings.etchbi_llm_provider == "bedrock"
    assert settings.etchbi_bedrock_model_id == "us.anthropic.claude-sonnet-5-5"


def test_bedrock_defaults(monkeypatch) -> None:
    for name in (
        "AWS_REGION",
        "ETCHBI_BEDROCK_MODEL_ID",
        "ETCHBI_BEDROCK_MAX_TOKENS",
        "ETCHBI_BEDROCK_CACHE_POINTS",
        "ETCHBI_BEDROCK_ADDITIONAL_FIELDS",
        "BEDROCK_ACCESS_KEY_ID",
        "BEDROCK_SECRET_ACCESS_KEY",
        "BEDROCK_SESSION_TOKEN",
        "BEDROCK_RUNTIME_ENDPOINT",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings()

    assert settings.aws_region == "us-east-1"
    assert settings.etchbi_bedrock_model_id is None
    assert settings.etchbi_bedrock_max_tokens == 32768
    assert settings.etchbi_bedrock_cache_points is True
    assert settings.etchbi_bedrock_additional_fields == ""
    assert settings.bedrock_access_key_id is None
    assert settings.bedrock_runtime_endpoint is None


def test_empty_bedrock_strings_become_none(monkeypatch) -> None:
    monkeypatch.setenv("AWS_REGION", "")
    monkeypatch.setenv("BEDROCK_ACCESS_KEY_ID", "")
    monkeypatch.setenv("BEDROCK_SECRET_ACCESS_KEY", "")
    monkeypatch.setenv("BEDROCK_SESSION_TOKEN", "")
    monkeypatch.setenv("BEDROCK_RUNTIME_ENDPOINT", "")
    monkeypatch.setenv("ETCHBI_BEDROCK_MODEL_ID", "")

    settings = Settings()

    assert settings.aws_region is None
    assert settings.bedrock_access_key_id is None
    assert settings.bedrock_secret_access_key is None
    assert settings.bedrock_session_token is None
    assert settings.bedrock_runtime_endpoint is None
    assert settings.etchbi_bedrock_model_id is None


def test_bedrock_additional_fields_must_be_json_object(monkeypatch) -> None:
    monkeypatch.setenv(
        "ETCHBI_BEDROCK_ADDITIONAL_FIELDS", '{"thinking": {"type": "adaptive"}}'
    )
    assert Settings().etchbi_bedrock_additional_fields == (
        '{"thinking": {"type": "adaptive"}}'
    )

    monkeypatch.setenv("ETCHBI_BEDROCK_ADDITIONAL_FIELDS", "[1, 2]")
    with pytest.raises(ValueError, match="JSON object"):
        Settings()

    monkeypatch.setenv("ETCHBI_BEDROCK_ADDITIONAL_FIELDS", "{not json")
    with pytest.raises(ValueError, match="JSON object"):
        Settings()


def test_empty_opper_key_becomes_none(monkeypatch) -> None:
    monkeypatch.setenv("OPPER_API_KEY", "")
    monkeypatch.setenv("OPPER_PROJECT_ID", "")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.delenv("ETCHBI_OPPER_MODEL_ID", raising=False)
    monkeypatch.delenv("ETCHBI_OPPER_FAST_MODEL_ID", raising=False)

    settings = Settings()

    assert settings.opper_api_key is None
    assert settings.opper_project_id is None
    assert settings.etchbi_opper_model_id == "openai/gpt-6.1-sol"
    assert settings.etchbi_opper_fast_model_id == "openai/gpt-6.1-sol"
    assert settings.etchbi_opper_reasoning_effort == "low"


def test_default_llm_is_opper_gpt_61_sol(monkeypatch) -> None:
    monkeypatch.delenv("ETCHBI_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("ETCHBI_OPPER_MODEL_ID", raising=False)
    monkeypatch.delenv("ETCHBI_OPPER_FAST_MODEL_ID", raising=False)

    settings = Settings()

    assert settings.etchbi_llm_provider == "opper"
    assert settings.etchbi_opper_model_id == "openai/gpt-6.1-sol"
    assert settings.etchbi_opper_fast_model_id == "openai/gpt-6.1-sol"


@pytest.mark.parametrize(
    ("environment", "cookie_setting", "expected_secure"),
    [
        ("dev", "auto", False),
        ("development", "auto", False),
        ("test", "auto", False),
        ("production", "auto", True),
        ("dev", "true", True),
        ("production", "false", False),
        ("production", " FALSE ", False),
        ("dev", "", False),
    ],
)
def test_session_cookie_secure_matrix(
    monkeypatch, environment, cookie_setting, expected_secure
) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", environment)
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "a-real-unique-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_COOKIE_SECURE", cookie_setting)

    settings = Settings()

    assert settings.etchbi_session_cookie_secure is expected_secure


def test_cookie_secure_defaults_to_auto(monkeypatch) -> None:
    monkeypatch.delenv("ETCHBI_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "a-real-unique-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)

    assert Settings().etchbi_cookie_secure == "auto"


def test_cookie_secure_rejects_unknown_values(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_COOKIE_SECURE", "maybe")

    with pytest.raises(ValueError):
        Settings()


def test_http_install_still_refuses_default_secrets(monkeypatch) -> None:
    # An install served over plain HTTP sets ETCHBI_COOKIE_SECURE=false, but the
    # environment is still production, so the public defaults stay refused.
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_COOKIE_SECURE", "false")
    monkeypatch.delenv("ETCHBI_SESSION_SECRET", raising=False)

    with pytest.raises(ValueError, match="ETCHBI_SESSION_SECRET"):
        Settings()
