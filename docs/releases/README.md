<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-087`
> - 状态：`现行`
> - 修改日期：`2026-12-17`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Release Records
<!-- HT-DOC-METADATA END -->

# Release Records

## Current State

The [v2.1.4 conference build](https://github.com/xiaokunshi5-lang/Sema/releases/tag/v2.1.4-conference-20261217)
includes macOS and Windows artifacts. Windows device verification and user acceptance
remain pending. The sidecar startup and Aidge TLS fixes in this branch are source
changes only. The original conference assets remain unchanged.

- Accepted macOS release: `v2.0-r18.1-ready`, application version `0.2.1`.
- Windows: implementation and acceptance are governed only by R01-R17 in seven
  stages. No Windows release is declared by this repository index.
- Final dual-platform release: not created; it is gated on all seven stages,
  Windows 10/11 x64 device verification and explicit user acceptance.

## Stage Reports

| Stage | Rounds | Report | State |
| --- | --- | --- | --- |
| 1 | R01-R02 | [Stage 1 record](windows/STAGE-1-R01-R02.md) | Candidate code merged by PR #10 on 2026-12-12; physical Windows verification and user acceptance pending |
| 2 | R03-R05 | Created at stage closeout | Not started |
| 3 | R06-R07 | Created at stage closeout | Not started |
| 4 | R08-R09 | Created at stage closeout | Not started |
| 5 | R10-R12 | Created at stage closeout | Not started |
| 6 | R13-R15 | Created at stage closeout | Not started |
| 7 | R16-R17 | Created at stage closeout | Not started |

Stage 1 implementation is present on `main` through [PR #10](https://github.com/xiaokunshi5-lang/Sema/pull/10), merged on 2026-12-12. The recorded Frontend, Hygiene, macOS Python/Rust, Windows stage-contract and Windows package checks passed; the merge did not record physical Windows verification or user acceptance. The stage remains open until those acceptance records are added.

Stage reports must distinguish implemented, automatically verified,
physical-device verified, user accepted and deferred states. A candidate branch,
CI result or validation package is not a release or acceptance.

## Historical Archive

`archive/windows-w1-w6/` contains retired W1-W6 planning drafts and an old
dual-platform release template. They are retained for provenance only. Do not
use their scope, order, branch names, tags or validation claims as current
instructions. The final release notes must be authored from current evidence
after stage 7; the archived template is not a source.
