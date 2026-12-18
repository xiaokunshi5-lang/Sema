from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).resolve()
OLD_REPOSITORY_PATH = b"xiaokunshi5-lang/harry-translate-v2"
HISTORICAL_ALLOWLIST = {"docs/RELEASE_REPORT_v2.0.md"}


class SemaBrandSurfaceTests(unittest.TestCase):
    def read(self, relative: str) -> str:
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_readme_presents_sema_as_current_brand(self) -> None:
        readme = self.read("README.md")

        self.assertIn("./frontend/public/brand/sema-lockup.svg", readme)
        self.assertIn("https://github.com/xiaokunshi5-lang/Sema", readme)
        self.assertIn("Sema 是当前产品品牌", readme)
        self.assertIn("com.harry.translate.mac", readme)
        self.assertIn("com.harry.translate.windows", readme)
        self.assertNotIn("xiaokunshi5-lang/harry-translate-v2", readme)
        self.assertNotIn("harry-translate-v2-mac", readme)
        self.assertNotIn("实验性翻译路线", readme)
        self.assertNotIn("实验 provider", readme)
        self.assertNotIn("中英双向实验", readme)

    def test_active_repository_identity_points_to_sema(self) -> None:
        active_surfaces = {
            "README.md": "https://github.com/xiaokunshi5-lang/Sema",
            "INSTALL.md": "https://github.com/xiaokunshi5-lang/Sema",
            "docs/BASELINE_INDEX.md": "`xiaokunshi5-lang/Sema`",
            "docs/releases/README.md": "https://github.com/xiaokunshi5-lang/Sema/pull/10",
            "docs/releases/windows/STAGE-1-R01-R02.md": (
                "https://github.com/xiaokunshi5-lang/Sema/pull/10"
            ),
        }

        for relative, expected in active_surfaces.items():
            with self.subTest(relative=relative):
                text = self.read(relative)
                self.assertIn(expected, text)
                self.assertNotIn("xiaokunshi5-lang/harry-translate-v2", text)
                self.assertNotIn("harry-translate-v2-mac", text)

    def test_public_product_metadata_stays_on_sema_brand(self) -> None:
        tauri = json.loads(self.read("src-tauri/tauri.conf.json"))
        windows = json.loads(self.read("src-tauri/tauri.windows.conf.json"))
        package = json.loads(self.read("frontend/package.json"))

        self.assertEqual(tauri["productName"], "Sema")
        self.assertEqual(tauri["identifier"], "com.harry.translate.mac")
        self.assertEqual(windows["identifier"], "com.harry.translate.windows")
        self.assertEqual(windows["mainBinaryName"], "sema")
        self.assertEqual(package["name"], "sema-frontend")

    def test_only_historical_release_report_keeps_old_repository_path(self) -> None:
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout.split(b"\0")
        findings: set[str] = set()
        for raw_name in tracked:
            if not raw_name:
                continue
            path = ROOT / raw_name.decode("utf-8")
            if path.resolve() == SELF or not path.is_file():
                continue
            payload = path.read_bytes()
            if OLD_REPOSITORY_PATH in payload:
                findings.add(path.relative_to(ROOT).as_posix())

        self.assertEqual(findings, HISTORICAL_ALLOWLIST)


if __name__ == "__main__":
    unittest.main()
