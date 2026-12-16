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
        "target/x86_64-pc-windows-msvc/release/harry-translate.exe": b"host fixture",
        "src-tauri/binaries/harry-sidecar-x86_64-pc-windows-msvc.exe": b"sidecar fixture",
        "LICENSE": b"license fixture",
        "THIRD_PARTY_NOTICES.md": b"notices fixture",
    }
    for rel, data in inputs.items():
        file = tmp_path / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    env = {**os.environ, "CARGO_TARGET_DIR": "target"}
    env.pop("HARRY_BUILD_EDITION", None)
    env.pop("VITE_HARRY_EDITION", None)
    # Start Desktop PowerShell with its own module search path.
    env.pop("PSMODULEPATH", None)
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    artifact = tmp_path / "dist" / "HARRY.Translate_1.2.3_x64-account-portable.zip"
    return script, command, env, artifact


@unittest.skipUnless(os.name == "nt", "Windows PowerShell packaging")
def test_portable_zip_matches_the_build_inputs(portable_package):
    script, command, env, artifact = portable_package
    result = subprocess.run(
        [*command, "-File", str(script), "-Edition", "account"],
        env=env,
        capture_output=True,
        timeout=35,
    )
    assert result.returncode == 0, result.stderr
    with ZipFile(artifact) as archive:
        assert {entry: archive.read(entry) for entry in archive.namelist()} == {
            "harry-translate.exe": b"host fixture",
            "harry-sidecar.exe": b"sidecar fixture",
            "LICENSE": b"license fixture",
            "THIRD_PARTY_NOTICES.md": b"notices fixture",
        }


@unittest.skipUnless(os.name == "nt", "Windows PowerShell packaging")
def test_portable_zip_supports_local_key_edition(portable_package):
    script, command, env, artifact = portable_package
    local_artifact = artifact.with_name(
        "HARRY.Translate_1.2.3_x64-local-key-portable.zip"
    )
    result = subprocess.run(
        [*command, "-File", str(script), "-Edition", "local_key"],
        env=env,
        capture_output=True,
        timeout=35,
    )
    assert result.returncode == 0, result.stderr
    assert local_artifact.is_file()
    assert not artifact.exists()
    with ZipFile(local_artifact) as archive:
        assert set(archive.namelist()) == {
            "harry-translate.exe",
            "harry-sidecar.exe",
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
        }


@unittest.skipUnless(os.name == "nt", "Windows PowerShell packaging")
def test_portable_zip_rejects_conflicting_edition_environment(portable_package):
    script, command, env, artifact = portable_package
    conflicting = {**env, "HARRY_BUILD_EDITION": "account"}
    result = subprocess.run(
        [*command, "-File", str(script), "-Edition", "local_key"],
        env=conflicting,
        capture_output=True,
        timeout=35,
    )
    assert result.returncode != 0
    assert not artifact.exists()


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
    assert b"harry-sidecar.exe differs from the build input" in result.stderr
    assert artifact.read_bytes() == b"previous candidate"
    assert list(artifact.parent.iterdir()) == [artifact]
