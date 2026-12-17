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
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.build_edition import (  # noqa: E402
    DEFAULT_BUILD_EDITION,
    ENV_VAR as BUILD_EDITION_ENV,
    BuildEditionError,
    normalize_build_edition,
)
from scripts.release import anti_ai_notice  # noqa: E402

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


def resolve_edition(requested: str | None) -> str:
    environment_edition: str | None = None
    raw_environment = os.environ.get(BUILD_EDITION_ENV)
    if raw_environment is not None and raw_environment.strip():
        environment_edition = normalize_build_edition(
            raw_environment,
            source=BUILD_EDITION_ENV,
        )
    cli_edition: str | None = None
    if requested is not None and str(requested).strip():
        normalized = str(requested).strip()
        if normalized == "local-key":
            normalized = "local_key"
        cli_edition = normalize_build_edition(normalized, source="--edition")
    if (
        environment_edition is not None
        and cli_edition is not None
        and environment_edition != cli_edition
    ):
        raise BuildEditionError(
            f"{BUILD_EDITION_ENV}={environment_edition!r} conflicts with "
            f"--edition {cli_edition!r}"
        )
    return cli_edition or environment_edition or DEFAULT_BUILD_EDITION


def edition_suffix(edition: str) -> str:
    return edition.replace("_", "-")


def metadata_filename(platform: str, edition: str) -> str:
    return f"BUILD-METADATA-{platform}-{edition_suffix(edition)}.json"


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


def write_metadata(
    output: Path,
    *,
    platform: str,
    edition: str,
    tag: str,
    version: str,
    assets: list[Path],
) -> Path:
    commit = (
        os.environ.get("GITHUB_SHA")
        or os.environ.get("SEMA_RELEASE_COMMIT")
        or os.environ.get("HARRY_RELEASE_COMMIT")
        or ""
    )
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
            "macOS DMG is built from the release source on an Apple Silicon runner; "
            "Developer ID signing and notarization depend on configured secrets."
        )
    payload = {
        "tag": tag,
        "commit": commit,
        "platform": platform,
        "build_edition": edition,
        "version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "signature_mode": signature_mode,
        "verification_boundary": boundary,
        "assets": [
            {"name": path.name, "size": path.stat().st_size, "sha256": sha256(path)}
            for path in sorted(assets, key=lambda item: item.name)
        ],
    }
    metadata_path = output / metadata_filename(platform, edition)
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


def collect_windows(
    dist: Path,
    output: Path,
    tag: str,
    edition: str | None = None,
) -> list[Path]:
    edition = resolve_edition(edition)
    version = read_version()
    label = f"{round_suffix(tag)}-{edition_suffix(edition)}"
    installer_name = f"Sema_{version}_x64{label}-setup.exe"
    portable_name = f"Sema_{version}_x64{label}-portable.zip"
    installer = dist / installer_name
    if not installer.is_file():
        target_dir = ROOT / os.environ.get("CARGO_TARGET_DIR", "src-tauri/target")
        nsis_dir = target_dir / WINDOWS_TARGET / "release" / "bundle" / "nsis"
        installer = newest(
            list(nsis_dir.glob(f"*_{version}_x64-setup.exe")),
            f"Windows NSIS installer for {version} in {nsis_dir}",
        )
    portable = dist / portable_name
    if not portable.is_file():
        raise SystemExit(f"ERROR: Windows portable ZIP not found: {portable}")

    installer_destination = output / installer_name
    portable_destination = output / portable_name
    assets = [
        copy_asset(installer, installer_destination),
        copy_asset(portable, portable_destination),
    ]
    for asset in assets:
        write_checksum(asset)
    write_metadata(
        output,
        platform="windows",
        edition=edition,
        tag=tag,
        version=version,
        assets=assets,
    )
    return assets


def collect_macos(
    dist: Path,
    output: Path,
    tag: str,
    edition: str | None = None,
) -> list[Path]:
    edition = resolve_edition(edition)
    version = read_version()
    filename = f"Sema_{version}_aarch64-{edition_suffix(edition)}.dmg"
    candidates = [dist / filename, output / filename]
    dmg = next((candidate for candidate in candidates if candidate.is_file()), None)
    if dmg is None:
        raise SystemExit(
            f"ERROR: macOS {edition} DMG not found: {candidates[0]}"
        )
    destination = output / filename
    asset = copy_asset(dmg, destination)
    write_checksum(asset)
    write_metadata(
        output,
        platform="macos",
        edition=edition,
        tag=tag,
        version=version,
        assets=[asset],
    )
    return [asset]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("windows", "macos", "combine"), required=True)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "release")
    parser.add_argument(
        "--tag",
        default=os.environ.get("SEMA_RELEASE_TAG")
        or os.environ.get("HARRY_RELEASE_TAG", ""),
    )
    parser.add_argument(
        "--edition",
        choices=("account", "local_key", "local-key"),
        default=None,
    )
    args = parser.parse_args(argv)

    args.output.mkdir(parents=True, exist_ok=True)
    if args.platform == "combine":
        checksum_path = combine_checksums(args.output)
        print(f"combined checksums: {checksum_path}")
        return 0

    try:
        edition = resolve_edition(args.edition)
    except BuildEditionError as error:
        raise SystemExit(f"ERROR: {error}") from error
    if args.platform == "windows":
        assets = collect_windows(args.dist, args.output, args.tag, edition)
    else:
        assets = collect_macos(args.dist, args.output, args.tag, edition)
    notice_exit = anti_ai_notice.main(
        [
            "--target-dir",
            str(args.output),
            "--edition",
            edition,
            "--platform",
            args.platform,
        ]
    )
    if notice_exit != 0:
        raise SystemExit(notice_exit)

    for asset in assets:
        print(f"asset: {asset.name} {asset.stat().st_size} bytes sha256={sha256(asset)}")
    print(f"metadata: {args.output / metadata_filename(args.platform, edition)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
