<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-095`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Windows Stage 1 record (R01-R02)
<!-- HT-DOC-METADATA END -->

# Windows Stage 1 record (R01-R02)

> **Current status (2026-12-13):** Stage 1 candidate code was integrated into
> `main` by [PR #10](https://github.com/xiaokunshi5-lang/harry-translate-v2/pull/10)
> on 2026-12-12 (`b3ec37011af83c22bb741b8cb0f153346418c12`). Recorded hosted
> checks passed. Physical Windows 10/11 verification and explicit user
> acceptance remain pending, so Stage 1 is not closed and Windows is not
> released. The details below describe the integrated candidate and its
> automated evidence; they do not substitute for the pending physical report.

R01 adds an explicit-target PowerShell and CMD rollback, protected-file
recovery and rescue branches. R02 adds the Python watchdog and reproducible
Stage 1 verification package. The candidate also covers Windows Sidecar
process ownership, file locking and shared Sidecar lifecycle tests.

This candidate integrates the stage changes with the current repository
layout. Its package records the source commit in `BUILD-METADATA.json`.
The builder requires `--source-commit` to resolve to the checked-out `HEAD`
so a package cannot record the SHA of a different checkout.
The builder reads payload files from the resolved Git commit and normalizes
Windows script line endings for the verifier.
The Stage 1 PR and candidate record bind the candidate source and automated
evidence. Physical-host evidence must identify the tested artifact and its
hash; earlier evidence applies only to its original source commit. The Stage 1
physical report and explicit user acceptance are still pending.

The scope of this stage is rollback, repository and watchdog gates, and
Sidecar regressions. Native Windows desktop, WASAPI hardware, application ACLs
and installation are scheduled in the later R01-R17 stages.

The shared soak again showed a false failure from the Windows CPU timer's
15.625 ms steps. The Windows test records five independent sessions with a
high-resolution elapsed clock and checks the median of the five tail/head
ratios against 1.2. Each session still covers 2,000 sentences and checks
card history and retained memory. macOS uses the same repeated sessions with
CPU time and the same performance threshold.

The Windows gate tests watchdog output on non-UTF-8 parent locales. It
checks that both launch paths preserve the child exit code, Unicode failure
signatures and invalid output bytes.
 On a clean Windows checkout of the accepted
baseline commit, run `python scripts/capture_baseline.py <stable-ref>` with
that checkout's configured workflow commands. Then run the watchdog against
its candidate with the captured local evidence. The Windows watchdog rejects
baselines captured on another platform. The evidence stays in the checkout's
ignored `.agents/baseline` directory.

On Windows, pytest reports six native macOS bootstrap fixtures as
deselected. They exercise POSIX file modes, Bash runtime and the macOS venv
layout. The macOS run keeps all six fixtures, and shared bootstrap tests
run on both platforms. The watchdog diff scan still checks all added test
lines.

Windows stage pull requests and manual CI runs execute the macOS regression
on a macOS 15 ARM64 runner and check its architecture before testing.
Enable `windows_package` on the manual entry when running
the separate NSIS and portable package checks scheduled in later stages.

See the [staged verification workflow](../../workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md)
and [backend audit](../../WINDOWS_BACKEND_AUDIT.md).
