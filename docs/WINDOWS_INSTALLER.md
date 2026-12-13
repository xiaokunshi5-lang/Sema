<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-084`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Windows Installer Contract
<!-- HT-DOC-METADATA END -->

# Windows Installer Contract

## Scope

This document describes the Windows NSIS installer behavior implemented in
`src-tauri/tauri.windows.conf.json`,
`src-tauri/nsis/harry-installer-hooks.nsh`, and
`src-tauri/nsis/languages/English.nsh`.

It does not replace physical Windows verification. Installation, upgrade,
uninstall, SmartScreen and WebView2 behavior still require a Windows 10/11 x64
host.

## Downgrade policy

`bundle.windows.allowDowngrades` is set to `false`.

Tauri's current schema documents `allowDowngrades` with a default of `true`
(`tauri-cli-2.9.4/config.schema.json`, `allowDowngrades` definition). The
generated NSIS template therefore emits `ALLOWDOWNGRADES "true"` unless the
application overrides it. The Windows config now overrides it to `false`.

The pre-install hook also checks the current user's registered version before
replacing application files. Silent installation bypasses the Tauri maintenance
page, so it needs this independent check. A silent downgrade exits with code 3.
If the Sidecar is still running, install and uninstall exit with code 2. An
uninstaller launcher can return before its child completes, so a silent test
must verify the child result and check that the installed files and registry
entry remain intact.

## Sidecar process check

The installer and uninstaller check for `harry-sidecar.exe` with
`nsis_tauri_utils::FindProcessCurrentUser`.

If the Sidecar is alive, the installer or uninstaller shows a blocking message
and aborts. It does not kill processes by name. The user must exit HARRY
Translate and retry.

This is intentionally a refusal path, not a cleanup path. It avoids terminating
an unrelated process that happens to share the Sidecar executable name.

## Uninstall checkbox scope

The Tauri uninstaller checkbox is relabeled through a small custom English
language file:

`Delete app web profile (keep HARRY data)`

The custom file contains the current 27 Tauri English messages with only
`deleteAppData` changed. It does not copy the NSIS installer template.

The install hook intentionally does not implement user-data deletion. The
application data directory:

`%LOCALAPPDATA%\HARRY Translate Data`

is always retained by the installer, whether the checkbox is selected or not.
With the checkbox selected, the Tauri-generated uninstaller removes the
`com.harry.translate.windows` directories under the current user's local and
roaming AppData folders and clears its installer settings. This includes the
WebView2 profile, which can hold cookies, site storage and cache.

A path-based recursive delete was rejected because the reparse-point check and
the later path-based read/delete are subject to a path race, and the
intermediate AppData ancestors are not held by a native handle. A future
deletion implementation must anchor the target and ancestors with native
handles, define the exact UI interaction, and pass physical tests before it is
enabled.

## Installed sidecar check

After installation, the hook verifies that `$INSTDIR\harry-sidecar.exe` exists.
If it is missing, the installer reports an incomplete installation and aborts.

## Portable ZIP

The ZIP can be unpacked and run without installing HARRY Translate. Windows
must already have the WebView2 Runtime for the ZIP to start. The NSIS installer
handles the WebView2 prerequisite. Both editions use the current user's
`%LOCALAPPDATA%\HARRY Translate Data` and share the desktop single-instance
behavior.

## Sidecar extraction workspace

The Windows release host gives its owned Sidecar a per-launch extraction
workspace under `%LOCALAPPDATA%\HARRY Translate Data\sidecar-scratch`.
The host cleans that workspace after the Sidecar job terminates. On the next
launch, it retries cleanup of abandoned workspaces whose Windows file leases
are no longer held. The cleanup only considers marked launch directories under
the application scratch root and leaves other temporary directories untouched.

## Required physical tests

- Install on a clean Windows 11 x64 user profile.
- Install with an existing newer version and confirm downgrade rejection.
- Upgrade N -> N+1 and confirm `HARRY Translate Data` is preserved.
- Start the Sidecar without the host, then run install and uninstall; confirm
  both refuse and do not kill the process.
- Uninstall with the checkbox cleared and confirm the app web profile and
  `HARRY Translate Data` are retained.
- Uninstall with the checkbox selected in a test profile. Confirm the bundle-id
  directories are removed and `HARRY Translate Data` is retained.
- Uninstall with `/UPDATE`; confirm `HARRY Translate Data` is retained.
