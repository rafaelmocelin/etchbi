"""`python -m backend.cli` runs the CLI: the Docker image and every local
command (`api`, `worker`, `control-arm`) start through it."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_python_dash_m_backend_cli_prints_its_commands() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "backend.cli", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PYTHONPATH": str(REPO_ROOT), "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0, result.stderr
    for command in ("api", "worker", "control-arm"):
        assert command in result.stdout
