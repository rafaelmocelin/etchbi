"""Exercise pytest startup itself, before any database fixture can run."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "live_flag,selection,expected_code",
    [
        ("1", "not live_opper and not live_bedrock and not browser", 4),
        ("1", "", 4),
        ("1", "live_opper or hermetic", 4),
        ("1", "live_opper or live_bedrock", 0),
        ("1", "live_opper", 0),
        ("0", "not live_opper and not live_bedrock and not browser", 0),
    ],
)
def test_live_opt_out_requires_live_only_selection_before_fixtures_run(
    tmp_path: Path, live_flag: str, selection: str, expected_code: int
) -> None:
    repo = Path(__file__).resolve().parents[3]
    (tmp_path / "conftest.py").write_text(
        "from backend.conftest import pytest_configure\n", encoding="utf-8"
    )
    marker = "@pytest.mark.live_opper\n" if "not live" not in selection else ""
    (tmp_path / "test_probe.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "import pytest\n"
        "@pytest.fixture(autouse=True)\n"
        "def fixture_probe():\n"
        "    Path('fixture-ran').touch()\n"
        f"{marker}"
        "def test_database_selection():\n"
        "    if os.environ['ETCHBI_LIVE_SUITE'] == '1':\n"
        "        assert os.environ['DATABASE_URL'] == 'development-sentinel'\n"
        "    else:\n"
        "        assert os.environ['DATABASE_URL'].endswith('/etchbi_test_probe')\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.update(
        ETCHBI_LIVE_SUITE=live_flag,
        DATABASE_URL="development-sentinel",
        ETCHBI_TEST_DATABASE_URL=(
            "postgresql+asyncpg://postgres:postgres@localhost/etchbi_test_probe"
        ),
        PYTHONPATH=str(repo),
        PYTEST_ADDOPTS="",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-m", selection],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == expected_code, result.stdout + result.stderr
    assert (tmp_path / "fixture-ran").exists() == (expected_code == 0)
    if expected_code:
        assert "requires explicit live-only selection" in result.stderr
