"""deploy/release-steps.sh: ref classification, SBOM check and promotion."""

from __future__ import annotations

import subprocess

import pytest

from release_fakes import DIGEST, IMAGE, OTHER_DIGEST, STEPS, Tools, oci_archive

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Release test",
    "GIT_AUTHOR_EMAIL": "release@example.test",
    "GIT_COMMITTER_NAME": "Release test",
    "GIT_COMMITTER_EMAIL": "release@example.test",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


class Clone:
    """A full clone as the plan job sees it: tags, history, origin/main."""

    def __init__(self, root, tools: Tools):
        self.path = root / "clone"
        self.tools = tools
        self.path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.main = self.commit("main")
        self.git("update-ref", "refs/remotes/origin/main", self.main)

    def git(self, *args):
        result = self.tools.run(["git", *args], cwd=self.path, **GIT_ENV)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def tag(self, *names, at=None):
        for name in names:
            self.git("tag", name, at or self.main)

    def plan(self, ref, event="push", sha=None, image="ghcr.io/Example/etchbi"):
        return self.tools.run(
            [STEPS, "plan"],
            cwd=self.path,
            EVENT_NAME=event,
            GIT_REF=ref,
            GIT_SHA=sha or self.main,
            DEFAULT_BRANCH="main",
            IMAGE=image,
            **GIT_ENV,
        )


def outputs(result):
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


@pytest.fixture
def clone(tmp_path):
    return Clone(tmp_path, Tools(tmp_path / "tools", {}))


# Manual runs ------------------------------------------------------------


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/feature", "refs/tags/v1.2.3", "refs/tags/junk"])
def test_manual_run_only_builds_on_any_ref(clone, ref):
    clone.tag("v1.2.3")
    out = outputs(clone.plan(ref, event="workflow_dispatch"))
    assert out == {"mode": "build-only", "image": "ghcr.io/example/etchbi"}


# Pushes that must not release ---------------------------------------------


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/v1.2.3", "refs/pull/1/merge"])
def test_branch_push_is_rejected(clone, ref):
    result = clone.plan(ref)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "not a tag" in result.stderr


@pytest.mark.parametrize("event", ["pull_request", "pull_request_target", "schedule", "workflow_run", "release"])
def test_other_events_are_rejected(clone, event):
    clone.tag("v1.2.3")
    result = clone.plan("refs/tags/v1.2.3", event=event)
    assert result.returncode != 0
    assert result.stdout == ""


@pytest.mark.parametrize(
    "tag",
    [
        "v1",
        "v1.2",
        "v1.2.3.4",
        "v01.2.3",
        "v1.02.3",
        "v1.2.03",
        "1.2.3",
        "V1.2.3",
        "vfoo",
        "v1.2.3-",
        "v1.2.3-rc.1.x.01",
        "v1.2.3-rc.01",
        "v1.2.3+build.5",
        "v1.2.3-rc.1+build.5",
        "v1.2.3_rc1",
        "v1.2.3-rc_1",
        "v-1.2.3",
        "latest",
        "v1.2.3-" + "a" * 130,
    ],
)
def test_invalid_tags_are_rejected(clone, tag):
    clone.tag(tag)
    result = clone.plan(f"refs/tags/{tag}")
    assert result.returncode != 0
    assert result.stdout == ""


def test_ineligible_tags_do_not_freeze_moving_tags(clone):
    clone.git("tag", "-a", "v0.2.0", "-m", "annotated release", clone.main)
    unpublished = clone.commit("not yet on origin/main")
    clone.tag("v0.2.8", "v9.0.0", at=unpublished)
    out = outputs(clone.plan("refs/tags/v0.2.0"))
    assert out["moving_tags"] == "0.2 latest"


def test_tag_off_the_default_branch_is_rejected(clone):
    clone.git("checkout", "-q", "-b", "side")
    side = clone.commit("side")
    clone.tag("v1.2.3", at=side)
    result = clone.plan("refs/tags/v1.2.3", sha=side)
    assert result.returncode != 0
    assert "not on the default branch" in result.stderr


def test_tag_must_point_at_the_triggering_commit(clone):
    later = clone.commit("later")
    clone.git("update-ref", "refs/remotes/origin/main", later)
    clone.tag("v1.2.3")
    result = clone.plan("refs/tags/v1.2.3", sha=later)
    assert result.returncode != 0
    assert "not the triggering commit" in result.stderr


def test_missing_default_branch_is_rejected(clone):
    clone.git("update-ref", "-d", "refs/remotes/origin/main")
    clone.tag("v1.2.3")
    result = clone.plan("refs/tags/v1.2.3")
    assert result.returncode != 0


def test_missing_tag_is_rejected(clone):
    result = clone.plan("refs/tags/v1.2.3")
    assert result.returncode != 0


@pytest.mark.parametrize("image", ["ghcr.io/example/etch bi", "ghcr.io/example/etchbi:1", "etchbi", "ghcr.io//etchbi"])
def test_invalid_image_is_rejected(clone, image):
    clone.tag("v1.2.3")
    assert clone.plan("refs/tags/v1.2.3", image=image).returncode != 0


# Releases -----------------------------------------------------------------


def test_first_stable_release_moves_minor_and_latest(clone):
    clone.tag("v0.1.0")
    out = outputs(clone.plan("refs/tags/v0.1.0"))
    assert out == {
        "mode": "release",
        "image": "ghcr.io/example/etchbi",
        "version": "0.1.0",
        "channel": "stable",
        "moving_tags": "0.1 latest",
    }


def test_prerelease_publishes_only_its_own_tag(clone):
    clone.tag("v0.1.0", "v0.2.0-rc.1")
    out = outputs(clone.plan("refs/tags/v0.2.0-rc.1"))
    assert out["channel"] == "prerelease"
    assert out["version"] == "0.2.0-rc.1"
    assert out["moving_tags"] == ""


@pytest.mark.parametrize("tag", ["v1.0.0-alpha", "v1.0.0-0.3.7", "v1.0.0-x.7.z.92", "v1.0.0-x-y-z.--", "v1.0.0-rc.1"])
def test_semver_prereleases_are_accepted(clone, tag):
    clone.tag(tag)
    assert outputs(clone.plan(f"refs/tags/{tag}"))["channel"] == "prerelease"


def test_backport_does_not_move_latest(clone):
    clone.tag("v0.1.0", "v0.2.0", "v0.1.1")
    assert outputs(clone.plan("refs/tags/v0.1.1"))["moving_tags"] == "0.1"


def test_older_patch_moves_nothing(clone):
    clone.tag("v0.1.0", "v0.1.2", "v0.1.1")
    assert outputs(clone.plan("refs/tags/v0.1.1"))["moving_tags"] == ""


def test_versions_compare_numerically(clone):
    clone.tag("v0.9.0", "v0.10.0", "v0.10.9", "v0.10.10")
    assert outputs(clone.plan("refs/tags/v0.10.10"))["moving_tags"] == "0.10 latest"


def test_prereleases_and_invalid_tags_do_not_block_latest(clone):
    clone.tag("v0.1.0", "v9.0.0-rc.1", "v10", "v99.0.0+meta")
    assert outputs(clone.plan("refs/tags/v0.1.0"))["moving_tags"] == "0.1 latest"


def test_release_from_an_earlier_default_branch_commit(clone):
    clone.tag("v0.1.0")
    later = clone.commit("later")
    clone.git("update-ref", "refs/remotes/origin/main", later)
    assert outputs(clone.plan("refs/tags/v0.1.0"))["version"] == "0.1.0"


# SBOM check on the manual build -----------------------------------------------


def test_oci_archive_with_spdx_attestation_passes(tmp_path):
    tools = Tools(tmp_path / "tools", {})
    archive = tmp_path / "image.oci.tar"
    oci_archive(archive, ["https://slsa.dev/provenance/v0.2", "https://spdx.dev/Document"])
    result = tools.run([STEPS, "check-oci-sbom", archive])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "predicates, root",
    [
        ([], None),
        (["https://slsa.dev/provenance/v0.2"], None),
        (["https://spdx.dev/Document"], "application/vnd.oci.image.manifest.v1+json"),
    ],
    ids=["no-attestations", "provenance-only", "root-not-index"],
)
def test_oci_archive_without_spdx_attestation_fails(tmp_path, predicates, root):
    tools = Tools(tmp_path / "tools", {})
    archive = tmp_path / "image.oci.tar"
    oci_archive(archive, predicates, root)
    result = tools.run([STEPS, "check-oci-sbom", archive])
    assert result.returncode != 0


def test_non_archive_fails(tmp_path):
    tools = Tools(tmp_path / "tools", {})
    junk = tmp_path / "junk.tar"
    junk.write_text("not a tar")
    assert tools.run([STEPS, "check-oci-sbom", junk]).returncode != 0
    assert tools.run([STEPS, "check-oci-sbom", tmp_path / "absent.tar"]).returncode != 0


# Promotion ----------------------------------------------------------------

SOURCE = f"sha256:{DIGEST}"


def promote(tmp_path, tags=None, *args, **state):
    tools = Tools(tmp_path / "tools", {"tags": dict(tags or {}), **state})
    return tools, tools.run([STEPS, "promote", *args])


def created(tools):
    return [call[call.index("--tag") + 1] for call in tools.calls() if call[1:4] == ["buildx", "imagetools", "create"]]


def test_promotion_points_every_tag_at_the_verified_digest(tmp_path):
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0", "0.2", "latest")
    assert result.returncode == 0, result.stderr
    assert created(tools) == [f"{IMAGE}:0.2.0", f"{IMAGE}:0.2", f"{IMAGE}:latest"]
    for call in tools.calls():
        if call[1:4] == ["buildx", "imagetools", "create"]:
            assert call[-1] == f"{IMAGE}@{SOURCE}"
    assert set(tools.state()["tags"].values()) == {SOURCE}


def test_promotion_moves_existing_moving_tags(tmp_path):
    old = {f"{IMAGE}:0.1": f"sha256:{OTHER_DIGEST}", f"{IMAGE}:latest": f"sha256:{OTHER_DIGEST}"}
    tools, result = promote(tmp_path, old, IMAGE, SOURCE, "0.1.1", "0.1", "latest")
    assert result.returncode == 0, result.stderr
    assert tools.state()["tags"][f"{IMAGE}:latest"] == SOURCE


def test_prerelease_promotion_creates_only_the_version(tmp_path):
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0-rc.1")
    assert result.returncode == 0, result.stderr
    assert created(tools) == [f"{IMAGE}:0.2.0-rc.1"]


def test_existing_version_with_another_digest_is_never_overwritten(tmp_path):
    existing = {f"{IMAGE}:0.2.0": f"sha256:{OTHER_DIGEST}"}
    tools, result = promote(tmp_path, existing, IMAGE, SOURCE, "0.2.0", "0.2", "latest")
    assert result.returncode != 0
    assert "already points to" in result.stderr
    assert created(tools) == []
    assert tools.state()["tags"] == existing


def test_existing_version_with_the_same_digest_is_kept(tmp_path):
    existing = {f"{IMAGE}:0.2.0": SOURCE}
    tools, result = promote(tmp_path, existing, IMAGE, SOURCE, "0.2.0", "latest")
    assert result.returncode == 0, result.stderr
    assert created(tools) == [f"{IMAGE}:latest"]


def test_registry_error_fails_closed(tmp_path):
    errors = {f"{IMAGE}:0.2.0": "ERROR: unexpected status 500 Internal Server Error"}
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0", "latest", inspect_errors=errors)
    assert result.returncode != 0
    assert created(tools) == []


@pytest.mark.parametrize(
    "message", ["ERROR: ghcr.io/example/etchbi:0.2.0: not found", "MANIFEST_UNKNOWN: manifest unknown"]
)
def test_registry_not_found_means_absent(tmp_path, message):
    errors = {f"{IMAGE}:0.2.0": message}
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0", inspect_errors=errors)
    assert result.returncode == 0, result.stderr
    assert created(tools) == [f"{IMAGE}:0.2.0"]


def test_digest_mismatch_after_tagging_fails(tmp_path):
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0", "latest", create_digest=f"sha256:{OTHER_DIGEST}")
    assert result.returncode != 0
    assert created(tools) == [f"{IMAGE}:0.2.0"]


def test_failed_tagging_stops(tmp_path):
    tools, result = promote(tmp_path, None, IMAGE, SOURCE, "0.2.0", "latest", create_fails=True)
    assert result.returncode != 0
    assert created(tools) == [f"{IMAGE}:0.2.0"]


@pytest.mark.parametrize(
    "args",
    [
        [IMAGE, SOURCE],
        [IMAGE, f"{IMAGE}:candidate-1-1", "0.2.0"],
        [IMAGE, DIGEST, "0.2.0"],
        [IMAGE, "sha256:" + "A" * 64, "0.2.0"],
        [f"{IMAGE}:candidate-1-1", SOURCE, "0.2.0"],
        [IMAGE.upper(), SOURCE, "0.2.0"],
        [IMAGE, SOURCE, "0.2.0+meta"],
        [IMAGE, SOURCE, "0.2.0", "bad tag"],
        [IMAGE, SOURCE, "candidate-1-1"],
        [IMAGE, SOURCE, "0.2.0", "-x"],
    ],
)
def test_invalid_promotion_arguments_touch_nothing(tmp_path, args):
    tools, result = promote(tmp_path, None, *args)
    assert result.returncode != 0
    assert tools.calls() == []


def test_unknown_command_fails(tmp_path):
    tools = Tools(tmp_path / "tools", {})
    assert tools.run([STEPS]).returncode != 0
    assert tools.run([STEPS, "sign"]).returncode != 0


def test_scripts_are_executable():
    for path in (STEPS, STEPS.parent / "verify-release.sh"):
        assert path.stat().st_mode & 0o111
        mode = subprocess.run(
            ["git", "ls-files", "-s", path.name], cwd=path.parent, capture_output=True, text=True, check=True
        ).stdout.split()[0]
        assert mode == "100755"
