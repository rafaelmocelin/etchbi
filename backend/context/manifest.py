from __future__ import annotations

import hashlib
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

SectionStatus = Literal["included", "omitted", "truncated"]


class ContextSection(BaseModel):
    """Telemetry about one context section, never the section's content."""

    model_config = ConfigDict(frozen=True)

    name: str
    status: SectionStatus
    source_type: str
    source_id: str | None = None
    source_version: str | None = None
    estimated_chars: int = Field(ge=0)
    cacheable: bool = False
    content_sha256: str | None = None
    omission_reason: str | None = None
    truncation_reason: str | None = None
    selected_ids: list[str] = Field(default_factory=list)
    omitted_ids: list[str] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def estimated_tokens(self) -> int:
        return math.ceil(self.estimated_chars / 4)


class ContextManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: Literal[1] = 1
    policy_version: str
    role: str
    workspace_id: str
    dataset_id: str | None = None
    sections: list[ContextSection] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def estimated_chars(self) -> int:
        return sum(section.estimated_chars for section in self.sections)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def estimated_tokens(self) -> int:
        return sum(section.estimated_tokens for section in self.sections)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def omitted_sections(self) -> list[str]:
        return [
            section.name for section in self.sections if section.status == "omitted"
        ]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def truncated_sections(self) -> list[str]:
        return [
            section.name
            for section in self.sections
            if section.status == "truncated"
        ]


def section_for_content(
    *,
    name: str,
    content: str,
    source_type: str,
    source_id: str | None = None,
    source_version: str | None = None,
    cacheable: bool = False,
    status: SectionStatus = "included",
    omission_reason: str | None = None,
    truncation_reason: str | None = None,
    selected_ids: list[str] | None = None,
    omitted_ids: list[str] | None = None,
) -> ContextSection:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest() if content else None
    return ContextSection(
        name=name,
        status=status,
        source_type=source_type,
        source_id=source_id,
        source_version=source_version,
        estimated_chars=len(content),
        cacheable=cacheable,
        content_sha256=digest,
        omission_reason=omission_reason,
        truncation_reason=truncation_reason,
        selected_ids=selected_ids or [],
        omitted_ids=omitted_ids or [],
    )
