"""Offline stand-ins for cosign and docker used by the release tests.

The fakes model each tool's success contract (exit status and output shape),
not its cryptography. Real signing and verification are rehearsed separately
with cosign against a disposable registry.

Run the release tests from the repository root in a throwaway environment:

    uv run --no-project --with pytest --with pyyaml --with actionlint-py \
        --with shellcheck-py python -B -m pytest -q -p no:cacheprovider \
        infra/publication/tests/test_release_steps.py \
        infra/publication/tests/test_release_verify.py \
        infra/publication/tests/test_release_workflow.py

They need git, jq, tar and bash on /usr/bin or /bin, and no network, Docker,
cosign, registry or key.
"""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import sys
import hashlib
import io
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
VERIFY = REPO / "deploy" / "verify-release.sh"
STEPS = REPO / "deploy" / "release-steps.sh"
WORKFLOW = REPO / ".github" / "workflows" / "release-image.yml"

DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64
IMAGE = "ghcr.io/example/etchbi"
KEY_A = "-----BEGIN PUBLIC KEY-----\nZmFrZS1rZXktYQ==\n-----END PUBLIC KEY-----\n"
KEY_B = "-----BEGIN PUBLIC KEY-----\nZmFrZS1rZXktYg==\n-----END PUBLIC KEY-----\n"

FAKE_COSIGN = r'''
import json, os, sys
state = json.load(open(os.environ["FAKE_STATE"]))
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["cosign"] + sys.argv[1:]) + "\n")
args = sys.argv[1:]
def flag(name):
    return args[args.index(name) + 1] if name in args else None
if args[:1] == ["version"]:
    if state.get("version") is None:
        sys.exit(1)
    print(json.dumps({"gitVersion": state["version"]}))
    sys.exit(0)
if args[:1] in (["sign"], ["attest"]):
    sys.exit(0)
if args[:1] not in (["verify"], ["verify-attestation"]):
    sys.exit(2)
ref = args[-1]
if "--insecure-ignore-tlog" not in args:
    print("Error: no transparency log entry", file=sys.stderr)
    sys.exit(1)
if open(flag("--key")).read() != state["signing_key"]:
    print("Error: invalid signature when validating ASN.1 encoded signature", file=sys.stderr)
    sys.exit(1)
if "@sha256:" not in ref or ref.split("@sha256:")[1] != state["signed_digest"]:
    print("Error: no signatures found", file=sys.stderr)
    sys.exit(1)
if args[0] == "verify":
    print(json.dumps(state["signatures"]))
    sys.exit(0)
if flag("--type") != "spdxjson":
    sys.exit(2)
if not state["attestations"]:
    print("Error: none of the attestations matched the predicate type", file=sys.stderr)
    sys.exit(1)
for line in state["attestations"]:
    print(line)
'''

FAKE_DOCKER = r'''
import json, os, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["docker"] + sys.argv[1:]) + "\n")
args = sys.argv[1:]
if args[:3] == ["buildx", "imagetools", "inspect"]:
    ref = args[3]
    fmt = args[args.index("--format") + 1]
    if ref in state.get("inspect_errors", {}):
        print(state["inspect_errors"][ref], file=sys.stderr)
        sys.exit(1)
    if "SBOM" in fmt:
        print(json.dumps(state["sbom"]))
        sys.exit(0)
    if "@sha256:" in ref:
        print(ref.split("@", 1)[1])
        sys.exit(0)
    if ref in state["tags"]:
        print(state["tags"][ref])
        sys.exit(0)
    print("ERROR: " + ref + ": not found", file=sys.stderr)
    sys.exit(1)
if args[:3] == ["buildx", "imagetools", "create"]:
    if "--prefer-index=false" not in args:
        sys.exit(2)
    if state.get("create_fails"):
        sys.exit(1)
    target = args[args.index("--tag") + 1]
    source = args[-1]
    state.get("inspect_errors", {}).pop(target, None)
    state["tags"][target] = state.get("create_digest") or source.split("@", 1)[1]
    json.dump(state, open(path, "w"))
    sys.exit(0)
sys.exit(2)
'''


class Tools:
    """A temporary bin directory holding fake cosign and docker."""

    def __init__(self, root: Path, state: dict):
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir(parents=True)
        self.state_path = root / "state.json"
        self.log_path = root / "calls.log"
        self.log_path.write_text("")
        self.write_state(state)
        for name, body in (("cosign", FAKE_COSIGN), ("docker", FAKE_DOCKER)):
            tool = self.bin / name
            tool.write_text(f"#!{sys.executable} -I\n{body}")
            tool.chmod(tool.stat().st_mode | stat.S_IXUSR)

    def write_state(self, state: dict) -> None:
        self.state_path.write_text(json.dumps(state))

    def state(self) -> dict:
        return json.loads(self.state_path.read_text())

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log_path.read_text().splitlines()]

    def env(self, **extra: str) -> dict:
        env = {
            "PATH": f"{self.bin}{os.pathsep}/usr/bin:/bin",
            "FAKE_STATE": str(self.state_path),
            "FAKE_LOG": str(self.log_path),
            "HOME": str(self.root),
            "LC_ALL": "C",
        }
        env.update(extra)
        return env

    def run(self, args: list, cwd: Path | None = None, **extra: str):
        return subprocess.run(
            [str(a) for a in args],
            cwd=cwd,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            timeout=60,
        )


def sbom(packages: int = 1) -> dict:
    return {
        "spdxVersion": "SPDX-2.3",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "sbom",
        "packages": [{"SPDXID": f"SPDXRef-Package-{i}", "name": f"p{i}"} for i in range(packages)],
    }


def statement(digest: str = DIGEST, **changes) -> dict:
    body = {
        "_type": "https://in-toto.io/Statement/v0.1",
        "predicateType": "https://spdx.dev/Document",
        "subject": [{"name": IMAGE, "digest": {"sha256": digest}}],
        "predicate": sbom(),
    }
    body.update(changes)
    return body


def envelope(body, payload_type: str = "application/vnd.in-toto+json") -> str:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return json.dumps(
        {
            "payloadType": payload_type,
            "payload": base64.b64encode(raw).decode(),
            "signatures": [{"keyid": "", "sig": "c2ln"}],
        }
    )


def signature(digest: str = DIGEST) -> dict:
    return {
        "critical": {
            "identity": {"docker-reference": IMAGE},
            "image": {"docker-manifest-digest": f"sha256:{digest}"},
            "type": "cosign container image signature",
        },
        "optional": None,
    }


def cosign_state(**changes) -> dict:
    state = {
        "version": "v2.5.3",
        "signing_key": KEY_A,
        "signed_digest": DIGEST,
        "signatures": [signature()],
        "attestations": [envelope(statement())],
    }
    state.update(changes)
    return state


def oci_archive(path: Path, predicate_types: list[str], root_media_type: str | None = None) -> None:
    """Write a BuildKit-shaped OCI archive with one image and its attestations."""
    blobs: dict[str, bytes] = {}

    def add(obj: dict) -> str:
        data = json.dumps(obj).encode()
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return digest

    image = add({"mediaType": "application/vnd.oci.image.manifest.v1+json", "layers": []})
    manifests = [
        {
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "digest": image,
            "platform": {"os": "linux", "architecture": "amd64"},
        }
    ]
    for predicate in predicate_types:
        attestation = add(
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "layers": [
                    {
                        "mediaType": "application/vnd.in-toto+json",
                        "digest": "sha256:" + "c" * 64,
                        "annotations": {"in-toto.io/predicate-type": predicate},
                    }
                ],
            }
        )
        manifests.append(
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": attestation,
                "annotations": {
                    "vnd.docker.reference.type": "attestation-manifest",
                    "vnd.docker.reference.digest": image,
                },
            }
        )
    index = add({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": manifests})
    root = {
        "schemaVersion": 2,
        "manifests": [
            {"mediaType": root_media_type or "application/vnd.oci.image.index.v1+json", "digest": index}
        ],
    }
    with tarfile.open(path, "w") as tar:
        def put(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        put("oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
        put("index.json", json.dumps(root).encode())
        for digest, data in blobs.items():
            put(f"blobs/sha256/{digest.split(':')[1]}", data)
