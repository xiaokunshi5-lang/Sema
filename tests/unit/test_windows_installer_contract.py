from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_TAURI = ROOT / "src-tauri"
WINDOWS_CONFIG = SRC_TAURI / "tauri.windows.conf.json"
BUNDLE_CONFIG = SRC_TAURI / "tauri.windows.bundle.conf.json"
HOOKS = SRC_TAURI / "nsis" / "sema-installer-hooks.nsh"
ENGLISH = SRC_TAURI / "nsis" / "languages" / "English.nsh"
PACKAGE_SCRIPT = ROOT / "scripts" / "windows" / "package-windows.ps1"


class WindowsInstallerContractTests(unittest.TestCase):
    def test_windows_config_blocks_downgrades_and_wires_safe_installer(self) -> None:
        config = json.loads(WINDOWS_CONFIG.read_text(encoding="utf-8"))
        windows = config["bundle"]["windows"]
        nsis = windows["nsis"]

        self.assertIs(windows["allowDowngrades"], False)
        self.assertEqual(nsis["installMode"], "currentUser")
        self.assertEqual(nsis["installerHooks"], "nsis/sema-installer-hooks.nsh")
        self.assertEqual(nsis["languages"], ["English"])
        self.assertEqual(
            nsis["customLanguageFiles"],
            {"English": "nsis/languages/English.nsh"},
        )
        self.assertTrue(HOOKS.is_file(), HOOKS)
        self.assertTrue(ENGLISH.is_file(), ENGLISH)

    def test_silent_install_checks_installed_version_before_writing(self) -> None:
        hooks = HOOKS.read_text(encoding="utf-8")
        self.assertIn('ReadRegStr $SemaInstalledVersion SHCTX "${UNINSTKEY}" "DisplayVersion"', hooks)
        self.assertIn('SemverCompare "${VERSION}" "$SemaInstalledVersion"', hooks)
        self.assertIn('${If} $SemaInstalledVersion = -1', hooks)
        self.assertIn('!macro NSIS_HOOK_PREINSTALL\n  !insertmacro SemaRejectDowngrade', hooks)

    def test_sidecar_presence_is_checked_without_process_kill(self) -> None:
        text = HOOKS.read_text(encoding="utf-8")

        self.assertIn("NSIS_HOOK_PREINSTALL", text)
        self.assertIn("NSIS_HOOK_PREUNINSTALL", text)
        self.assertIn("NSIS_HOOK_POSTINSTALL", text)
        self.assertIn('FindProcessCurrentUser "sema-sidecar.exe"', text)
        self.assertIn('FindProcessCurrentUser "harry-sidecar.exe"', text)
        self.assertIn('"$INSTDIR\\sema-sidecar.exe"', text)
        forbidden = (
            "Kill" + "Process",
            "Kill" + "ProcessCurrentUser",
            "task" + "kill",
            "Stop-" + "Process",
            "Terminate" + "Process",
        )
        for token in forbidden:
            self.assertNotIn(token, text)

    def test_uninstall_hook_never_deletes_user_data(self) -> None:
        text = HOOKS.read_text(encoding="utf-8")

        for forbidden in (
            "Sema Data",
            "SemaDeleteTree",
            "SemaDataDeletionAllowed",
            "DeleteAppDataCheckboxState",
            "REPARSE_POINT",
            "RMDir",
            "NSIS_HOOK_POSTUNINSTALL",
        ):
            self.assertNotIn(forbidden, text)

    def test_uninstall_label_describes_web_profile_removal(self) -> None:
        text = ENGLISH.read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if line.startswith("LangString ")]

        self.assertEqual(len(lines), 27)
        self.assertIn(
            'LangString deleteAppData ${LANG_ENGLISH} '
            '"Delete app web profile (keep Sema data)"',
            text,
        )
        self.assertNotIn('"Delete the application data"', text)

    def test_existing_external_sidecar_bundle_contract_is_preserved(self) -> None:
        bundle = json.loads(BUNDLE_CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(bundle["bundle"]["externalBin"], ["binaries/sema-sidecar"])

    def test_windows_packager_builds_edition_named_nsis_and_portable_inputs(self) -> None:
        script = PACKAGE_SCRIPT.read_text(encoding="utf-8")
        for needle in (
            'ValidateSet("account", "local_key", "local-key")',
            "$env:HARRY_BUILD_EDITION = $editionValue",
            "$env:VITE_HARRY_EDITION = $editionValue",
            "scripts/build_sidecar.py --platform windows --edition $editionValue",
            "--edition $editionValue",
            "Sema_${version}_x64-${editionKey}-setup.exe",
            "Copy-Item -LiteralPath $installer.FullName -Destination $artifact -Force",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, script)


if __name__ == "__main__":
    unittest.main()
