<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-073`
> - 状态：`现行`
> - 修改日期：`2026-12-14`
> - 基线锚点：`fd11ef0`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：HARRY Translate V2 Baseline Index
<!-- HT-DOC-METADATA END -->

# HARRY Translate V2 Baseline Index

This is the single documentation entry for the current repository baseline. Start
here, then read only the active documents relevant to the task. Open superseded
or historical material only when provenance is required.

## Baseline

| Field | Value |
| --- | --- |
| Repository | `xiaokunshi5-lang/harry-translate-v2` |
| Integration/release branch | `main` |
| Original audit baseline commit | `cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7` |
| Original baseline commit subject | `docs: reconcile Stage 1 acceptance status (#12)` |
| Current public tree / PR #13 merge anchor | `fd11ef0` |
| Current public anchor subject | `UI/light lime only v2 (#13)` |
| Documentation governance date | 2026-12-13 |
| Governance branch | Local `docs/baseline-governance` candidate; not pushed or merged |

The original audit baseline above is the source revision used to audit the
documents and code. `fd11ef0` identifies the current public tree after PR #13;
it is a public merge anchor, not the original audit baseline. Neither anchor is
a release tag or closes any Windows stage.

## Current Project State

| Area | State at the baseline |
| --- | --- |
| macOS | Accepted release `v2.0-r18.1-ready`, application version `0.2.1` |
| Windows source | R01-R17 only, grouped into seven stages; Stage 1 candidate code is present on `main` through PR #10 |
| Windows Stage 1 acceptance | Hosted checks recorded; Windows 10/11 x64 physical verification and explicit user acceptance remain pending |
| Windows Stage 2 | Not started |
| Final dual-platform release | Not created; requires all seven stages, Windows device evidence, documentation parity and explicit user acceptance |
| Deferred capabilities | User-facing MD/SRT/JSON export; native single-application process loopback; Developer ID notarization and Authenticode verification |

Code presence, a CI pass, a candidate package or a mock result must not be
described as Windows delivery. See [MULTIPLATFORM_RELEASE.md](MULTIPLATFORM_RELEASE.md)
and [releases/README.md](releases/README.md) for the stage and release rules.

## Reading Rules

1. Read this index first.
2. For project invariants and accepted scope, read `AGENTS.md` and
   `.agents/PROJECT_CONTRACT.md`.
3. Read only the ADRs relevant to the change.
4. For Windows stages, read the current R01-R17 round and
   [WINDOWS_STAGE_VALIDATION_WORKFLOW.md](workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md).
5. Use [CROSS_PLATFORM_CONSISTENCY.md](CROSS_PLATFORM_CONSISTENCY.md) for the
   code-derived cross-platform contract.
6. Read documents marked `已旧` or `历史归档` only for provenance, migration or
   acceptance history. They are never active instructions.
7. If an active document conflicts with code or with another active hard rule,
   stop and resolve the conflict in the index before implementation.

## Current Repository Documents

| Document | Purpose |
| --- | --- |
| [README.md](README.md) | Repository documentation map |
| [DOCUMENT_NUMBERING_POLICY.md](DOCUMENT_NUMBERING_POLICY.md) | New document identifiers, metadata and legacy compatibility |
| [MULTIPLATFORM_RELEASE.md](MULTIPLATFORM_RELEASE.md) | Stage and release policy |
| [REPOSITORY_GOVERNANCE.md](REPOSITORY_GOVERNANCE.md) | Repository map, naming and cleanup debt |
| [CROSS_PLATFORM_CONSISTENCY.md](CROSS_PLATFORM_CONSISTENCY.md) | Code-derived platform and UI consistency rules |
| [PRODUCT_READINESS_AUDIT.md](PRODUCT_READINESS_AUDIT.md) | Read-only product readiness assessment and remaining P0/P1/P2 gaps |
| [releases/README.md](releases/README.md) | Current release and stage state |
| [releases/windows/STAGE-1-R01-R02.md](releases/windows/STAGE-1-R01-R02.md) | Stage 1 candidate record and pending acceptance boundary |
| [WINDOWS_INSTALLER.md](WINDOWS_INSTALLER.md) | Implemented Windows installer contract |
| [workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md](workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md) | Windows stage candidate and verifier workflow |
| [DOCUMENT_INVENTORY.md](DOCUMENT_INVENTORY.md) | Complete MD inventory, dates, status and code relationship |

Root project entry points remain `README.md`, `CONTRIBUTING.md`,
`TECHNICAL_ARCHITECTURE.md`, `AGENTS.md` and `.agents/PROJECT_CONTRACT.md`.
The active workflow entry is `项目工作流/核心守则.md`; the older
`docs/workflows/` kit is retained only for provenance, except for the current
Windows stage-validation document listed above.

## Current Plan Documents

The external plan root is recorded as `HARRY Translate-V2计划文档/`. Active
planning material is:

- `计划文档-基线与工作流先行-Codex执行.md`: current documentation/workflow
  sequence and stage gates.
- `计划文档-UI只留浅色青柠-Codex执行.md`: authorized UI specification for the
  later UI rerun. It is not executed by the documentation baseline step.
- `AI可执行阶段化总计划书_1至17轮全量整合版.md`: integrated R01-R17 roadmap.
- `02_分轮任务执行书/第一轮计划文档.md` through `第十七轮计划文档.md`:
  supporting round execution documents.
- `01_总纲与双系统改进计划/Windows版专门改进计划文档.md`: Windows technical
  difference reference only, never a second roadmap.
- `基线索引入口.md`: pointer back to this repository index.

The integrated plan and individual round documents may contain planning
language written before Stage 1 was integrated. In case of disagreement, current
repository state is controlled by `AGENTS.md`, the project contract, accepted
ADRs and current release records in this repository.

## Metadata And Archival Rules

Every inventoried Markdown document has a metadata block with:

- Legacy IDs: `HT-DOC-YYYYMMDD-NNN`; these existing identifiers are not renamed.
- New IDs: `HT-YYYY.MM.DD-NNN`, for example `HT-2026.12.13-105`.
- Status: `现行`, `已旧` or `历史归档`
- Update date in ISO `YYYY-MM-DD`
- Replacement/supersession relationship in the index

New documents use a three-line metadata block: identifier, status and update
date. A superseded new document uses `已旧（被 HT-YYYY.MM.DD-NNN 取代）` and
keeps its original identifier. The new numbering rule takes effect from
`HT-2026.12.13-105` in
[DOCUMENT_NUMBERING_POLICY.md](DOCUMENT_NUMBERING_POLICY.md). Earlier documents
retain their legacy identifiers and metadata fields.

The complete inventory table records every document's identifier, status,
update date and replacement relationship. The date portion of a legacy
identifier is only considered a calendar date when all eight digits form a
real date; an invalid `YYYYMMDD` value remains a sanitization finding.

Creating a metadata block is not permission to rewrite historical prose.
Superseded documents retain their original body and receive only the marked
metadata preamble. Current documents must be revised when the code-derived
contract changes.

`docs/DOCUMENT_INVENTORY.md` is the complete audit table. The current document
counts are:

| Status | Count |
| --- | ---: |
| `现行` | 38 |
| `已旧` | 37 |
| `历史归档` | 34 |
| Total | 109 |

## Workflow v2 Migration Record

| Field | Value |
| --- | --- |
| Migration date | 2026-12-13 |
| weed-plan-md source commit | `61ed8c3f37b6375b4e6b0439a8daaadfbf8c3598` |
| License | MIT |
| Installed package | `项目工作流/` |
| Pre-migration snapshot | `../archives/harry-translate-workflow-pre-v2-20261213.tar.gz` relative to the worktree root |
| Snapshot SHA-256 | `ce44c2783692c5727aac62e5bc610816f1809c1830d1d3b1e83ce12635562b87` |
| L1 contract SHA-256 | `8061db5b9e853c02e4c9f84a506dda2d77fffdf5c2adec2aebeec08d1a570ce8` |
| Current migration state | `PASS`; contract, strict baseline, entry and risk-routing gates passed |

| Gate | Result |
| --- | --- |
| `contract_check.sh --require` | `CONTRACT_STATUS=OK`, `STALE_COUNT=0` |
| `capture_baseline.sh --strict` | `BASELINE_QUALITY=TRUSTED`; test/core/smoke/lint/bench status all `0` |
| Full Python regression | `407 passed`, `26 skipped`, `585 subtests passed` |
| Core regression | `120 passed`, `112 subtests passed` |
| Smoke / lint / bench | Mock smoke PASS; lint PASS; benchmark `0.000653` |
| New-session entry simulation | One 0-Hop block in `AGENTS.md`; `项目工作流/核心守则.md` and confirmed contract resolved from a clean environment |
| Risk routing | Declared `R0` correctly escalated to `R2` with exit `110`; declared `R2` returned `0` |

### Rollback

The migration can be reversed without touching user data or historical tags:

1. Do not run a destructive rollback until the user has reviewed
   `项目工作流/scripts/rollback.sh <target> --dry-run`.
2. For Git-only rollback, revert the workflow migration commit and its
   documentation follow-ups in reverse order; keep the earlier documentation
   baseline commits unless the user also requests undoing step 2.
3. If file restoration is required, extract the pre-migration snapshot outside
   the repository first, compare `AGENTS.md`, `.agents/PROJECT_CONTRACT.md` and
   the old workflow directories, then restore only the user-approved paths.
4. Remove `项目工作流/` only as part of an approved full rollback; the local
   `.agents/workflow.config`, `.agents/TASK_CARD.md`, `.agents/baseline/` and
   build environments are ignored process data and can be regenerated.
5. Never delete or rewrite historical tags, Releases, the original
   `ui/light-lime-only` worktree changes, user configuration, logs or exports.

## UI Light-Lime Rerun Record

| Field | Value |
| --- | --- |
| Start branch/commit | `ui/light-lime-only-v2` began from a local unpublished commit (identifier omitted); run record `HT-2026.12.13-107`, 2026-12-13 |
| Public PR #13 merge record | `fd11ef0` (public merge record; not the local branch start) |
| Old worktree | `ui/light-lime-only` remains unchanged with its original uncommitted work |
| Visual system | Only `light + lime`; system dark mode, URL overrides and three legacy localStorage keys are cleared or ignored |
| Interface preferences | Language only, Chinese/English switching verified |
| Backend/Tauri/subtitle/overlay | No implementation files changed |
| Frontend checks | Typecheck PASS, `85/85` Vitest tests PASS, production build PASS |
| Backend regression | Full unified command PASS: `407 passed`, `26 skipped`, `585 subtests passed` |
| Runtime checks | All five settings tabs, monitor page, 900/620px layouts, focus/navigation and computed colors verified |
| PR #11 coordination | `origin/pr-11` is not an ancestor; branch-wide overlap is `docs/README.md`, `messages.ts`, `SettingsView.tsx`; UI-local overlap is the latter two |
| Evidence | Three PNG screenshots; the original patch remains at `docs/ui-light-lime-2026-12-12/final.patch` in PR #13 commit `fd11ef0` history (recover with `git show fd11ef0:docs/ui-light-lime-2026-12-12/final.patch`) |
| Current state | Locally complete, awaiting explicit user confirmation; not pushed or merged |

## Current Governance Boundary

- Step 1 baseline audit is complete.
- Step 2 establishes this index, the code-derived consistency specification and
  document status metadata.
- Step 3 installs the weed-plan-md v2 package, records the L1/L2/L3 contract,
  writes the E3 handoff card and requires both contract and baseline gates.
- Step 3 is complete locally and awaits explicit user confirmation before
  starting the UI rerun.
- Step 4 has been executed locally on `ui/light-lime-only-v2` and awaits
  explicit user confirmation.
- The old branch `ui/light-lime-only` and its uncommitted files remain untouched
  in the original worktree.
- Do not use old W1-W6 material as a roadmap, branch, tag or acceptance source.
