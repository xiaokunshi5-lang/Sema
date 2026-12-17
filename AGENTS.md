# Project Entry

## 前端基线与工作树警示（所有本项目 agent 先读）

- 新版软件前端基线以最新 `origin/main`（或明确包含 `origin/main` 最新提交的任务分支）为准：青柠浅色主题、`frontend/src/i18n/`、`WorkspacePreferences`（“偏好设置”），主导航依次为「模型与服务 / 声音与语言 / 字幕与外观 / 热词与总结 / 通用与诊断」。
- 修改前先核对当前目录、分支、`git status --short --branch` 和 `git merge-base --is-ancestor origin/main HEAD`。若当前工作树没有 `frontend/src/i18n/`，或设置页仍是「保存与导出 / 字幕与外观为首项」的六栏旧 UI，立即停止，不要在旧底子上改 Logo、品牌、设置页、软件壳或打包配置。
- 旧分支 `Closure/experimental-bidirectional-translation` 及其旧 worktree 只用于历史核查，不作为 UI、品牌、桌面壳和发布配置的修改基线。不要跨 worktree 猜测“哪个更新”；以本提示所在工作树和最新 `origin/main` 为准。
- 网页与 Tauri 软件共用 `frontend/` 源码，但桌面软件交付必须同时验证 `frontend/dist`、`src-tauri` 原生窗口/托盘/安装包元数据和实际 Tauri 构建；只改网页或只跑前端构建不算完成。

## Current State

- The accepted macOS release is `v2.0-r18.1-ready` (application version
  `0.2.1`). Preserve its behavior, release evidence, installed-user data
  expectations and historical tags.
- Windows work starts from the same source tree and follows R01-R17 in seven
  stages. Do not use archived W1-W6 plans as a roadmap.
- Stage 1 candidate code is integrated on `main` by PR #10 (2026-12-12), but
  physical Windows 10/11 verification and explicit user acceptance remain
  pending. A Windows candidate, mock, CI run or build is not physical Windows
  acceptance. Do not describe Windows as released until the required evidence
  and user acceptance are recorded.
- `main` is the integration/release branch. Stage candidates use
  `windows/stage-*`; integrate only after the current stage's evidence and
  acceptance gates.

## How To Work

- Follow the latest explicit user request. Use this file and
  `.agents/PROJECT_CONTRACT.md` for current invariants; read only the relevant
  ADRs and current stage documents for the change at hand.
- Prefer the smallest change that solves the requested problem. Do not run a
  project workflow, full regression, benchmark or release process unless the
  change risk or user request calls for it.
- Preserve unrelated local changes. Do not reset, clean, force-push, move tags,
  rewrite Releases or include unrelated work in a commit.
- Keep documentation factual: distinguish implemented, automated, platform
  device-verified, user-accepted, deferred and unverified states.
- Do not read, print, copy or commit `.env` contents or workspace secrets.
  Never add credentials, user settings, logs, exports, local QA artifacts,
  private workspace names or personal absolute paths to tracked files.
- Use public, locally deployable and license-compatible dependencies. Update
  `THIRD_PARTY_NOTICES.md` when adding or adapting a dependency.

## Protected Product Behavior

- Keep one overlay window, one main session and one active translation
  WebSocket. Native fullscreen projection is accepted as a user-controlled
  presentation mode of that same overlay/session/WebSocket (including Esc exit);
  it must not create a second overlay, session or upstream connection. Any
  independent second window or parallel session still requires a new explicit
  decision and contract update.
- Keep the 50 ms audio frame and bounded-queue behavior.
- Do not add Token, `usage`, billing or cost fields to product data/events.
- Do not add automatic subtitle red-highlighting, exception badges or UI sound.
- Do not restore `useSubtitleTail` or send top-level `turn_detection` for
  `qwen3.8*`.
- User-facing MD/SRT/JSON export is not delivered; keep it described as deferred.
- Preserve the accepted macOS window lifecycle and known platform limitations.
- Product branding on the unified mainline is Sema; preserve legacy
  `com.harry.translate.*` identifiers and upgrade-compatible aliases/data
  migration without presenting the old HARRY name as the active product.

## Entry Points

- Documentation baseline: `docs/BASELINE_INDEX.md` is the first-read document
  index and current-status entry; read only active documents for normal work.
- Product and release status: `README.md`, `docs/releases/README.md`.
- Development and PR checks: `CONTRIBUTING.md`.
- Documentation map: `docs/README.md`.
- Multi-platform stage/release policy: `docs/MULTIPLATFORM_RELEASE.md`.
- Project invariants and accepted decisions: `.agents/PROJECT_CONTRACT.md` and
  relevant files in `.agents/decisions/`.

The active documents above take precedence over files under `docs/releases/archive/`.


<!-- BEGIN CODEX PROJECT WORKFLOW -->
## 本项目工作流

接到或继续本项目任务时，先实际打开项目根目录下的 `项目工作流/核心守则.md`，按它的风险×工作量分级与 1-Hop 路由选择手册、机械门禁与任务交接。以当前项目的真实代码与 L1 契约为准。
<!-- END CODEX PROJECT WORKFLOW -->
