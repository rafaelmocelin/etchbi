"""Stage the static landing page and offline Report kit for GitHub Pages."""

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def stage_site(output: Path, cosign_pub: Path | None = None) -> None:
    files = {
        "etchbi-report.html": ROOT / "frontend/dist/etchbi-report.html",
        "example.etchbi.json": ROOT / "shared/portable-report/example.etchbi.json",
        "etchbi-offline.zip": ROOT / "frontend/dist/etchbi-offline.zip",
    }
    if cosign_pub is not None:
        files["cosign.pub"] = cosign_pub
    site_dir = ROOT / "site"
    if site_dir.is_symlink() or not site_dir.is_dir():
        raise SystemExit(f"Invalid site source directory: {site_dir}")
    for entry in site_dir.rglob("*"):
        if entry.is_symlink():
            raise SystemExit(f"Refusing symlink in site source: {entry}")
    for source in files.values():
        if source.is_symlink() or not source.is_file():
            raise SystemExit(f"Missing or invalid site input: {source}")

    if output.is_symlink():
        raise SystemExit(f"Refusing symlink output path: {output}")
    if output.exists():
        if not output.is_dir() or any(output.iterdir()):
            raise SystemExit(f"Output directory must be empty or absent: {output}")
    shutil.copytree(site_dir, output, dirs_exist_ok=True, symlinks=False)
    for name, source in files.items():
        shutil.copyfile(source, output / name)
    (output / ".nojekyll").touch()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cosign-pub", type=Path)
    args = parser.parse_args()
    stage_site(args.output, args.cosign_pub)
