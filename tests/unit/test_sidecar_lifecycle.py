from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from app.main import bind_server_socket, write_runtime_port, write_runtime_state
from app.secure_io import windows_private_acl
from tests.sidecar_support import read_sidecar_ready, stop_sidecar

ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = "sk-your-dashscope-api-key-here"
LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class SidecarLifecycleTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows runtime ACL test")
    def test_windows_runtime_files_apply_private_acl(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            port_path = root / "runtime_port"
            state_path = root / "runtime_state.json"
            lock_path = root / "runtime_state.json.lock"
            write_runtime_port(port_path, 8765)
            self.assertTrue(write_runtime_state(
                state_path,
                port=8765,
                pid=os.getpid(),
                project_root=root,
                frontend_fingerprint="test-fingerprint",
                overlay_control_url=None,
                instance_token="test-instance",
            ))
            self.assertEqual(port_path.read_text(encoding="utf-8").strip(), "8765")
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["pid"], os.getpid())
            for path in (port_path, state_path, lock_path):
                with self.subTest(path=path.name):
                    self.assertTrue(windows_private_acl(path))

    def test_runtime_state_refuses_live_owner_without_terminating_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime_file = root / "runtime_state.json"
            options = {
                "port": 8765,
                "project_root": root,
                "frontend_fingerprint": "test-fingerprint",
                "overlay_control_url": None,
            }
            with subprocess.Popen(
                [sys.executable, "-c", "import sys; sys.stdin.read()"],
                stdin=subprocess.PIPE,
            ) as owner:
                try:
                    self.assertTrue(write_runtime_state(
                        runtime_file, pid=owner.pid, instance_token="owner", **options,
                    ))
                    self.assertFalse(write_runtime_state(
                        runtime_file, pid=os.getpid(), instance_token="contender", **options,
                    ))
                    with self.assertRaises(subprocess.TimeoutExpired):
                        owner.wait(timeout=0.2)
                finally:
                    assert owner.stdin is not None
                    owner.stdin.close()
                    try:
                        owner.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        owner.kill()
                        owner.wait(timeout=5)
            self.assertTrue(write_runtime_state(
                runtime_file, pid=os.getpid(), instance_token="contender", **options,
            ))

    def test_dynamic_port_fallback_when_preferred_port_occupied_and_stdin_eof_exit(self) -> None:
        occupier = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        occupier.bind(("127.0.0.1", 0))
        occupier.listen(1)
        busy_port = occupier.getsockname()[1]

        try:
            reserved = bind_server_socket(host="127.0.0.1", preferred_port=busy_port, max_scan=10)
            self.assertNotEqual(reserved.getsockname()[1], busy_port)
            reserved.close()

            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "config").mkdir()
                (root / ".env.example").write_text(
                    f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
                    encoding="utf-8",
                )
                runtime_file = root / ".agents" / "runtime_port"
                env = os.environ.copy()
                env["DASHSCOPE_API_KEY"] = PLACEHOLDER
                env["PYTHONUNBUFFERED"] = "1"

                started_at = time.monotonic()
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
                        "--watch-stdin",
                        "--no-audio-capture",
                    ],
                    cwd=ROOT,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    ready = read_sidecar_ready(process)
                    elapsed_ready = time.monotonic() - started_at
                    self.assertLess(elapsed_ready, 5.0)
                    self.assertGreater(ready["port"], 0)
                    self.assertNotEqual(ready["port"], busy_port)

                    with LOCAL_OPENER.open(
                        f"http://127.0.0.1:{ready['port']}/api/health",
                        timeout=3,
                    ) as resp:
                        self.assertEqual(resp.status, 200)
                        health = json.loads(resp.read())
                        self.assertEqual(health["status"], "ok")

                    assert process.stdin is not None
                    eof_at = time.monotonic()
                    process.stdin.close()
                    process.wait(timeout=3.0)
                    self.assertLess(time.monotonic() - eof_at, 2.5)
                    self.assertIsNotNone(process.poll())
                    self.assertFalse(runtime_file.exists())
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=3)
        finally:
            occupier.close()

    def test_system_shutdown_endpoint_terminates_sidecar_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
                encoding="utf-8",
            )
            runtime_file = root / ".agents" / "runtime_port"
            env = os.environ.copy()
            env["DASHSCOPE_API_KEY"] = PLACEHOLDER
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
                ],
                cwd=ROOT,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready = read_sidecar_ready(process)
                req = urllib.request.Request(
                    f"http://127.0.0.1:{ready['port']}/api/system/shutdown",
                    data=b"{}",
                    method="POST",
                )
                with LOCAL_OPENER.open(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(json.loads(resp.read())["ok"])
                process.wait(timeout=4.0)
                self.assertIsNotNone(process.poll())
                self.assertFalse(runtime_file.exists())
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)

    def test_saved_credentials_clear_manager_needs_setup_without_restart(self) -> None:
        """The running sidecar must share the ConfigStore used by API mutations."""

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
                encoding="utf-8",
            )
            runtime_file = root / ".agents" / "runtime_port"
            env = os.environ.copy()
            env["HARRY_BUILD_EDITION"] = "local_key"
            env["DASHSCOPE_API_KEY"] = PLACEHOLDER
            env["QWEN_REALTIME_WS_URL"] = "wss://127.0.0.1:1/api-ws/v1/realtime"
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
                ],
                cwd=ROOT,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready = read_sidecar_ready(process)
                self.assertTrue(ready["needs_setup"])
                base = f"http://127.0.0.1:{ready['port']}"

                secret_request = urllib.request.Request(
                    f"{base}/api/config/secrets",
                    data=json.dumps({"api_key": "sk-test-runtime-config-sync"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with LOCAL_OPENER.open(secret_request, timeout=3) as response:
                    self.assertFalse(json.loads(response.read())["needs_setup"])

                config_request = urllib.request.Request(
                    f"{base}/api/config",
                    data=json.dumps(
                        {
                            "settings": {
                                "active_provider": "qwen",
                                "provider": "qwen",
                                "workspace_id": "test-workspace",
                            }
                        }
                    ).encode(),
                    headers={"Content-Type": "application/json"},
                    method="PUT",
                )
                with LOCAL_OPENER.open(config_request, timeout=3) as response:
                    self.assertFalse(json.loads(response.read())["needs_setup"])

                from websocket import create_connection

                websocket = create_connection(
                    f"ws://127.0.0.1:{ready['port']}/ws/main",
                    timeout=3,
                    http_no_proxy=["127.0.0.1", "localhost"],
                )
                try:
                    initial_state = json.loads(websocket.recv())
                    self.assertEqual(initial_state["type"], "engine_state")
                    self.assertNotEqual(initial_state.get("reason"), "needs_setup")
                finally:
                    websocket.close()
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

    def test_second_sidecar_serves_without_taking_over_live_runtime_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
                encoding="utf-8",
            )
            runtime_file = root / ".agents" / "runtime_port"
            env = os.environ.copy()
            env["HARRY_BUILD_EDITION"] = "local_key"
            env["DASHSCOPE_API_KEY"] = PLACEHOLDER

            def start_sidecar() -> tuple[subprocess.Popen[str], dict]:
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
                        "--watch-stdin",
                        "--no-audio-capture",
                    ],
                    cwd=ROOT,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                return process, read_sidecar_ready(process)

            first, first_ready = start_sidecar()
            second = None
            try:
                self.assertTrue(first_ready.get("runtime_state_published", True))
                second, second_ready = start_sidecar()
                self.assertFalse(second_ready.get("runtime_state_published", True))
                self.assertNotEqual(first_ready["port"], second_ready["port"])
                self.assertEqual(
                    runtime_file.read_text(encoding="utf-8").strip(),
                    str(first_ready["port"]),
                )

                with LOCAL_OPENER.open(
                    f"http://127.0.0.1:{second_ready['port']}/api/health?fast=true",
                    timeout=3,
                ) as response:
                    health = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["pid"], second_ready["pid"])
                self.assertEqual(health["build_edition"], "local_key")

                stop_sidecar(second)
                second = None
                self.assertTrue(runtime_file.is_file())
                with LOCAL_OPENER.open(
                    f"http://127.0.0.1:{first_ready['port']}/api/health?fast=true",
                    timeout=3,
                ) as response:
                    first_health = json.loads(response.read())
                self.assertEqual(first_health["status"], "ok")
                self.assertEqual(first_health["pid"], first_ready["pid"])
            finally:
                if second is not None and second.poll() is None:
                    stop_sidecar(second)
                if first.poll() is None:
                    stop_sidecar(first)
            self.assertFalse(runtime_file.exists())

    def test_zero_non_persistent_data_store_and_zero_pywebview_across_active_code(self) -> None:
        scan_dirs = [ROOT / "app", ROOT / "frontend" / "src", ROOT / "src-tauri" / "src"]
        hits_non_persistent = 0
        hits_pywebview = 0
        for base in scan_dirs:
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix not in {".py", ".ts", ".tsx", ".rs", ".css"}:
                    continue
                content = path.read_text(encoding="utf-8")
                hits_non_persistent += content.count("nonPersistentDataStore")
                hits_pywebview += content.count("pywebview")
        self.assertEqual(hits_non_persistent, 0)
        self.assertEqual(hits_pywebview, 0)


if __name__ == "__main__":
    unittest.main()
