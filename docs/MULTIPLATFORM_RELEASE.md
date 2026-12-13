<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-077`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Multi-Platform Development And Release
<!-- HT-DOC-METADATA END -->

# Multi-Platform Development And Release

This is the active repository's single stage and release guide. The accepted
macOS application remains the behavior and release baseline. Windows is built
from the same source tree and is not considered delivered until its device and
user acceptance evidence is complete.

## Repository And Product State

- `main` is the integration and release branch.
- The accepted macOS baseline is `v2.0-r18.1-ready`, internal version `0.2.1`.
- The only Windows execution plan is R01-R17, grouped into seven stages.
- `windows/stage-*` branches are stage candidates. A candidate upload or CI pass
  is not final integration, user release or physical-device acceptance.
- W1-W6 documents are archived and must not supply current scope, order,
  branches, tags or acceptance.
- Do not move or delete historical tags, overwrite historical Releases, force
  push, or publish per-stage user Releases.

## Stage Flow

1. Start the authorized stage from the latest accepted `main`.
2. Keep changes limited to the stage's R-round scope. Run focused checks and the
   shared regression gates required by the stage plan.
3. Preserve accepted macOS behavior. Record tests and evidence by platform;
   mocks and hosted runners do not prove physical-device behavior.
4. After candidate gates and public-sanitization checks pass, the stage owner
   may publish a candidate branch and draft PR for Windows verification.
5. When a candidate changes, create a new commit and validation generation;
   never force-push or reuse stale reports or hashes.
6. Integrate to `main` only after automatic checks, required Windows device
   evidence, independent review, documentation consistency and explicit user
   acceptance. Then start the next stage from the updated `main`.
7. Keep one writer in a shared worktree at a time. Do not include local archives,
   credentials or unrelated user changes in a candidate.

Consult `docs/releases/README.md` for the stage state present in this branch.
Use the current R01-R17 plan and the stage's supplied verifier record for
acceptance details; those task-specific records are not duplicated here. A
stage report is a factual record, not a replacement roadmap.

## CI Scope

The GitHub workflow is the source of truth for automatic job routing:

- Frontend checks and hygiene run for the configured pull requests and pushes.
- Windows stage checks run for authorized `windows/stage-*` changes and manual
  workflow runs, subject to the current stage's implemented gates.
- macOS Python/Rust checks are manually dispatched because hosted macOS runner
  availability has been unreliable; maintain the required local macOS checks.
- A successful CI job proves only the checks it executed. Windows audio,
  multi-monitor DPI, GUI, installation, uninstall and SmartScreen require a
  Windows 10/11 x64 physical host.

Keep PR templates synchronized with workflow triggers and actual job content.
Do not claim a check runs automatically unless the workflow condition proves it.

## Final Dual-Platform Release

The only user Release is the final dual-platform release after stages 1-7 and
explicit acceptance. Its configured tag name is `v2.0-dual-platform-ready`; do
not create that tag until the release gates and user acceptance are complete.

Required assets and evidence:

- Accepted Apple Silicon macOS DMG and its SHA-256 sidecar.
- Windows x64 NSIS installer and portable ZIP, each with SHA-256 evidence.
- Combined checksum manifest plus separate macOS and Windows build metadata
  describing source commit, signing state and the exact verification boundary.
- Release notes based on accepted reports, including known limits and deferred
  capabilities. Do not claim Windows support from a CI-only result.

The release workflow must accept only the final release tag, create a new
GitHub Release and fail if that Release already exists. It must never edit an
existing Release or overwrite assets. Candidate builds use CI artifacts or
draft PR evidence and must not receive user-facing release tags.

## Security And Rollback

- Never commit `.env`, credentials, user settings, logs, exports, local test
  artifacts, private workspace names or personal absolute paths.
- Keep API keys operator-supplied and optional for Mock/local engineering tests.
- Preserve historical Mac assets and tags. If a new release fails, publish a
  new accepted version after repair; do not rewrite prior release records.
- See `SECURITY.md` and `CONTRIBUTING.md` for reporting and review requirements.
