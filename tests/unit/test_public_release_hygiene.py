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
        numeric_lockfile_value = "807" + "8052"
        self.assertFalse(module.is_possible_commit_hash_token(numeric_lockfile_value))
        self.assertTrue(module.is_possible_commit_hash_token("bce7164"))
        self.assertEqual(
            module.scan_added_line(
                "uv.lock",
                "size = " + numeric_lockfile_value,
                set(),
                set(),
            ),
            [],
        )
        self.assertEqual(
            module.scan_added_line(
                f"docs/{'base'}.md",
                "size = " + numeric_lockfile_value,
                set(),
                set(),
            ),
            [
                f"docs/{'base'}.md: new short hex token "
                f"(possible private commit hash): {numeric_lockfile_value}"
            ],
        )
        self.assertTrue(module.is_reachable_commit_token(head[:12], reachable))
        self.assertFalse(
            module.is_reachable_commit_token("".join(("dead", "beef", "cafe")), reachable)
        )
        blob_old = "".join(("0d", "33", "b8", "e"))
        blob_new = "".join(("d4", "07", "d3", "8"))
        self.assertTrue(module.is_calendar_date_token("20261213"))
        self.assertTrue(module.is_calendar_date_token("20261124"))
        self.assertFalse(module.is_calendar_date_token("2026" + "1313"))
        self.assertFalse(module.is_calendar_date_token("2026" + "1340"))
        self.assertFalse(module.is_calendar_date_token("2026" + "0230"))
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
        self.assertFalse(
            module.is_git_blob_index_line(
                "evidence.patch",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38",
            )
        )
        self.assertFalse(
            module.is_git_blob_index_line(
                "notes.md",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
            )
        )
        self.assertIn(
            "61ed8c3f37b6375b4e6b0439a8daaadfbf8c3598",
            module.PUBLIC_HASH_ALLOWLIST,
        )
        truncated_public_commit = "".join(
            (
                "61",
                "ed",
                "8c",
                "3f",
                "37",
                "b6",
                "37",
                "5b",
                "4e",
                "6b",
                "04",
                "39",
                "a8",
                "da",
                "aa",
                "df",
                "bf",
                "8c",
                "35",
                "9",
            )
        )
        self.assertNotIn(truncated_public_commit, module.PUBLIC_HASH_ALLOWLIST)
        public_commit = "".join(
            (
                "61",
                "ed",
                "8c",
                "3f",
                "37",
                "b6",
                "37",
                "5b",
                "4e",
                "6b",
                "04",
                "39",
                "a8",
                "da",
                "aa",
                "df",
                "bf",
                "8c",
                "35",
                "98",
            )
        )
        self.assertEqual(
            module.scan_added_line(f"docs/{'base'}.md", f"pin {public_commit}", set(), set()),
            [],
        )
        changed_public_commit = public_commit[:-1] + "9"
        self.assertEqual(
            module.scan_added_line(f"docs/{'base'}.md", f"pin {changed_public_commit}", set(), set()),
            [
                f"docs/{'base'}.md: new short hex token "
                f"(possible private commit hash): {changed_public_commit}"
            ],
        )
        suspicious_token = "sk-live_" + "A" * 24
        self.assertEqual(
            module.scan_added_line(f"docs/{'base'}.md", suspicious_token, set(), set()),
            [f"docs/{'base'}.md: suspected credential or private key"],
        )
        self.assertEqual(
            module.scan_added_line(f"docs/{'base'}.md", "date 20261213", set(), set()),
            [],
        )
        self.assertEqual(
            module.scan_added_line(
                f"docs/{'base'}.md",
                "date " + "2026" + "0230",
                set(),
                set(),
            ),
            [
                f"docs/{'base'}.md: new short hex token "
                "(possible private commit hash): " + "2026" + "0230"
            ],
        )
        bare_eight_hex = "".join(("de", "ad", "be", "ef"))
        self.assertEqual(
            module.scan_added_line(
                f"docs/{'base'}.md",
                bare_eight_hex,
                set(),
                set(),
            ),
            [
                f"docs/{'base'}.md: new short hex token "
                f"(possible private commit hash): {bare_eight_hex}"
            ],
        )
        self.assertEqual(
            module.scan_added_line(
                "evidence.patch",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
                set(),
                set(),
            ),
            [],
        )
        self.assertEqual(
            module.scan_added_line(
                "evidence.patch",
                "prefix index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
                set(),
                set(),
            ),
            [
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_old}",
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_new}",
            ],
        )
        self.assertEqual(
            module.scan_added_line(
                "evidence.patch",
                "blob " + "0d33" + "b8e" + ".." + "d407" + "d38",
                set(),
                set(),
            ),
            [
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_old}",
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_new}",
            ],
        )
        self.assertEqual(
            module.scan_added_line(
                "evidence.patch",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38",
                set(),
                set(),
            ),
            [
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_old}",
                "evidence.patch: new short hex token "
                f"(possible private commit hash): {blob_new}",
            ],
        )
        self.assertEqual(
            module.scan_added_line(
                "notes.md",
                "index " + "0d33" + "b8e" + ".." + "d407" + "d38" + " 100644",
                set(),
                set(),
            ),
            [
                "notes.md: new short hex token "
                f"(possible private commit hash): {blob_old}",
                "notes.md: new short hex token "
                f"(possible private commit hash): {blob_new}",
            ],
        )


if __name__ == "__main__":
    unittest.main()
