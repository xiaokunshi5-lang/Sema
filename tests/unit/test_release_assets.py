from __future__ import annotations

import hashlib
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from app.build_edition import BuildEditionError
from scripts.release.collect_assets import (
    WINDOWS_TARGET,
    collect_macos,
    collect_windows,
    combine_checksums,
)


class ReleaseAssetTests(unittest.TestCase):
    def test_packaged_application_versions_agree(self) -> None:
        root = Path(__file__).resolve().parents[2]
        python_config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        rust_config = tomllib.loads((root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8"))
        tauri_config = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
        version = python_config["project"]["version"]
        self.assertEqual(rust_config["package"]["version"], version)
        self.assertEqual(tauri_config["version"], version)

    def test_macos_metadata_is_edition_specific(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / "dist"
            dist.mkdir()
            source = dist / "HARRY.Translate_0.2.1_aarch64-account.dmg"
            output = root / "release"
            source.write_bytes(b"accepted macOS artifact")

            with patch(
                "scripts.release.collect_assets.read_version",
                return_value="0.2.1",
            ):
                assets = collect_macos(
                    dist,
                    output,
                    "v2.0-dual-platform-ready",
                    "account",
                )

            self.assertEqual(len(assets), 1)
            self.assertEqual(assets[0].name, source.name)
            metadata_path = output / "BUILD-METADATA-macos-account.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            self.assertEqual(metadata["tag"], "v2.0-dual-platform-ready")
            self.assertEqual(metadata["platform"], "macos")
            self.assertEqual(metadata["build_edition"], "account")
            expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(metadata["assets"][0]["sha256"], expected_hash)
            self.assertTrue((output / f"{source.name}.sha256").is_file())

            local_dist = root / "local-dist"
            local_dist.mkdir()
            local_source = local_dist / "HARRY.Translate_0.2.1_aarch64-local-key.dmg"
            local_source.write_bytes(b"local macOS artifact")
            with patch(
                "scripts.release.collect_assets.read_version",
                return_value="0.2.1",
            ):
                local_assets = collect_macos(
                    local_dist,
                    output,
                    "candidate",
                    "local_key",
                )
            self.assertEqual(local_assets[0].name, local_source.name)
            local_metadata = json.loads(
                (output / "BUILD-METADATA-macos-local-key.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(local_metadata["build_edition"], "local_key")

    def test_windows_collects_edition_named_installer_and_portable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / "dist"
            dist.mkdir()
            installer_dir = root / "custom-target" / WINDOWS_TARGET / "release" / "bundle" / "nsis"
            installer_dir.mkdir(parents=True)
            (dist / "HARRY.Translate_0.2.1_x64-account-setup.exe").write_bytes(
                b"installer"
            )
            (installer_dir / "HARRY Translate_0.2.0_x64-setup.exe").write_bytes(b"stale")
            portable = dist / "HARRY.Translate_0.2.1_x64-account-portable.zip"
            portable.write_bytes(b"portable")
            (dist / "validation.zip").write_bytes(b"unrelated")

            with (
                patch(
                    "scripts.release.collect_assets.os.environ",
                    {"CARGO_TARGET_DIR": "custom-target"},
                ),
                patch("scripts.release.collect_assets.ROOT", root),
                patch("scripts.release.collect_assets.read_version", return_value="0.2.1"),
            ):
                assets = collect_windows(dist, dist / "release", "candidate", "account")
                self.assertEqual([asset.read_bytes() for asset in assets], [b"installer", b"portable"])
                self.assertEqual(
                    [asset.name for asset in assets],
                    [
                        "HARRY.Translate_0.2.1_x64-account-setup.exe",
                        "HARRY.Translate_0.2.1_x64-account-portable.zip",
                    ],
                )
                metadata = json.loads(
                    (dist / "release" / "BUILD-METADATA-windows-account.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(metadata["build_edition"], "account")
                portable.unlink()
                with self.assertRaisesRegex(SystemExit, "Windows portable ZIP not found"):
                    collect_windows(dist, dist / "release", "candidate", "account")

    def test_windows_local_key_uses_distinct_names_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / "dist"
            dist.mkdir()
            (dist / "HARRY.Translate_0.2.1_x64-local-key-setup.exe").write_bytes(
                b"local installer"
            )
            (dist / "HARRY.Translate_0.2.1_x64-local-key-portable.zip").write_bytes(
                b"local portable"
            )
            with (
                patch("scripts.release.collect_assets.ROOT", root),
                patch(
                    "scripts.release.collect_assets.read_version",
                    return_value="0.2.1",
                ),
            ):
                assets = collect_windows(
                    dist,
                    dist / "release",
                    "candidate",
                    "local_key",
                )
            self.assertEqual(
                [asset.name for asset in assets],
                [
                    "HARRY.Translate_0.2.1_x64-local-key-setup.exe",
                    "HARRY.Translate_0.2.1_x64-local-key-portable.zip",
                ],
            )
            metadata = json.loads(
                (
                    dist / "release" / "BUILD-METADATA-windows-local-key.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["build_edition"], "local_key")
            self.assertEqual(len(metadata["assets"]), 2)

    def test_unknown_edition_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(BuildEditionError, "account, local_key"):
                collect_windows(
                    root,
                    root / "release",
                    "candidate",
                    "invalid",
                )

    def test_combined_checksums_include_binaries_not_metadata_or_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            windows_asset = root / "app-setup.exe"
            macos_asset = root / "app.dmg"
            windows_asset.write_bytes(b"windows")
            macos_asset.write_bytes(b"macos")
            (root / "app-setup.exe.sha256").write_text("sidecar", encoding="utf-8")
            (root / "BUILD-METADATA-windows.json").write_text("{}", encoding="utf-8")
            (root / "BUILD-METADATA-macos.json").write_text("{}", encoding="utf-8")

            manifest = combine_checksums(root)

            expected = "".join(
                f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                for path in sorted((macos_asset, windows_asset), key=lambda item: item.name)
            )
            self.assertEqual(manifest.read_text(encoding="utf-8"), expected)


if __name__ == "__main__":
    unittest.main()
