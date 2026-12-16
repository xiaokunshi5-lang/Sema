#!/usr/bin/env python3
"""Check the packaged Windows x64 Sidecar in a disposable data directory."""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from app.build_edition import BuildEditionError
from scripts.build_sidecar import WINDOWS_OUTPUT, resolve_script_edition
from tests.sidecar_support import read_sidecar_ready


def require_amd64_executable(binary: Path) -> None:
    with binary.open("rb") as handle:
        header = handle.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError("the Sidecar binary is missing a DOS executable header")
        (pe_offset,) = struct.unpack_from("<I", header, 0x3C)
        handle.seek(pe_offset)
        if handle.read(6) != b"PE\x00\x00\x64\x86":
            raise ValueError("the Sidecar binary is not a Windows AMD64 PE executable")


def verify_sidecar(binary: Path, expected_edition: str) -> None:
    require_amd64_executable(binary)
    environment = os.environ.copy()
    for key in (
        "DASHSCOPE_API_KEY",
        "WORKSPACE_ID",
        "HARRY_BUILD_EDITION",
        "VITE_HARRY_EDITION",
    ):
        environment.pop(key, None)
    opener = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix="harry-windows-sidecar-") as temporary:
        # The Sidecar reports a resolved path, including when TEMP is a junction.
        root = Path(temporary).resolve(strict=True)
        runtime = root / "runtime" / "runtime_port"
        state = runtime.with_name("runtime_state.json")
        command = [
            str(binary), "--port", "0", "--project-root", str(root),
            "--runtime-port-file", str(runtime), "--watch-stdin", "--no-audio-capture",
        ]
        with subprocess.Popen(
            command, cwd=root, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", errors="backslashreplace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as process:
            assert process.stdin is not None and process.stderr is not None
            try:
                ready = read_sidecar_ready(process, timeout_sec=25)
                with opener.open(f"http://127.0.0.1:{ready['port']}/api/health?fast=true", timeout=5) as response:
                    health = json.load(response)
                    if response.status != 200 or health["status"] != "ok":
                        raise RuntimeError("packed Sidecar health request failed")
                if health["pid"] != ready["pid"]:
                    raise RuntimeError("packed Sidecar health PID does not match the ready record")
                if Path(health["project_root"]) != root:
                    raise RuntimeError("packed Sidecar health data directory does not match the disposable root")
                if health.get("build_edition") != expected_edition:
                    raise RuntimeError(
                        "packed Sidecar embedded build edition mismatch: "
                        f"expected {expected_edition}, received {health.get('build_edition')!r}"
                    )
                if not runtime.is_file() or not state.is_file():
                    raise RuntimeError("packed Sidecar did not publish runtime records")
                process.stdin.close()
                status = process.wait(timeout=12)
                if status != 0:
                    raise RuntimeError(f"packed Sidecar exited {status}: {process.stderr.read()}")
                if runtime.exists() or state.exists():
                    raise RuntimeError("packed Sidecar did not clean up runtime records")
            finally:
                if not process.stdin.closed:
                    process.stdin.close()
                if process.poll() is None:
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=WINDOWS_OUTPUT)
    parser.add_argument(
        "--edition",
        choices=("account", "local_key", "local-key"),
        default=None,
    )
    arguments = parser.parse_args()
    if os.name != "nt":
        parser.error("the smoke check requires Windows")
    try:
        edition = resolve_script_edition(arguments.edition)
    except BuildEditionError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    verify_sidecar(arguments.binary.resolve(strict=True), edition)
    print(
        "WINDOWS PACKAGED SIDECAR PASS: "
        f"edition={edition}, AMD64, HTTP health, process identity, stdin shutdown, cleanup"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
