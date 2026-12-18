"""Structure of .github/workflows/release-image.yml.

Which jobs run is checked end to end: the real plan step classifies a ref in a
scratch clone, then each job's `if:` is evaluated against that output.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
import yaml

from release_fakes import DIGEST, IMAGE, KEY_A, REPO, STEPS, WORKFLOW, Tools, sbom
from test_release_steps import Clone

SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


@pytest.fixture(scope="module")
def jobs(workflow):
    return workflow["jobs"]


def steps(job):
    return job["steps"]


def step(job, name=None, uses=None, id=None):
    for s in steps(job):
        if name and s.get("name") == name:
            return s
        if uses and s.get("uses", "").startswith(uses):
            return s
        if id and s.get("id") == id:
            return s
    raise AssertionError(f"no step {name or uses or id}")


# Triggers and permissions -------------------------------------------------


def test_triggers_are_version_tags_and_manual_only(workflow):
    on = workflow.get("on", workflow.get(True))
    assert set(on) == {"push", "workflow_dispatch"}
    assert on["push"] == {"tags": ["v*"]}
    assert on["workflow_dispatch"] in (None, {})


def test_default_permissions_are_empty(workflow, jobs):
    assert workflow["permissions"] == {}
    for name, job in jobs.items():
        assert "permissions" in job, name
        perms = job["permissions"]
        assert perms.get("contents") == "read", name
        assert "id-token" not in perms and "actions" not in perms, name
    writers = {name for name, job in jobs.items() if "write" in job["permissions"].values()}
    assert writers == {"publish"}
    assert jobs["publish"]["permissions"] == {"contents": "read", "packages": "write"}


def test_release_pushes_share_a_group_and_do_not_cancel_running_builds(workflow):
    assert workflow["concurrency"]["cancel-in-progress"] is False
    # Serialize different version pushes before the plan job reads the tag set.
    assert workflow["concurrency"]["group"] == "release-image-${{ github.event_name }}"


# Job selection ------------------------------------------------------------

TOKEN = re.compile(r"\s*(?:(&&|\|\||==|!=|!|\(|\)|,)|'([^']*)'|([A-Za-z_][\w.-]*))")


def evaluate(expr: str, context: dict) -> bool:
    """Evaluate the small subset of Actions expressions the workflow uses."""
    tokens, pos = [], 0
    expr = expr.strip()
    while pos < len(expr):
        match = TOKEN.match(expr, pos)
        assert match, f"cannot parse {expr[pos:]!r}"
        op, string, name = match.groups()
        tokens.append(("op", op) if op else ("str", string) if string is not None else ("name", name))
        pos = match.end()
    tokens.append(("end", None))
    index = 0

    def peek():
        return tokens[index]

    def take():
        nonlocal index
        index += 1
        return tokens[index - 1]

    def primary():
        kind, value = take()
        if kind == "op" and value == "!":
            return not primary()
        if kind == "op" and value == "(":
            result = disjunction()
            assert take() == ("op", ")")
            return result
        if kind == "str":
            return value
        if kind == "name" and value == "startsWith":
            assert take() == ("op", "(")
            left = disjunction()
            assert take() == ("op", ",")
            right = disjunction()
            assert take() == ("op", ")")
            return str(left).lower().startswith(str(right).lower())
        if kind == "name":
            assert value in context, f"unknown context {value}"
            return context[value]
        raise AssertionError(f"unexpected {value!r}")

    def comparison():
        left = primary()
        if peek() in (("op", "=="), ("op", "!=")):
            op = take()[1]
            right = primary()
            return (left == right) if op == "==" else (left != right)
        return left

    def conjunction():
        result = comparison()
        while peek() == ("op", "&&"):
            take()
            right = comparison()
            result = result and right
        return result

    def disjunction():
        result = conjunction()
        while peek() == ("op", "||"):
            take()
            right = conjunction()
            result = result or right
        return result

    result = disjunction()
    assert peek() == ("end", None)
    return bool(result)


def selected_jobs(jobs, event, ref, mode):
    context = {
        "github.event_name": event,
        "github.ref": ref,
        "needs.plan.outputs.mode": mode,
    }
    return {name for name, job in jobs.items() if "if" not in job or evaluate(job["if"], context)}


CASES = [
    # event, ref, tags in the clone, expected plan mode, expected jobs
    ("workflow_dispatch", "refs/heads/main", [], "build-only", {"plan", "build-check"}),
    ("workflow_dispatch", "refs/heads/topic", [], "build-only", {"plan", "build-check"}),
    ("workflow_dispatch", "refs/tags/v1.2.3", ["v1.2.3"], "build-only", {"plan", "build-check"}),
    ("workflow_dispatch", "refs/tags/v1.2.3-rc.1", ["v1.2.3-rc.1"], "build-only", {"plan", "build-check"}),
    ("push", "refs/heads/main", [], None, {"plan"}),
    ("push", "refs/tags/v1.2", ["v1.2"], None, {"plan"}),
    ("push", "refs/tags/v1.2.3+meta", ["v1.2.3+meta"], None, {"plan"}),
    ("push", "refs/tags/v1.2.3-rc.1", ["v1.2.3-rc.1"], "release", {"plan", "publish"}),
    ("push", "refs/tags/v1.2.3", ["v1.2.3"], "release", {"plan", "publish"}),
]


@pytest.mark.parametrize("event, ref, tags, mode, expected", CASES, ids=[f"{c[0]}:{c[1]}" for c in CASES])
def test_jobs_selected_for_each_trigger(tmp_path, jobs, event, ref, tags, mode, expected):
    clone = Clone(tmp_path, Tools(tmp_path / "tools", {}))
    clone.tag(*tags)
    result = clone.plan(ref, event=event)
    if mode is None:
        # A failed plan job produces no outputs, and dependent jobs are skipped.
        assert result.returncode != 0
        actual = {"plan"} | {n for n, j in jobs.items() if "needs" not in j and n != "plan"}
    else:
        assert result.returncode == 0, result.stderr
        out = dict(line.split("=", 1) for line in result.stdout.splitlines())
        assert out["mode"] == mode
        actual = selected_jobs(jobs, event, ref, out["mode"])
    assert actual == expected


def test_publish_guards_hold_even_if_plan_were_wrong(jobs):
    # Defence in depth: the job condition itself requires a pushed v* tag.
    for event, ref in [
        ("workflow_dispatch", "refs/tags/v1.2.3"),
        ("workflow_dispatch", "refs/heads/main"),
        ("push", "refs/heads/main"),
        ("pull_request", "refs/tags/v1.2.3"),
    ]:
        assert "publish" not in selected_jobs(jobs, event, ref, "release")
    assert "build-check" not in selected_jobs(jobs, "push", "refs/tags/v1.2.3", "release")


def test_every_job_except_plan_needs_plan(jobs):
    for name, job in jobs.items():
        if name != "plan":
            assert job["needs"] == "plan", name
            assert "needs.plan.outputs.mode" in job["if"], name


# Publish job --------------------------------------------------------------


def test_signing_happens_in_the_protected_environment(jobs):
    assert jobs["publish"]["environment"] == "release"


def test_secrets_appear_only_in_the_publish_job(jobs):
    for name, job in jobs.items():
        text = yaml.safe_dump(job)
        if name == "publish":
            assert "secrets.COSIGN_PRIVATE_KEY" in text
        else:
            assert "secrets." not in text, name
            assert "vars." not in text, name


def test_publish_order(jobs):
    names = [s.get("name") or s.get("id") or s["uses"].split("@")[0] for s in steps(jobs["publish"])]
    order = [
        "Check signing configuration",
        "docker/login-action",
        "build",
        "Sign image and SPDX attestation",
        "Verify candidate",
        "Promote verified digest",
    ]
    positions = [names.index(n) for n in order]
    assert positions == sorted(positions)
    assert names[-1] == "Promote verified digest"


def test_build_pushes_only_the_candidate_tag(jobs):
    build = step(jobs["publish"], id="build")["with"]
    assert build["push"] is True
    assert build["tags"] == "${{ steps.candidate.outputs.ref }}"
    candidate = step(jobs["publish"], id="candidate")["run"]
    assert ":candidate-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" in candidate


def test_only_the_promote_step_moves_release_tags(jobs):
    text = WORKFLOW.read_text()
    assert text.count("imagetools create") == 0
    assert text.count("release-steps.sh promote") == 1
    assert "release-steps.sh promote" in step(jobs["publish"], name="Promote verified digest")["run"]


@pytest.mark.parametrize("job", ["build-check", "publish"])
def test_multi_arch_builds_without_shared_cache(jobs, job):
    sequence = steps(jobs[job])
    qemu = step(jobs[job], uses="docker/setup-qemu-action")
    assert qemu["with"]["platforms"] == "arm64"
    assert sequence.index(qemu) < sequence.index(step(jobs[job], uses="docker/setup-buildx-action"))
    build = step(jobs[job], uses="docker/build-push-action")["with"]
    assert build["platforms"] == "linux/amd64,linux/arm64"
    assert build["no-cache"] is True
    assert build["pull"] is True
    assert build["sbom"] is True
    assert build["provenance"] == "mode=min"
    assert "cache-from" not in build and "cache-to" not in build


def test_manual_build_check_has_no_external_effects(jobs):
    job = jobs["build-check"]
    build = step(job, uses="docker/build-push-action")["with"]
    assert build["push"] is False
    assert build["outputs"].startswith("type=oci,dest=")
    text = yaml.safe_dump(job)
    for forbidden in ("login-action", "cosign", "packages", "secrets.", "imagetools", "environment"):
        assert forbidden not in text
    assert "check-oci-sbom" in step(job, name="Check the SBOM attestation")["run"]


def test_cosign_is_pinned_and_skips_the_transparency_log(jobs):
    installer = step(jobs["publish"], uses="sigstore/cosign-installer")
    assert installer["with"]["cosign-release"] == "v2.5.3"
    sign = step(jobs["publish"], name="Sign image and SPDX attestation")["run"]
    assert sign.count("--tlog-upload=false") == 2
    assert sign.count("--key env://COSIGN_PRIVATE_KEY") == 2
    assert "--type spdxjson" in sign
    verify = step(jobs["publish"], name="Verify candidate")["run"]
    assert verify.strip() == 'deploy/verify-release.sh "$IMAGE@$DIGEST" "$RUNNER_TEMP/cosign.pub"'


# Hygiene ------------------------------------------------------------------


def all_steps(jobs):
    for job in jobs.values():
        yield from steps(job)


def test_actions_are_pinned_to_full_commits(jobs):
    for s in all_steps(jobs):
        if "uses" in s:
            assert SHA_PIN.match(s["uses"]), s["uses"]


def test_checkouts_do_not_persist_credentials(jobs):
    for s in all_steps(jobs):
        if s.get("uses", "").startswith("actions/checkout@"):
            assert s["with"]["persist-credentials"] is False


def test_run_blocks_take_inputs_only_from_env(jobs):
    for s in all_steps(jobs):
        if "run" in s:
            assert "${{" not in s["run"], s["run"]


def test_runner_is_pinned(jobs):
    assert {job["runs-on"] for job in jobs.values()} == {"ubuntu-24.04"}


def test_referenced_files_exist_and_nothing_private_is_named():
    text = WORKFLOW.read_text()
    for path in re.findall(r"\b(deploy/[\w./-]+\.(?:sh|md)|Dockerfile)\b", text):
        assert (REPO / path).is_file(), path
    for private in ("quality-reports", "docs/plans", "docs/adr", ".claude", "live-gate", "infra/publication", "AGENTS.md"):
        assert private not in text, private


# Run blocks, executed with stand-ins ----------------------------------------


def run_block(tmp_path, script, tools_state=None, **env):
    """Run a step's script with bash -e, as Actions does, in a scratch checkout."""
    tools = Tools(tmp_path / "tools", tools_state or {})
    work = tmp_path / "work"
    (work / "deploy").mkdir(parents=True)
    (work / "runner").mkdir()
    for name in ("release-steps.sh", "verify-release.sh"):
        stub = work / "deploy" / name
        stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "{name}" "$@" > "$FAKE_LOG.{name}"\n')
        stub.chmod(0o755)
    env.setdefault("RUNNER_TEMP", str(work / "runner"))
    env.setdefault("GITHUB_STEP_SUMMARY", str(work / "summary.md"))
    env.setdefault("GITHUB_OUTPUT", str(work / "output"))
    result = tools.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], cwd=work, **env)
    return tools, work, result


def stub_args(tools, name):
    path = tools.log_path.parent / f"calls.log.{name}"
    return path.read_text().splitlines()[1:] if path.exists() else None


@pytest.mark.parametrize(
    "moving, expected",
    [("", []), ("latest", ["latest"]), ("0.2 latest", ["0.2", "latest"])],
)
def test_promote_block_passes_each_tag_once(tmp_path, jobs, moving, expected):
    script = step(jobs["publish"], name="Promote verified digest")["run"]
    tools, work, result = run_block(
        tmp_path, script, IMAGE=IMAGE, VERSION="0.2.0", DIGEST=f"sha256:{DIGEST}", MOVING_TAGS=moving
    )
    assert result.returncode == 0, result.stderr
    assert stub_args(tools, "release-steps.sh") == ["promote", IMAGE, f"sha256:{DIGEST}", "0.2.0", *expected]
    assert f"sha256:{DIGEST}" in (work / "summary.md").read_text()


def test_signing_check_requires_every_value(tmp_path, jobs):
    script = step(jobs["publish"], name="Check signing configuration")["run"]
    good = {"COSIGN_PRIVATE_KEY": "private", "COSIGN_PASSWORD": "pw", "COSIGN_PUBLIC_KEY": KEY_A.strip()}
    _, work, result = run_block(tmp_path / "ok", script, **good)
    assert result.returncode == 0, result.stderr
    assert (work / "runner" / "cosign.pub").read_text() == KEY_A
    for missing, value in [("COSIGN_PRIVATE_KEY", ""), ("COSIGN_PASSWORD", ""), ("COSIGN_PUBLIC_KEY", ""),
                           ("COSIGN_PUBLIC_KEY", "not a key")]:
        _, _, result = run_block(tmp_path / f"{missing}-{len(value)}", script, **{**good, missing: value})
        assert result.returncode != 0, missing
        assert "private" not in result.stdout + result.stderr


def test_sign_block_signs_and_attests_the_digest(tmp_path, jobs):
    script = step(jobs["publish"], name="Sign image and SPDX attestation")["run"]
    documents = {"linux/amd64": {"SPDX": sbom()}, "linux/arm64": {"SPDX": sbom(packages=2)}}
    tools, work, result = run_block(
        tmp_path, script, {"sbom": documents, "tags": {}}, IMAGE=IMAGE, DIGEST=f"sha256:{DIGEST}"
    )
    assert result.returncode == 0, result.stderr
    cosign = [c for c in tools.calls() if c[0] == "cosign"]
    assert [c[1] for c in cosign] == ["sign", "attest", "attest"]
    for call in cosign:
        assert call[-1] == f"{IMAGE}@sha256:{DIGEST}"
    for call, arch in zip(cosign[1:], ("amd64", "arm64")):
        predicate = work / "runner" / f"{arch}.spdx.json"
        assert call[call.index("--predicate") + 1] == str(predicate)
        assert json.loads(predicate.read_text()) == documents[f"linux/{arch}"]["SPDX"]


@pytest.mark.parametrize(
    "digest, document",
    [
        ("", sbom()),
        (f"sha256:{DIGEST[:-1]}", sbom()),
        (f"sha256:{DIGEST}", sbom(packages=0)),
        (f"sha256:{DIGEST}", None),
        (f"sha256:{DIGEST}", {"SPDXID": "SPDXRef-DOCUMENT"}),
    ],
    ids=["no-digest", "short-digest", "empty-sbom", "null-sbom", "no-version"],
)
def test_sign_block_refuses_before_signing(tmp_path, jobs, digest, document):
    script = step(jobs["publish"], name="Sign image and SPDX attestation")["run"]
    documents = {"linux/amd64": {"SPDX": sbom()}}
    if document is not None:
        documents["linux/arm64"] = {"SPDX": document}
    tools, _, result = run_block(tmp_path, script, {"sbom": documents, "tags": {}}, IMAGE=IMAGE, DIGEST=digest)
    assert result.returncode != 0
    assert [c for c in tools.calls() if c[0] == "cosign"] == []


def test_plan_block_writes_outputs(tmp_path, jobs):
    clone = Clone(tmp_path, Tools(tmp_path / "tools", {}))
    clone.tag("v0.3.0")
    (clone.path / "deploy").mkdir()
    shutil.copy2(STEPS, clone.path / "deploy" / "release-steps.sh")
    output = tmp_path / "output"
    script = step(jobs["plan"], id="plan")["run"]
    result = clone.tools.run(
        ["bash", "-eo", "pipefail", "-c", script],
        cwd=clone.path,
        GITHUB_OUTPUT=str(output),
        EVENT_NAME="push",
        GIT_REF="refs/tags/v0.3.0",
        GIT_SHA=clone.main,
        DEFAULT_BRANCH="main",
        IMAGE="ghcr.io/Example/etchbi",
    )
    assert result.returncode == 0, result.stderr
    out = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert set(jobs["plan"]["outputs"]) <= set(out) | {"channel"}
    assert out["moving_tags"] == "0.3 latest"


# Linters --------------------------------------------------------------------


PAGES = WORKFLOW.with_name("pages.yml")


def test_pages_is_manual_and_only_deployment_can_write():
    pages = yaml.safe_load(PAGES.read_text())
    assert set(pages.get("on", pages.get(True))) == {"workflow_dispatch"}
    assert pages["permissions"] == {}
    jobs = pages["jobs"]
    assert jobs["build"]["permissions"] == {"contents": "read"}
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    assert jobs["deploy"]["needs"] == "build"
    for action in all_steps(jobs):
        if "uses" in action:
            assert SHA_PIN.match(action["uses"])


def test_actionlint_and_shellcheck_pass():
    actionlint = shutil.which("actionlint")
    shellcheck = shutil.which("shellcheck")
    assert actionlint and shellcheck, "install actionlint and shellcheck (see release_fakes.py)"
    result = subprocess.run([actionlint, str(WORKFLOW), str(PAGES)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run(
        [shellcheck, str(STEPS), str(STEPS.parent / "verify-release.sh")], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run(
        [shellcheck, "-s", "sh", str(STEPS.parent / "install.sh"), str(STEPS.parent / "etchbi-cli.sh")],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
