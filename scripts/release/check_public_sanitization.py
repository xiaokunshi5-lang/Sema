#!/usr/bin/env python3
"""Reject new public commits that reintroduce private development references.

The public release repository is a sanitized mirror. Historical files may still
contain older references, so this check deliberately scans only the added lines
of a diff range instead of the whole tree.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HEX_TOKEN = re.compile(r"\b[0-9a-f]{7,40}\b")
# A Git patch index line has both blob IDs and the file mode. Requiring the
# complete form avoids treating arbitrary prose or malformed patch lines as
# patch metadata.
GIT_BLOB_INDEX_LINE = re.compile(
    r"index [0-9a-f]{7,40}\.\.[0-9a-f]{7,40} [0-7]{6}"
)
# Exact, full-length public upstream commits. Do not add short prefixes: a
# token that differs from a recorded hash must still be investigated.
PUBLIC_HASH_ALLOWLIST = {
    # yuxino/Mimi, MIT, v1.7.6; public source pin verified 2026-12-13.
    "bce7164fcea4591b912050c298c9b72bdbeb6f61",
    # weed-plan-md v2 workflow, MIT; public source pin verified 2026-12-13.
    "61ed8c3f37b6375b4e6b0439a8daaadfbf8c3598",
}
# Public Common Controls v6 assembly identity used by Windows, scoped to its manifest.
COMMON_CONTROLS_PUBLIC_KEY_TOKEN = "6595b64144ccf1df"
SUSPICIOUS_CREDENTIAL = re.compile(
    r"(?:"
    r"sk-(?:live|test)_[A-Za-z0-9_-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"xox[baprs]-[A-Za-z0-9-]{20,}|"
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
    r")"
)
BENIGN_NUMERIC_LITERAL = re.compile(
    r"(?:(?:max-age=|size = |admin-token-for-tests-)\d+)"
)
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


def git_diff(range_spec: str) -> str:
    result = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", range_spec],
        cwd=ROOT,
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
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def reachable_commit_hashes() -> set[str]:
    """Return commits already present in the candidate's public history."""

    result = subprocess.run(
        ["git", "rev-list", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def is_reachable_commit_token(token: str, reachable_hashes: set[str]) -> bool:
    return any(commit.startswith(token) for commit in reachable_hashes)


def is_calendar_date_token(token: str) -> bool:
    """Avoid treating valid compact YYYYMMDD dates as abbreviated commit IDs."""

    if len(token) != 8 or not token.isdigit():
        return False
    try:
        datetime.strptime(token, "%Y%m%d")
    except ValueError:
        return False
    return True


def is_git_blob_index_line(path: str, added: str) -> bool:
    """Recognize only complete Git blob metadata lines in patch files."""

    return path.endswith((".patch", ".diff")) and GIT_BLOB_INDEX_LINE.fullmatch(added) is not None


def hex_tokens_for_added_line(path: str, added: str) -> list[str]:
    """Return candidate hash tokens unless the line is strict patch metadata."""

    if is_git_blob_index_line(path, added):
        return []
    sanitized = remove_manifest_public_token(path, added)
    if path in {
        "uv.lock",
        "cloud/account_gateway/deploy/Caddyfile.template",
        "tests/unit/test_account_gateway.py",
    }:
        sanitized = BENIGN_NUMERIC_LITERAL.sub("", sanitized)
    if path == ".gitleaks.toml":
        sanitized = re.sub(r"\d{7,}", "", sanitized)
    return HEX_TOKEN.findall(sanitized)


def remove_manifest_public_token(path: str, added: str) -> str:
    if path == "src-tauri/windows.manifest":
        attribute = f'publicKeyToken="{COMMON_CONTROLS_PUBLIC_KEY_TOKEN}"'
        if added.strip() == attribute:
            return ""
    return added


def scan_added_line(
    path: str,
    added: str,
    known: set[str],
    reachable: set[str],
) -> list[str]:
    """Inspect one added line and return all sanitization findings."""

    if path in DETECTION_PATTERN_FILES:
        return []
    findings: list[str] = []
    tokens = hex_tokens_for_added_line(path, added)
    for token in tokens:
        if not token.strip("0"):
            # GitHub uses an all-zero SHA in first-push event payloads.
            continue
        if is_calendar_date_token(token):
            continue
        if (
            token not in known
            and token not in PUBLIC_HASH_ALLOWLIST
            and not is_reachable_commit_token(token, reachable)
        ):
            findings.append(
                f"{path}: new short hex token (possible private commit hash): {token}"
            )
    if SUSPICIOUS_CREDENTIAL.search(added):
        findings.append(f"{path}: suspected credential or private key")
    checks = [
        ("private tag", PRIVATE_TAG),
        ("private workspace host", WORKSPACE_HOST),
    ]
    if path not in PERSONAL_PATH_GUARD_FILES:
        checks.extend(
            [
                ("personal macOS home path", POSIX_HOME),
                ("personal Windows home path", WINDOWS_HOME),
            ]
        )
    for label, pattern in checks:
        if pattern.search(added):
            findings.append(f"{path}: {label}: {added.strip()}")
    return findings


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
        findings.extend(scan_added_line(current_file, added, known, reachable))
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
