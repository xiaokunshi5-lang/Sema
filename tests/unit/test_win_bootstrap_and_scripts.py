from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
WINDOWS_SCRIPTS = (
    SCRIPTS / "rollback.ps1",
    SCRIPTS / "rollback.bat",
)
WATCHDOG = SCRIPTS / "watchdog_gate.py"


def assert_crlf_without_bom(case: unittest.TestCase, path: Path) -> None:
    payload = path.read_bytes()
    case.assertTrue(payload, f"{path.name} must not be empty")
    case.assertFalse(payload.startswith(b"\xef\xbb\xbf"), f"{path.name} must not contain a BOM")
    case.assertIn(b"\r\n", payload, f"{path.name} must use CRLF")
    case.assertIsNone(re.search(rb"(?<!\r)\n", payload), f"{path.name} contains a lone LF")


class WindowsBootstrapAndScriptTests(unittest.TestCase):
    def test_gitattributes_declares_dual_platform_line_endings(self) -> None:
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        for rule in (
            "* text=auto eol=lf",
            "*.bat text eol=crlf",
            "*.cmd text eol=crlf",
            "*.ps1 text eol=crlf",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, attributes)

    def test_windows_rollback_scripts_are_crlf_and_bom_free(self) -> None:
        for path in WINDOWS_SCRIPTS:
            with self.subTest(path=path.name):
                assert_crlf_without_bom(self, path)

    def test_windows_rollback_scripts_have_no_retired_process_probe(self) -> None:
        for path in WINDOWS_SCRIPTS:
            text = path.read_text(encoding="utf-8").casefold()
            with self.subTest(path=path.name):
                self.assertNotIn("wmic", text)
                self.assertNotIn("git stash create", text)

    def test_powershell_rollback_contract_is_lossless_and_explicit(self) -> None:
        text = (SCRIPTS / "rollback.ps1").read_text(encoding="utf-8")
        for token in (
            "rescue/head_",
            "rescue/wip_",
            "--dry-run",
            "--list",
            "$ProtectedAssets",
            "$RuntimeFiles",
            "Get-CimInstance",
            "robocopy",
            "git reset --hard",
            "git clean",
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)
        for protected in (
            ".venv-v2",
            "node_modules",
            "src-tauri/target",
            "glossary_bank",
            "config/user_settings.json",
            "config/glossary.json",
            ".agents",
            ".env",
        ):
            with self.subTest(protected=protected):
                self.assertIn(protected, text)

    def test_batch_entrypoint_sets_utf8_and_propagates_exit_code(self) -> None:
        text = (SCRIPTS / "rollback.bat").read_text(encoding="utf-8")
        for token in (
            "chcp 65001",
            "PYTHONUTF8=1",
            "powershell",
            "rollback.ps1",
            "%ERRORLEVEL%",
            "exit /b",
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)

    def test_powershell_can_parse_script_when_available(self) -> None:
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if powershell is None:
            self.assertTrue((SCRIPTS / "rollback.ps1").is_file())
            return
        command = (
            "$ErrorActionPreference = 'Stop'; $null = [ScriptBlock]::Create("
            "(Get-Content -LiteralPath $env:HARRY_ROLLBACK_PARSE_FIXTURE -Raw))"
        )
        result = subprocess.run(
            [powershell, "-NoProfile", "-Command", command],
            env={**os.environ, "HARRY_ROLLBACK_PARSE_FIXTURE": str(SCRIPTS / "rollback.ps1")},
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_windows_entrypoints_require_explicit_target(self) -> None:
        if os.name != "nt":
            self.assertTrue((SCRIPTS / "rollback.bat").is_file())
            return
        result = subprocess.run(
            ["cmd", "/c", str(SCRIPTS / "rollback.bat")],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Usage", result.stdout + result.stderr)

    def test_windows_list_and_dry_run_do_not_mutate_repository(self) -> None:
        if os.name != "nt":
            self.assertTrue((SCRIPTS / "rollback.ps1").is_file())
            return
        with tempfile.TemporaryDirectory(prefix="rollback-win-dryrun-") as temporary:
            repo = Path(temporary)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.name", "Rollback Test"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.email", "rollback-test@local"],
                cwd=repo,
                check=True,
            )
            (repo / "tracked.txt").write_text("stable\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "stable"], cwd=repo, check=True)

            for arguments in (["--list"], ["HEAD", "--dry-run"]):
                result = subprocess.run(
                    ["cmd", "/c", str(SCRIPTS / "rollback.bat"), *arguments],
                    cwd=repo,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse((repo / ".tmp").exists())
                status = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=repo,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(status.stdout.strip(), "")
                branches = subprocess.run(
                    ["git", "branch", "--list", "rescue/*"],
                    cwd=repo,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(branches.stdout.strip(), "")

    def test_python_watchdog_uses_standard_library_and_exit_codes(self) -> None:
        text = WATCHDOG.read_text(encoding="utf-8")
        for token in ("101", "102", "103", "104", "105", "106", "107", "108"):
            with self.subTest(token=token):
                self.assertIn(token, text)
        self.assertIn("adapt_command_for_platform", text)
        self.assertIn(r".venv-v2\Scripts\python.exe", text)
        self.assertNotIn("requests", text)

    def test_python_watchdog_self_test_passes(self) -> None:
        result = subprocess.run(
            [sys.executable, str(WATCHDOG), "--self-test"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WATCHDOG SELF-TEST PASS", result.stdout)

    def test_python_watchdog_exports_platform_helpers_for_ci(self) -> None:
        spec = importlib.util.spec_from_file_location("watchdog_gate_under_test", WATCHDOG)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        self.assertEqual(
            module.adapt_command_for_platform(
                ".venv-v2/bin/python -m pytest -q tests/",
                "Windows",
            ),
            r".venv-v2\Scripts\python.exe -m pytest -q tests/",
        )
        self.assertTrue(module.detect_cheat_hits("+@pytest.mark.skip"))
        self.assertFalse(module.detect_cheat_hits("+def test_real_behavior():"))
        self.assertEqual(module.extract_bench_value("0.125\n"), 0.125)
        self.assertIsNone(module.extract_bench_value("0.125\nextraneous trailing line\n"))


if __name__ == "__main__":
    unittest.main()
