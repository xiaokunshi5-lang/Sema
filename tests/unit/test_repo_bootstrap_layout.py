from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path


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
            "exports",
            "frontend",
            "glossary_bank",
            "legacy/v1",
            "logs",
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

    def test_ignore_and_line_ending_contract_is_dual_platform(self) -> None:
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")

        for pattern in [
            ".env",
            ".venv/",
            ".venv-*/",
            ".DS_Store",
            "node_modules/",
            "src-tauri/target/",
            ".tmp/",
            "exports/*",
            "config/user_settings.json",
        ]:
            with self.subTest(ignore=pattern):
                self.assertIn(pattern, ignore)

        self.assertIn("*.command text eol=lf", attributes)
        self.assertIn("*.py text eol=lf", attributes)
        self.assertIn("*.bat text eol=crlf", attributes)
        self.assertIn("*.cmd text eol=crlf", attributes)
        self.assertIn("*.ps1 text eol=crlf", attributes)

    def test_shell_scripts_parse(self) -> None:
        scripts = sorted((ROOT / "scripts").glob("*.sh"))
        scripts.extend([ROOT / "start.sh", ROOT / "启动同传系统.command"])
        bash = "bash"
        if os.name == "nt":
            git_exec = Path(subprocess.check_output(["git", "--exec-path"], text=True).strip())
            bash_path = git_exec.parents[2] / "bin" / "bash.exe"
            self.assertTrue(bash_path.is_file(), "Git for Windows with Git Bash is required")
            bash = str(bash_path)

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


if __name__ == "__main__":
    unittest.main()
