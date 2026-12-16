#!/usr/bin/env python3
"""Reject new public commits that reintroduce private development references.

The public release repository is a sanitized mirror. Historical files may still
contain older references, so this check deliberately scans only the added lines
of a diff range instead of the whole tree.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HEX_TOKEN = re.compile(r"\b[0-9a-f]{7,40}\b")
# Public upstream pin (Mimi) that may legitimately appear on a new line.
PUBLIC_HASH_ALLOWLIST = {"bce7164"}
PRIVATE_TAG = re.compile(
    r"(?:post-fix-OVERLAY-RESIZE|post-fix-R18|post-fix-R155S|"
    r"checkpoint-r18|checkpoint-r155|checkpoint-r16|"
    r"fix-attempt/(?:OVERLAY-RESIZE|R18|R155)|"
    r"pre-fix-overlay-resize|pre-fix-r18|pre-fix-r155|pre-feature-p6)"
)
WORKSPACE_HOST = re.compile(r"llm-[a-z0-9]{8,}\.cn-beijing\.maas\.aliyuncs\.com")
POSIX_HOME = re.compile(r"/Users/[A-Za-z0-9._-]+/")
WINDOWS_HOME = re.compile(r"[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._-]+[\\/]")

PERSONAL_PATH_GUARD_FILES = {
    "tests/unit/test_public_release_hygiene.py",
    "tests/unit/test_bootstrap_config.py",
}
DETECTION_PATTERN_FILES = {
    "scripts/release/check_public_sanitization.py",
}


def clean_git_environment() -> dict[str, str]:
    """Drop ephemeral command-line Git config inherited from tool runners."""

    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_CONFIG_")
    }


def git_diff(range_spec: str) -> str:
    result = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", range_spec],
        cwd=ROOT,
        env=clean_git_environment(),
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"ERROR: git diff {range_spec} failed: {result.stderr.strip()}")
    return result.stdout


def known_hex_tokens(base: str) -> set[str]:
    """Collect short hex tokens already present in the base public tree.

    Any *new* 7-40 character hex token in an added line is treated as a
    possible private commit hash. Existing public hashes remain allowed, so
    the check does not require a hard-coded private-hash list in the public
    repository.
    """

    result = subprocess.run(
        ["git", "grep", "-hoE", HEX_TOKEN.pattern, base, "--", "."],
        cwd=ROOT,
        env=clean_git_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def reachable_commit_hashes() -> set[str]:
    """Return commits already present in the candidate's public history."""

    result = subprocess.run(
        ["git", "rev-list", "HEAD"],
        cwd=ROOT,
        env=clean_git_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def is_reachable_commit_token(token: str, reachable_hashes: set[str]) -> bool:
    return any(commit.startswith(token) for commit in reachable_hashes)


def scan(range_spec: str) -> list[str]:
    findings: list[str] = []
    current_file = ""
    base = range_spec.split("..")[0] or "HEAD~1"
    if set(base) == {"0"}:
        base = "HEAD~1"
    known = known_hex_tokens(base)
    reachable = reachable_commit_hashes()
    for line in git_diff(range_spec).splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        added = line[1:]
        if current_file in DETECTION_PATTERN_FILES:
            continue
        for token in HEX_TOKEN.findall(added):
            if not token.strip("0"):
                # GitHub uses an all-zero SHA in first-push event payloads.
                continue
            if (
                token not in known
                and token not in PUBLIC_HASH_ALLOWLIST
                and not is_reachable_commit_token(token, reachable)
            ):
                findings.append(
                    f"{current_file}: new short hex token (possible private commit hash): {token}"
                )
        checks = [
            ("private tag", PRIVATE_TAG),
            ("private workspace host", WORKSPACE_HOST),
        ]
        if current_file not in PERSONAL_PATH_GUARD_FILES:
            checks.extend(
                [
                    ("personal macOS home path", POSIX_HOME),
                    ("personal Windows home path", WINDOWS_HOME),
                ]
            )
        for label, pattern in checks:
            if pattern.search(added):
                findings.append(f"{current_file}: {label}: {added.strip()}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--range", default="HEAD~1..HEAD", help="git diff range to scan")
    args = parser.parse_args(argv)
    findings = scan(args.range)
    if findings:
        for finding in findings:
            print(f"ERROR: {finding}", file=sys.stderr)
        return 1
    print(f"public sanitization check PASS ({args.range})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
