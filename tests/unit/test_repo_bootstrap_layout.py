from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from tests.shell_support import bash_executable


ROOT = Path(__file__).resolve().parents[2]


class RepositoryBootstrapLayoutTests(unittest.TestCase):
    def test_required_directories_exist(self) -> None:
        required = [
            "app/audio",
            "app/bypass",
            "app/engines",
            "app/glossary",
            "config",
            "docs/workflows",
            "frontend",
            "glossary_bank",
            "legacy/v1",
            "scripts",
            "src-tauri",
            "tests/unit",
        ]
        for relative in required:
            with self.subTest(path=relative):
                self.assertTrue((ROOT / relative).is_dir())

    def test_workflow_assets_and_entrypoints_exist(self) -> None:
        required = [
            "启动同传系统.command",
            "start.sh",
            "requirements.txt",
            "scripts/init_project_contract.sh",
            "scripts/capture_baseline.sh",
            "scripts/watchdog_gate.sh",
            "scripts/fix_attempt.sh",
            "scripts/rollback.sh",
            "docs/workflows/计划工作流.md",
            "docs/workflows/项目契约模板.md",
            "docs/MAC_EXECUTION_PLAN.md",
        ]
        for relative in required:
            with self.subTest(path=relative):
                self.assertTrue((ROOT / relative).is_file())

        for relative in [
            "启动同传系统.command",
            "start.sh",
            "scripts/rollback.sh",
        ]:
            with self.subTest(executable=relative):
                self.assertTrue(os.access(ROOT / relative, os.X_OK))

    def test_ignore_and_line_ending_contract_supports_both_platforms(self) -> None:
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")

        for pattern in [
            ".env",
            ".venv/",
            ".venv-*/",
            ".DS_Store",
            "[Tt]humbs.db",
            "[Dd]esktop.ini",
            "node_modules/",
            "src-tauri/target/",
            ".tmp/",
            "exports/*",
            "config/user_settings.json",
            "coverage/",
            "*.dmp",
            "*.stackdump",
            "npm-debug.log*",
        ]:
            with self.subTest(ignore=pattern):
                self.assertIn(pattern, ignore)

        self.assertIn("*.command text eol=lf", attributes)
        self.assertIn("*.ps1 text eol=crlf", attributes)
        self.assertIn("*.cmd text eol=crlf", attributes)
        self.assertIn("*.bat text eol=crlf", attributes)
        self.assertIn("*.py text eol=lf", attributes)

    def test_shell_scripts_parse(self) -> None:
        scripts = sorted((ROOT / "scripts").glob("*.sh"))
        scripts.extend([ROOT / "start.sh", ROOT / "启动同传系统.command"])
        bash = bash_executable()

        for script in scripts:
            with self.subTest(script=script.name):
                result = subprocess.run(
                    [bash, "-n", script.relative_to(ROOT).as_posix()],
                    cwd=ROOT,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_windows_rollback_entrypoints_exist(self) -> None:
        for relative in ["scripts/rollback.ps1", "scripts/rollback.bat"]:
            with self.subTest(path=relative):
                self.assertTrue((ROOT / relative).is_file())

    def test_manual_ci_tests_mac_arm64_without_requiring_windows_packaging(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        dispatch = workflow.split("  workflow_dispatch:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("windows_package:", dispatch)
        self.assertIn("type: boolean", dispatch)
        self.assertIn("default: false", dispatch)
        mac_job = workflow.split("  python-macos:\n", 1)[1].split("  python-windows:\n", 1)[0]
        self.assertIn("runs-on: macos-26", mac_job)
        self.assertIn('test "$(uname -m)" = arm64', mac_job)
        self.assertIn("rustup target add aarch64-apple-darwin", mac_job)
        self.assertIn("frontend-dist-account", mac_job)
        package_job = workflow.split("  windows-package:\n", 1)[1].split("  hygiene:\n", 1)[0]
        self.assertIn("(github.event_name == 'workflow_dispatch' && inputs.windows_package)", package_job)
        self.assertIn("edition: [account, local_key]", package_job)
        self.assertIn("windows-${{ matrix.edition }}-release-assets", package_job)

        frontend_job = workflow.split("  frontend:\n", 1)[1].split("  python-macos:\n", 1)[0]
        self.assertIn("edition: [account, local_key]", frontend_job)
        self.assertIn("VITE_HARRY_EDITION: ${{ matrix.edition }}", frontend_job)
        self.assertIn("frontend-dist-${{ matrix.edition }}", frontend_job)

        windows_test_job = workflow.split("  python-windows:\n", 1)[1].split("  windows-package:\n", 1)[0]
        self.assertIn("Create temporary Rust sidecar placeholder", windows_test_job)
        self.assertIn("harry-sidecar-x86_64-pc-windows-msvc.exe", windows_test_job)
        self.assertIn("Remove temporary Rust sidecar placeholder", windows_test_job)
        self.assertIn("if: always()", windows_test_job)

    def test_windows_stage_pr_packages_the_candidate_commit(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        package_job = workflow.split("  windows-package:\n", 1)[1].split("  hygiene:\n", 1)[0]
        self.assertIn("needs: python-windows", package_job)
        self.assertIn("github.event_name == 'pull_request'", package_job)
        self.assertIn("startsWith(github.head_ref, 'windows/stage-')", package_job)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha || github.sha }}", package_job)
        self.assertIn("$env:GITHUB_SHA = git rev-parse HEAD", package_job)
        self.assertIn("--edition ${{ matrix.edition }}", package_job)

    def test_windows_package_job_reports_missing_scripts_before_building(self) -> None:
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("Verify Windows packaging scripts", workflow)
        self.assertIn("package-windows.ps1", workflow)
        self.assertIn("package-windows-portable.ps1", workflow)
        self.assertIn("Windows packaging is not implemented yet", workflow)


if __name__ == "__main__":
    unittest.main()
