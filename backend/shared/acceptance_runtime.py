"""Foreground local acceptance stack, using an already prepared isolated DB."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

from backend.shared.database_isolation import validate_disposable_database_url
from backend.shared.runtime_preflight import (
    database_identity,
    inventory,
    valid_database_identity,
)

ROOT = Path(__file__).resolve().parents[2]


def acceptance_environment() -> tuple[dict[str, str], int, int]:
    database = os.environ.get("ETCHBI_ACCEPTANCE_DATABASE_URL", "")
    validate_disposable_database_url(database, purpose="acceptance")
    api_port = int(os.environ.get("ETCHBI_ACCEPTANCE_API_PORT", "8001"))
    frontend_port = int(os.environ.get("ETCHBI_ACCEPTANCE_FRONTEND_PORT", "5174"))
    if api_port == frontend_port or not all(
        1024 <= p <= 65535 for p in (api_port, frontend_port)
    ):
        raise ValueError(
            "Acceptance ports must be distinct ports between 1024 and 65535"
        )
    env = {
        **os.environ,
        "DATABASE_URL": database,
        "ETCHBI_RUNTIME_STACK": "acceptance",
        "ETCHBI_ENVIRONMENT": "dev",
        "ETCHBI_DEV_API_TARGET": f"http://127.0.0.1:{api_port}",
    }
    return env, api_port, frontend_port


def reject_conflicting_processes(database: str) -> None:
    processes, errors = inventory(ROOT)
    if errors:
        raise ValueError("Existing runtime inventory is incomplete")
    target = database_identity(database)
    for process in processes:
        identity = process["identity"]
        if not identity:
            raise ValueError("An existing process has no verified startup identity")
        if process["role"] != "frontend":
            observed = identity.get("database")
            if not valid_database_identity(observed) or observed == target:
                raise ValueError("Existing process may share the acceptance database")


def launch() -> int:
    try:
        env, api_port, frontend_port = acceptance_environment()
        reject_conflicting_processes(env["DATABASE_URL"])
        for port in (api_port, frontend_port):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
    except (ValueError, OSError, subprocess.SubprocessError):
        print(
            "Acceptance startup refused: use an isolated local database "
            "and free, distinct ports; resolve unknown/conflicting runtimes first.",
            file=sys.stderr,
        )
        return 1
    processes: list[subprocess.Popen[bytes]] = []

    def stop(_signal: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    commands = [
        [
            sys.executable,
            "-m",
            "backend.cli",
            "api",
            "--host",
            "127.0.0.1",
            "--port",
            str(api_port),
        ],
        [sys.executable, "-m", "backend.cli", "worker"],
        [
            "pnpm",
            "--dir",
            "frontend",
            "dev",
            "--host",
            "127.0.0.1",
            "--port",
            str(frontend_port),
            "--strictPort",
        ],
    ]
    try:
        for command in commands:
            processes.append(
                subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True)
            )
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("A service exited during acceptance startup")
            try:
                # Through Vite: proves its proxy reaches the launched API.
                # Fixed loopback address; only the port varies.
                # nosemgrep
                with urlopen(
                    f"http://127.0.0.1:{frontend_port}/health", timeout=1
                ) as response:
                    ready = response.status == 200
                if ready:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("Acceptance startup timed out")
        result = subprocess.run(
            [sys.executable, "-m", "backend.cli", "runtime-preflight", "--acceptance"],
            cwd=ROOT,
            env=env,
            check=False,
        )
        if result.returncode:
            return result.returncode
        print(
            f"Acceptance ready: http://127.0.0.1:{frontend_port} "
            "(Ctrl-C stops this stack)",
            flush=True,
        )
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        raise RuntimeError("An acceptance service exited")
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"Acceptance stack stopped: {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        # Only our own process groups; allow running model/build work to drain.
        for process in processes:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for process in processes:
            process.wait()


if __name__ == "__main__":
    raise SystemExit(launch())
