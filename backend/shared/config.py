from __future__ import annotations

import json
import os
import re
from enum import StrEnum
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_SESSION_HOURS = 30 * 24


def _settings_env_file() -> str | None:
    """``None`` disables ``.env`` loading for hermetic tests (ETCHBI_IGNORE_DOTENV)."""

    flag = os.environ.get("ETCHBI_IGNORE_DOTENV", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return None
    return ".env"


DEFAULT_SESSION_SECRET = "etchbi-dev-session-secret"
DEFAULT_KMS_MASTER_KEY = (
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)


class McpClient(StrEnum):
    CHATGPT = "ChatGPT"
    CLAUDE = "Claude"


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/etchbi"
    frontend_dist_dir: str = "/app/frontend-dist"
    kms_master_key: str = DEFAULT_KMS_MASTER_KEY
    log_level: str = "INFO"
    etchbi_model_max_attempts: int = 3
    # Wall-clock budget of one answer turn (AV-10); checked before each model
    # call, so a turn ends within the budget plus one attempt's deadline.
    etchbi_answer_turn_deadline_seconds: float = 300.0
    configurator_max_turns: int = 120
    # Dashboard tile build budgets (Track A1). Heavy widget families
    # (tabular/pivot_table) legitimately need profiling + iteration + a wide
    # aggregation query, so they get a larger budget than charts/single numbers.
    tile_build_timeout_seconds: int = 120
    tile_build_heavy_timeout_seconds: int = 240
    etchbi_environment: str = "dev"
    etchbi_bootstrap_user_id: UUID | None = None
    etchbi_bootstrap_workspace_id: UUID | None = None
    # Use the browser-facing address for invitations, Report links and MCP
    # results. Behind a proxy the API may only see a private HTTP upstream.
    etchbi_public_app_url: str = "http://localhost:5173"
    # Explicit public origin only. Never derive the issuer from request headers.
    etchbi_mcp_oauth_origin: str | None = None
    etchbi_mcp_oauth_clients: str = "chatgpt"
    etchbi_session_secret: str = DEFAULT_SESSION_SECRET
    etchbi_session_hours: int = Field(default=12, ge=1, le=MAX_SESSION_HOURS)
    # Whether the session cookie carries the Secure flag. `auto` follows the
    # environment (Secure outside dev). `false` serves plain-HTTP installs such as
    # http://localhost; `true` is for HTTPS deployments that force it on in dev.
    etchbi_cookie_secure: Literal["auto", "true", "false"] = "auto"
    etchbi_model_fake: bool = False
    # Production model transport: opper or bedrock. Fake mode serves local tests.
    etchbi_llm_provider: str = "opper"
    opper_api_key: str | None = None
    opper_project_id: str | None = None
    etchbi_opper_model_id: str = "openai/gpt-6.1-sol"
    etchbi_opper_fast_model_id: str = "openai/gpt-6.1-sol"
    etchbi_opper_reasoning_effort: str = "low"
    # Bedrock (used when etchbi_llm_provider is bedrock). Without keys, boto3's
    # default credential chain applies (instance or task role, profile).
    aws_region: str | None = "us-east-1"
    bedrock_access_key_id: str | None = None
    bedrock_secret_access_key: str | None = None
    bedrock_session_token: str | None = None
    bedrock_runtime_endpoint: str | None = None
    etchbi_bedrock_model_id: str | None = None
    etchbi_bedrock_max_tokens: int = 32768
    etchbi_bedrock_cache_points: bool = True
    # JSON object passed as additionalModelRequestFields; empty means none.
    etchbi_bedrock_additional_fields: str = ""
    # When true, the install provider settings above always win and workspace
    # model provider records are ignored (kept, not deleted). ADR 0027.
    etchbi_model_provider_locked: bool = False
    etchbi_report_max_publish_age_seconds: int = Field(
        default=7 * 24 * 60 * 60,
        ge=300,
    )
    etchbi_ops_reader_password: str = "etchbi-ops-reader-dev-password"
    etchbi_provision_ops: bool = False
    # Wave 0 rollout gates. They intentionally default off so later lifecycle,
    # public-link, session, and shell changes can ship additively.
    etchbi_rollout_destructive_lifecycle: bool = False
    etchbi_rollout_public_share_resolution: bool = False
    etchbi_rollout_active_workspace_switching: bool = False
    etchbi_rollout_new_shell: bool = False
    etchbi_ux_fixture_mutations: bool = False
    # Hosted sample e-commerce Postgres (PRD story 22). Defaults match the
    # docker-compose sample-postgres service.
    etchbi_sample_db_host: str = "localhost"
    etchbi_sample_db_port: int = 5433
    etchbi_sample_db_name: str = "sample"
    etchbi_sample_db_username: str = "etchbi_sample"
    etchbi_sample_db_password: str = "sample"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("_env_file", _settings_env_file())
        super().__init__(**kwargs)

    @field_validator(
        "etchbi_bootstrap_user_id",
        "etchbi_bootstrap_workspace_id",
        "opper_api_key",
        "opper_project_id",
        "aws_region",
        "bedrock_access_key_id",
        "bedrock_secret_access_key",
        "bedrock_session_token",
        "bedrock_runtime_endpoint",
        "etchbi_bedrock_model_id",
        mode="before",
    )
    @classmethod
    def _empty_bootstrap_ids_as_none(cls, value: object) -> object:
        if value == "":
            return None
        return value

    @field_validator("etchbi_public_app_url")
    @classmethod
    def _normalize_public_app_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "ETCHBI_PUBLIC_APP_URL must be an http(s) URL with no credentials, "
                "query or fragment"
            )
        return value.strip().rstrip("/")

    @field_validator("etchbi_mcp_oauth_origin", mode="before")
    @classmethod
    def _mcp_origin(cls, value: str | None) -> str | None:
        if not value:
            return None
        origin = value.strip().removesuffix("/")
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?", origin):
            raise ValueError(
                "ETCHBI_MCP_OAUTH_ORIGIN must be an HTTPS origin without a path"
            )
        if urlsplit(origin).port == 0:
            raise ValueError("Invalid OAuth port")
        return origin.lower()

    @field_validator("etchbi_mcp_oauth_clients")
    @classmethod
    def _web_clients(cls, value: str) -> str:
        names = {item.strip().lower() for item in value.split(",")}
        if not names <= {client.value.lower() for client in McpClient}:
            raise ValueError("Choose chatgpt, claude or both separated by a comma")
        return ",".join(sorted(names))

    @property
    def enabled_mcp_clients(self) -> tuple[McpClient, ...]:
        if not self.etchbi_mcp_oauth_origin:
            return ()
        names = self.etchbi_mcp_oauth_clients.split(",")
        return tuple(client for client in McpClient if client.value.lower() in names)

    @property
    def mcp_oauth_resource(self) -> str | None:
        if self.etchbi_mcp_oauth_origin:
            return self.etchbi_mcp_oauth_origin + "/mcp"
        return None

    @field_validator("etchbi_cookie_secure", mode="before")
    @classmethod
    def _normalize_cookie_secure(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or "auto"
        return value

    @field_validator("etchbi_llm_provider")
    @classmethod
    def _normalize_llm_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"opper", "bedrock"}:
            raise ValueError("ETCHBI_LLM_PROVIDER must be opper or bedrock")
        return normalized

    @field_validator("etchbi_bedrock_additional_fields")
    @classmethod
    def _validate_bedrock_additional_fields(cls, value: str) -> str:
        text = value.strip()
        if not text:
            return ""
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise ValueError(
                "ETCHBI_BEDROCK_ADDITIONAL_FIELDS must be a JSON object"
            ) from exc
        if not isinstance(parsed, dict):
            raise ValueError("ETCHBI_BEDROCK_ADDITIONAL_FIELDS must be a JSON object")
        return text

    @field_validator("etchbi_opper_reasoning_effort")
    @classmethod
    def _normalize_opper_reasoning_effort(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"none", "low", "medium", "high", "max", "xhigh"}:
            raise ValueError(
                "ETCHBI_OPPER_REASONING_EFFORT must be none, low, medium, "
                "high, max, or xhigh"
            )
        return normalized

    @property
    def etchbi_development_auth_enabled(self) -> bool:
        """Whether trusted header/bootstrap identity is allowed.

        Those fallbacks exist for local tooling and hermetic tests. Outside a
        disposable environment, the signed session cookie is the only accepted
        identity source.
        """
        return self.etchbi_environment.lower() in {"dev", "development", "test"}

    @property
    def etchbi_session_cookie_secure(self) -> bool:
        if self.etchbi_cookie_secure == "true":
            return True
        if self.etchbi_cookie_secure == "false":
            return False
        return not self.etchbi_development_auth_enabled

    @model_validator(mode="after")
    def _reject_default_secrets_in_production(self) -> Settings:
        if self.etchbi_mcp_oauth_origin:
            app = urlsplit(self.etchbi_public_app_url)
            local = app.hostname in {"localhost", "127.0.0.1", "::1"} or (
                app.hostname or ""
            ).endswith(".localhost")
            if (
                self.etchbi_session_secret == DEFAULT_SESSION_SECRET
                or len(self.etchbi_session_secret) < 32
            ):
                raise ValueError(
                    "Configure a strong ETCHBI_SESSION_SECRET before enabling MCP OAuth"
                )
            if not local and (
                app.scheme != "https" or not self.etchbi_session_cookie_secure
            ):
                raise ValueError(
                    "MCP OAuth requires HTTPS and secure cookies outside loopback"
                )
            if self.etchbi_bootstrap_user_id or self.etchbi_bootstrap_workspace_id:
                raise ValueError(
                    "MCP OAuth requires an installation without bootstrap identities"
                )
        # The committed defaults are public. Booting a production-like
        # environment with them is a security hole, so refuse to start. This keys
        # on the environment, not the cookie setting: an HTTP install sets
        # ETCHBI_COOKIE_SECURE=false and must still refuse the public defaults.
        if self.etchbi_development_auth_enabled:
            return self
        # Session cookies are HMAC-signed with this secret; the default would
        # let anyone forge a cookie for any (user_id, workspace_id).
        if self.etchbi_session_secret == DEFAULT_SESSION_SECRET:
            raise ValueError(
                "ETCHBI_SESSION_SECRET must be set to a unique value outside "
                "dev/development/test environments; refusing to start with the "
                "default session signing secret."
            )
        # Customer DB credentials are encrypted at rest with this key; the
        # default would let anyone with metadata-DB access decrypt them.
        if self.kms_master_key == DEFAULT_KMS_MASTER_KEY:
            raise ValueError(
                "KMS_MASTER_KEY must be set to a unique value outside "
                "dev/development/test environments; refusing to start with the "
                "default credential-encryption key."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
