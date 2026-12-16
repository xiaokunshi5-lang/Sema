from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).resolve()
SANITIZER = ROOT / "scripts" / "release" / "check_public_sanitization.py"


def clean_git_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_CONFIG_")
    }


class PublicReleaseHygieneTests(unittest.TestCase):
    def test_no_private_workspace_host_or_personal_home_path_is_tracked(self) -> None:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            env=clean_git_environment(),
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            result.stderr.decode("utf-8", errors="replace"),
        )
        tracked = result.stdout.split(b"\0")
        patterns = [
            re.compile(rb"llm-[a-z0-9]{8,}\.cn-beijing\.maas\.aliyuncs\.com"),
            re.compile(rb"/Users/[A-Za-z0-9._-]+/"),
            re.compile(rb"[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._-]+[\\/]"),
        ]

        findings: list[str] = []
        for raw_name in tracked:
            if not raw_name:
                continue
            path = ROOT / raw_name.decode("utf-8")
            if path.resolve() == SELF or not path.is_file():
                continue
            payload = path.read_bytes()
            if b"\0" in payload[:4096]:
                continue
            for pattern in patterns:
                if pattern.search(payload):
                    findings.append(f"{path.relative_to(ROOT)}: {pattern.pattern!r}")

        self.assertEqual(findings, [])

    def test_secret_file_is_ignored_and_example_is_safe_and_portable(self) -> None:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            env=clean_git_environment(),
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            result.stderr.decode("utf-8", errors="replace"),
        )
        tracked = result.stdout.split(b"\0")
        self.assertNotIn(b".env", tracked)

        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn(
            "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here",
            example,
        )
        self.assertIn("QWEN_REALTIME_WS_URL=\n", example)
        self.assertIn("CHUNK_SIZE=800", example)
        self.assertNotIn("maas.aliyuncs.com", example)

    def test_sanitizer_allows_only_reachable_commit_tokens(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "check_public_sanitization_under_test",
            SANITIZER,
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)

        head_result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            env=clean_git_environment(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(head_result.returncode, 0, head_result.stderr)
        head = head_result.stdout.strip()
        reachable = module.reachable_commit_hashes()
        self.assertTrue(module.is_reachable_commit_token(head[:12], reachable))
        self.assertFalse(
            module.is_reachable_commit_token("".join(("dead", "beef", "cafe")), reachable)
        )


if __name__ == "__main__":
    unittest.main()
