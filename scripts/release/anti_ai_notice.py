#!/usr/bin/env python3
"""Copy the AI-usage notice and emit integrity metadata for release packages."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTICE_SOURCE = ROOT / "AI_USAGE_NOTICE.txt"
NOTICE_FILENAME = "AI_USAGE_NOTICE.txt"
METADATA_FILENAME = "BUILD-AI-NOTICE.json"
_VERSION_PATTERN = re.compile(r"^Version:\s*([^\s]+)\s*$", re.MULTILINE)


def _utc_build_time() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_notice(source: Path) -> tuple[bytes, str]:
    try:
        content = source.read_bytes()
        text = content.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SystemExit(f"ERROR: cannot read notice source {source}: {error}") from error
    match = _VERSION_PATTERN.search(text)
    if match is None:
        raise SystemExit(f"ERROR: notice version header missing in {source}")
    return content, match.group(1)


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _flatten_targets(groups: list[list[Path]]) -> list[Path]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for group in groups:
        for target in group:
            resolved = target.expanduser().resolve()
            if resolved not in seen:
                seen.add(resolved)
                unique.append(target.expanduser())
    return unique


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target-dir",
        action="append",
        nargs="+",
        type=Path,
        required=True,
        metavar="DIR",
        help="Release directory to populate; may be repeated or accept multiple paths.",
    )
    parser.add_argument(
        "--edition",
        default="",
        help="Optional build edition label recorded in BUILD-AI-NOTICE.json.",
    )
    parser.add_argument(
        "--platform",
        choices=("windows", "macos"),
        default="",
        help="Optional platform label for unique per-artifact notice filenames.",
    )
    args = parser.parse_args(argv)

    notice_bytes, version = _read_notice(NOTICE_SOURCE)
    notice_sha256 = hashlib.sha256(notice_bytes).hexdigest()
    build_time = _utc_build_time()
    edition = args.edition.strip()
    platform = args.platform.strip()
    notice_filename = NOTICE_FILENAME
    metadata_filename = METADATA_FILENAME
    if platform:
        edition_key = (edition or "default").replace("_", "-")
        notice_filename = f"AI_USAGE_NOTICE-{platform}-{edition_key}.txt"
        metadata_filename = f"BUILD-AI-NOTICE-{platform}-{edition_key}.json"
    metadata: dict[str, str] = {
        "version": version,
        "sha256": notice_sha256,
        "build_time": build_time,
        "notice_file": notice_filename,
    }
    if edition:
        metadata["edition"] = edition
    if platform:
        metadata["platform"] = platform
    metadata_bytes = (
        json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    targets = _flatten_targets(args.target_dir)
    for target in targets:
        target.mkdir(parents=True, exist_ok=True)
        notice_destination = target / notice_filename
        if notice_destination.resolve() != NOTICE_SOURCE.resolve():
            _atomic_write_bytes(notice_destination, notice_bytes)
        _atomic_write_bytes(target / metadata_filename, metadata_bytes)
        print(f"AI usage notice: {notice_destination} version={version} sha256={notice_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
