"""deploy/verify-release.sh accepts only a signed, attested digest."""

from __future__ import annotations

import base64
import json

import pytest

from release_fakes import (
    DIGEST,
    IMAGE,
    KEY_A,
    KEY_B,
    OTHER_DIGEST,
    VERIFY,
    Tools,
    cosign_state,
    envelope,
    sbom,
    signature,
    statement,
)

REF = f"{IMAGE}@sha256:{DIGEST}"


@pytest.fixture
def keys(tmp_path):
    a = tmp_path / "a.pub"
    b = tmp_path / "b.pub"
    a.write_text(KEY_A)
    b.write_text(KEY_B)
    return a, b


def verify(tmp_path, ref, key, **state):
    tools = Tools(tmp_path / "tools", cosign_state(**state))
    return tools, tools.run([VERIFY, ref, key])


def test_correct_key_and_digest_pass(tmp_path, keys):
    tools, result = verify(tmp_path, REF, keys[0])
    assert result.returncode == 0, result.stderr
    assert f"Verified {REF}" in result.stdout
    verbs = [call[1] for call in tools.calls()]
    assert verbs == ["version", "verify", "verify-attestation"]
    for call in tools.calls()[1:]:
        assert call[-1] == REF
        assert "--insecure-ignore-tlog" in call
        assert call[call.index("--key") + 1] == str(keys[0])
    assert tools.calls()[2][tools.calls()[2].index("--type") + 1] == "spdxjson"


def test_local_registry_with_port_passes(tmp_path, keys):
    _, result = verify(tmp_path, f"localhost:5000/etchbi@sha256:{DIGEST}", keys[0])
    assert result.returncode == 0, result.stderr


def test_v1_statement_passes(tmp_path, keys):
    body = statement(_type="https://in-toto.io/Statement/v1")
    _, result = verify(tmp_path, REF, keys[0], attestations=[envelope(body)])
    assert result.returncode == 0, result.stderr


def test_wrong_key_fails(tmp_path, keys):
    tools, result = verify(tmp_path, REF, keys[1])
    assert result.returncode != 0
    assert "no signature" in result.stderr
    assert [call[1] for call in tools.calls()] == ["version", "verify"]


@pytest.mark.parametrize(
    "ref",
    [
        f"{IMAGE}:0.1.0",
        f"{IMAGE}:latest",
        IMAGE,
        f"{IMAGE}:0.1.0@sha256:{DIGEST}",
        f"{IMAGE}@sha256:{DIGEST[:-1]}",
        f"{IMAGE}@sha256:{DIGEST.upper()}",
        f"{IMAGE}@sha512:{DIGEST}{DIGEST}",
        f"GHCR.io/Example/EtchBI@sha256:{DIGEST}",
        f"etchbi@sha256:{DIGEST}",
        f"{IMAGE} @sha256:{DIGEST}",
    ],
)
def test_mutable_or_malformed_reference_fails_before_cosign(tmp_path, keys, ref):
    tools, result = verify(tmp_path, ref, keys[0])
    assert result.returncode != 0
    assert tools.calls() == []


def test_unsigned_digest_fails(tmp_path, keys):
    tools, result = verify(tmp_path, f"{IMAGE}@sha256:{OTHER_DIGEST}", keys[0])
    assert result.returncode != 0
    assert "verify-attestation" not in [call[1] for call in tools.calls()]


def test_missing_key_file_fails(tmp_path):
    tools, result = verify(tmp_path, REF, tmp_path / "absent.pub")
    assert result.returncode != 0
    assert tools.calls() == []


def test_private_key_is_refused(tmp_path):
    key = tmp_path / "cosign.key"
    key.write_text("-----BEGIN ENCRYPTED SIGSTORE PRIVATE KEY-----\nx\n-----END ENCRYPTED SIGSTORE PRIVATE KEY-----\n")
    tools, result = verify(tmp_path, REF, key)
    assert result.returncode != 0
    assert "private key" in result.stderr
    assert tools.calls() == []


def test_non_pem_key_is_refused(tmp_path):
    key = tmp_path / "cosign.pub"
    key.write_text("ZmFrZQ==\n")
    _, result = verify(tmp_path, REF, key)
    assert result.returncode != 0


@pytest.mark.parametrize("version", ["v3.0.2", "v1.13.1", None])
def test_other_cosign_major_versions_fail(tmp_path, keys, version):
    tools, result = verify(tmp_path, REF, keys[0], version=version)
    assert result.returncode != 0
    assert "cosign 2.x" in result.stderr
    assert [call[1] for call in tools.calls()] == ["version"]


@pytest.mark.parametrize(
    "signatures",
    [
        [],
        {},
        [signature(OTHER_DIGEST)],
        [signature(), signature(OTHER_DIGEST)],
        [{"critical": {"type": "other", "image": {"docker-manifest-digest": f"sha256:{DIGEST}"}}}],
    ],
    ids=["empty", "not-a-list", "other-digest", "one-other-digest", "wrong-type"],
)
def test_signature_payload_must_name_the_digest(tmp_path, keys, signatures):
    _, result = verify(tmp_path, REF, keys[0], signatures=signatures)
    assert result.returncode != 0
    assert "signature payload" in result.stderr


def test_missing_attestation_fails(tmp_path, keys):
    _, result = verify(tmp_path, REF, keys[0], attestations=[])
    assert result.returncode != 0
    assert "no SPDX attestation" in result.stderr


def _bad_statements():
    no_packages = sbom(packages=0)
    yield "other-subject", envelope(statement(OTHER_DIGEST))
    yield "extra-subject", envelope(
        statement(subject=[
            {"name": IMAGE, "digest": {"sha256": DIGEST}},
            {"name": IMAGE, "digest": {"sha256": OTHER_DIGEST}},
        ])
    )
    yield "no-subject", envelope(statement(subject=[]))
    yield "wrong-predicate-type", envelope(statement(predicateType="https://slsa.dev/provenance/v0.2"))
    yield "unknown-statement-type", envelope(statement(_type="https://example.test/Statement"))
    yield "predicate-as-string", envelope(statement(predicate=json.dumps(sbom())))
    yield "not-spdx-document", envelope(statement(predicate={**sbom(), "SPDXID": "SPDXRef-Other"}))
    yield "no-spdx-version", envelope(statement(predicate={k: v for k, v in sbom().items() if k != "spdxVersion"}))
    yield "empty-sbom", envelope(statement(predicate=no_packages))
    yield "wrong-payload-type", envelope(statement(), payload_type="application/json")
    yield "payload-not-json", envelope(b"not json")
    yield "payload-not-base64", json.dumps({"payloadType": "application/vnd.in-toto+json", "payload": "%%%"})
    yield "envelope-not-json", "{not json"
    yield "payload-missing", json.dumps({"payloadType": "application/vnd.in-toto+json"})
    yield "truncated-payload", json.dumps(
        {
            "payloadType": "application/vnd.in-toto+json",
            "payload": base64.b64encode(json.dumps(statement()).encode())[:-12].decode(),
        }
    )


@pytest.mark.parametrize("line", [line for _, line in _bad_statements()], ids=[name for name, _ in _bad_statements()])
def test_malformed_or_mismatched_attestation_fails(tmp_path, keys, line):
    _, result = verify(tmp_path, REF, keys[0], attestations=[line])
    assert result.returncode != 0
    assert "SPDX attestation is malformed" in result.stderr
    assert "Verified" not in result.stdout


@pytest.mark.parametrize("line", [line for _, line in _bad_statements()][:3], ids=["other-subject", "extra-subject", "no-subject"])
def test_one_bad_statement_beside_a_good_one_fails(tmp_path, keys, line):
    _, result = verify(tmp_path, REF, keys[0], attestations=[envelope(statement()), line])
    assert result.returncode != 0
    assert "SPDX attestation is malformed" in result.stderr


def test_wrong_arguments_fail(tmp_path, keys):
    tools = Tools(tmp_path / "tools", cosign_state())
    assert tools.run([VERIFY, REF]).returncode != 0
    assert tools.run([VERIFY, REF, keys[0], "extra"]).returncode != 0
    assert tools.calls() == []
