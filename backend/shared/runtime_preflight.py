"""Local development runtime identity; no credentials or process argv are emitted.

Startup records are observations, not a security boundary. The preflight checks
live process start times independently, so stale records cannot count as workers.
Container/remote runtimes need a separate inventory; this command never guesses.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from backend.shared.config import Settings

ROOT = Path(__file__).resolve().parents[2]
SOURCE_PATHS = (
    "backend",
    "frontend",
    "shared",
    "Makefile",
    "docker-compose.yml",
    "pnpm-lock.yaml",
    "package.json",
    "pnpm-workspace.yaml",
    "pyproject.toml",
    "uv.lock",
)


def _run(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(
        args, cwd=cwd, text=True, stderr=subprocess.DEVNULL, timeout=10
    ).strip()


def repository_dir(checkout: Path) -> Path:
    return Path(
        _run(
            "git",
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            cwd=checkout,
        )
    )


def build_identity(checkout: Path) -> dict[str, str]:
    """Fingerprint tracked/untracked source; respect Git exclusions such as .env."""
    names = _run(
        "git",
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        *SOURCE_PATHS,
        cwd=checkout,
    )
    digest = hashlib.sha256()
    for name in sorted(set(names.split("\0")) - {""}):
        path = checkout / name
        if path.name.startswith(".env"):
            continue
        digest.update(name.encode() + b"\0")
        # Symlinks are identified without following them outside the source tree.
        data = (
            os.readlink(path).encode()
            if path.is_symlink()
            else path.read_bytes()
            if path.is_file()
            else b"<missing>"
        )
        digest.update(data + b"\0")
    return {
        "commit": _run("git", "rev-parse", "HEAD", cwd=checkout),
        "source_sha256": digest.hexdigest(),
    }


def _canonical_database_host(host: str) -> str:
    host = host.lower()
    if host == "localhost":
        host = "loopback"
    else:
        try:
            address = ipaddress.ip_address(host)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if address.is_loopback:
                host = "loopback"
        except ValueError:
            pass
    return host


def database_identity(url: str) -> dict[str, str | int | None]:
    """No username, password or query values leave the settings boundary."""
    parsed = urlsplit(url)
    if parsed.query or not parsed.hostname or not parsed.path.lstrip("/"):
        raise ValueError("Cannot establish database target from this URL")
    return {
        "host": _canonical_database_host(parsed.hostname),
        "port": parsed.port or 5432,
        "database": parsed.path.lstrip("/"),
    }


def valid_database_identity(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"host", "port", "database"}
        and isinstance(value.get("host"), str)
        and bool(value["host"])
        # Older startup records used raw aliases. Require a restart rather than
        # mistaking them for proof of a different database.
        and value["host"] == _canonical_database_host(value["host"])
        and isinstance(value.get("port"), int)
        and 1 <= value["port"] <= 65535
        and isinstance(value.get("database"), str)
        and bool(value["database"])
    )


def api_target_identity(target: str) -> str:
    parsed = urlsplit(target)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or parsed.port is None
    ):
        raise ValueError("Runtime proxy target must be a plain local HTTP endpoint")
    return f"http://{parsed.hostname}:{parsed.port}"


def process_start(pid: int) -> str:
    return _run("ps", "-p", str(pid), "-o", "lstart=")


def write_identity(
    role: str,
    *,
    settings: Settings | None = None,
    pid: int | None = None,
    checkout: Path = ROOT,
    api_target: str | None = None,
) -> Path:
    pid = pid or os.getpid()
    record: dict[str, Any] = {
        "role": role,
        "stack": os.environ.get("ETCHBI_RUNTIME_STACK", "development"),
        "pid": pid,
        "process_start": process_start(pid),
        "checkout": str(checkout.resolve()),
        **build_identity(checkout),
        "mode": "browser" if role == "frontend" else None,
        "database": None,
    }
    if settings is not None:
        record.update(
            mode="fake" if settings.etchbi_model_fake else "live",
            database=database_identity(settings.database_url),
            configuration={
                "environment": settings.etchbi_environment,
                "provider": settings.etchbi_llm_provider,
                "model": settings.etchbi_opper_model_id,
                "fast_model": settings.etchbi_opper_fast_model_id,
                "reasoning_effort": settings.etchbi_opper_reasoning_effort,
            },
        )
    if api_target:
        # The plugin passes a fixed public loopback target, not an arbitrary URL.
        record["api_target"] = api_target_identity(api_target)
    if role == "api":
        record["api_port"] = int(os.environ.get("ETCHBI_RUNTIME_API_PORT", "8000"))
    directory = repository_dir(checkout) / "etchbi-runtime"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / f"{pid}.json"
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(record, indent=2) + "\n")
    temp.chmod(0o600)
    temp.replace(target)
    return target


@contextmanager
def runtime_identity(role: str, settings: Settings) -> Iterator[None]:
    """Best-effort local diagnostics; never write from tests or production."""
    path = None
    if (
        settings.etchbi_environment in {"dev", "development"}
        and "PYTEST_CURRENT_TEST" not in os.environ
    ):
        try:
            path = write_identity(role, settings=settings)
        except (OSError, ValueError, subprocess.SubprocessError):
            # A missing record produces UNKNOWN in preflight, never a false pass.
            pass
    try:
        yield
    finally:
        if path:
            path.unlink(missing_ok=True)


def _cwd(pid: int) -> Path | None:
    if sys.platform == "linux":
        try:
            return Path(f"/proc/{pid}/cwd").resolve(strict=True)
        except OSError:
            return None
    if sys.platform == "darwin":
        try:
            lines = _run("lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn").splitlines()
            return next(
                (Path(line[1:]) for line in lines if line.startswith("n")), None
            )
        except subprocess.SubprocessError:
            return None
    return None


def _role(command: str) -> str | None:
    try:
        args = shlex.split(command)
    except ValueError:
        return None
    if not args:
        return None
    executable = Path(args[0]).name
    if executable.startswith("python") and "backend.cli" in args:
        index = args.index("backend.cli") + 1
        if index < len(args) and args[index] in {"api", "worker", "build-worker"}:
            return args[index]
    if executable == "node" and any(arg.endswith("/vite.js") for arg in args[1:]):
        return "frontend"
    if executable.startswith("python") and any(
        "backend.api.app" in arg for arg in args
    ):
        return "api"
    return None


def inventory(checkout: Path = ROOT) -> tuple[list[dict[str, Any]], list[str]]:
    """Discover legacy processes as well as registered ones; never emit argv."""
    if sys.platform not in {"darwin", "linux"}:
        return [], ["Local process inventory is unsupported on this platform"]
    repo = repository_dir(checkout)
    processes = []
    errors = []
    rows = _run("ps", "-axo", "pid=,command=").splitlines()
    for row in rows:
        fields = row.strip().split(None, 1)
        if len(fields) != 2:
            continue
        pid, command = int(fields[0]), fields[1]
        record_path = repo / "etchbi-runtime" / f"{pid}.json"
        role = _role(command)
        if role is None and not record_path.exists():
            continue
        cwd = _cwd(pid)
        if cwd is not None:
            try:
                if repository_dir(cwd) != repo:
                    if role not in {"worker", "build-worker"}:
                        continue
                    errors.append(
                        f"UNKNOWN: worker PID {pid} runs from another repository"
                    )
            except subprocess.SubprocessError:
                if role not in {"worker", "build-worker"}:
                    continue
                errors.append(f"UNKNOWN: worker PID {pid} repository is unavailable")
        else:
            errors.append(f"PID {pid}: checkout could not be observed")
        record = None
        try:
            loaded = json.loads(record_path.read_text())
            if loaded["pid"] == pid and loaded["process_start"] == process_start(pid):
                record = loaded
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            pass
        processes.append(
            {
                "pid": pid,
                "role": role or (record or {}).get("role", "unknown"),
                "observed_cwd": str(cwd) if cwd else None,
                "identity": record,
            }
        )
    return processes, errors


def assess_runtime(
    processes: list[dict[str, Any]],
    *,
    expected: dict[str, Any],
    inventory_errors: list[str] | None = None,
) -> dict[str, Any]:
    findings = list(inventory_errors or [])

    def separate_target(process: dict[str, Any]) -> bool:
        identity = process["identity"]
        if not identity or identity.get("stack") == expected["stack"]:
            return False
        if process["role"] == "frontend":
            target = identity.get("api_target")
            return isinstance(target, str) and target != expected["api_target"]
        database = identity.get("database")
        return valid_database_identity(database) and database != expected["database"]

    other_processes = [p for p in processes if separate_target(p)]
    processes = [p for p in processes if not separate_target(p)]
    for role in ("api", "frontend", "worker"):
        matches = [
            p
            for p in processes
            if p["role"] == role or role == "worker" and p["role"] == "build-worker"
        ]
        if not matches:
            findings.append(f"MISSING: {role}")
    for process in processes:
        label = f"{process['role']} PID {process['pid']}"
        identity = process["identity"]
        if identity is None:
            findings.append(
                f"UNKNOWN: {label} has no verified startup identity; "
                "restart from the acceptance checkout"
            )
            continue
        for field in ("checkout", "commit", "source_sha256", "stack"):
            if identity.get(field) != expected.get(field):
                findings.append(f"MISMATCH: {label} {field}")
        cwd = process.get("observed_cwd")
        if cwd is None or not (
            isinstance(identity.get("checkout"), str)
            and (
                Path(cwd) == Path(identity["checkout"])
                or Path(identity["checkout"]) in Path(cwd).parents
            )
        ):
            findings.append(
                f"UNKNOWN: {label} startup checkout is not corroborated by process cwd"
            )
        if (
            process["role"] == "api"
            and identity.get("api_port") != urlsplit(expected["api_target"]).port
        ):
            findings.append(f"MISMATCH: {label} API port")
        if process["role"] != "frontend":
            for field in ("mode", "database", "configuration"):
                if identity.get(field) is None:
                    findings.append(f"UNKNOWN: {label} {field}")
                elif identity[field] != expected[field]:
                    findings.append(f"MISMATCH: {label} {field}")
        elif identity.get("api_target") != expected["api_target"]:
            findings.append(f"UNKNOWN: {label} API proxy target")
    return {
        "status": "PASSED" if not findings else "DID_NOT_PASS",
        "scope": "local development processes; startup identity, not service health",
        "expected": expected,
        "processes": processes,
        "other_processes": other_processes,
        "findings": findings,
    }


def preflight(settings: Settings, checkout: Path = ROOT) -> dict[str, Any]:
    expected = {
        "checkout": str(checkout.resolve()),
        "stack": os.environ.get("ETCHBI_RUNTIME_STACK", "development"),
        "api_target": api_target_identity(
            os.environ.get("ETCHBI_DEV_API_TARGET", "http://localhost:8000")
        ),
        **build_identity(checkout),
        "mode": "fake" if settings.etchbi_model_fake else "live",
        "database": database_identity(settings.database_url),
        "configuration": {
            "environment": settings.etchbi_environment,
            "provider": settings.etchbi_llm_provider,
            "model": settings.etchbi_opper_model_id,
            "fast_model": settings.etchbi_opper_fast_model_id,
            "reasoning_effort": settings.etchbi_opper_reasoning_effort,
        },
    }
    processes, errors = inventory(checkout)
    return assess_runtime(processes, expected=expected, inventory_errors=errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["frontend"])
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--api-target", default="http://localhost:8000")
    args = parser.parse_args()
    print(write_identity(args.role, pid=args.pid, api_target=args.api_target))
