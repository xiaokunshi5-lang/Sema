from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import unittest
from zipfile import ZipFile

import pytest


@pytest.fixture
def portable_package(tmp_path):
    root = Path(__file__).resolve().parents[2]
    script = tmp_path / "scripts" / "windows" / "package-windows-portable.ps1"
    script.parent.mkdir(parents=True)
    shutil.copyfile(root / "scripts" / "windows" / script.name, script)
    manifest = tmp_path / "src-tauri" / "tauri.conf.json"
    manifest.parent.mkdir()
    manifest.write_text('{"version":"1.2.3"}', encoding="utf-8")
    inputs = {
        "target/x86_64-pc-windows-msvc/release/sema.exe": b"host fixture",
        "src-tauri/binaries/sema-sidecar-x86_64-pc-windows-msvc.exe": b"sidecar fixture",
        "LICENSE": b"license fixture",
        "THIRD_PARTY_NOTICES.md": b"notices fixture",
    }
    for rel, data in inputs.items():
        file = tmp_path / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    env = {**os.environ, "CARGO_TARGET_DIR": "target"}
    # Start Desktop PowerShell with its own module search path.
    env.pop("PSMODULEPATH", None)
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    artifact = tmp_path / "dist" / "Sema_1.2.3_x64-portable.zip"
    return script, command, env, artifact


@unittest.skipUnless(os.name == "nt", "Windows PowerShell packaging")
def test_portable_zip_matches_the_build_inputs(portable_package):
    script, command, env, artifact = portable_package
    result = subprocess.run(
        [*command, "-File", str(script)], env=env, capture_output=True, timeout=35,
    )
    assert result.returncode == 0, result.stderr
    with ZipFile(artifact) as archive:
        assert {entry: archive.read(entry) for entry in archive.namelist()} == {
            "sema.exe": b"host fixture",
            "sema-sidecar.exe": b"sidecar fixture",
            "LICENSE": b"license fixture",
            "THIRD_PARTY_NOTICES.md": b"notices fixture",
        }


@unittest.skipUnless(os.name == "nt", "Windows PowerShell packaging")
def test_portable_zip_rejects_a_corrupted_entry_without_replacing_previous_zip(portable_package):
    script, command, env, artifact = portable_package
    artifact.parent.mkdir()
    artifact.write_bytes(b"previous candidate")
    wrapper = script.with_name("test-wrapper.ps1")
    wrapper.write_text(
        """$ErrorActionPreference = "Stop"
function Compress-Archive {
    param([string[]]$LiteralPath, [string]$DestinationPath, [string]$CompressionLevel)
    [IO.File]::WriteAllText($LiteralPath[-1], 'mismatched sidecar')
    Microsoft.PowerShell.Archive\\Compress-Archive @PSBoundParameters
}
& (Join-Path $PSScriptRoot 'package-windows-portable.ps1')
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [*command, "-File", str(wrapper)], env=env, capture_output=True, timeout=35,
    )
    assert result.returncode != 0
    assert b"sema-sidecar.exe differs from the build input" in result.stderr
    assert artifact.read_bytes() == b"previous candidate"
    assert list(artifact.parent.iterdir()) == [artifact]
