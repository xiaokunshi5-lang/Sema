<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-2026.12.13-109`
> - 状态：`现行（最新版）`
> - 更新日期：`2026-12-13`
<!-- HT-DOC-METADATA END -->

# HARRY Translate V2 Product Readiness Audit

> **Audit date**: 2026-12-13
> **Baseline**: default branch `main` at `b3ec37011af8`, reviewed on 2026-12-13.
> The experimental Aidge mode is a separate candidate and is not counted as an
> accepted release capability.
> GitHub confirms PR #10 merged to `main` at `2026-12-12T17:54:03Z`; its Frontend,
> Hygiene, macOS Python/Rust, Windows stage-contract and Windows package checks
> passed, but it has no recorded review. The Stage 1 report still records physical
> Windows verification and user acceptance as pending.
> **Assessment scope**: tracked repository paths, accepted releases, current stage
> evidence, and source inspection. This is not a new roadmap.

## 1. Verdict

| Surface | Current status | Readiness conclusion |
| :--- | :--- | :--- |
| macOS Apple Silicon | Accepted and delivered as `v2.0-r18.1-ready` / `0.2.1`; ad-hoc signed and not notarized. [`docs/RELEASE_REPORT_R18.1.md:1-11`](./RELEASE_REPORT_R18.1.md#L1-L11), [`docs/RELEASE_REPORT_R18.1.md:74-88`](./RELEASE_REPORT_R18.1.md#L74-L88) | Delivered with the documented limits. The accepted behavior and installed-app evidence remain valid. |
| Windows 10/11 x64 | Development candidate on `main`; some client, audio, Tauri and packaging code exists. Windows release is not declared; Stage 1 physical-host verification and acceptance remain pending. [`docs/releases/README.md`](./releases/README.md), [`docs/releases/windows/STAGE-1-R01-R02.md`](./releases/windows/STAGE-1-R01-R02.md) | Not ready for a Windows or dual-platform ship claim. Continue within the existing R01-R17 seven-stage spine. |
| Aidge bidirectional mode | User-authorized experimental candidate. A real Windows Alibaba Cloud meeting produced both Chinese-to-English and English-to-Chinese subtitle events; persistent final-card recording and live scrolling still need retest. [`.agents/decisions/ADR-028-experimental-bidirectional-translation.md:1-21`](../.agents/decisions/ADR-028-experimental-bidirectional-translation.md#L1-L21) | Keep it optional and experimental until Windows subtitle persistence, corrections, scrolling and quality are accepted. |
| Repository normalization | Current tree is coherent enough for the accepted Mac artifact, but platform names, script ownership, tests, docs, CI references, and release-note sources have drifted. | Normalize through existing R01-R17 stages after each accepted stage boundary; do not start a parallel cleanup program. |

PR #10 is merged, while the Stage 1 ledger and report still mark physical-device
verification and acceptance as pending. GitHub reports no review records for
PR #10. The merge therefore establishes code presence on `main`; it does not
establish Windows physical acceptance or product release. This conflict needs a
roll-forward status correction and enforceable acceptance gates; do not rewrite
the merged history.

## 2. Evidence Rules and Severity

These readiness labels are requested audit labels and are separate from the
project's quality priorities `P1 > P2 > P3` in `.agents/PROJECT_CONTRACT.md`.

- **P0 ship blocker**: blocks the stated release claim, or would produce a
  materially misleading installer/release.
- **P1 core user functionality**: core workflow or trust gap that should close
  before the next feature-bearing release.
- **P2 polish**: usability, documentation, and diagnostic improvements that do
  not invalidate the main path.
- **Optional later**: explicitly deferred, credentialed, or platform-specific
  work that is outside the current accepted Mac scope.

Paths below are repository-relative and line numbers refer to the current
worktree. "Confirmed" means directly observed in source or current documents.
"Unverified" means the repository contains no acceptance evidence yet. Old
W1-W6 delivery files, old Windows reports/branches, and pre-existing untracked
assessment drafts were not used. No `.env` or secret content was read.

## 3. P0 Ship Blockers

### P0-1: Windows code presence is being confused with Windows acceptance

**Status:** Confirmed release blocker and status-record inconsistency. Windows
implementation and packaging scaffolding exist on `main`, but Windows remains
unreleased and its physical-device acceptance is not recorded. This does not
invalidate the accepted macOS R18.1 release.

Evidence:

- `README.md` and `docs/releases/README.md` say there is no Windows release and
  Stage 1 acceptance remains in progress.
- The current tree contains `scripts/windows/package-windows.ps1`,
  `scripts/windows/package-windows-portable.ps1`,
  `src-tauri/tauri.windows.conf.json`, and `app/audio/wasapi.py`; therefore the
  older governance sentence that those package scripts are absent is stale.
- The Stage 1 report places native Windows desktop, WASAPI hardware and
  installation in later stages, while those implementation files are already
  present on `main`. The report does not identify PR #10 or distinguish code
  presence, hosted CI/package evidence, physical-device verification and stage
  acceptance.
- PR #10 merged on 2026-12-12 at `17:54:03Z`. Its recorded Frontend, Hygiene,
  macOS Python/Rust, Windows stage-contract and Windows package checks passed,
  while GitHub reports no review records. The current Stage 1 documents still
  show physical Windows verification and user acceptance as pending.

Acceptance criteria:

1. Update the Stage 1 status record with the exact merged source commit and the
   evidence that ran; label code, automation, physical-device verification,
   user acceptance and release as separate states.
2. Complete and archive the Windows 10/11 x64 physical-host verifier evidence
   required by the authorized stage plan. Do not infer it from Windows CI or
   package construction.
3. Reconcile stale README, repository-governance and release-index statements
   so they describe existing code accurately without calling Windows released.
4. Require independent review, passing checks, physical evidence, documentation
   parity and explicit user acceptance before any later stage integration or
   dual-platform release.
### P0-2: The final release workflow can publish historical W1-W6 notes

**Status:** Confirmed documentary/CI contradiction. It blocks the final
dual-platform release gate, not the existing Mac tag.

Evidence:

- The release workflow selects
  `docs/releases/DUAL_PLATFORM_v2.0.md` as release notes.
  [`.github/workflows/release.yml:126`](../.github/workflows/release.yml#L126)
- That file declares itself a historical draft based on W1-W6 and says it is
  not an execution source. [`docs/releases/DUAL_PLATFORM_v2.0.md:3-8`](./releases/DUAL_PLATFORM_v2.0.md#L3-L8),
  [`docs/releases/DUAL_PLATFORM_v2.0.md:33-37`](./releases/DUAL_PLATFORM_v2.0.md#L33-L37)
- The active release manual says the W1-W6 files and the dual-platform draft
  are historical and non-authoritative.
  [`docs/MULTIPLATFORM_RELEASE.md:134-136`](./MULTIPLATFORM_RELEASE.md#L134-L136)
- The documentation index labels the same file as a historical draft.
  [`docs/README.md:31-32`](./README.md#L31-L32)

Acceptance criteria:

1. Release notes must come from the accepted Stage 7 report produced under
   R01-R17.
2. The final note must state macOS signature/notarization status, Windows
   real-device status, deferred user-facing export, and deferred native
   per-application process-loopback work.
3. CI must reject a release-note path that is marked historical or contains
   active W1-W6 completion claims.

## 4. P1 Core User Functionality

### P1-1: Audio input mode and microphone-device selection are not wired to capture

**Status:** Confirmed in source. Physical-device impact was not re-run during
this documentation-only audit.

Evidence:

- The UI offers a microphone-device selector and exposes
  `microphone`, `system`, and `both` modes.
  [`frontend/src/components/settings/AudioLanguagePanel.tsx:138-168`](../frontend/src/components/settings/AudioLanguagePanel.tsx#L138-L168)
- The mode API sends only the mode string.
  [`frontend/src/shared/apiClient.ts:70-76`](../frontend/src/shared/apiClient.ts#L70-L76)
- `AudioRuntime.start()` creates a backend and calls `open_stream()` without
  passing the selected device or a loopback device.
  [`app/main.py:101-113`](../app/main.py#L101-L113)
- The audio-mode endpoint persists the mode and updates
  `SessionManager.audio_source`, but does not restart or reconfigure an active
  capture stream. [`app/main.py:1403-1434`](../app/main.py#L1403-L1434)
- `SessionManager.set_audio_source()` stores metadata only.
  [`app/session_manager.py:462-469`](../app/session_manager.py#L462-L469)
- The single captured frame is routed to every supported channel.
  [`app/main.py:92-99`](../app/main.py#L92-L99),
  [`app/session_manager.py:385-391`](../app/session_manager.py#L385-L391)

Consequences: the visible device choice cannot guarantee which device opens;
`system` is not tied to the detected loopback device; `both` does not create
two distinct captures; and changing a device or mode during a live session
does not guarantee a live capture switch.

Acceptance criteria:

1. Persisted `input_device` resolves to an explicit backend device index and is
   passed to `open_stream`.
2. A live mode/device change atomically closes the old stream and opens the new
   one, or returns an explicit "restart required" result without claiming a
   switch occurred.
3. `system` opens the selected detected loopback device.
4. `both` either opens distinct microphone and loopback captures or is not
   offered as available until the two-source path is implemented.
5. Add a fake-backend test proving the exact device and mode are requested, plus
   a physical Mac test that changes devices while realtime translation is on.

### P1-2: Audio status reports probe capability, not active capture state

**Status:** Confirmed in the health contract and UI.

Evidence:

- The health response contains an audio backend, device list, and error, but no
  active device, active mode, capture state, last-frame time, or level.
  [`frontend/src/shared/types.ts:225-241`](../frontend/src/shared/types.ts#L225-L241),
  [`app/main.py:1042-1067`](../app/main.py#L1042-L1067)
- The settings UI renders the microphone as "可用" whenever any health object
  exists, even though no stream is opened during the probe.
  [`frontend/src/components/settings/AudioLanguagePanel.tsx:170-180`](../frontend/src/components/settings/AudioLanguagePanel.tsx#L170-L180),
  [`app/audio/device_probe.py:1-25`](../app/audio/device_probe.py#L1-L25)

Acceptance criteria:

1. Expose structured capture states such as `idle`, `starting`, `capturing`,
   `degraded`, and `error`.
2. Include the actual active mode/device(s), last captured-frame timestamp, and
   a non-recording level or activity indicator.
3. Show distinct idle and live states; a successful device probe must not be
   rendered as proof that audio is being captured.
4. Cover lost devices, permission denial, loopback fallback, and recovery from
   an idle state with automated and physical-device acceptance.

### P1-3: User-facing export is deferred, but the UI exposes live-looking controls

**Status:** Confirmed contradiction. The capability remains deferred by the
user; this audit does not authorize implementing it.

Evidence:

- The general diagnostic card correctly says MD/SRT/JSON export is "尚未开放".
  [`frontend/src/components/settings/GeneralDiagnosticsPanel.tsx:64-72`](../frontend/src/components/settings/GeneralDiagnosticsPanel.tsx#L64-L72)
- The same page renders enabled MD, SRT, and JSON buttons and a
  `downloadSession()` anchor path.
  [`frontend/src/screens/SettingsView.tsx:512-524`](../frontend/src/screens/SettingsView.tsx#L512-L524),
  [`frontend/src/screens/SettingsView.tsx:788-805`](../frontend/src/screens/SettingsView.tsx#L788-L805)
- The product and release documentation repeat that user-facing download/open
  is not delivered.
  [`USER_GUIDE.md:141-144`](../USER_GUIDE.md#L141-L144),
  [`docs/RELEASE_REPORT_R18.1.md:150-158`](RELEASE_REPORT_R18.1.md#L150-L158)
- Backend save/read/export routes and formatters exist.
  [`app/main.py:1465-1528`](../app/main.py#L1465-L1528),
  [`app/transcript_exporter.py:372-393`](../app/transcript_exporter.py#L372-L393)

The current screen can therefore say export is unavailable while presenting
controls that appear usable.

Acceptance criteria:

1. Until separately authorized, hide or disable the controls and show one
   consistent "not available in this release" explanation.
2. Do not set a success message such as "已准备下载" unless a file was actually
   saved or opened.
3. Keep the backend foundation and existing tests; do not delete or downgrade
   them.
4. If export is later authorized, add an end-to-end save/open test for all
   three formats in the packaged Mac application and the eventual Windows
   package.

### P1-4: Qwen "connectivity test" verifies TLS reachability, not credentials

**Status:** Confirmed. The Aidge path does perform an authenticated protocol
handshake; the Qwen path does not.

Evidence:

- The Qwen probe opens a TCP socket, wraps it with a certificate-validated TLS
  context, reads the peer certificate, and never opens the authenticated
  WebSocket session. [`app/main.py:563-616`](../app/main.py#L563-L616)
- The provider endpoint checks only that the required key string is non-empty
  before calling that probe. [`app/main.py:1968-1975`](../app/main.py#L1968-L1975)
- The Aidge branch connects the adapter and waits for `ready` or an auth/closed
  state. [`app/main.py:1976-1997`](../app/main.py#L1976-L1997)
- The UI section says it checks whether the service address and key are usable,
  while its own detail says it validates TLS only and the success label is
  "TLS 路由可用". [`frontend/src/components/settings/ProvidersPanel.tsx:195-228`](../frontend/src/components/settings/ProvidersPanel.tsx#L195-L228)

Acceptance criteria:

1. Either relabel Qwen as "TLS endpoint reachability" and stop implying key
   validity, or perform a bounded authenticated WebSocket handshake without
   sending audio.
2. Surface distinct outcomes for DNS/network, TLS, authentication, quota, and
   protocol errors.
3. Display the stable error code and a plain-language remediation in the UI.
4. Test valid, invalid, expired, rate-limited, offline, and wrong-endpoint
   cases without printing credentials.

### P1-5: Aidge has mock evidence only, not real-customer acceptance

**Status:** Unverified. The current evidence does not establish real provider
or meeting behavior.

Evidence:

- ADR-028 marks the mode as a candidate and explicitly requires real Alibaba
  Cloud credential and Chinese/English meeting acceptance.
  [`.agents/decisions/ADR-028-experimental-bidirectional-translation.md:1-21`](../.agents/decisions/ADR-028-experimental-bidirectional-translation.md#L1-L21)
- The UI exposes "双向动态翻译（实验）" as a selectable mode.
  [`frontend/src/components/settings/ProvidersPanel.tsx:89-97`](../frontend/src/components/settings/ProvidersPanel.tsx#L89-L97)
- The provider catalog marks the mode experimental, Chinese/English-only, and
  credential-dependent.
  [`config/provider_catalog.json:80-105`](../config/provider_catalog.json#L80-L105)
- Current tests use a fake socket and a mock connector.
  [`tests/unit/test_aidge_bidirectional.py:13-86`](../tests/unit/test_aidge_bidirectional.py#L13-L86)
- The SDK path creates the provider socket but does not prove account
  permission, region/endpoint availability, audio quality, or bidirectional
  turn behavior in a real meeting.
  [`app/engines/aidge_bidirectional.py:118-128`](../app/engines/aidge_bidirectional.py#L118-L128)

Acceptance criteria:

1. Validate both directions with real credentials on the supported endpoint:
   Chinese speech to English and English speech to Chinese.
2. Verify `SessionCreate`, `SessionUpdated`, late transcription pairing,
   direction labels, final sentence semantics, reconnect behavior, and the
   bounded finish path.
3. Run a representative long meeting with realistic speakers, network changes,
   and overlapping speech; record latency, failures, and recovery behavior.
4. Repeat the packaged-user path on macOS and the eventually accepted Windows
   client.
5. Keep the feature labeled experimental and out of default-product claims
   until all of the above pass and a user accepts it.

### P1-6: Local transcript persistence and data flow are not transparent enough

**Status:** Confirmed data-flow documentation mismatch. The current product
autosaves session JSON even though user-facing export is deferred.

Evidence:

- The recorder posts session snapshots to `/api/session/save`.
  [`frontend/src/shared/wsClient.ts:198-233`](../frontend/src/shared/wsClient.ts#L198-L233)
- `SessionPersistenceManager` creates `project_root/exports` and atomically
  writes `session_<id>.json`.
  [`app/transcript_exporter.py:180-229`](../app/transcript_exporter.py#L180-L229)
- The architecture document calls the location a "local application data
  directory". [`TECHNICAL_ARCHITECTURE.md:129-140`](../TECHNICAL_ARCHITECTURE.md#L129-L140)
- The user guide's file-location table omits exported/session JSON files, while
  saying exports and logs do not enter source control.
  [`USER_GUIDE.md:165-177`](../USER_GUIDE.md#L165-L177)
- The server exposes save/load/latest/export routes but no clear/delete route
  for retained sessions in the inspected route block.
  [`app/main.py:1465-1528`](../app/main.py#L1465-L1528)
- Repository policy correctly states that local secrets, logs, and exports must
  stay out of source control. [`README.md:381-393`](../README.md#L381-L393),
  [`SECURITY.md:16-39`](../SECURITY.md#L16-L39)

Acceptance criteria:

1. Show an in-product privacy/data-flow disclosure covering: audio is sent to
   the selected provider only while realtime translation is active; local
   settings and transcript files are retained; browser storage and telemetry
   policy; and the provider's own retention boundary.
2. Use one authoritative runtime-data path in code and documentation.
3. Provide a user-visible way to inspect and clear retained local sessions.
4. Add acceptance checks for first-run disclosure, clear/delete behavior, and
   the absence of secrets or unmasked transcript data in diagnostics.

## 5. P2 Polish and Usability

### P2-1: First-run setup is honest but not a guided onboarding flow

**Status:** Partial. The no-key state is explicit, but setup is distributed
across documentation and separate settings sections.

Evidence:

- Settings always opens on the provider tab.
  [`frontend/src/screens/SettingsView.tsx:204`](../frontend/src/screens/SettingsView.tsx#L204)
- A missing-key notice points to credentials and a handshake test.
  [`frontend/src/components/settings/ProvidersPanel.tsx:74-82`](../frontend/src/components/settings/ProvidersPanel.tsx#L74-L82)
- Installation and usage instructions exist in separate documents.
  [`INSTALL.md:6-14`](../INSTALL.md#L6-L14),
  [`USER_GUIDE.md:73-79`](../USER_GUIDE.md#L73-L79)

Acceptance criteria:

1. Provide one first-run checklist: choose provider, store a key locally,
   perform an honest connectivity/auth check, confirm audio mode/device, read
   the data-flow notice, and start one test translation.
2. Make the next incomplete step visible from the settings shell without
   requiring the user to discover the correct tab or external document.
3. Keep advanced diagnostics collapsible and keep the no-key state
   fail-closed.

### P2-2: Diagnostics are technically present but not consistently readable

**Status:** Confirmed. Some paths have good remediation; others expose raw codes
or static labels.

Evidence:

- Provider failure renders "测验未通过" and an empty endpoint/latency area,
  without displaying `error_code` or a corrective action.
  [`frontend/src/components/settings/ProvidersPanel.tsx:209-220`](../frontend/src/components/settings/ProvidersPanel.tsx#L209-L220)
- A settings load failure renders the raw error/code.
  [`frontend/src/screens/SettingsView.tsx:336-343`](../frontend/src/screens/SettingsView.tsx#L336-L343),
  [`frontend/src/store/settingsStore.ts:46-49`](../frontend/src/store/settingsStore.ts#L46-L49)
- The general diagnostics panel uses static labels such as "certifi 校验" and
  "由 WS 驱动" rather than the result of the latest probe.
  [`frontend/src/components/settings/GeneralDiagnosticsPanel.tsx:39-45`](../frontend/src/components/settings/GeneralDiagnosticsPanel.tsx#L39-L45)

Acceptance criteria:

1. Every user-visible failure has a stable code, plain-language cause, next
   action, and timestamp.
2. Show actual last-test/last-health results, not unconditional labels.
3. Add a redacted "copy diagnostics" action that never includes API keys,
   workspace hostnames, transcript text, or absolute user paths.
4. Add UI tests for network, TLS, auth, quota, audio permission, loopback
   missing, and unknown-error states.

### P2-3: Status information is split across several incompatible layers

**Status:** Inspection-based usability finding, not a claim from user
research.

Evidence:

- The top bar presents one realtime switch and engine state.
  [`frontend/src/screens/SettingsView.tsx:648-738`](../frontend/src/screens/SettingsView.tsx#L648-L738)
- Audio cards separately present probe/switch status.
  [`frontend/src/components/settings/AudioLanguagePanel.tsx:170-221`](../frontend/src/components/settings/AudioLanguagePanel.tsx#L170-L221)
- General diagnostics uses another set of labels and semantics.
  [`frontend/src/components/settings/GeneralDiagnosticsPanel.tsx:21-60`](../frontend/src/components/settings/GeneralDiagnosticsPanel.tsx#L21-L60)

Acceptance criteria:

1. Show a single plain-language summary of realtime, provider, audio capture,
   and storage state.
2. Keep technical details expandable, but do not require users to reconcile
   multiple status models.
3. Test the summary against the best, degraded, fallback, and error states.

## 6. Optional or Explicitly Deferred Work

| Item | Status and evidence | Acceptance boundary |
| :--- | :--- | :--- |
| Actual MD/SRT/JSON user-facing save/open UX | Explicitly deferred by the user; backend foundations remain. [`docs/RELEASE_REPORT_v2.0.md:169-172`](RELEASE_REPORT_v2.0.md#L169-L172) | Do not un-defer as part of this audit. Implement only after new authorization and end-to-end package acceptance. |
| Developer ID signing, notarization, and clean-Mac no-prompt launch | Unverified without commercial credentials. [`docs/RELEASE_REPORT_R18.1.md:160-166`](RELEASE_REPORT_R18.1.md#L160-L166), [`.agents/decisions/ADR-022-r18-dmg-signing-dual-track.md:64-73`](../.agents/decisions/ADR-022-r18-dmg-signing-dual-track.md#L64-L73) | Prove a credential-backed app and DMG are accepted, stapled, and `spctl`-accepted on a clean Mac. |
| Native per-application WASAPI Process Loopback | Deferred and not equivalent to device probing. [`docs/MULTIPLATFORM_RELEASE.md:87-98`](MULTIPLATFORM_RELEASE.md#L87-L98), [`.agents/decisions/ADR-024-single-repository-multiplatform-scope.md`](../.agents/decisions/ADR-024-single-repository-multiplatform-scope.md) | Keep the current loopback-device fallback honest; require a later explicit design and physical Windows acceptance before claiming per-app capture. |
| Mission Control, login window, screensaver, and exclusive-game overlay coverage | Documented exclusions. [`docs/RELEASE_REPORT_v2.0.md:178-178`](RELEASE_REPORT_v2.0.md#L178-L178) | Do not imply coverage beyond the accepted full-screen Space behavior. |
| Windows Authenticode and SmartScreen cold-start behavior | Not verified until a real Windows release build is produced. [`docs/MULTIPLATFORM_RELEASE.md:87-98`](MULTIPLATFORM_RELEASE.md#L87-L98) | Publish only the actual signature state, SHA-256 values, and physical-host result; never recommend disabling global security controls. |

## 7. Confirmed Structural Disorder

The current tree is not yet a normalized dual-platform repository. The
accepted Mac artifact is real and should be preserved; the disorder is a
boundary and maintenance problem, not evidence that the Mac release is fake.

| Surface | Confirmed disorder and source evidence | Proposed target convention |
| :--- | :--- | :--- |
| Platform naming and packaging identity | Shared product source is still named Mac-specific: `harry-translate-v2-mac`, `harry-translate-mac-frontend`, and `harry-translate-mac`. [`pyproject.toml:1-5`](../pyproject.toml#L1-L5), [`frontend/package.json:1-4`](../frontend/package.json#L1-L4), [`src-tauri/Cargo.toml:1-4`](../src-tauri/Cargo.toml#L1-L4). Tauri's base config also contains Mac-only private API/bundle settings and only app/DMG targets. [`src-tauri/tauri.conf.json:12-54`](../src-tauri/tauri.conf.json#L12-L54) | Keep a shared product name and shared configuration; isolate bundle identifiers, targets, permissions, signing, and native APIs in platform overrides. Compatibility artifact names remain valid for accepted Mac releases. |
| Shared versus platform-native code | `src-tauri/src/windows` means application windows, but contains Mac AppKit modules and will collide conceptually with Windows OS code. [`src-tauri/src/windows/mod.rs:1-14`](../src-tauri/src/windows/mod.rs#L1-L14), [`TECHNICAL_ARCHITECTURE.md:74-83`](../TECHNICAL_ARCHITECTURE.md#L74-L83) | Separate `app_windows` or `surfaces` from `platform/macos` and `platform/windows`; shared contracts own state and IPC semantics, while platform modules own AppKit/Win32 behavior. |
| Script ownership | Mac-only behavior lives in generic `scripts/build_sidecar.py` and `scripts/package-app.sh`; [`scripts/build_sidecar.py:18-40`](../scripts/build_sidecar.py#L18-L40), [`scripts/package-app.sh:130-138`](../scripts/package-app.sh#L130-L138), [`scripts/verify_package_smoke.py:21-21`](../scripts/verify_package_smoke.py#L21-L21). Windows package scripts already exist at `scripts/windows/package-windows.ps1` and `scripts/windows/package-windows-portable.ps1`; the audit concerns script ownership and duplicated entrypoint conventions, not missing files. | `scripts/shared/`, `scripts/platform/macos/`, `scripts/platform/windows/`, and `scripts/ci/`; each platform package command must have an existence test and one documented entrypoint. |
| Test taxonomy | Test kind, execution speed, OS, and ownership are mixed under `unit`, `core_regression`, `smoke`, and `bench`. Windows contract checks and Mac native/package checks are all run through unit paths. [`pyproject.toml:26-28`](../pyproject.toml#L26-L28), [`.github/workflows/ci.yml:129-149`](../.github/workflows/ci.yml#L129-L149), [`tests/unit/test_package_smoke.py:45-58`](../tests/unit/test_package_smoke.py#L45-L58) | `tests/shared/`, `tests/platform/macos/`, `tests/platform/windows/`, `tests/acceptance/`, and `tests/benchmark/`, with explicit markers for slow, hardware, credential, and packaging tests. Keep a single full-regression command. |
| Documentation taxonomy | Current, historical, workflow, fix, assessment, and stage/release documents are mixed in `docs/`. The index labels a historical draft but also indexes it beside active material. [`docs/README.md:30-32`](./README.md#L30-L32), [`docs/MULTIPLATFORM_RELEASE.md:134-136`](./MULTIPLATFORM_RELEASE.md#L134-L136) | `docs/product/`, `docs/engineering/`, `docs/operations/`, `docs/releases/macos/`, `docs/releases/windows/`, `docs/releases/dual/`, and an explicitly authorized archive area. Historical W1-W6 material must not appear as an active source. |
| Reference and CI drift | The PR template still asks contributors to choose W1-W6 and a `WN` report. [`.github/pull_request_template.md:1-4`](../.github/pull_request_template.md#L1-L4), [`.github/pull_request_template.md:34-38`](../.github/pull_request_template.md#L34-L38). CI still says "W round" [`.github/workflows/ci.yml:53-55`](../.github/workflows/ci.yml#L53-L55). The contract test only rejects the substring `win-w`, so it misses these W-era references. [`tests/unit/test_contract_and_config.py:192-199`](../tests/unit/test_contract_and_config.py#L192-L199) | Use only `R01`-`R17`, `windows/stage-*`, and explicit stage/release names. Add a repository-wide reference lint that rejects `W1`-`W6` outside a small historical allowlist and verifies every CI-referenced script/link. |
| Launchers and generated assets | Root `.command` launchers are Mac compatibility entrypoints; generic `start.sh` delegates to the Chinese `.command` name. [`README.md:222-242`](../README.md#L222-L242), [`start.sh:1-6`](../start.sh#L1-L6). Brand screenshots are mixed between root preview files and `image/generated/` shards. | `launchers/macos/` and `launchers/windows/`, with thin root compatibility forwarders if still required; put curated screenshots in `assets/screenshots/` and keep generated QA material under ignored `.artifacts/`. |

### Proposed target tree

```text
app/
  core/
  platform/{macos,windows}/
frontend/src/
  app/
  surfaces/{settings,monitor,overlay,summary}/
  platform/{macos,windows}/
src-tauri/
  src/app_windows/
  src/platform/{macos,windows}/
  capabilities/{common,macos,windows}/
  tauri.conf.json                 # shared minimum
  tauri.macos.conf.json           # Mac-only override
  tauri.windows.conf.json         # Windows-only override
config/
  defaults/
scripts/
  shared/
  platform/{macos,windows}/
  ci/
  release/
tests/
  shared/
  platform/{macos,windows}/
  acceptance/
  benchmark/
docs/
  product/
  engineering/
  operations/
  releases/{macos,windows,dual}/
  archive/                        # only by explicit authorization
assets/
  brand/
  screenshots/
```

This is a target, not an instruction to move accepted files immediately.
Moving an accepted Mac path requires a no-behavior-change change set, import or
link shims, a full Mac regression, and a clear rollback point.

### Phased move map inside the existing R01-R17 spine

| Existing stage | Normalization allowed inside that stage | Guard |
| :--- | :--- | :--- |
| Stage 1: R01-R02 | First accept the current physical-host candidate. Then replace W-era references in active CI/PR/docs and add a path/reference invariant test. | No directory moves while the current generation is being validated; do not alter Stage 1 evidence. |
| Stage 2: R03-R05 | Move launchers and platform I/O to `launchers/` and `scripts/platform/`; introduce the shared/platform backend boundary; keep compatibility forwarders. | Mac no-regression, Windows Stage 2 checks, and no changed audio semantics. |
| Stage 3: R06-R07 | Move provider/config/frontend platform bridges into explicit shared and platform folders; make the provider capability catalog the single source. | One main websocket, one main window, and unchanged settings semantics. |
| Stage 4: R08-R09 | Normalize session/data paths, file-lock ownership, tests, and documentation links. | Atomic persistence, BOM/encoding, recovery, and secret-exclusion tests remain green. |
| Stage 5: R10-R12 | Split Tauri app-window state from `platform/macos` and `platform/windows`; separate capabilities and native manifests. | Preserve accepted Mac overlay/settings/tray behavior and add Windows physical evidence. |
| Stage 6: R13-R15 | Consolidate acceptance tests, documentation taxonomy, and fixtures without behavior changes. | Timeline, correction, summary, and single-window soak thresholds do not change. |
| Stage 7: R16-R17 | Finalize package scripts, release notes, assets, CI path checks, and remove historical drafts from the active index. | NSIS/portable install, SmartScreen, Windows 10/11, Mac regression, sanitization, and user acceptance must all pass before any Release. |

Structural acceptance criteria:

1. Every active document and CI workflow references only paths and stage names
   that exist in the same tree.
2. Shared modules contain no unguarded Mac or Windows native imports.
3. Every platform-specific script has one owner and one CI-tested entrypoint.
4. The docs index identifies exactly one current product status, one current
   Windows stage status, and one current release-note source.
5. No historical W1-W6 material is required to understand, build, test, or
   release the active product.

## 8. Recommended Sequence

1. Preserve macOS `v2.0-r18.1-ready` and its historical tags/evidence.
2. Record that PR #10 already merged its candidate code; correct the Stage 1
   ledger and obtain the missing physical-host evidence and explicit acceptance
   before advancing to later stages.
3. Fix trust and core-functionality gaps under separately authorized code work:
   audio device/mode wiring, actual capture status, provider-test semantics,
   privacy disclosure, and the export UI contradiction.
4. Execute normalization only inside the mapped existing stage, with
   compatibility shims and full regression evidence.
5. Do not claim Windows delivery until all seven stages, real-device evidence,
   installer checks, documentation parity, independent acceptance, and explicit
   user acceptance are present.

## 9. Explicitly Unverified

- Remote tag ancestry was not exhaustively audited. PR #10 merge state and
  recorded checks/reviews were verified through GitHub on 2026-12-13.
- Windows physical-host validation of generation 5 and any later Windows stage.
- Windows WebView2, Win32 focus/DPI, WASAPI hardware capture, NSIS install,
  portable launch, uninstall, and SmartScreen behavior.
- Real Qwen long-duration network conditions and model quality.
- Real Aidge account permissions, endpoint availability, latency, and meeting
  quality.
- Developer ID signing, Apple notarization, and clean-Mac no-prompt launch.
- Real microphone/device switching, BlackHole two-source behavior, and the
  proposed transcript delete/clear flow.
- Any test outcome not already stated in the cited accepted release/stage
  reports; this documentation-only audit did not rerun the product test matrix.

## 10. Luna Translator comparison: bidirectional design

**Reviewed:** Luna Translator `main` at `ffda816c04832601fcefb1d15d26e0406d2e457b` (2026-12-14). This is a source-level design comparison, not an acceptance result for HARRY.

Luna's face-to-face conversation showcase is turn-based: the user selects which side is speaking, the selected side's language becomes the source, and the other side becomes the target. Switching turns drains/stops the previous session before starting the reverse route. Its public streaming request also carries a fixed source and target language. The repository roadmap lists automatic language identification (Auto-LID) as planned work. Therefore this interaction is useful for deliberate turn-taking, but it is not evidence of automatic direction switching inside a mixed meeting recording.

Reference implementation: [ConversationShowcase.tsx](https://github.com/VUILabsAI/Luna-Translator/blob/ffda816c04832601fcefb1d15d26e0406d2e457b/web/src/components/ConversationShowcase.tsx), [conversationAudio.ts](https://github.com/VUILabsAI/Luna-Translator/blob/ffda816c04832601fcefb1d15d26e0406d2e457b/web/src/lib/conversationAudio.ts), [provider documentation](https://github.com/VUILabsAI/Luna-Translator/blob/ffda816c04832601fcefb1d15d26e0406d2e457b/docs/providers.md), and [roadmap](https://github.com/VUILabsAI/Luna-Translator/blob/ffda816c04832601fcefb1d15d26e0406d2e457b/docs/roadmap.zh-CN.md).

### Design decisions for HARRY

- Keep automatic per-segment Chinese-English direction for meeting audio. A manual direction lock or explicit turn-taking UI can be considered as a separate user-controlled fallback; do not make manual turn switching a prerequisite for meetings.
- Keep one selected translation route and one live audio path. Do not start parallel provider sessions to simulate bidirectionality.
- Drain and fence session generations at lifecycle boundaries so delayed events from a prior session cannot overwrite current subtitles. The existing channel-generation reset and bounded Aidge segment state are the applicable HARRY mechanisms.
- Preserve draft/final distinction, incremental stable-prefix rendering, timeline follow-live with an explicit history-reading state, and late-source updates on the same sentence ID. These mechanisms already exist in the shared subtitle/timeline path and are covered by automated regressions; they need confirmation in the packaged meeting-video workflow.
- Record a sentence only when its final semantics and direction are known. If source/translation timing cannot establish a reliable sentence pairing, retain the truthful available text rather than inventing alignment.
- Treat per-side microphone/output routing, TTS, conversation archives and subtitle export as distinct product features. They do not follow automatically from a bidirectional ASR/translation engine, and deferred export remains deferred.

### Remaining evidence

Automated tests do not establish real meeting quality. For each experimental route, acceptance should capture both language directions, direction metadata, final transcript and late correction, continuous scroll and manual history reading, stop/drain behavior, reconnect behavior, end-to-end latency, and route-specific usage/cost. HARRY's current Aidge candidate previously produced bilingual translation events in a Windows meeting test, but final transcript history, correction and scrolling still require re-verification after the candidate fixes. The Paraformer plus Qwen-MT route also needs real-credential handshake and audio validation. Keep both routes labeled experimental until that evidence is reviewed.
