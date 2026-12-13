<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-082`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Repository Governance
<!-- HT-DOC-METADATA END -->

# Repository Governance

This file records the repository's layout conventions and known cleanup debt.
It is a guide, not a requirement to move files during unrelated product work.

## Top-Level Map

| Path | Responsibility |
| --- | --- |
| `app/` | Python application services, audio, engines and session state |
| `frontend/` | Shared React application, views and platform-specific UI adapters |
| `src-tauri/` | Tauri host, Rust native integration, capabilities and platform packaging |
| `config/`, `glossary_bank/` | Public defaults and shipped glossary data; user settings remain local |
| `tests/` | Python, frontend, Rust-host integration, regression and smoke coverage |
| `scripts/` | Build, validation, release, recovery and platform-specific automation |
| `docs/` | Current product/engineering docs, accepted evidence and explicitly marked archives |
| `legacy/v1/` | Manual emergency fallback only; not part of the V2 runtime path |
| `logs/`, `exports/` | Local runtime output; contents are ignored by Git |

Generated output, local environment state, credentials, user configuration,
logs, exports, screenshots and validation artifacts do not belong in the source
tree or release commit.

## Path And Naming Rules

- Keep product code in `app/`, `frontend/` and `src-tauri/`; do not add another
  runtime tree at the repository root.
- Put shared automation in `scripts/`, with operating-system-specific tools in
  `scripts/macos/` or `scripts/windows/`. Keep release-only tooling in
  `scripts/release/`.
- Keep tests under `tests/`, grouped by test purpose or product area. Reusable
  fixtures belong under the test suite, not beside application entry points.
- Put maintained product and engineering references in `docs/`. Historical
  material belongs in a clearly labeled archive and must not be indexed as an
  active plan.
- Use `HT-YYYY.MM.DD-NNN` for newly created document identifiers. Keep legacy
  `HT-DOC-YYYYMMDD-NNN` identifiers and names unchanged; do not rewrite old
  references just to normalize their spelling.
- New document metadata has three lines: identifier, status and ISO update
  date. The status is `现行（最新版）` or, when superseded,
  `已旧（被 HT-YYYY.MM.DD-NNN 取代）`. See
  [DOCUMENT_NUMBERING_POLICY.md](DOCUMENT_NUMBERING_POLICY.md).
- Use names that describe purpose. Keep established user-facing launch files
  and compatibility paths in place until their callers, tests and install
  expectations can be migrated together.
- Ignore local credentials, user data, OS metadata, caches, logs, crash dumps,
  test output and build artifacts. Track only safe examples, source assets and
  reproducible lockfiles.

## Active Sources Of Truth

- Project state and safety boundaries: `AGENTS.md`.
- Product invariants and confirmed direction: `.agents/PROJECT_CONTRACT.md`.
- Repository/release decisions: `.agents/decisions/ADR-024-*` and `ADR-025-*`.
- Contribution and local checks: `CONTRIBUTING.md`.
- Release and stage status: `docs/releases/README.md`.
- Retired W1-W6 documents: `docs/releases/archive/windows-w1-w6/` only.

Avoid copying the same current status into multiple documents. Where duplication
is needed for an entry point, link to the source document and keep the summary
short.

## Known Cleanup Debt

These are findings, not changes made by this repository-governance update:

1. **Platform identity in package metadata.** Python, frontend and Rust package
   names still include `mac` in places while the source tree is intended to
   become multi-platform. Normalize names only with a compatibility plan for
   bundle identifiers, app data locations, package upgrades and existing
   installs; do not rename identities as cosmetic cleanup.
2. **Platform ownership in native code.** Some Rust modules and configuration
   retain macOS-specific names/defaults in shared paths. Move them only when a
   Windows implementation consumes a clear platform interface and tests cover
   both targets.
3. **Script placement.** macOS launch scripts remain at the repository root
   for user discoverability. New automation should go under `scripts/macos/`,
   `scripts/windows/` or `scripts/shared/`; existing entry points move only
   when their links, installer references and user habits are handled together.
4. **Application composition.** `app/main.py` owns several lifecycle and
   assembly responsibilities. Split it only around stable, tested service
   boundaries, not to satisfy a preferred file count.
5. **Workflow v2 authority.** `项目工作流/` is the active weed-plan-md v2
   package and 0-Hop entry. `docs/workflows/` retains the superseded kit and
   the current Windows stage-validation reference; do not route normal work
   through the old workflow documents.
6. **Root-level entry points.** The Chinese `.command` launchers, `start.sh`,
   `server.py` and `switch_key.py` remain at the root for compatibility and
   discoverability. Consolidate them only with an explicit migration of tests,
   guides and user workflows.
7. **Windows packaging.** `scripts/windows/package-windows.ps1` and
   `scripts/windows/package-windows-portable.ps1` are present and wired to CI
   and release workflows. Their presence and hosted package checks do not prove
   physical Windows installation, launch, upgrade, uninstall or SmartScreen
   acceptance; keep those states separate in stage and release records.
8. **Tauri sidecar placeholder.**
   `src-tauri/binaries/harry-sidecar-aarch64-apple-darwin` is a small tracked
   development launcher, not a compiled application binary. Packaging replaces
   it with the standalone sidecar; do not mistake it for a stray build artifact.
9. **Superseded workflow-kit copies.**
   `docs/workflows/` contains the old v1 workflow kit and portable scripts. It
   remains in place for provenance and is marked `已旧`; new work must use
   `项目工作流/scripts/`. Do not edit or revive both kits in parallel.
10. **Similar release-template names.**
    `docs/releases/DUAL_PLATFORM_v2.0.md` is the active final-release template;
    the retired W1-W6 template is named
    `docs/releases/archive/windows-w1-w6/DUAL_PLATFORM_v2.0-retired-template.md`
    to distinguish it from the active file.

## Change Hygiene

- Keep changes scoped by user outcome and ownership boundary; avoid drive-by
  directory moves.
- Prefer paths and names that describe responsibility rather than operating
  system when code is genuinely shared.
- Keep platform code behind explicit modules/target guards and test behavior,
  not directory spelling alone.
- Use lockfiles and reproducible package commands. Add dependencies only when
  their deployment and license fit the project.
- Run local-link, whitespace, secret and package checks appropriate to the
  changed files. Do not claim an operating-system check that did not run.
- Archive retired material with a clear index; never leave conflicting plans
  beside the active roadmap without a deprecation label.
