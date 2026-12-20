"""Stage the static landing page and offline Report kit for GitHub Pages."""

import argparse
import hashlib
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


INSTALL_FILES = (
    "install.sh",
    "etchbi-cli.sh",
    "docker-compose.yml",
    "docker-compose.aws.yml",
    "verify-release.sh",
)


def stage_site(
    output: Path,
    cosign_pub: Path | None = None,
    release_version: str | None = None,
    release_digest: str | None = None,
) -> None:
    if release_version is not None or release_digest is not None:
        if not re.fullmatch(
            r"v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?", release_version or ""
        ):
            raise SystemExit("Provide --release-version in vX.Y.Z format")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", release_digest or ""):
            raise SystemExit(
                "Provide --release-digest as sha256: followed by 64 lowercase hex digits"
            )
    if (ROOT / "deploy").is_symlink():
        raise SystemExit("Refusing symlink deploy directory")
    files = {
        "etchbi-report.html": ROOT / "frontend/dist/etchbi-report.html",
        "example.etchbi.json": ROOT / "shared/portable-report/example.etchbi.json",
        "etchbi-offline.zip": ROOT / "frontend/dist/etchbi-offline.zip",
    }
    files.update({name: ROOT / "deploy" / name for name in INSTALL_FILES})
    artifacts = list(INSTALL_FILES)
    if cosign_pub is not None:
        artifacts.append("cosign.pub")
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
    if release_version:
        (output / "latest.env").write_text(
            f"ETCHBI_VERSION={release_version}\nETCHBI_IMAGE=ghcr.io/rafaelmocelin/etchbi@{release_digest}\n"
        )
        artifacts.append("latest.env")
    (output / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((output / name).read_bytes()).hexdigest()}  {name}\n"
            for name in sorted(artifacts)
        )
    )
    (output / ".nojekyll").touch()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cosign-pub", type=Path)
    parser.add_argument("--release-version")
    parser.add_argument("--release-digest")
    args = parser.parse_args()
    stage_site(args.output, args.cosign_pub, args.release_version, args.release_digest)
