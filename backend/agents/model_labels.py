"""Labels and data-flow copy for the workspace model (ADR 0027, MP-5).

``label_for`` says whether EtchBI has measured a model's accuracy. The labels
come from ``shared/verified-models.json`` and are only ``verified`` or
``not_verified``. ``passed_check`` (MP-6b) needs a stored model check, so the
route adds it; this function stays pure.

``data_flow_sentence`` says where prompts and query results go. Both functions
are pure over a ``ModelConfig`` (the secret is never read), so the copy and the
label stay the same wherever they are shown.
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from backend.agents.model_config import ModelConfig

Label = Literal["verified", "passed_check", "not_verified"]

_VERIFIED_MODELS_PATH = (
    Path(__file__).resolve().parents[2] / "shared" / "verified-models.json"
)


@dataclass(frozen=True, slots=True)
class VerifiedModel:
    kind: str
    preset: str | None
    model_id_pattern: re.Pattern[str]
    reasoning_effort: str | None
    label: Literal["verified"]
    evidence: str


@functools.lru_cache(maxsize=1)
def load_verified_models() -> tuple[VerifiedModel, ...]:
    raw = json.loads(_VERIFIED_MODELS_PATH.read_text(encoding="utf-8"))
    return tuple(
        VerifiedModel(
            kind=entry["kind"],
            preset=entry.get("preset"),
            model_id_pattern=re.compile(entry["model_id_pattern"]),
            reasoning_effort=entry.get("reasoning_effort"),
            label=entry["label"],
            evidence=entry["evidence"],
        )
        for entry in raw
    )


def label_for(config: ModelConfig) -> tuple[Label, str | None]:
    """(label, evidence path) for a config. The install default counts too."""
    for entry in load_verified_models():
        if entry.kind != config.kind:
            continue
        if entry.preset != config.preset:
            continue
        if entry.reasoning_effort != config.reasoning_effort:
            continue
        if not entry.model_id_pattern.search(config.model_id):
            continue
        return entry.label, entry.evidence
    return "not_verified", None


def _host(base_url: str | None) -> str | None:
    if not base_url:
        return None
    return urlparse(base_url).hostname or None


def data_flow_sentence(config: ModelConfig) -> str:
    """One plain sentence saying where prompts and query results go."""
    if config.kind == "bedrock":
        region = config.region or "the configured region"
        account = (
            "the AWS account of the keys saved for this workspace"
            if config.auth_mode == "aws_keys" and config.source == "workspace"
            else "the AWS account this server runs in"
        )
        return (
            f"Prompts and query results go to Amazon Bedrock in {region}, in {account}."
        )

    preset = config.preset
    host = _host(config.base_url)
    if preset == "opper":
        return (
            "Prompts and query results go to the Opper gateway, "
            "which forwards them to the model's provider."
        )
    if preset == "openrouter":
        return (
            "Prompts and query results go to OpenRouter, "
            "which forwards them to the model's provider."
        )
    if preset == "openai":
        return "Prompts and query results go to OpenAI."
    if preset == "anthropic" and host in {"api.anthropic.com", None}:
        return "Prompts and query results go to Anthropic."
    if preset == "gemini" and host in {"generativelanguage.googleapis.com", None}:
        return "Prompts and query results go to Google."
    if preset == "azure_openai":
        if host:
            return (
                f"Prompts and query results go to your Azure OpenAI resource at {host}."
            )
        return "Prompts and query results go to your Azure OpenAI resource."
    if preset in {"ollama", "vllm", "custom", None}:
        if host:
            return f"Prompts and query results go to {host}."
        return "Prompts and query results go to the model provider you configured."
    if host:
        return f"Prompts and query results go to {host}."
    return "Prompts and query results go to the model provider you configured."
