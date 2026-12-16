#!/usr/bin/env python3
"""Collect, rename, checksum and describe public release assets.

The script is intentionally stdlib-only so it runs on macOS, Linux and Windows
runners without extra dependencies. Binaries are written outside Git; the
release workflow uploads them as GitHub Release assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOWS_TARGET = "x86_64-pc-windows-msvc"
MACOS_TARGET = "aarch64-apple-darwin"

FORBIDDEN_METADATA = {"SHA256SUMS.txt"}


def read_version() -> str:
    pyproject = ROOT / "pyproject.toml"
    if pyproject.is_file():
        match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.MULTILINE)
        if match:
            return match.group(1)
    return "0.2.1"


def round_suffix(tag: str) -> str:
    match = re.fullmatch(r"win-w([1-6])-ok(?:-r\d+)?", tag)
    return f"-w{match.group(1)}" if match else ""


def newest(paths: list[Path], description: str) -> Path:
    candidates = [path for path in paths if path.is_file()]
    if not candidates:
        raise SystemExit(f"ERROR: no {description} found")
    return max(candidates, key=lambda path: path.stat().st_mtime)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text_lf(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_checksum(path: Path) -> Path:
    checksum_path = path.with_name(f"{path.name}.sha256")
    write_text_lf(checksum_path, f"{sha256(path)}  {path.name}\n")
    return checksum_path


def copy_asset(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == destination.resolve():
        return destination
    shutil.copy2(source, destination)
    return destination


def write_metadata(output: Path, *, platform: str, tag: str, version: str, assets: list[Path]) -> Path:
    commit = os.environ.get("GITHUB_SHA") or os.environ.get("SEMA_RELEASE_COMMIT") or ""
    if not commit:
        try:
            import subprocess

            commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=ROOT,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            ).stdout.strip()
        except OSError:
            commit = ""
    if platform == "windows":
        signature_mode = "authenticode_signed" if os.environ.get("WINDOWS_SIGN_THUMBPRINT") else "unsigned_local"
        boundary = (
            "Windows package is built and smoke-checked on a Windows runner; "
            "Win10/11 WebView2/Win32 GUI, WASAPI hardware capture, install/uninstall "
            "and SmartScreen cold start still require a real Windows host."
        )
    else:
        signature_mode = "developer_id" if os.environ.get("APPLE_SIGNING_IDENTITY") else "adhoc_local"
        boundary = (
            "macOS DMG is the accepted R18.1 artifact; Developer ID signing and "
            "notarization are not configured in this release."
        )
    payload = {
        "tag": tag,
        "commit": commit,
        "platform": platform,
        "version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "signature_mode": signature_mode,
        "verification_boundary": boundary,
        "assets": [
            {"name": path.name, "size": path.stat().st_size, "sha256": sha256(path)}
            for path in sorted(assets, key=lambda item: item.name)
        ],
    }
    metadata_path = output / "BUILD-METADATA.json"
    write_text_lf(metadata_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return metadata_path


def combine_checksums(directory: Path) -> Path:
    assets = sorted(
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.name not in FORBIDDEN_METADATA
        and not path.name.startswith("BUILD-METADATA")
        and path.suffix != ".sha256"
    )
    if not assets:
        raise SystemExit(f"ERROR: no release assets found in {directory}")
    lines = [f"{sha256(path)}  {path.name}\n" for path in assets]
    checksum_path = directory / "SHA256SUMS.txt"
    write_text_lf(checksum_path, "".join(lines))
    return checksum_path


def collect_windows(dist: Path, output: Path, tag: str) -> list[Path]:
    version = read_version()
    suffix = round_suffix(tag)
    target_dir = ROOT / os.environ.get("CARGO_TARGET_DIR", "src-tauri/target")
    nsis_dir = target_dir / WINDOWS_TARGET / "release" / "bundle" / "nsis"
    installer = newest(
        list(nsis_dir.glob(f"*_{version}_x64-setup.exe")),
        f"Windows NSIS installer for {version} in {nsis_dir}",
    )
    portable = dist / f"Sema_{version}_x64-portable.zip"
    if not portable.is_file():
        raise SystemExit(f"ERROR: Windows portable ZIP not found: {portable}")

    installer_destination = output / f"Sema_{version}_x64{suffix}-setup.exe"
    portable_destination = output / f"Sema_{version}_x64{suffix}-portable.zip"
    assets = [
        copy_asset(installer, installer_destination),
        copy_asset(portable, portable_destination),
    ]
    for asset in assets:
        write_checksum(asset)
    write_metadata(output, platform="windows", tag=tag, version=version, assets=assets)
    return assets


def collect_macos(dist: Path, output: Path, tag: str) -> list[Path]:
    version = read_version()
    candidates = list((ROOT / "src-tauri" / "target" / MACOS_TARGET / "release" / "bundle" / "dmg").glob("*.dmg"))
    candidates += list(dist.glob("*.dmg"))
    candidates += list(output.glob("*.dmg"))
    dmg = newest(candidates, "macOS DMG")
    destination = output / f"Sema_{version}_aarch64.dmg"
    asset = copy_asset(dmg, destination)
    write_checksum(asset)
    write_metadata(output, platform="macos", tag=tag, version=version, assets=[asset])
    return [asset]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("windows", "macos", "combine"), required=True)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "release")
    parser.add_argument("--tag", default=os.environ.get("SEMA_RELEASE_TAG", ""))
    args = parser.parse_args(argv)

    args.output.mkdir(parents=True, exist_ok=True)
    if args.platform == "windows":
        assets = collect_windows(args.dist, args.output, args.tag)
    elif args.platform == "macos":
        assets = collect_macos(args.dist, args.output, args.tag)
    else:
        checksum_path = combine_checksums(args.output)
        print(f"combined checksums: {checksum_path}")
        return 0

    for asset in assets:
        print(f"asset: {asset.name} {asset.stat().st_size} bytes sha256={sha256(asset)}")
    print(f"metadata: {args.output / 'BUILD-METADATA.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
