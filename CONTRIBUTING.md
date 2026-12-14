# Contributing

This is the single source repository for HARRY Translate V2. The accepted
macOS release is `v2.0-r18.1-ready` (application version `0.2.1`). Windows work
starts from that source tree and follows the supplied R01-R17 plan in seven
stages. Windows is not a released product until the physical-device and user
acceptance gates are complete.

## Start Here

1. Read `AGENTS.md` for current project state and safety boundaries.
2. Read `.agents/PROJECT_CONTRACT.md` and only the ADRs relevant to your change.
3. Use `docs/README.md` as the documentation index and
   `docs/MULTIPLATFORM_RELEASE.md` for stage/release boundaries.
4. Do not use archived W1-W6 material as a plan or acceptance source.
5. See `docs/REPOSITORY_GOVERNANCE.md` for the repository map and deferred
   structural cleanup; it does not require drive-by refactors.

Do not read or commit `.env`, credentials, user settings, logs, exports,
machine-local artifacts or personal paths. Keep the accepted Mac behavior and
historical release tags unchanged unless a separately accepted change says
otherwise.

## Local Checks

Use the focused tests for the changed area. The common checks are:

```powershell
uv sync --frozen --python 3.12
npm ci --prefix frontend
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
.venv-v2\Scripts\python.exe -m ruff check app scripts tests switch_key.py
.venv-v2\Scripts\python.exe -m pytest -q tests/
.venv-v2\Scripts\python.exe scripts/smoke_e2e.py --mock
cargo test --manifest-path src-tauri/Cargo.toml
git diff --check
```

On macOS, use `.venv-v2/bin/python` for Python commands. Run platform-specific
checks on that operating system; CI or mocks do not prove physical-device
behavior. Never remove or weaken an assertion just to obtain a passing run.

### Public documentation before commit

- [ ] Classify commit-like values and hash-shaped text by context using the
  [Document Numbering Policy](docs/DOCUMENT_NUMBERING_POLICY.md). Cite this
  repository's commits as durable evidence only when reachable from
  `origin/main` or a public official release tag. Treat remote topic branches
  as non-stable evidence anchors.
- [ ] For local-only starting points, use a registered `HT-YYYY.MM.DD-NNN`
  identifier with its real date or state that the local identifier is omitted.
  Do not label a later merge commit as the start. Identify upstream repositories
  for external source pins, and preserve historical patches or clearly label
  normalized derivatives with their changed scope and public-record anchor.
- [ ] Run the public sanitization check over the full branch range:

  ```bash
  python scripts/release/check_public_sanitization.py --range origin/main..HEAD
  ```

  The Hygiene CI job also scans the full pull request diff from its base commit
  through GitHub's pull request merge commit, so a clean final commit cannot
  hide an earlier added reference in the same pull request.

## Branches, Pull Requests, And Releases

- `main` is the integration and release branch.
- Windows work uses the current `windows/stage-*` candidate branch for its
  authorized stage. Do not revive `windows/wN`, `win-wN-ok`, or a parallel
  Windows roadmap.
- PRs must state the problem, change, exact checks and results, platform
  coverage, remaining risks, and data/security impact.
- A stage candidate or successful Runner is not Windows physical acceptance.
  Final integration requires the evidence and explicit acceptance recorded in
  the current stage process.
- Only the final dual-platform tag may publish a user Release. Historical tags
  and Releases are immutable. Never force-push, move tags, overwrite a Release,
  or use `--clobber` for release assets.
- Do not push directly to `main`. Publish work on its named branch and use a PR.

## Licensing

Use publicly available, locally deployable and license-compatible dependencies.
Update `THIRD_PARTY_NOTICES.md` when adding a dependency or adapted source.
