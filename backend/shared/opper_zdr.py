"""Opper zero-data-retention preflight.

ZDR is an external Opper organization/project setting. An environment flag
or the presence of OPPER_API_KEY is not proof. This module reads a local
attestation and classifies PASSED / FAILED / DID_NOT_RUN without printing
secrets.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ATTESTATION_PATH = (
    REPO_ROOT / "docs" / "runbooks" / "opper-zdr-attestation.json"
)
VERDICT_PREFIX = "OPPER ZDR PREFLIGHT:"


class ZdrVerdict(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    DID_NOT_RUN = "DID_NOT_RUN"


class ZdrModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpperZdrAttestation(ZdrModel):
    status: Literal["unverified", "verified", "failed"]
    organization_id: str | None = None
    project_id: str | None = None
    verified_by: str | None = None
    verified_at: datetime | None = None
    evidence_location: str
    zero_data_retention_confirmed: bool = False
    prompt_payload_logs_disabled: bool = False
    notes: str = ""
    runbook: str = "docs/provider-data-flow.md#checking-opper-retention"


class ZdrPreflightResult(ZdrModel):
    verdict: ZdrVerdict
    detail: str
    attestation_path: str
    blockers: list[str] = Field(default_factory=list)


def load_attestation(path: Path | None = None) -> OpperZdrAttestation | None:
    target = path or DEFAULT_ATTESTATION_PATH
    if not target.is_file():
        return None
    return OpperZdrAttestation.model_validate_json(target.read_text())


def classify_attestation(
    attestation: OpperZdrAttestation | None,
    *,
    expected_project_id: str | None = None,
    path: Path | None = None,
) -> ZdrPreflightResult:
    target = path or DEFAULT_ATTESTATION_PATH
    if attestation is None:
        return ZdrPreflightResult(
            verdict=ZdrVerdict.DID_NOT_RUN,
            detail="no ZDR attestation file is present",
            attestation_path=str(target),
            blockers=["attestation file is missing"],
        )
    blockers: list[str] = []
    if attestation.status == "unverified":
        return ZdrPreflightResult(
            verdict=ZdrVerdict.DID_NOT_RUN,
            detail="Opper ZDR has not been verified in the external project settings",
            attestation_path=str(target),
            blockers=[
                "attestation status is unverified",
                "see docs/provider-data-flow.md#checking-opper-retention",
            ],
        )
    if attestation.status == "failed":
        blockers.append("attestation status is failed")
    if not attestation.zero_data_retention_confirmed:
        blockers.append("zero_data_retention_confirmed is false")
    if not attestation.prompt_payload_logs_disabled:
        blockers.append("prompt_payload_logs_disabled is false")
    if not attestation.verified_by or not attestation.verified_at:
        blockers.append("verified_by and verified_at are required")
    if not attestation.organization_id or not attestation.project_id:
        blockers.append("organization_id and project_id are required")
    if (
        expected_project_id
        and attestation.project_id
        and attestation.project_id.strip() != expected_project_id.strip()
    ):
        blockers.append("attestation project_id does not match OPPER_PROJECT_ID")
    if blockers:
        return ZdrPreflightResult(
            verdict=ZdrVerdict.FAILED,
            detail="Opper ZDR attestation is incomplete or contradictory",
            attestation_path=str(target),
            blockers=blockers,
        )
    return ZdrPreflightResult(
        verdict=ZdrVerdict.PASSED,
        detail=(
            "Opper ZDR attested for organization "
            f"{attestation.organization_id} project {attestation.project_id}"
        ),
        attestation_path=str(target),
    )


def announce(result: ZdrPreflightResult) -> str:
    lines = [f"{VERDICT_PREFIX} {result.verdict.value} — {result.detail}"]
    lines.extend(f"  - {blocker}" for blocker in result.blockers)
    return "\n".join(lines)


def exit_code_for(verdict: ZdrVerdict) -> int:
    return 0 if verdict is ZdrVerdict.PASSED else 1
