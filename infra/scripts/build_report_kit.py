"""Package the standalone Report viewer and its approved, data-free instructions."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
QUICK_START = """EtchBI offline Report

1. Extract the zip. Open etchbi-report.html in a browser.
2. Choose Try example or open example.etchbi.json. The fictional sites have
   20,932 clicks. Choose Cedar to see 8,644 clicks across 14 rows.
3. For a managed Claude Code session, see claude-code-report.md. If you
   cannot export data, keep the analysis and definitions in that session.
   See etchbi-report/README.md for the optional local Python builder.
4. If an aggregate export is approved, use the viewer's Report prompts.
   Open the resulting .etchbi.json and check its date, coverage and totals.

The viewer needs no login or network connection. It reads a snapshot.
Updating it requires a new approved export. A JSON file contains all its
rows, including those hidden by a filter. Only open trusted copies of the
viewer. Keep organizational data in approved locations.
"""


def build_kit(dist: Path) -> Path:
    guide = (ROOT / "deploy/claude-code-report.md").read_text(encoding="utf-8")
    files = {
        "README.txt": QUICK_START.encode(),
        "etchbi-report.html": (dist / "etchbi-report.html").read_bytes(),
        "example.etchbi.json": (
            ROOT / "shared/portable-report/example.etchbi.json"
        ).read_bytes(),
        "claude-code-report.md": guide.replace(
            "../shared/portable-report/", ""
        ).encode(),
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
    }
    # Only ship reviewed kit files. Local exports and team glossaries stay private.
    for relative in (
        "README.md",
        "SKILL.md",
        "build_report.py",
        "semantic/README.md",
        "semantic/TEMPLATE.md",
        "semantic/example.semantic.json",
    ):
        name = f"etchbi-report/{relative}"
        files[name] = (ROOT / "deploy" / name).read_bytes()
    # Fixed dates and permissions. Never enumerate the user's build directory.
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED)
    output = dist / "etchbi-offline.zip"
    output.write_bytes(buffer.getvalue())
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend/dist")
    kit = build_kit(parser.parse_args().dist)
    print(f"{sha256(kit.read_bytes()).hexdigest()}  {kit}")
