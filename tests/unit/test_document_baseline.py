from __future__ import annotations

import datetime as dt
import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_document_baseline.py"


class DocumentBaselineTests(unittest.TestCase):
    def load_module(self):
        spec = importlib.util.spec_from_file_location(
            "check_document_baseline_under_test",
            SCRIPT,
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        return module

    def test_accepts_only_real_calendar_dates_in_both_identifier_forms(self) -> None:
        module = self.load_module()

        self.assertEqual(
            module.document_id_date("HT-2026.12.13-105"),
            dt.date(2026, 12, 13),
        )
        self.assertEqual(
            module.document_id_date("HT-DOC-20261213-073"),
            dt.date(2026, 12, 13),
        )
        self.assertIsNone(module.document_id_date("HT-2026.02.30-105"))
        self.assertIsNone(module.document_id_date("HT-2026.13.01-105"))
        invalid_legacy = "HT-DOC-" + "2026" + "1340" + "-073"
        self.assertIsNone(module.document_id_date(invalid_legacy))
        self.assertFalse(module.valid_document_id(invalid_legacy))

    def test_parses_three_line_new_metadata_and_legacy_metadata(self) -> None:
        module = self.load_module()
        new_metadata = """<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-2026.12.13-105`
> - 状态：`现行（最新版）`
> - 更新日期：`2026-12-13`
<!-- HT-DOC-METADATA END -->
"""
        parsed_new = module.parse_metadata(new_metadata)
        self.assertEqual(parsed_new["编号"], "HT-2026.12.13-105")
        self.assertEqual(parsed_new["状态"], "现行（最新版）")
        self.assertEqual(parsed_new["更新日期"], "2026-12-13")

        legacy_metadata = """<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-073`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档
<!-- HT-DOC-METADATA END -->
"""
        parsed_legacy = module.parse_metadata(legacy_metadata)
        self.assertEqual(parsed_legacy["编号"], "HT-DOC-20261213-073")
        self.assertEqual(parsed_legacy["修改日期"], "2026-12-13")
        self.assertEqual(parsed_legacy["关系"], "当前仓库现行文档")

    def test_build_metadata_has_exactly_the_three_new_lines(self) -> None:
        module = self.load_module()
        document = module.Document(
            "repo",
            ROOT / "docs" / "DOCUMENT_NUMBERING_POLICY.md",
            "docs/DOCUMENT_NUMBERING_POLICY.md",
        )
        metadata = module.build_metadata(
            document,
            "HT-2026.12.13-105",
            "现行",
            "Document Numbering Policy",
        )

        self.assertIn("> - 编号：`HT-2026.12.13-105`", metadata)
        self.assertIn("> - 状态：`现行（最新版）`", metadata)
        self.assertIn("> - 更新日期：`2026-12-13`", metadata)
        self.assertNotIn("基线锚点", metadata)
        self.assertNotIn("修改日期", metadata)


if __name__ == "__main__":
    unittest.main()
