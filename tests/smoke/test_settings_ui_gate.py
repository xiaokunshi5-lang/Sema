from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.sidecar_support import read_sidecar_ready, stop_sidecar


ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = "sk-your-dashscope-api-key-here"


class SettingsUiGateTests(unittest.TestCase):
    def test_settings_and_dashboard_at_desktop_tablet_and_native_minimum(self) -> None:
        node_modules = ROOT / "frontend" / "node_modules" / "playwright-core"
        self.assertTrue(node_modules.is_dir(), "run npm ci in frontend before pytest")
        output_dir = ROOT / ".tmp" / "r07-artifacts"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
                encoding="utf-8",
            )
            runtime_file = root / ".agents" / "runtime_port"
            environment = os.environ.copy()
            environment["DASHSCOPE_API_KEY"] = PLACEHOLDER
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "app.main",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "0",
                    "--runtime-port-file",
                    str(runtime_file),
                    "--project-root",
                    str(root),
                    "--no-audio-capture",
                    "--watch-stdin",
                ],
                cwd=ROOT,
                env=environment,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready = read_sidecar_ready(process, timeout_sec=15)
                base_url = f"http://127.0.0.1:{ready['port']}"
                result = subprocess.run(
                    [
                        "node",
                        str(ROOT / "tests" / "smoke" / "settings_ui_gate.mjs"),
                        base_url,
                        str(output_dir),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=110,  # Includes screenshots and the full responsive UI matrix.
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                payload = json.loads(result.stdout)
                self.assertEqual(len(payload["results"]), 3)
                self.assertTrue(
                    (output_dir / "desktop-settings.png").is_file(),
                    "missing desktop screenshot",
                )
                self.assertTrue(
                    (output_dir / "tablet-settings.png").is_file(),
                    "missing tablet screenshot",
                )
                self.assertTrue(
                    (output_dir / "native-settings-min-settings.png").is_file(),
                    "missing native minimum settings screenshot",
                )
            finally:
                stop_sidecar(process)


if __name__ == "__main__":
    unittest.main()
