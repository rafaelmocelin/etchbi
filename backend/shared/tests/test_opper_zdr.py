from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from backend.shared.opper_zdr import (
    OpperZdrAttestation,
    ZdrVerdict,
    classify_attestation,
    exit_code_for,
)


def test_missing_attestation_is_did_not_run(tmp_path: Path) -> None:
    result = classify_attestation(None, path=tmp_path / "missing.json")
    assert result.verdict is ZdrVerdict.DID_NOT_RUN
    assert exit_code_for(result.verdict) == 1


def test_unverified_attestation_is_did_not_run() -> None:
    attestation = OpperZdrAttestation(
        status="unverified",
        evidence_location="Opper dashboard",
    )
    result = classify_attestation(attestation)
    assert result.verdict is ZdrVerdict.DID_NOT_RUN
    assert "not been verified" in result.detail


def test_verified_attestation_passes_without_network() -> None:
    attestation = OpperZdrAttestation(
        status="verified",
        organization_id="org_test",
        project_id="proj_test",
        verified_by="owner",
        verified_at=datetime(2026, 9, 11, tzinfo=UTC),
        evidence_location="Opper project settings screenshot in 1Password",
        zero_data_retention_confirmed=True,
        prompt_payload_logs_disabled=True,
    )
    result = classify_attestation(attestation, expected_project_id="proj_test")
    assert result.verdict is ZdrVerdict.PASSED
    assert exit_code_for(result.verdict) == 0


def test_project_mismatch_fails() -> None:
    attestation = OpperZdrAttestation(
        status="verified",
        organization_id="org_test",
        project_id="proj_a",
        verified_by="owner",
        verified_at=datetime(2026, 9, 11, tzinfo=UTC),
        evidence_location="ticket",
        zero_data_retention_confirmed=True,
        prompt_payload_logs_disabled=True,
    )
    result = classify_attestation(attestation, expected_project_id="proj_b")
    assert result.verdict is ZdrVerdict.FAILED
