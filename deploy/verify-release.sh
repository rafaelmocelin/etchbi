#!/usr/bin/env bash
# Verify an EtchBI release image before running it.
#
#   deploy/verify-release.sh REGISTRY/REPOSITORY@sha256:DIGEST PUBLIC_KEY_FILE
#
# Passes only when, for exactly that digest:
#   1. a cosign signature verifies against the trusted public key, and
#   2. every SPDX attestation that verifies against the same key is an in-toto
#      statement whose subject is that digest and whose predicate is an SPDX
#      JSON document. At least one must exist.
#
# Requires cosign 2.x and jq. Releases are signed without a transparency log,
# so the public key you obtained independently is the only trust root. See
# deploy/release-verification.md.
set -euo pipefail

die() {
  printf 'verify-release: %s\n' "$*" >&2
  exit 1
}

(( $# == 2 )) || die "usage: verify-release.sh REGISTRY/REPOSITORY@sha256:DIGEST PUBLIC_KEY_FILE"
ref=$1
key=$2

command -v cosign > /dev/null || die "cosign 2.x is required"
command -v jq > /dev/null || die "jq is required"

# A tag can be moved after verification. Only a digest pins what you run.
[[ $ref == *@sha256:* ]] || die "use a digest reference (name@sha256:...), not a tag: $ref"
repo=${ref%@sha256:*}
digest=${ref##*@sha256:}
[[ $digest =~ ^[0-9a-f]{64}$ ]] || die "invalid sha256 digest in $ref"
[[ ${repo##*/} != *:* ]] || die "remove the tag and keep only the digest: $ref"
[[ $repo =~ ^[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]+)?(/[a-z0-9]+([._-][a-z0-9]+)*)+$ ]] \
  || die "invalid repository name: $repo"

[[ -f $key && -r $key ]] || die "public key file not readable: $key"
if grep -q 'PRIVATE KEY' "$key"; then die "$key holds a private key; pass the public key"; fi
grep -q -e '-----BEGIN PUBLIC KEY-----' "$key" || die "$key is not a PEM public key"

version=$(cosign version --json 2> /dev/null | jq -r '.gitVersion // empty') || version=
[[ $version == v2.* ]] || die "cosign 2.x is required, found ${version:-an unknown version}"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Releases carry no transparency-log entry, so skip that lookup explicitly.
cosign verify --key "$key" --insecure-ignore-tlog --output json "$ref" > "$work/signatures.json" \
  || die "no signature on $ref verifies with $key"
jq -e --arg digest "sha256:$digest" '
  type == "array" and length > 0 and all(.[];
    .critical.type == "cosign container image signature"
    and .critical.image["docker-manifest-digest"] == $digest)
' "$work/signatures.json" > /dev/null \
  || die "verified signature payload does not name sha256:$digest"

cosign verify-attestation --key "$key" --insecure-ignore-tlog --type spdxjson "$ref" \
  > "$work/attestations.jsonl" \
  || die "no SPDX attestation on $ref verifies with $key"
jq -e -s --arg digest "$digest" '
  def statement:
    select(.payloadType == "application/vnd.in-toto+json")
    | .payload | @base64d | fromjson;
  def valid:
    (._type == "https://in-toto.io/Statement/v0.1" or ._type == "https://in-toto.io/Statement/v1")
    and .predicateType == "https://spdx.dev/Document"
    and (.subject | type == "array" and length > 0)
    and all(.subject[]; .digest.sha256 == $digest)
    and (.predicate | type == "object"
      and .SPDXID == "SPDXRef-DOCUMENT"
      and (.spdxVersion | type == "string" and startswith("SPDX-"))
      and (.packages | type == "array" and length > 0));
  length > 0
  and all(.[]; .payloadType == "application/vnd.in-toto+json")
  and all(.[]; statement | valid)
' "$work/attestations.jsonl" > /dev/null 2>&1 \
  || die "SPDX attestation is malformed or names a different digest than sha256:$digest"

printf 'Verified %s: signature and SPDX SBOM attestation match the trusted key.\n' "$ref"
