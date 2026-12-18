# Release image verification

Each EtchBI release is a container image that the release workflow signed and
attested. Verify it **by digest** with the project's public key before you run
it. A tag such as `latest` or `0.1.0` is only a pointer, and a registry can move
it after you check it.

## Supported platform

Each release is an OCI index with native **`linux/amd64` and `linux/arm64`** images.
Docker selects the host platform automatically, including on Apple Silicon.
Set `ETCHBI_PLATFORM` only to override that choice.
You can also build from source for your own platform. That build is not
signed, and you cannot verify it this way.

## Verify a release

You need:

- `cosign` 2.x. The workflow signs with v2.5.3. The script refuses other
  major versions.
- `jq` and `bash`.
- The project's cosign public key (`cosign.pub`), obtained from the channel
  named in the release announcement. Do not take it from the registry or from
  the same place as the image. That key is the only trust anchor.
- The image digest from the release notes.

```sh
REF='ghcr.io/rafaelmocelin/etchbi@sha256:<64-hex digest from the release notes>'
deploy/verify-release.sh "$REF" cosign.pub
```

It prints `Verified ...` and exits 0 only when all checks pass. Then run
exactly that index digest with the matching install stack.

```sh
export ETCHBI_IMAGE="$REF"
docker compose -f deploy/docker-compose.yml pull --policy always api
docker compose -f deploy/docker-compose.yml up -d --no-build
```

Save `ETCHBI_IMAGE` in `deploy/.env` to reuse it after closing the terminal. Remove it before building from source. The database uses the native platform.

### What is checked

| Check | Passes when |
|---|---|
| Reference | It is `registry/repository@sha256:<64 hex>` with no tag. Tags are refused. |
| Key file | It is a readable PEM public key. Private keys are refused. |
| Signature | `cosign verify --key cosign.pub --insecure-ignore-tlog` finds a signature for that digest, and every verified payload names that digest as a `cosign container image signature`. |
| SBOM attestation | `cosign verify-attestation --type spdxjson` with the same key finds at least one attestation. **Every** attestation it returns is an in-toto statement (v0.1 or v1) with predicate type `https://spdx.dev/Document`. All of its subjects equal the digest. Its predicate is an SPDX JSON document (`SPDXID` `SPDXRef-DOCUMENT`, an `SPDX-` version, at least one package). |

Any failure stops the script with a non-zero exit. Malformed, missing or
mismatched attestations fail.

### What is not checked

- **Publication.** The workflow signs a candidate before it promotes tags.
  A candidate can pass verification even when promotion later fails. Match
  the digest to the release announcement you trust before installing.
  The signature alone does not establish a version or a source revision.
- **Transparency log and timestamps.** Releases are signed without uploading
  to a public transparency log. Verification therefore cannot show when the
  signature was made or prove that it was publicly logged. It shows only that
  the holder of the private key signed this digest.
- **Build provenance.** The image index also carries BuildKit's minimal
  provenance attestation (`mode=min`) and its own SBOM. Both are covered by the
  signed index digest, but the script does not interpret them. No SLSA
  provenance is signed or verified.
- **Repository name.** The signature binds the digest, not the registry path.
  A copy mirrored to another registry verifies if the cosign signature and
  attestation are mirrored with it.
- **Platform manifests.** Only the index digest is signed. Pull and run the
  index digest, not the digest of a per-platform manifest inside it.
- **Contents.** A valid signature shows where the image came from. It does not
  show that the image is free of vulnerabilities. The SBOM lists what the image
  contains so that you can check it yourself.

## How releases are made

`.github/workflows/release-image.yml` reads the event and ref in a `plan` job.
Version pushes share a [release queue](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).
Each run fetches tags after the previous release finishes so a slower build
cannot move `latest` back to an older version. Manual checks run separately.
Push one version at a time. GitHub keeps one pending release by default.
A third push can replace the pending run. Check each version has a completed
run and rerun any skipped version before announcing it.
That job has read-only access. The policy is in `deploy/release-steps.sh plan`.

| Trigger | Result |
|---|---|
| Manual run (`workflow_dispatch`) on any branch or tag | Builds the image and SBOM into a local OCI archive and checks that it holds an SPDX attestation. It does not log in, sign or push, and it never moves a tag. |
| Push of `vMAJOR.MINOR.PATCH` on the default branch | Publishes `MAJOR.MINOR.PATCH`. Moves `MAJOR.MINOR` only when this is the highest patch of that line, and `latest` only when it is the highest stable version reachable from the default branch. |
| Push of `vMAJOR.MINOR.PATCH-PRERELEASE` on the default branch, with SemVer identifiers such as `-rc.1` | Publishes only `MAJOR.MINOR.PATCH-PRERELEASE`. |
| Any other `v*` tag, such as `v1.2`, `v01.2.3` or build metadata `+...` | The plan fails before any build or registry access. |
| Version tag on a commit outside the default branch | The plan fails. |
| Branch push, pull request or any other event | The workflow is not triggered. If it were, the plan would refuse it. |

A release run then works in this order, in the `release` environment:

1. Check that the signing key, password and public key are configured.
2. Build `linux/amd64` and `linux/arm64` with no shared build cache and fresh base images. Push
   it only under `candidate-<run id>-<attempt>`, with a BuildKit SPDX SBOM per platform.
   Cosign stores signatures in the registry next to the image, so the image
   is pushed before it is signed.
3. Validate both SBOMs and sign the image index digest. Attest each platform’s SBOM against that digest as a separate `spdxjson` predicate.
   Neither step uploads to a transparency log.
4. Run `deploy/verify-release.sh` against the digest with the configured public
   key. This is the same check that consumers run.
5. Promote the verified digest with `deploy/release-steps.sh promote`. It
   copies tags without rebuilding (`docker buildx imagetools create
   --prefer-index=false`) and confirms that each tag resolves to the same
   digest. The exact version tag is written once. If it already points to a
   different digest, the run stops.

### Failure and recovery

- A failure before step 5 leaves only the candidate tag and its signatures.
  The candidate tag does not carry a release tag. Delete it according to your
  registry policy.
- A failure during step 5 can leave some tags moved and not others. Each
  promoted tag points to the verified digest. Rerunning the workflow builds a
  new digest, and the immutable version tag check stops it. To finish a
  partial promotion, a maintainer runs
  `deploy/release-steps.sh promote IMAGE DIGEST VERSION [MAJOR.MINOR] [latest]`
  locally with the original digest from the run summary. For a corrected
  build, tag a new patch version instead.

## Maintainer setup

The workflow relies on these repository settings. They are not stored in the
workflow file.

- **`release` environment.** Store the encrypted cosign private key as the
  environment secret `COSIGN_PRIVATE_KEY`, its password as `COSIGN_PASSWORD`
  and the matching public key as the environment variable `COSIGN_PUBLIC_KEY`.
  Do not store them as repository-wide secrets. Restrict deployments to tags
  matching `v*`. Add required reviewers if a second person should approve each
  release. GitHub creates an unprotected environment the first time a job
  names it, so configure it before the first tag.
- **Tag rules.** Restrict creation of `v*` tags to maintainers, and block
  updating or deleting them.
- **Packages.** Workflows need permission to write packages. The image package
  must be public for anonymous installs.
- **Workflow changes.** Review changes to `.github/workflows/` and `deploy/`
  as carefully as changes to the key. Whoever can change the workflow on the
  default branch can change what is signed.
- **Key custody and rotation.** Keep the private key offline apart from the
  environment secret. Publish the public key through a channel that is
  independent of the registry. On rotation, publish the new key through the
  same channel before the next release. Images signed with the old key
  verify only with the old key.
- **Pages workflow variable.** `.github/workflows/pages.yml` reads the
  public key from the **repository-level** variable `COSIGN_PUBLIC_KEY` (not
  the `release` environment) when staging `cosign.pub` for GitHub Pages. Set
  that repository variable to the same PEM public key (never the private key)
  if you want Pages to serve `cosign.pub`.
- **One-command installer.** After promotion, set the optional repository
  variables `ETCHBI_RELEASE_VERSION` (such as `v0.2.0`) and
  `ETCHBI_RELEASE_DIGEST` (the index `sha256:` digest). Run Pages to publish
  `latest.env` and checksums. The `workflow_dispatch` inputs `release_version`
  and `release_digest` override their respective defaults for one run. Supply
  both values or omit both. Without them the installer requires `--image`.
  The installer trusts Pages for the scripts, checksums and public key.
  For independent verification, follow the manual steps above.
- **Multi-platform attestation note.** `release-image.yml` verifies and
  attaches separate `linux/amd64` and `linux/arm64` SPDX attestations to the
  multi-arch index digest. `deploy/verify-release.sh` verifies every present
  SPDX attestation on that digest and requires at least one; independent
  verification that both distinct platform attestations remain attached should
  be exercised during the hosted release rehearsal before `v0.1.0`.

## Rehearsing a release

Rehearse without the production key and without the public registry:

- **Locally**, push a build to a disposable local registry. Sign and attest it
  with a temporary key pair, using `--tlog-upload=false`. Then run
  `deploy/verify-release.sh` with the matching public key, with an unrelated
  key, and with a tag in place of the digest. Only the first must pass.
  Delete the registry and the keys afterwards.
- **Hosted**, in a private fork, configure a `release` environment with a
  rehearsal-only key, then push a prerelease tag such as `v0.0.0-rc.1`. Only
  that tag is published, and `latest` does not move. Never reuse a rehearsal
  key for production.

## Image dependencies

The runtime image installs hashed artifacts exported from `backend/uv.lock`
with pinned uv 0.11.8. The export omits the project and its direct development
tools (mypy, pytest, pytest-asyncio and ruff). Update that omission list if
those dependencies change. The Python dependency audit covers the lockfile.
The image SBOM records the artifacts actually installed.

References: [Docker SBOM attestations](https://docs.docker.com/build/metadata/attestations/sbom/),
[Docker imagetools create](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/),
[Sigstore verification](https://docs.sigstore.dev/cosign/verifying/verify/).
