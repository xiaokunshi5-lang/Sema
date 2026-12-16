#!/usr/bin/env python3
"""Build and validate the public PyInstaller sidecar."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GLOSSARY_DIR = ROOT / "glossary_bank"
EXPECTED_PACKS = {"00_base_emergency.json", "01_curated_everyday.json"}
TARGET_TRIPLE = "aarch64-apple-darwin"
WINDOWS_TARGET_TRIPLE = "x86_64-pc-windows-msvc"
WINDOWS_OUTPUT = ROOT / "src-tauri" / "binaries" / f"harry-sidecar-{WINDOWS_TARGET_TRIPLE}.exe"
DEFAULT_OUTPUT = ROOT / "src-tauri" / "binaries" / f"harry-sidecar-{TARGET_TRIPLE}"


def glossary_count() -> int:
    total = 0
    for path in GLOSSARY_DIR.glob("*.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"glossary pack must be an object: {path.name}")
        for key in ("asr_fixes", "terms_zh_to_en", "terms_en_to_zh"):
            value = payload.get(key, {})
            if isinstance(value, (dict, list)):
                total += len(value)
    return total


def check_static(target: str = "macos") -> list[str]:
    errors: list[str] = []
    machine = platform.machine().lower()
    if target == "windows":
        if platform.system() != "Windows" or machine not in {"amd64", "x86_64"} or sys.maxsize < 2**32:
            errors.append("Windows sidecar builds require Windows x64 and 64-bit Python")
    else:
        if platform.system() != "Darwin":
            errors.append("build_sidecar requires macOS")
        if machine not in {"arm64", "aarch64"}:
            errors.append("build_sidecar requires Apple Silicon arm64")
    found = {path.name for path in GLOSSARY_DIR.glob("*.json")}
    if found != EXPECTED_PACKS:
        errors.append(f"unexpected glossary packs: {sorted(found)}")
    try:
        count = glossary_count()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        errors.append(str(error))
        count = 999
    if count > 250:
        errors.append(f"glossary count exceeds 250: {count}")
    required_files = [ROOT / "config" / "provider_catalog.json", ROOT / "app" / "main.py"]
    mac_config = ROOT / "src-tauri" / "tauri.macos.conf.json"
    if target == "macos":
        required_files.extend([
            mac_config,
            ROOT / "src-tauri" / "Info.plist",
            ROOT / "src-tauri" / "Entitlements.plist",
        ])
    for required in required_files:
        if not required.is_file():
            errors.append(f"missing packaging input: {required.relative_to(ROOT)}")
    if target == "macos" and mac_config.is_file():
        config = json.loads(mac_config.read_text(encoding="utf-8"))
        if "binaries/harry-sidecar" not in config.get("bundle", {}).get("externalBin", []):
            errors.append("tauri externalBin does not declare binaries/harry-sidecar")
        if config.get("bundle", {}).get("macOS", {}).get("minimumSystemVersion") != "13.0":
            errors.append("tauri minimumSystemVersion must be 13.0")
    return errors


def pyinstaller_command(target: str = "macos") -> list[str]:
    build_prefix = "windows-sidecar" if target == "windows" else "r16-sidecar"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        "harry-sidecar",
        "--paths",
        str(ROOT),
        "--collect-submodules",
        "sounddevice",
        "--add-data",
        f"{GLOSSARY_DIR}{os.pathsep}glossary_bank",
        "--add-data",
        f"{ROOT / 'config' / 'provider_catalog.json'}{os.pathsep}config",
        "--distpath",
        str(ROOT / ".tmp" / f"{build_prefix}-dist"),
        "--workpath",
        str(ROOT / ".tmp" / f"{build_prefix}-work"),
        "--specpath",
        str(ROOT / ".tmp" / f"{build_prefix}-spec"),
    ]
    if target == "windows":
        command.extend(["--collect-all", "pyaudiowpatch"])
    frontend_dist = ROOT / "frontend" / "dist"
    if frontend_dist.is_dir():
        command.extend(
            ["--add-data", f"{frontend_dist}{os.pathsep}frontend/dist"]
        )
    notice_path = ROOT / "AI_USAGE_NOTICE.txt"
    if notice_path.is_file():
        command.extend(["--add-data", f"{notice_path}{os.pathsep}."])
    command.append(str(ROOT / "app" / "main.py"))
    return command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="validate inputs only")
    parser.add_argument("--dry-run", action="store_true", help="print build command")
    parser.add_argument("--platform", choices=("macos", "windows"), default="macos")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    build_windows = args.platform == "windows"
    output = args.output or (WINDOWS_OUTPUT if build_windows else DEFAULT_OUTPUT)
    target_triple = WINDOWS_TARGET_TRIPLE if build_windows else TARGET_TRIPLE
    errors = check_static(args.platform)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    count = glossary_count()
    print(f"sidecar target={target_triple} glossary_terms={count}")
    if args.check:
        print("SIDECAR-CHECK PASS")
        return 0

    command = pyinstaller_command(args.platform)
    if args.dry_run:
        print(" ".join(str(part) for part in command))
        return 0
    if importlib.util.find_spec("PyInstaller") is None:
        print(
            "ERROR: PyInstaller is not installed. Run `uv sync --frozen` in the repository.",
            file=sys.stderr,
        )
        return 2

    if build_windows and importlib.util.find_spec("pyaudiowpatch") is None:
        print("ERROR: WASAPI support is missing. Run `uv sync --frozen` with UV_PROJECT_ENVIRONMENT=.venv-v2.", file=sys.stderr)
        return 2

    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode != 0:
        return completed.returncode
    built = ROOT / ".tmp" / (
        "windows-sidecar-dist/harry-sidecar.exe" if build_windows else "r16-sidecar-dist/harry-sidecar"
    )
    if not built.is_file():
        print(f"ERROR: PyInstaller did not create {built}", file=sys.stderr)
        return 3
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, output)
    output.chmod(0o755)
    print(f"Sidecar written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
