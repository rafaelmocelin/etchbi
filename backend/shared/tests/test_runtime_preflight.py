from __future__ import annotations

import copy
import json
import subprocess

import pytest

from backend.shared import acceptance_runtime as launcher
from backend.shared import runtime_preflight as runtime
from backend.shared.config import Settings


def expected():
    return {
        "checkout": "/repo",
        "commit": "abc",
        "source_sha256": "123",
        "stack": "acceptance",
        "mode": "live",
        "database": {
            "host": "loopback",
            "port": 5432,
            "database": "etchbi_acceptance_p0",
        },
        "configuration": {"model": "test"},
        "api_target": "http://127.0.0.1:8001",
    }


def processes():
    result = []
    for pid, role in enumerate(("api", "frontend", "worker"), 1):
        identity = {**expected(), "role": role, "pid": pid, "api_port": 8001}
        if role == "frontend":
            identity.update(mode="browser", database=None)
        result.append(
            {"pid": pid, "role": role, "observed_cwd": "/repo", "identity": identity}
        )
    return result


def test_matching_runtime_passes_and_missing_worker_does_not():
    assert (
        runtime.assess_runtime(processes(), expected=expected())["status"] == "PASSED"
    )
    report = runtime.assess_runtime(processes()[:-1], expected=expected())
    assert "MISSING: worker" in report["findings"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("checkout", "/old-worktree"),
        ("commit", "old"),
        ("source_sha256", "old"),
        ("mode", "fake"),
        ("database", {"host": "remote"}),
        ("configuration", None),
    ],
)
def test_worker_mismatches_never_pass(field, value):
    observed = processes()
    observed[-1]["identity"][field] = value
    assert runtime.assess_runtime(observed, expected=expected())["status"] != "PASSED"


def test_unknown_legacy_worker_does_not_count_as_verified():
    observed = processes()
    observed[-1]["identity"] = None
    report = runtime.assess_runtime(observed, expected=expected())
    assert any("UNKNOWN: worker" in item for item in report["findings"])


def test_other_stack_worker_on_same_database_still_fails():
    observed = processes()
    extra = copy.deepcopy(observed[-1])
    extra["identity"]["stack"] = "development"
    report = runtime.assess_runtime([*observed, extra], expected=expected())
    assert report["status"] != "PASSED"
    extra["identity"]["database"]["database"] = "etchbi"
    assert (
        runtime.assess_runtime([*observed, extra], expected=expected())["status"]
        == "PASSED"
    )
    extra["identity"]["database"] = None
    assert (
        runtime.assess_runtime([*observed, extra], expected=expected())["status"]
        != "PASSED"
    )


def test_database_identity_redacts_credentials_and_normalizes_loopback():
    actual = runtime.database_identity(
        "postgresql+asyncpg://secret-user:secret-pass@localhost:5432/etchbi"
    )
    assert actual == runtime.database_identity(
        "postgresql+asyncpg://x:y@127.0.0.1/etchbi"
    )
    assert "secret" not in json.dumps(actual)
    with pytest.raises(ValueError):
        runtime.database_identity(
            "postgresql+asyncpg://x:y@localhost/etchbi?host=remote"
        )


@pytest.mark.parametrize(
    "target",
    [
        "http://secret:password@localhost:8000",
        "https://remote:8000",
        "http://localhost:8000?token=secret",
    ],
)
def test_proxy_target_never_records_credentials(target):
    with pytest.raises(ValueError):
        runtime.api_target_identity(target)


def test_source_fingerprint_tracks_dirty_source_and_excludes_env(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], capture_output=True, check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "--allow-empty",
            "-m",
            "baseline",
        ],
        capture_output=True,
        check=True,
    )
    (tmp_path / "backend").mkdir()
    source = tmp_path / "backend" / "app.py"
    source.write_text("one")
    first = runtime.build_identity(tmp_path)
    (tmp_path / "backend" / ".env").write_text("SECRET=hidden")
    assert runtime.build_identity(tmp_path) == first
    source.write_text("two")
    assert runtime.build_identity(tmp_path)["source_sha256"] != first["source_sha256"]


def test_startup_record_only_serializes_safe_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "repository_dir", lambda _: tmp_path)
    monkeypatch.setattr(
        runtime, "build_identity", lambda _: {"commit": "abc", "source_sha256": "123"}
    )
    monkeypatch.setattr(runtime, "process_start", lambda _: "now")
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://user:password@localhost/etchbi",
        opper_api_key="must-not-appear",
        etchbi_model_fake=True,
    )
    path = runtime.write_identity("worker", settings=settings, pid=42)
    text = path.read_text()
    assert "must-not-appear" not in text and "password" not in text
    assert json.loads(text)["mode"] == "fake"  # hermetic test environment


def test_inventory_rejects_stale_pid_record_and_hides_argv(tmp_path, monkeypatch):
    directory = tmp_path / "etchbi-runtime"
    directory.mkdir()
    (directory / "42.json").write_text(
        json.dumps({"pid": 42, "process_start": "yesterday", "role": "worker"})
    )
    monkeypatch.setattr(runtime, "repository_dir", lambda _: tmp_path)
    monkeypatch.setattr(runtime, "_cwd", lambda _: tmp_path)
    monkeypatch.setattr(runtime, "process_start", lambda _: "today")
    monkeypatch.setattr(
        runtime,
        "_run",
        lambda *args, **kwargs: "42 /venv/python -m backend.cli worker --secret=hidden",
    )
    rows, errors = runtime.inventory(tmp_path)
    assert errors == [] and rows[0]["identity"] is None
    assert "secret" not in json.dumps(rows)


def test_unsupported_inventory_never_passes(monkeypatch):
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    rows, errors = runtime.inventory()
    assert (
        runtime.assess_runtime(rows, expected=expected(), inventory_errors=errors)[
            "status"
        ]
        != "PASSED"
    )


def test_acceptance_environment_rejects_shared_database(monkeypatch):
    monkeypatch.setenv(
        "ETCHBI_ACCEPTANCE_DATABASE_URL", "postgresql+asyncpg://x:secret@localhost/etchbi"
    )
    with pytest.raises(ValueError, match="Disposable acceptance"):
        launcher.acceptance_environment()
    monkeypatch.setenv(
        "ETCHBI_ACCEPTANCE_DATABASE_URL",
        "postgresql+asyncpg://x:y@localhost/etchbi_acceptance_p0",
    )
    env, api_port, frontend_port = launcher.acceptance_environment()
    assert (api_port, frontend_port) == (8001, 5174)
    assert env["DATABASE_URL"].endswith("/etchbi_acceptance_p0")
    assert env["ETCHBI_DEV_API_TARGET"] == "http://127.0.0.1:8001"


def test_launcher_checks_conflicts_before_spawning(monkeypatch):
    monkeypatch.setenv(
        "ETCHBI_ACCEPTANCE_DATABASE_URL",
        "postgresql+asyncpg://x:y@localhost/etchbi_acceptance_p0",
    )
    monkeypatch.setattr(
        launcher, "inventory", lambda _: ([{"role": "worker", "identity": None}], [])
    )
    monkeypatch.setattr(
        launcher.subprocess, "Popen", lambda *a, **k: pytest.fail("must not spawn")
    )
    assert launcher.launch() == 1


def test_prelaunch_detects_other_stack_database_collision(monkeypatch):
    worker = processes()[-1]
    worker["identity"]["stack"] = "development"
    monkeypatch.setattr(launcher, "inventory", lambda _: ([worker], []))
    with pytest.raises(ValueError, match="share"):
        launcher.reject_conflicting_processes(
            "postgresql+asyncpg://x:y@127.0.0.1/etchbi_acceptance_p0"
        )


def test_other_clone_worker_cannot_be_hidden_from_inventory(tmp_path, monkeypatch):
    other = tmp_path / "other"
    monkeypatch.setattr(
        runtime, "repository_dir", lambda path: other if path == other else tmp_path
    )
    monkeypatch.setattr(runtime, "_cwd", lambda _: other)
    monkeypatch.setattr(
        runtime, "_run", lambda *a, **k: "42 /venv/python -m backend.cli worker"
    )
    rows, errors = runtime.inventory(tmp_path)
    assert len(rows) == 1 and rows[0]["identity"] is None
    assert any("another repository" in error for error in errors)


def test_closed_identity_record_is_removed_on_exit(tmp_path, monkeypatch):
    target = tmp_path / "identity.json"
    target.write_text("{}")
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setattr(runtime, "write_identity", lambda *a, **k: target)
    with runtime.runtime_identity(
        "worker", Settings(_env_file=None, etchbi_environment="dev")
    ):
        assert target.exists()
    assert not target.exists()


def test_prelaunch_malformed_database_is_unknown(monkeypatch):
    worker = processes()[-1]
    worker["identity"]["database"] = None
    monkeypatch.setattr(launcher, "inventory", lambda _: ([worker], []))
    with pytest.raises(ValueError):
        launcher.reject_conflicting_processes(
            "postgresql+asyncpg://x:y@localhost/etchbi_acceptance_p0"
        )


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_legacy_host_records_cannot_prove_database_isolation(monkeypatch, host):
    worker = processes()[-1]
    worker["identity"]["stack"] = "development"
    worker["identity"]["database"]["host"] = host
    report = runtime.assess_runtime([*processes(), worker], expected=expected())
    assert report["status"] != "PASSED"
    monkeypatch.setattr(launcher, "inventory", lambda _: ([worker], []))
    with pytest.raises(ValueError):
        launcher.reject_conflicting_processes(
            "postgresql+asyncpg://x:y@localhost/etchbi_acceptance_p0"
        )


def test_manual_kit_refuses_shared_db_before_migrations(monkeypatch):
    from click.testing import CliRunner

    from backend.cli import cli

    monkeypatch.setattr(
        "backend.cli.get_settings",
        lambda: Settings(
            _env_file=None, database_url="postgresql+asyncpg://x:secret@localhost/etchbi"
        ),
    )
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("must not migrate")
    )
    result = CliRunner().invoke(cli, ["canvas-manual", "--prepare"])
    assert result.exit_code != 0
    assert "isolated acceptance database" in result.output
    assert "secret" not in result.output


def test_launcher_cleans_up_only_its_children_after_failed_gate(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    monkeypatch.setenv(
        "ETCHBI_ACCEPTANCE_DATABASE_URL",
        "postgresql+asyncpg://x:y@localhost/etchbi_acceptance_p0",
    )
    monkeypatch.setattr(launcher, "reject_conflicting_processes", lambda _: None)
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def bind(self, address):
            pass

    monkeypatch.setattr(launcher.socket, "socket", Socket)
    children = [Mock(pid=pid, poll=Mock(return_value=None)) for pid in (501, 502, 503)]
    remaining = iter(children)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: next(remaining))

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(launcher, "urlopen", lambda *a, **k: Response())
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1)
    )
    killed = []
    monkeypatch.setattr(launcher.os, "killpg", lambda pid, sig: killed.append(pid))
    assert launcher.launch() == 1
    assert killed == [501, 502, 503]
    assert all(child.wait.call_count == 1 for child in children)


@pytest.mark.parametrize("host", ["127.0.0.2", "[::ffff:127.0.0.1]", "[::1]"])
def test_all_loopback_database_aliases_detect_collision(host):
    assert runtime.database_identity(
        f"postgresql+asyncpg://x:y@{host}/etchbi"
    ) == runtime.database_identity("postgresql+asyncpg://x:y@localhost/etchbi")


def test_worker_with_unavailable_repository_is_unknown(tmp_path, monkeypatch):
    other = tmp_path / "other"

    def repo(path):
        if path == other:
            raise subprocess.CalledProcessError(1, "git")
        return tmp_path

    monkeypatch.setattr(runtime, "repository_dir", repo)
    monkeypatch.setattr(runtime, "_cwd", lambda _: other)
    monkeypatch.setattr(
        runtime, "_run", lambda *a, **k: "42 /venv/python -m backend.cli worker"
    )
    rows, errors = runtime.inventory(tmp_path)
    assert rows[0]["identity"] is None
    assert any("repository is unavailable" in error for error in errors)
