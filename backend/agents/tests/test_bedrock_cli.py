"""`python -m backend.cli bedrock models`: fake boto3 client, no AWS."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import boto3  # type: ignore[import-untyped]
import pytest
from botocore.exceptions import (  # type: ignore[import-untyped]
    ClientError,
    NoCredentialsError,
)
from click.testing import CliRunner

from backend.cli import cli
from backend.shared.config import get_settings


class FakeBedrockControlPlane:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.profile_calls: list[dict[str, Any]] = []

    def list_foundation_models(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs == {"byProvider": "Anthropic"}
        if self.error is not None:
            raise self.error
        return {
            "modelSummaries": [
                {
                    "modelId": "anthropic.claude-sonnet-5-5-v1:0",
                    "modelName": "Claude Sonnet 5.5",
                    "modelLifecycle": {"status": "ACTIVE"},
                }
            ]
        }

    def list_inference_profiles(self, **kwargs: Any) -> dict[str, Any]:
        self.profile_calls.append(kwargs)
        if not kwargs:
            return {
                "inferenceProfileSummaries": [
                    {
                        "inferenceProfileId": "us.anthropic.claude-sonnet-5-5-v1:0",
                        "inferenceProfileName": "US Claude Sonnet 5.5",
                        "status": "ACTIVE",
                    }
                ],
                "nextToken": "page-2",
            }
        return {
            "inferenceProfileSummaries": [
                {
                    "inferenceProfileId": "eu.anthropic.claude-haiku-5-v1:0",
                    "inferenceProfileName": "EU Claude Haiku 5",
                    "status": "ACTIVE",
                }
            ]
        }


@pytest.fixture
def control_plane(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.delenv("BEDROCK_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("BEDROCK_SECRET_ACCESS_KEY", raising=False)
    get_settings.cache_clear()
    state: dict[str, Any] = {"client": FakeBedrockControlPlane(), "calls": []}

    def fake_client(service: str, **kwargs: Any) -> FakeBedrockControlPlane:
        state["calls"].append((service, kwargs))
        return state["client"]

    monkeypatch.setattr(boto3, "client", fake_client)
    try:
        yield state
    finally:
        get_settings.cache_clear()


def test_models_lists_anthropic_models_and_profiles(
    control_plane: dict[str, Any],
) -> None:
    result = CliRunner().invoke(cli, ["bedrock", "models"])

    assert result.exit_code == 0, result.output
    assert (
        "anthropic.claude-sonnet-5-5-v1:0\tClaude Sonnet 5.5\tACTIVE" in result.output
    )
    assert (
        "us.anthropic.claude-sonnet-5-5-v1:0\tUS Claude Sonnet 5.5\tACTIVE"
        in result.output
    )
    # Second page of inference profiles is followed.
    assert (
        "eu.anthropic.claude-haiku-5-v1:0\tEU Claude Haiku 5\tACTIVE" in result.output
    )
    assert control_plane["client"].profile_calls == [{}, {"nextToken": "page-2"}]


def test_models_uses_the_runtime_region_and_control_plane_service(
    control_plane: dict[str, Any],
) -> None:
    CliRunner().invoke(cli, ["bedrock", "models"])

    service, kwargs = control_plane["calls"][0]
    assert service == "bedrock"
    assert kwargs["region_name"] == "eu-west-1"


def test_models_no_credentials_prints_one_line_and_exits_1(
    control_plane: dict[str, Any],
) -> None:
    control_plane["client"] = FakeBedrockControlPlane(error=NoCredentialsError())

    result = CliRunner().invoke(cli, ["bedrock", "models"])

    assert result.exit_code == 1
    lines = [line for line in result.output.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith("Error: NoCredentials")
    assert "Traceback" not in result.output


def test_models_client_error_prints_code_and_message(
    control_plane: dict[str, Any],
) -> None:
    error = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "not allowed"}},
        "ListFoundationModels",
    )
    control_plane["client"] = FakeBedrockControlPlane(error=error)

    result = CliRunner().invoke(cli, ["bedrock", "models"])

    assert result.exit_code == 1
    assert "AccessDeniedException: not allowed" in result.output
    assert "Traceback" not in result.output
