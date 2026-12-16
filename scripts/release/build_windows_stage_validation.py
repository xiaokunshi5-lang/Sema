#!/usr/bin/env python3
"""Build the reproducible Windows stage-validation artifact."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
STAGE_INPUTS: dict[int, dict[str, str]] = {
    1: {
        "validate-stage.cmd": "scripts/windows/stage-validation/validate-stage.cmd",
        "validate-stage.ps1": "scripts/windows/stage-validation/validate-stage.ps1",
        "WINDOWS_VALIDATION.md": (
            "scripts/windows/stage-validation/WINDOWS_VALIDATION.md"
        ),
        "validation-cases.json": (
            "scripts/windows/stage-validation/validation-cases.json"
        ),
        "files/rollback.ps1": "scripts/rollback.ps1",
        "files/rollback.bat": "scripts/rollback.bat",
        "files/watchdog_gate.py": "scripts/watchdog_gate.py",
        "files/PROJECT_CONTRACT.md": ".agents/PROJECT_CONTRACT.md",
    }
}
STAGE_ROUNDS = {1: ("R01", "R02")}
WINDOWS_EOL_SUFFIXES = {".cmd", ".ps1"}
WINDOWS_PACKAGE_TEXT_SUFFIXES = {".cmd", ".bat", ".ps1"}


class BuildFailure(RuntimeError):
    pass


def git(*arguments: str) -> str:
    result = subprocess.run(
        ("git", *arguments),
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise BuildFailure(result.stderr.strip() or f"git {' '.join(arguments)} failed")
    return result.stdout.strip()


def git_bytes(*arguments: str) -> bytes:
    result = subprocess.run(
        ("git", *arguments),
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise BuildFailure(message or f"git {' '.join(arguments)} failed")
    return result.stdout


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def stage_inputs(stage: int) -> dict[str, str]:
    try:
        return STAGE_INPUTS[stage]
    except KeyError as error:
        raise BuildFailure(f"unsupported stage: {stage}") from error


def package_name(stage: int) -> str:
    rounds = "-".join(label.lower() for label in STAGE_ROUNDS[stage])
    return f"windows-stage-{stage}-{rounds}-validation.zip"


def check_inputs(stage: int) -> None:
    inputs = stage_inputs(stage)
    for relative in inputs.values():
        path = ROOT / relative
        if not path.is_file():
            raise BuildFailure(f"missing validation input: {relative}")

    for relative in inputs.values():
        path = ROOT / relative
        if path.suffix.lower() not in WINDOWS_EOL_SUFFIXES:
            continue
        payload = path.read_bytes()
        if payload.startswith(b"\xef\xbb\xbf"):
            raise BuildFailure(f"{relative} must not contain a UTF-8 BOM")
        if b"\r\n" not in payload or re.search(rb"(?<!\r)\n", payload):
            raise BuildFailure(f"{relative} must use CRLF line endings")

    for relative in ("scripts/rollback.ps1", "scripts/rollback.bat"):
        text = (ROOT / relative).read_text(encoding="utf-8").casefold()
        if "w" + "mic" in text:
            raise BuildFailure(f"retired process command found in {relative}")

    cases_path = ROOT / inputs["validation-cases.json"]
    try:
        cases = json.loads(cases_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise BuildFailure(f"invalid validation-cases.json: {error}") from error
    case_ids = [str(case.get("id", "")) for case in cases]
    if not case_ids or any(not case_id for case_id in case_ids):
        raise BuildFailure("validation-cases.json must contain non-empty CASE ids")
    if len(case_ids) != len(set(case_ids)):
        raise BuildFailure("validation-cases.json contains duplicate CASE ids")


def commit_metadata(source_commit: str) -> tuple[str, str, datetime]:
    resolved = git("rev-parse", "--verify", f"{source_commit}^{{commit}}")
    commit_epoch = int(git("show", "-s", "--format=%ct", resolved))
    captured_at = git("show", "-s", "--format=%cI", resolved)
    commit_time = datetime.fromtimestamp(commit_epoch, tz=timezone.utc)
    return resolved, captured_at, commit_time


def build_metadata(stage: int, source_commit: str, captured_at: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "artifact_name": package_name(stage),
        "stage": stage,
        "rounds": list(STAGE_ROUNDS[stage]),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "source_commit": source_commit,
        "artifact_commit": source_commit,
        "commit_captured_at": captured_at,
        "verification_host": "Windows 10/11 x64 physical host",
        "verification_runtime": {
            "powershell": "Windows PowerShell 5.1",
            "git": "Git for Windows",
            "python": "3.12 for watchdog self-test",
        },
        "privacy": "No .env contents, credentials, user state or build output.",
    }


def write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def zip_timestamp(commit_time: datetime) -> tuple[int, int, int, int, int, int]:
    value = commit_time.timetuple()[:6]
    if value[0] < 1980:
        return (1980, 1, 1, 0, 0, 0)
    return value


def normalize_package_text(relative: str, payload: bytes) -> bytes:
    if Path(relative).suffix.lower() not in WINDOWS_PACKAGE_TEXT_SUFFIXES:
        return payload
    if payload.startswith(b"\xef\xbb\xbf"):
        payload = payload[3:]
    return payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")


def read_commit_input(resolved: str, relative: str) -> bytes:
    try:
        payload = git_bytes("cat-file", "blob", f"{resolved}:{relative}")
    except BuildFailure as error:
        raise BuildFailure(f"missing validation input at {resolved}: {relative}") from error
    return normalize_package_text(relative, payload)


def build_archive(stage: int, output: Path, source_commit: str) -> tuple[str, int]:
    inputs = stage_inputs(stage)
    required_clean = git("status", "--porcelain")
    if required_clean:
        raise BuildFailure("working tree must be clean before building the candidate package")

    resolved, captured_at, commit_time = commit_metadata(source_commit)
    if resolved != git("rev-parse", "--verify", "HEAD^{commit}"):
        raise BuildFailure("source commit must match the checked-out HEAD")

    with tempfile.TemporaryDirectory(prefix="sema-stage-validation-") as temporary:
        package_root = Path(temporary) / "package"
        package_root.mkdir(parents=True)
        for destination, source in inputs.items():
            target = package_root / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read_commit_input(resolved, source))

        write_json(
            package_root / "BUILD-METADATA.json",
            build_metadata(stage, resolved, captured_at),
        )

        files = sorted(
            path.relative_to(package_root).as_posix()
            for path in package_root.rglob("*")
            if path.is_file()
        )
        checksum_lines = [
            f"{sha256_file(package_root / relative)} *{relative}" for relative in files
        ]
        (package_root / "SHA256SUMS.txt").write_text(
            "\n".join(checksum_lines) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            output.unlink()
        archive_files = sorted(
            path.relative_to(package_root).as_posix()
            for path in package_root.rglob("*")
            if path.is_file()
        )
        with zipfile.ZipFile(
            output,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            for relative in archive_files:
                entry = zipfile.ZipInfo(relative, date_time=zip_timestamp(commit_time))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, (package_root / relative).read_bytes())

    return sha256_file(output), output.stat().st_size


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=int, default=1)
    parser.add_argument("--source-commit", default="HEAD")
    parser.add_argument(
        "--output",
        type=Path,
        help="Output ZIP path; defaults to release/<artifact-name>.",
    )
    parser.add_argument("--check", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_args(argv)
    try:
        check_inputs(arguments.stage)
        if arguments.check:
            print("STAGE VALIDATION CHECK PASS")
            return 0
        output = arguments.output or (ROOT / "release" / package_name(arguments.stage))
        digest, size = build_archive(
            arguments.stage,
            output.resolve(),
            arguments.source_commit,
        )
        print(f"PACKAGE PASS path={output.resolve()}")
        print(f"PACKAGE SHA256={digest}")
        print(f"PACKAGE BYTES={size}")
        return 0
    except BuildFailure as failure:
        print(f"STAGE VALIDATION FAIL: {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
