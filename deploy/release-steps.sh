#!/usr/bin/env bash
# Release workflow steps, kept out of YAML so they can be tested offline.
# See deploy/release-verification.md for the policy they implement.
#
#   release-steps.sh plan
#       Classify the triggering event and ref. Reads EVENT_NAME, GIT_REF,
#       GIT_SHA, DEFAULT_BRANCH and IMAGE from the environment and runs in a
#       full clone. Prints key=value lines for $GITHUB_OUTPUT.
#   release-steps.sh check-oci-sbom OCI_TAR
#       Require an SPDX SBOM attestation in a BuildKit OCI archive.
#   release-steps.sh promote IMAGE DIGEST VERSION [MOVING_TAG...]
#       Point release tags at an already verified digest without rebuilding.
#       VERSION is never moved once it exists; moving tags are.
set -euo pipefail

die() {
  printf 'release-steps: %s\n' "$*" >&2
  exit 1
}

num='(0|[1-9][0-9]*)'
pre_id='(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)'
stable_re="^v${num}\\.${num}\\.${num}\$"
prerelease_re="^v${num}\\.${num}\\.${num}-${pre_id}(\\.${pre_id})*\$"
image_re='^[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]+)?(/[a-z0-9]+([._-][a-z0-9]+)*)+$'
tag_re='^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$'
digest_re='^sha256:[0-9a-f]{64}$'

# Print stable version tags reachable from the default branch, without the v, highest first.
stable_versions() {
  local tag
  git tag --merged "refs/remotes/origin/$1" --list 'v*' | while IFS= read -r tag; do
    if [[ $tag =~ $stable_re ]]; then
      printf '%s\n' "${tag#v}"
    fi
  done | sort -t . -k 1,1nr -k 2,2nr -k 3,3nr
}

plan() {
  local event=${EVENT_NAME:?EVENT_NAME is required}
  local ref=${GIT_REF:?GIT_REF is required}
  local sha=${GIT_SHA:?GIT_SHA is required}
  local branch=${DEFAULT_BRANCH:?DEFAULT_BRANCH is required}
  local image
  image=$(printf '%s' "${IMAGE:?IMAGE is required}" | tr '[:upper:]' '[:lower:]')
  [[ $image =~ $image_re ]] || die "invalid image repository: $image"
  [[ $sha =~ ^[0-9a-f]{40}$ ]] || die "invalid commit: $sha"

  case $event in
    workflow_dispatch)
      # A manual run only proves the image builds. It never signs, pushes or
      # moves a tag, whatever ref it was started on.
      printf 'mode=build-only\nimage=%s\n' "$image"
      printf 'Manual run on %s: build check only, nothing is published.\n' "$ref" >&2
      return
      ;;
    push) ;;
    *) die "unsupported event: $event" ;;
  esac

  case $ref in
    refs/tags/*) ;;
    *) die "only version tags are released; $ref is not a tag" ;;
  esac
  local tag=${ref#refs/tags/}
  local channel
  if [[ $tag =~ $stable_re ]]; then
    channel=stable
  elif [[ $tag =~ $prerelease_re ]]; then
    channel=prerelease
  else
    die "tag $tag is not vMAJOR.MINOR.PATCH or vMAJOR.MINOR.PATCH-PRERELEASE"
  fi
  local version=${tag#v}
  [[ $version =~ $tag_re ]] || die "version $version is not a valid image tag"

  local tagged
  tagged=$(git rev-parse --verify --quiet "refs/tags/$tag^{commit}") \
    || die "tag $tag is not in this clone"
  [[ $tagged == "$sha" ]] || die "tag $tag points to $tagged, not the triggering commit $sha"
  git rev-parse --verify --quiet "refs/remotes/origin/$branch^{commit}" > /dev/null \
    || die "default branch origin/$branch is not in this clone"
  git merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch" \
    || die "tag $tag is not on the default branch $branch"

  local moving=()
  if [[ $channel == stable ]]; then
    local minor=${version%.*}
    local versions highest highest_in_minor
    versions=$(stable_versions "$branch")
    highest=$(awk 'NR == 1 { print; exit }' <<< "$versions")
    highest_in_minor=$(awk -v minor="$minor" \
      '{ line = $0; sub(/\.[^.]*$/, "", line) } line == minor { print; exit }' <<< "$versions")
    if [[ $highest_in_minor == "$version" ]]; then moving+=("$minor"); fi
    if [[ $highest == "$version" ]]; then moving+=(latest); fi
  fi

  printf 'mode=release\nimage=%s\nversion=%s\nchannel=%s\n' "$image" "$version" "$channel"
  printf 'moving_tags=%s\n' "${moving[*]:-}"
  printf 'Release %s (%s) of %s; tags: %s %s\n' \
    "$version" "$channel" "$sha" "$version" "${moving[*]:-}" >&2
}

work=
cleanup() {
  if [[ -n $work ]]; then rm -rf "$work"; fi
}
trap cleanup EXIT

blob() {
  local digest=$1
  [[ $digest =~ $digest_re ]] || die "invalid digest in archive: $digest"
  local path="$work/blobs/sha256/${digest#sha256:}"
  [[ -f $path ]] || die "archive is missing blob $digest"
  cat "$path"
}

check_oci_sbom() {
  local archive=${1:?OCI archive required}
  [[ -f $archive ]] || die "no OCI archive at $archive"
  work=$(mktemp -d)
  tar -xf "$archive" -C "$work" index.json blobs 2> /dev/null \
    || die "$archive is not an OCI archive"
  local root index attestations att manifest found=0
  root=$(jq -er '.manifests | if length == 1 then .[0] else error("expected one root") end
    | select(.mediaType == "application/vnd.oci.image.index.v1+json") | .digest' \
    "$work/index.json") || die "archive root is not a single image index"
  index=$(blob "$root") || exit 1
  attestations=$(jq -er '.manifests[]
      | select(.annotations["vnd.docker.reference.type"] == "attestation-manifest")
      | .digest' <<< "$index") || die "archive has no attestation manifest"
  for att in $attestations; do
    manifest=$(blob "$att") || exit 1
    if jq -e 'any(.layers[]?;
        .annotations["in-toto.io/predicate-type"] == "https://spdx.dev/Document")' \
        <<< "$manifest" > /dev/null; then
      found=1
    fi
  done
  [[ $found == 1 ]] || die "archive has no SPDX SBOM attestation"
  printf 'SPDX SBOM attestation present in %s\n' "$archive" >&2
}

# Print the digest a tag points to. Exit 3 when the registry reports that the
# tag does not exist; fail on any other registry error.
tag_digest() {
  local ref=$1 out err status=0
  err=$(mktemp)
  out=$(docker buildx imagetools inspect "$ref" --format '{{ .Manifest.Digest }}' 2> "$err") \
    || status=$?
  if [[ $status == 0 ]]; then
    rm -f "$err"
    [[ $out =~ $digest_re ]] || die "unexpected digest for $ref: $out"
    printf '%s\n' "$out"
    return 0
  fi
  if grep -E -i -q 'not found|manifest unknown|MANIFEST_UNKNOWN' "$err"; then
    rm -f "$err"
    return 3
  fi
  cat "$err" >&2
  rm -f "$err"
  die "could not read $ref"
}

point_tag() {
  local image=$1 digest=$2 tag=$3 actual
  docker buildx imagetools create --prefer-index=false --tag "$image:$tag" "$image@$digest" \
    || die "could not tag $image:$tag"
  actual=$(tag_digest "$image:$tag") || die "$image:$tag is missing after tagging"
  [[ $actual == "$digest" ]] || die "$image:$tag points to $actual, expected $digest"
  printf 'Tagged %s:%s -> %s\n' "$image" "$tag" "$digest" >&2
}

promote() {
  (( $# >= 3 )) || die "usage: promote IMAGE DIGEST VERSION [MOVING_TAG...]"
  local image=$1 digest=$2 version=$3
  shift 3
  [[ $image =~ $image_re ]] || die "invalid image repository: $image"
  [[ $digest =~ $digest_re ]] || die "invalid digest: $digest"
  local tag
  for tag in "$version" "$@"; do
    [[ $tag =~ $tag_re ]] || die "invalid tag: $tag"
    [[ $tag != candidate-* ]] || die "refusing to promote to candidate tag $tag"
  done

  # The exact version tag is written once. A rerun builds a new digest, so it
  # stops here instead of silently replacing what was released.
  local existing status=0
  existing=$(tag_digest "$image:$version") || status=$?
  if [[ $status == 0 ]]; then
    [[ $existing == "$digest" ]] \
      || die "$image:$version already points to $existing; release a new version instead"
    printf '%s:%s already points to %s\n' "$image" "$version" "$digest" >&2
  elif [[ $status == 3 ]]; then
    point_tag "$image" "$digest" "$version"
  else
    exit "$status"
  fi
  for tag in "$@"; do
    point_tag "$image" "$digest" "$tag"
  done
}

command=${1:-}
[[ -n $command ]] && shift
case $command in
  plan) plan "$@" ;;
  check-oci-sbom) check_oci_sbom "$@" ;;
  promote) promote "$@" ;;
  *) die "usage: release-steps.sh plan | check-oci-sbom OCI_TAR | promote IMAGE DIGEST VERSION [TAG...]" ;;
esac
