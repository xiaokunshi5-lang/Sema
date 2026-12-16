from __future__ import annotations

import hashlib
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.release.collect_assets import WINDOWS_TARGET, collect_macos, collect_windows, combine_checksums


class ReleaseAssetTests(unittest.TestCase):
    def test_packaged_application_versions_agree(self) -> None:
        root = Path(__file__).resolve().parents[2]
        python_config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        rust_config = tomllib.loads((root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8"))
        tauri_config = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
        version = python_config["project"]["version"]
        self.assertEqual(rust_config["package"]["version"], version)
        self.assertEqual(tauri_config["version"], version)

    def test_macos_metadata_can_be_generated_from_the_accepted_dmg(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "accepted.dmg"
            output = root / "release"
            source.write_bytes(b"accepted macOS artifact")

            assets = collect_macos(root, output, "v2.0-dual-platform-ready")

            self.assertEqual(len(assets), 1)
            metadata = json.loads((output / "BUILD-METADATA.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["tag"], "v2.0-dual-platform-ready")
            self.assertEqual(metadata["platform"], "macos")
            expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(metadata["assets"][0]["sha256"], expected_hash)

    def test_windows_collects_only_current_version_from_configured_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / "dist"
            dist.mkdir()
            installer_dir = root / "custom-target" / WINDOWS_TARGET / "release" / "bundle" / "nsis"
            installer_dir.mkdir(parents=True)
            (installer_dir / "Sema_0.2.1_x64-setup.exe").write_bytes(b"installer")
            (installer_dir / "Sema_0.2.0_x64-setup.exe").write_bytes(b"stale")
            portable = dist / "Sema_0.2.1_x64-portable.zip"
            portable.write_bytes(b"portable")
            (dist / "validation.zip").write_bytes(b"unrelated")

            with (
                patch.dict("os.environ", {"CARGO_TARGET_DIR": "custom-target"}),
                patch("scripts.release.collect_assets.ROOT", root),
                patch("scripts.release.collect_assets.read_version", return_value="0.2.1"),
            ):
                assets = collect_windows(dist, dist / "release", "candidate")
                self.assertEqual([asset.read_bytes() for asset in assets], [b"installer", b"portable"])
                portable.unlink()
                with self.assertRaisesRegex(SystemExit, "Windows portable ZIP not found"):
                    collect_windows(dist, dist / "release", "candidate")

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
