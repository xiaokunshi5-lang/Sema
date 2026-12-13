<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-074`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Code-Derived Cross-Platform Consistency Specification
<!-- HT-DOC-METADATA END -->

# Code-Derived Cross-Platform Consistency Specification

This specification is derived from the repository at
`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`. It replaces the previous
plan-directory consistency specification. Code, tests and accepted ADRs remain
the evidence; this document records the contract those sources currently imply.

## 1. Authority And Scope

Use the following precedence:

1. Latest explicit user instruction.
2. `AGENTS.md` and `.agents/PROJECT_CONTRACT.md`.
3. Accepted ADRs.
4. The R01-R17 integrated plan and current round document.
5. This specification.
6. Platform-specific technical appendices.

This specification covers the shared architecture, state semantics, product
invariants, user-visible parity and verification boundaries for macOS and
Windows. It does not redefine a current R-round or authorize a Windows release.

## 2. Verified Source Architecture

| Layer | Current implementation | Ownership boundary |
| --- | --- | --- |
| Python backend | `app/` FastAPI sidecar | Audio capture, configuration, glossary, Qwen upstream, session state, bypass workers and persistence |
| React frontend | `frontend/src/` | Settings, monitor screens, subtitle rendering and shared UI state |
| Tauri host | `src-tauri/src/` | Sidecar lifecycle, native windows, tray, pointer behavior, resize and platform packaging |
| Platform adapters | `app/secure_io.py`, `app/platform_lock.py`, `app/audio/`, `src-tauri/src/windows/` | File locking, ACLs, audio devices, native window APIs and process ownership |
| Tests and gates | `tests/`, frontend Vitest, Rust tests, `.github/workflows/ci.yml` | Behavioral contracts and honest platform evidence |

Shared behavior belongs in shared modules. Windows must not clone the settings
store, business API or subtitle semantics. Platform code may differ only where
the operating-system API necessarily differs.

## 3. Runtime And Product Invariants

The following values are present in the baseline source and protected by tests:

| Invariant | Baseline evidence |
| --- | --- |
| Current baseline: one subtitle overlay | `src-tauri/src/windows/overlay.rs`: `MAX_OVERLAY_WINDOWS = 1` |
| Current baseline: one main translation session | `app/main.py`, `app/session_manager.py` and `/ws/{channel}` gating |
| Current baseline: one active translation WebSocket | Session manager and Qwen engine tests |
| 50 ms audio frame | `SAMPLE_RATE=16_000`, `CHUNK_SAMPLES=800`, `CHUNK_BYTES=1600`, `CHUNK_DURATION_MS=50` in `app/audio/pipeline.py` |
| Bounded audio queue with drop-oldest behavior | `TX_QUEUE_MAXSIZE=8` and pipeline tests |
| No Token, usage, billing or cost product fields | `FORBIDDEN_METER_KEYS`, session sanitization and exporter tests |
| No automatic red subtitle highlighting, exception badges or UI sound | Contract, appearance tests and audit gates |
| No `useSubtitleTail` | Protected product behavior in `AGENTS.md` |
| No top-level `turn_detection` for `qwen3.8*` | Qwen adapter and regression tests |
| One thousand finalized subtitle cards | `MAX_TIMELINE_ENTRIES=1000` in `frontend/src/lib/subtitles/subtitlePipeline.ts` |
| 250 selected glossary terms | `DEFAULT_CLOUD_CAP=250` in `app/glossary/store.py` |
| 4096-byte default and 6144-byte hard glossary wire limit | `app/glossary/store.py`, configuration normalization and tests |
| Summary disabled by default | `summary_enabled: False` in `app/config_store.py` |
| Click-through formula | `immersive || (locked && click_through)` in `src-tauri/src/windows/overlay.rs` |
| Quiet startup | `realtime_enabled=False`, hidden overlay and native settings restoration behavior |

Changing an invariant requires a new explicit decision, matching code changes,
tests and an update to this specification. A UI-only change must not alter these
semantics.

Optional experimental Chinese-English bidirectional translation is authorized
by ADR-028. It replaces the active upstream while preserving one overlay, one
session and one active WebSocket; it does not change the accepted default Qwen
behavior. Dual windows remain a future target and require a separate explicit
architecture decision before implementation.

## 4. Configuration And State Ownership

- The Python configuration service is the business-state source of truth.
  Frontend state is a projection with pending-save behavior, not a second
  durable store.
- `/ws/config` is passive. It must not create a main translation session or
  start audio upstream.
- The realtime translation control has one visible authoritative switch and
  reasoning from the backend result; it must not use an optimistic fake success
  state.
- Closing the settings view hides it without stopping an active translation.
  Explicit application exit stops sidecar, audio and owned child processes.
- `settings` must not connect to `/ws/main`; only the overlay/session view owns
  the main channel.
- Local secrets, user configuration, logs and exports remain outside Git.

## 5. Web And Native View Contract

Current routing in `frontend/src/App.tsx` is:

| Route/window | Current owner |
| --- | --- |
| `?window=summary` | `SummaryWindow` |
| `/settings` | `SettingsView` with five tabs |
| `/hud` | `OverlayWindow`, including documented browser fallback |
| All remaining paths | `MonitorScreens`, including `/`, `/en`, `/zh` and `/split` |

The settings tabs remain:

1. Model and service
2. Audio and language
3. Subtitles and appearance
4. Glossary and summary
5. General and diagnostics

The shared UI layer is `frontend/src`; current presentation tokens come from
`frontend/src/styles/theme.css` and `frontend/src/styles/design-system.css`.
Existing theme variants are code state, not an independent specification.
Any authorized visual rewrite must update the component styles and this
document together while preserving the routes, state semantics and product
invariants above.

The native overlay remains a zero-button, zero-link subtitle surface. Recovery
controls live in the tray and settings window. Browser fallback may expose
browser-only controls, but it must not create a second upstream session.

## 6. Cross-Platform Parity

Windows and macOS must preserve the same information architecture, copy,
settings meanings, status semantics, interaction outcomes and failure
explanations. The following may differ only through explicit platform
adapters:

- macOS NSPanel/Space behavior versus Win32 topmost/no-activate behavior.
- Core Audio/BlackHole or loopback-device probing versus Windows WASAPI device
  probing.
- POSIX file locks and modes versus Windows `msvcrt` locks and ACL handling.
- Platform menu conventions, shortcut labels, title-bar controls, installation
  format and signing evidence.

Windows does not have to copy a macOS native API implementation literally. It
must copy the user-visible result and state contract. Windows may not use an OS
difference to omit a settings field, weaken a status check or add a second
session.

## 7. Evidence And Release Language

Use these states separately:

- Implemented in source.
- Automatically checked on a named platform.
- Physical-device verified on Windows 10/11 x64.
- User accepted.
- Deferred or unverified.

Do not infer a later state from an earlier one. Stage 1 candidate code is on
`main`, but physical Windows verification and user acceptance are still pending.
Do not claim Windows is released.

## 8. Verification Commands

Focused checks for a change should be selected from:

```bash
uv sync --frozen --python 3.12
npm ci --prefix frontend
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
.venv-v2/bin/python -m ruff check app scripts tests switch_key.py
.venv-v2/bin/python -m pytest -q tests/
.venv-v2/bin/python -m pytest -q tests/core_regression/
.venv-v2/bin/python scripts/smoke_e2e.py --mock
cargo test --manifest-path src-tauri/Cargo.toml
git diff --check
```

On Windows use `.venv-v2\Scripts\python.exe`. Hosted CI and mocks do not prove
physical Windows audio, DPI, installation or native-window behavior.

## 9. Differences From The Superseded Specification

| Old claim | Current baseline fact | Ruling |
| --- | --- | --- |
| Windows is a zero-code target awaiting all R01-R17 work | Stage 1 candidate code is integrated on `main`; stage acceptance is still open | Describe source and acceptance separately |
| Stage 1 had no Windows Sidecar, lock, process-ownership or packaging implementation | Current tree contains Windows-safe secure I/O, job-object lifecycle, stage validation and packaging contracts | Use current code evidence, not the old snapshot |
| Windows physical acceptance was complete | `AGENTS.md`, release index and Stage 1 record say physical verification and user acceptance remain pending | Treat older “verified” claims as historical only |
| A fixed old visual-token document alone controls the UI | Current shared frontend uses `theme.css`, `design-system.css` and workspace appearance components | Measure the current code and update this spec with future visual changes |
| The old plan-directory index was the single documentation entry | This repository index is now the entry; external plan documents point back to it | External overview documents are marked `已旧` |

## 10. Pre-Change Checklist

Before changing a shared behavior:

1. Identify the invariant and current code evidence.
2. Confirm the authorized R-round or task scope.
3. List every affected consumer across backend, frontend and native host.
4. Preserve a single business-state source and single main session.
5. Update tests at the same semantic boundary.
6. State which checks ran, on which platform, and what remains unverified.
7. Update this specification when the contract, routes, settings meaning or
   cross-platform boundary changes.
