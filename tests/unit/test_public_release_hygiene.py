from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).resolve()
SANITIZER = ROOT / "scripts" / "release" / "check_public_sanitization.py"


class PublicReleaseHygieneTests(unittest.TestCase):
    def test_no_private_workspace_host_or_personal_home_path_is_tracked(self) -> None:
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout.split(b"\0")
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
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout.split(b"\0")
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

        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()
        manifest = "src-tauri/windows.manifest"
        public_token = f'        publicKeyToken="{module.COMMON_CONTROLS_PUBLIC_KEY_TOKEN}"'
        self.assertEqual(module.remove_manifest_public_token(manifest, public_token), "")
        self.assertEqual(module.remove_manifest_public_token("other.xml", public_token), public_token)
        extra = public_token + " extra"
        self.assertEqual(module.remove_manifest_public_token(manifest, extra), extra)
        reachable = module.reachable_commit_hashes()
        self.assertTrue(module.is_reachable_commit_token(head[:12], reachable))
        self.assertFalse(
            module.is_reachable_commit_token("".join(("dead", "beef", "cafe")), reachable)
        )
        self.assertTrue(module.is_calendar_date_token("20261213"))
        self.assertTrue(module.is_calendar_date_token("20261124"))
        self.assertFalse(module.is_calendar_date_token("2026" + "1313"))
        self.assertFalse(module.is_calendar_date_token("2026" + "121" + "a"))
        self.assertTrue(
            module.is_git_blob_index_line(
                "evidence.patch",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
            )
        )
        self.assertFalse(
            module.is_git_blob_index_line(
                "notes.md",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
            )
        )
        self.assertFalse(
            module.is_git_blob_index_line(
                "evidence.patch",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644 extra",
            )
        )
        self.assertIn(
            "61ed8c3f37b6375b4e6b0439a8daaadfbf8c3598",
            module.PUBLIC_HASH_ALLOWLIST,
        )


if __name__ == "__main__":
    unittest.main()
