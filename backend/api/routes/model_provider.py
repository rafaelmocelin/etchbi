"""Workspace model provider settings (ADR 0027, MP-5).

GET, PUT and DELETE read and change the workspace's model. POST /test makes one
tool-calling probe through the same client builder the product uses. All routes
need workspace scope and ``manage_workspace``. Nothing here returns, logs or
audits a secret.

Secrets in the request: ``secret`` carries an API key (auth ``api_key``) and
``aws_keys`` carries AWS credentials (auth ``aws_keys``). Omitting the field
keeps the stored secret when the auth mode is unchanged. ``null`` clears it. A
config with an auth mode that needs a secret must end up with one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final, Literal, cast
from urllib.parse import urlparse

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from backend.agents.chat_clients import build_chat_client_for, pricing_version_for
from backend.agents.model_config import (
    ConfigKind,
    ModelConfig,
    config_fingerprint,
    install_model_config,
)
from backend.agents.model_labels import Label, data_flow_sentence, label_for
from backend.agents.openai_compat_client import CompatCompletion
from backend.agents.runtime import AgentRole
from backend.api.middleware.auth import require_active_session, require_workspace_scope
from backend.evaluation.model_check.scenarios import LADDER_CASES
from backend.models.schema import users_table
from backend.observability.cost_tracker import record_llm_call
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import ModelConfigurationError
from backend.storage import audit_log, model_checks, model_providers
from backend.storage.model_providers import (
    KEEP_SECRET,
    KeepSecret,
    ModelProviderDraft,
    StoredModelProvider,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}/model-provider")
logger = logging.getLogger(__name__)

LOCKED_DETAIL: Final = (
    "This install's administrator has fixed the model; it can't be changed here."
)
SAVE_CONFLICT_DETAIL: Final = (
    "Someone else just saved this setting; reload and try again."
)
TEST_TIMEOUT_SECONDS: Final = 30
TEST_ERROR_LIMIT: Final = 300
TEST_PURPOSE: Final = "model_provider_test"
TEST_TOOL_NAME: Final = "echo_ok"
TEST_SYSTEM_TEXT: Final = (
    'You are a connection test. Call the echo_ok tool with ok set to "yes".'
)
TEST_USER_TEXT: Final = "Run the connection test."
TEST_TOOL_CONFIG: Final = {
    "tools": [
        {
            "toolSpec": {
                "name": TEST_TOOL_NAME,
                "description": "Confirms the connection works.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {"ok": {"type": "string"}},
                        "required": ["ok"],
                    }
                },
            }
        }
    ]
}

AUTH_MODES_BY_KIND: Final[dict[str, tuple[str, ...]]] = {
    "openai_compatible": ("api_key", "none"),
    "bedrock": ("aws_keys", "aws_role"),
}
NO_SECRET_AUTH_MODES: Final = frozenset({"none", "aws_role"})
HTTP_SCHEMES: Final = frozenset({"http", "https"})

# Non-secret fields recorded in audit payloads, in the order they are shown.
AUDITED_FIELDS: Final = (
    "kind",
    "preset",
    "base_url",
    "region",
    "auth_mode",
    "model_id",
    "reasoning_effort",
    "max_output_tokens",
    "strict_tools",
    "cache_points",
    "price_input_per_mtok",
    "price_cached_input_per_mtok",
    "price_output_per_mtok",
)


class ModelProviderPrices(BaseModel):
    input_per_mtok: float | None = None
    cached_input_per_mtok: float | None = None
    output_per_mtok: float | None = None


class ModelProviderAwsKeys(BaseModel):
    access_key_id: str
    secret_access_key: str
    session_token: str | None = None


class ModelProviderResponse(BaseModel):
    source: Literal["workspace", "install"]
    locked: bool
    kind: str
    preset: str | None
    base_url: str | None
    region: str | None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None
    max_output_tokens: int
    strict_tools: bool
    cache_points: bool
    prices: ModelProviderPrices
    has_secret: bool
    version: int | None
    updated_at: datetime | None
    updated_by_email: str | None
    label: Literal["verified", "passed_check", "not_verified"]
    label_evidence: str | None
    data_flow: str


class ModelProviderWriteRequest(BaseModel):
    kind: str
    preset: str | None = None
    base_url: str | None = None
    region: str | None = None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None = None
    max_output_tokens: int
    strict_tools: bool = True
    cache_points: bool = False
    prices: ModelProviderPrices | None = None
    # Omitted keeps the stored key; null clears it; a string sets it.
    secret: str | None = None
    # Omitted keeps the stored AWS keys; null clears them; an object sets them.
    aws_keys: ModelProviderAwsKeys | None = None


class ModelProviderTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    model_echo: str | None
    tool_called: bool
    error: str | None


@dataclass(frozen=True, slots=True)
class _SavePlan:
    draft: ModelProviderDraft
    secret: str | None | KeepSecret


def _invalid(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message
    )


def _refuse_when_locked() -> None:
    if get_settings().etchbi_model_provider_locked:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LOCKED_DETAIL)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _to_float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _require_http_url(url: str) -> None:
    try:
        parsed = urlparse(url)
        valid = parsed.scheme in HTTP_SCHEMES and bool(parsed.hostname)
    except ValueError:
        valid = False
    if not valid:
        raise _invalid(
            "The base URL must start with http:// or https:// and name a host."
        )


def _parse_prices(
    prices: ModelProviderPrices | None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    if prices is None:
        return None, None, None
    parsed: list[Decimal | None] = []
    for value in (
        prices.input_per_mtok,
        prices.cached_input_per_mtok,
        prices.output_per_mtok,
    ):
        if value is None:
            parsed.append(None)
            continue
        if not math.isfinite(value) or value < 0:
            raise _invalid("Prices must be zero or more.")
        parsed.append(Decimal(str(value)))
    return parsed[0], parsed[1], parsed[2]


def _aws_keys_json(keys: ModelProviderAwsKeys) -> str:
    access_key_id = keys.access_key_id.strip()
    secret_access_key = keys.secret_access_key.strip()
    if not access_key_id or not secret_access_key:
        raise _invalid("Enter the AWS keys.")
    credentials: dict[str, str] = {
        "access_key_id": access_key_id,
        "secret_access_key": secret_access_key,
    }
    session_token = _clean(keys.session_token)
    if session_token:
        credentials["session_token"] = session_token
    return json.dumps(credentials, sort_keys=True)


def _secret_arg(
    *,
    field_given: bool,
    value: str | None,
    keep_stored: bool,
    for_test: bool,
    missing: str,
) -> str | None | KeepSecret:
    """Decide what to store. ``value`` is already cleaned and non-empty."""
    if value is not None:
        return value
    if not field_given and keep_stored:
        return KEEP_SECRET
    if for_test:
        # A probe may run without a key; the provider then answers with an error.
        return None
    raise _invalid(missing)


def _plan_save(
    payload: ModelProviderWriteRequest,
    existing: StoredModelProvider | None,
    *,
    for_test: bool,
) -> _SavePlan:
    """Mechanical validation and the secret decision. Raises 422 on a bad field."""
    kind = payload.kind.strip()
    if kind not in AUTH_MODES_BY_KIND:
        raise _invalid("Choose a provider kind: openai_compatible or bedrock.")
    auth_mode = payload.auth_mode.strip()
    if auth_mode not in AUTH_MODES_BY_KIND[kind]:
        raise _invalid(f"Auth mode '{auth_mode}' does not fit a {kind} provider.")
    model_id = payload.model_id.strip()
    if not model_id:
        raise _invalid("Enter the model ID.")
    if payload.max_output_tokens <= 0:
        raise _invalid("Max output tokens must be a positive whole number.")
    price_input, price_cached, price_output = _parse_prices(payload.prices)

    if kind == "bedrock":
        region = _clean(payload.region)
        if region is None:
            raise _invalid("Enter the AWS region.")
        preset: str | None = "bedrock"
        base_url: str | None = None
        reasoning_effort: str | None = None
    else:
        preset = _clean(payload.preset)
        if preset == "bedrock":
            raise _invalid("The bedrock preset needs the bedrock provider kind.")
        region = None
        base_url = _clean(payload.base_url)
        if base_url is None and preset != "opper":
            raise _invalid("Enter the base URL.")
        if base_url is not None:
            _require_http_url(base_url)
        reasoning_effort = _clean(payload.reasoning_effort)

    # A stored key is reused only for the same endpoint, so changing the base URL
    # never sends a saved key to a new host without the admin entering it again.
    keep_stored = (
        existing is not None
        and existing.has_secret
        and existing.kind == kind
        and existing.auth_mode == auth_mode
        and _clean(existing.base_url) == base_url
    )
    secret: str | None | KeepSecret
    if auth_mode in NO_SECRET_AUTH_MODES:
        # These modes take no secret, so anything stored is cleared.
        secret = None
    elif auth_mode == "api_key":
        if payload.aws_keys is not None:
            raise _invalid("Send the API key in secret, not in aws_keys.")
        value = None
        if payload.secret is not None:
            value = payload.secret.strip()
            if not value:
                raise _invalid("Enter the API key.")
        secret = _secret_arg(
            field_given="secret" in payload.model_fields_set,
            value=value,
            keep_stored=keep_stored,
            for_test=for_test,
            missing="Enter the API key.",
        )
    else:
        if payload.secret:
            raise _invalid("Send AWS keys in aws_keys, not in secret.")
        value = None
        if payload.aws_keys is not None:
            value = _aws_keys_json(payload.aws_keys)
        secret = _secret_arg(
            field_given="aws_keys" in payload.model_fields_set,
            value=value,
            keep_stored=keep_stored,
            for_test=for_test,
            missing="Enter the AWS keys.",
        )

    draft = ModelProviderDraft(
        kind=kind,
        preset=preset,
        base_url=base_url,
        region=region,
        auth_mode=auth_mode,
        model_id=model_id,
        reasoning_effort=reasoning_effort,
        max_output_tokens=payload.max_output_tokens,
        strict_tools=payload.strict_tools,
        cache_points=payload.cache_points,
        # Not editable in this API; kept as stored for the same kind.
        extra_request_fields=(
            existing.extra_request_fields
            if existing is not None and existing.kind == kind
            else None
        ),
        price_input_per_mtok=price_input,
        price_cached_input_per_mtok=price_cached,
        price_output_per_mtok=price_output,
    )
    return _SavePlan(draft=draft, secret=secret)


def _config_from_fields(
    fields: ModelProviderDraft | StoredModelProvider,
    *,
    version: int | None,
    secret: str | None,
) -> ModelConfig:
    return ModelConfig(
        source="workspace",
        kind=cast(ConfigKind, fields.kind),
        preset=fields.preset,
        base_url=fields.base_url,
        region=fields.region,
        auth_mode=fields.auth_mode,
        model_id=fields.model_id,
        reasoning_effort=fields.reasoning_effort,
        max_output_tokens=fields.max_output_tokens,
        strict_tools=fields.strict_tools,
        cache_points=fields.cache_points,
        extra_request_fields=fields.extra_request_fields,
        price_input_per_mtok=fields.price_input_per_mtok,
        price_cached_input_per_mtok=fields.price_cached_input_per_mtok,
        price_output_per_mtok=fields.price_output_per_mtok,
        version=version,
        secret=secret,
    )


def _record_config(record: StoredModelProvider) -> ModelConfig:
    """The workspace's config without its secret. Never decrypts."""
    return _config_from_fields(record, version=record.version, secret=None)


def _snapshot(config: ModelConfig) -> dict[str, object]:
    """Non-secret fields as an audit payload. JSON-safe."""
    snapshot: dict[str, object] = {}
    for name in AUDITED_FIELDS:
        value = getattr(config, name)
        if isinstance(value, Decimal):
            value = float(value)
        snapshot[name] = value
    return snapshot


async def _label_for_workspace(
    workspace_id: uuid.UUID, config: ModelConfig
) -> tuple[Label, str | None]:
    """The label for this workspace's config. A passed model check for the same
    configuration counts when the model is not already verified; a check for any other
    configuration never does, so changing the model drops the label."""
    label, evidence = label_for(config)
    if label == "verified":
        return label, evidence
    check = await model_checks.latest_finished_for_fingerprint(
        workspace_id, config_fingerprint(config)
    )
    if (
        check is not None
        and check.state == "passed"
        and check.result is not None
        and [case["case"] for case in check.result.get("cases", [])]
        == list(LADDER_CASES)
    ):
        return "passed_check", str(check.id)
    return label, evidence


def _response_for(
    config: ModelConfig,
    *,
    has_secret: bool,
    locked: bool,
    version: int | None,
    updated_at: datetime | None,
    updated_by_email: str | None,
    label: Label,
    label_evidence: str | None,
) -> ModelProviderResponse:
    return ModelProviderResponse(
        source=config.source,
        locked=locked,
        kind=config.kind,
        preset=config.preset,
        base_url=config.base_url,
        region=config.region,
        auth_mode=config.auth_mode,
        model_id=config.model_id,
        reasoning_effort=config.reasoning_effort,
        max_output_tokens=config.max_output_tokens,
        strict_tools=config.strict_tools,
        cache_points=config.cache_points,
        prices=ModelProviderPrices(
            input_per_mtok=_to_float(config.price_input_per_mtok),
            cached_input_per_mtok=_to_float(config.price_cached_input_per_mtok),
            output_per_mtok=_to_float(config.price_output_per_mtok),
        ),
        has_secret=has_secret,
        version=version,
        updated_at=updated_at,
        updated_by_email=updated_by_email,
        label=label,
        label_evidence=label_evidence,
        data_flow=data_flow_sentence(config),
    )


async def _email_for(user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(users_table.c.email).where(users_table.c.id == user_id)
        )
        return row.scalar_one_or_none()


async def _current_response(workspace_id: uuid.UUID) -> ModelProviderResponse:
    locked = get_settings().etchbi_model_provider_locked
    record = None if locked else await model_providers.get(workspace_id)
    if record is None:
        config = install_model_config()
        label, evidence = await _label_for_workspace(workspace_id, config)
        return _response_for(
            config,
            has_secret=bool(config.secret),
            locked=locked,
            version=None,
            updated_at=None,
            updated_by_email=None,
            label=label,
            label_evidence=evidence,
        )
    config = _record_config(record)
    label, evidence = await _label_for_workspace(workspace_id, config)
    return _response_for(
        config,
        has_secret=record.has_secret,
        locked=locked,
        version=record.version,
        updated_at=record.updated_at,
        updated_by_email=await _email_for(record.updated_by),
        label=label,
        label_evidence=evidence,
    )


def _is_unique_violation(exc: IntegrityError) -> bool:
    # Postgres SQLSTATE 23505: a concurrent first save inserted the row first.
    return getattr(exc.orig, "sqlstate", None) == "23505" or (
        getattr(exc.orig, "pgcode", None) == "23505"
    )


async def _save(
    workspace_id: uuid.UUID,
    draft: ModelProviderDraft,
    secret: str | None | KeepSecret,
    actor_id: uuid.UUID,
    existing: StoredModelProvider | None = None,
) -> StoredModelProvider:
    """Upsert once. A concurrent first save gets one retry as an update."""
    try:
        return await model_providers.upsert(
            workspace_id, draft, secret=secret, actor_id=actor_id, expected=existing
        )
    except IntegrityError as exc:
        if not _is_unique_violation(exc):
            raise
    try:
        return await model_providers.upsert(
            workspace_id, draft, secret=secret, actor_id=actor_id, expected=existing
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=SAVE_CONFLICT_DETAIL,
        ) from exc


def _secret_values(config: ModelConfig | None) -> list[str]:
    """Every plaintext secret string, so error text can be scrubbed of them."""
    if config is None or not config.secret:
        return []
    values = [config.secret]
    if config.auth_mode == "aws_keys":
        try:
            parsed = json.loads(config.secret)
        except ValueError:
            return values
        if isinstance(parsed, dict):
            values.extend(str(value) for value in parsed.values() if value)
    return values


def _plain_error(exc: BaseException, secrets: list[str]) -> str:
    text = str(exc).strip() or type(exc).__name__
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    return text[:TEST_ERROR_LIMIT]


async def _record_probe_call(
    workspace_id: uuid.UUID,
    config: ModelConfig | None,
    *,
    started_at: datetime,
    completion: CompatCompletion | None,
    error_code: str | None,
) -> None:
    if config is None:
        return
    system_hash = hashlib.sha256(
        json.dumps([{"text": TEST_SYSTEM_TEXT}], sort_keys=True).encode("utf-8")
    ).hexdigest()
    try:
        await record_llm_call(
            workspace_id=workspace_id,
            conversation_id=None,
            purpose=TEST_PURPOSE,
            model_id=config.model_id,
            pricing_version=pricing_version_for(config),
            tokens=dict(completion.tokens) if completion else {},
            system_prompt_hash=system_hash,
            tool_calls=(
                [{"name": call.name} for call in completion.tool_calls]
                if completion
                else []
            ),
            output=completion.text if completion else None,
            started_at=started_at,
            completed_at=datetime.now(UTC),
            error_code=error_code,
            resolved_model=completion.resolved_model if completion else None,
            cost_usd_reported=completion.cost_usd if completion else None,
            reasoning_effort=config.reasoning_effort,
        )
    except Exception as exc:  # noqa: BLE001 — the probe answer must still go out
        logger.warning(
            "model provider test call was not recorded: %s", type(exc).__name__
        )


async def _run_probe(
    workspace_id: uuid.UUID,
    plan: _SavePlan,
    existing: StoredModelProvider | None,
) -> ModelProviderTestResponse:
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    config: ModelConfig | None = None
    secrets: list[str] = []
    completion: CompatCompletion | None = None
    error: str | None = None
    error_code: str | None = None

    try:
        secret_value = (
            await model_providers.decrypt_secret(workspace_id, expected=existing)
            if plan.secret is KEEP_SECRET
            else plan.secret
        )
        config = _config_from_fields(
            plan.draft,
            version=existing.version if existing else None,
            secret=secret_value,
        )
        secrets = _secret_values(config)
        client = build_chat_client_for(config, AgentRole.INSIGHT)
        async with asyncio.timeout(TEST_TIMEOUT_SECONDS):
            completion = await client.complete(
                system=[{"text": TEST_SYSTEM_TEXT}],
                messages=[{"role": "user", "content": [{"text": TEST_USER_TEXT}]}],
                tool_config=TEST_TOOL_CONFIG,
                reasoning_effort=config.reasoning_effort or "none",
                session_id=str(uuid.uuid4()),
            )
    except TimeoutError:
        error_code = "timeout"
        error = f"The model did not answer within {TEST_TIMEOUT_SECONDS} seconds."
    except Exception as exc:  # noqa: BLE001 — every provider failure becomes an answer
        error_code = type(exc).__name__
        error = _plain_error(exc, secrets)

    latency_ms = round((time.perf_counter() - started) * 1000)
    model_echo = config.model_id if config else plan.draft.model_id
    tool_called = False
    if completion is not None:
        model_echo = completion.resolved_model or model_echo
        tool_called = any(call.name == TEST_TOOL_NAME for call in completion.tool_calls)
        if not tool_called:
            error_code = "tool_not_called"
            error = "The model answered but did not call the test tool."

    ok = completion is not None and tool_called
    await _record_probe_call(
        workspace_id,
        config,
        started_at=started_at,
        completion=completion,
        error_code=None if ok else error_code,
    )
    return ModelProviderTestResponse(
        ok=ok,
        latency_ms=latency_ms,
        model_echo=model_echo,
        tool_called=tool_called,
        error=None if ok else error,
    )


@router.get(
    "",
    response_model=ModelProviderResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def get_model_provider(workspace_id: uuid.UUID) -> ModelProviderResponse:
    return await _current_response(workspace_id)


@router.put(
    "",
    response_model=ModelProviderResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def put_model_provider(
    workspace_id: uuid.UUID,
    payload: ModelProviderWriteRequest,
    request: Request,
) -> ModelProviderResponse:
    _refuse_when_locked()
    actor_id: uuid.UUID = request.state.user_id
    existing = await model_providers.get(workspace_id)
    before = _snapshot(
        _record_config(existing) if existing is not None else install_model_config()
    )
    plan = _plan_save(payload, existing, for_test=False)

    try:
        stored = await _save(workspace_id, plan.draft, plan.secret, actor_id, existing)
    except ModelConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=SAVE_CONFLICT_DETAIL
        ) from exc

    after = _snapshot(_record_config(stored))
    changed_fields = [name for name in AUDITED_FIELDS if before[name] != after[name]]
    had_secret = existing.has_secret if existing is not None else False
    if plan.secret is KEEP_SECRET:
        secret_changed = False
    elif plan.secret is None:
        secret_changed = had_secret
    else:
        secret_changed = True
    await audit_log.record(
        workspace_id,
        actor_id,
        "model_provider.changed",
        "model_provider",
        str(stored.id),
        {
            "changed_fields": changed_fields,
            "before": before,
            "after": after,
            "secret_changed": secret_changed,
        },
    )

    saved = _record_config(stored)
    label, evidence = await _label_for_workspace(workspace_id, saved)
    return _response_for(
        saved,
        has_secret=stored.has_secret,
        locked=False,
        version=stored.version,
        updated_at=stored.updated_at,
        updated_by_email=await _email_for(stored.updated_by),
        label=label,
        label_evidence=evidence,
    )


@router.delete(
    "",
    response_model=ModelProviderResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def delete_model_provider(
    workspace_id: uuid.UUID,
    request: Request,
) -> ModelProviderResponse:
    _refuse_when_locked()
    actor_id: uuid.UUID = request.state.user_id
    existing = await model_providers.get(workspace_id)
    if existing is not None:
        before = _snapshot(_record_config(existing))
        await model_providers.delete(workspace_id)
        after = _snapshot(install_model_config())
        await audit_log.record(
            workspace_id,
            actor_id,
            "model_provider.reset",
            "model_provider",
            str(existing.id),
            {
                "before": before,
                "after": after,
                "secret_changed": existing.has_secret,
            },
        )
    return await _current_response(workspace_id)


@router.post(
    "/test",
    response_model=ModelProviderTestResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def post_model_provider_test(
    workspace_id: uuid.UUID,
    payload: ModelProviderWriteRequest,
) -> ModelProviderTestResponse:
    _refuse_when_locked()
    existing = await model_providers.get(workspace_id)
    plan = _plan_save(payload, existing, for_test=True)
    return await _run_probe(workspace_id, plan, existing)
