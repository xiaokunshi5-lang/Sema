# HARRY Translate V2

HARRY Translate 是一个本地桌面 AI 实时双语字幕与翻译工具，面向会议、
演讲和视频场景。它将音频实时转成原文和译文，并提供精选热词、静默纠错、
可选的隐藏式总结和单窗口大字幕体验。

仓库最终目标是使用同一源码树交付 Apple Silicon macOS 和 Windows 10/11
x64 客户端。当前可以下载和验收的是 macOS 正式版；Windows 仍按 R01-R17
从零建设，尚未提供可交付的安装包。

| 平台 | 当前状态 | 交付入口 |
| :--- | :--- | :--- |
| Apple Silicon macOS 13+ | 已验收、已发布 | `v2.0-r18.1-ready` |
| Windows 10/11 x64 | R01-R17 建设期；Stage 1 自动门禁通过，真机与阶段验收待完成 | 暂无 Windows 安装包 |

macOS 当前正式版为 **v2.0-r18.1-ready**，应用内部版本为 **0.2.1**。
R18.1 于 2026-12-01 修复原生悬浮窗在历史 `collapsed` 配置下无法调整大小
的问题，并同步更新了实际安装包。启动时不会自动采音或推流，实时翻译开关
显示后端真实状态，设置窗口可以随时唤回，退出应用会一并停止后台服务。
打包脚本支持 Developer ID 签名和公证流程，但本次发布的 DMG 仍是 ad-hoc
包，没有经过 Apple 公证。

## 下载 macOS 正式版

- [GitHub Release](https://github.com/xiaokunshi5-lang/harry-translate-v2/releases/tag/v2.0-r18.1-ready)
- [arm64 DMG 直接下载](https://github.com/xiaokunshi5-lang/harry-translate-v2/releases/download/v2.0-r18.1-ready/HARRY.Translate_0.2.1_aarch64.dmg)
- 文件大小：`22,221,655` 字节
- SHA-256：
  `d63fa4db8e43ab65780f92262c1a54732d3837ba9ddea6871a0febea4fe4000a`

双击 DMG，将 `HARRY Translate.app` 拖入「应用程序」，再从「应用程序」
启动。日常操作见 [USER_GUIDE.md](./USER_GUIDE.md)，完整安装和校验步骤见
[INSTALL.md](./INSTALL.md)。

下载后可在终端校验：

```bash
shasum -a 256 \
  "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
```

并可用 macOS 原生工具检查磁盘映像结构：

```bash
hdiutil verify \
  "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
```

### 为什么可能提示“已损坏”

当前公开发布包尚未使用付费 Apple Developer ID 证书签名，也未经过 Apple
公证。浏览器下载会给 DMG 加上 `com.apple.quarantine`，拖入 Applications
后该属性会继续传递给应用。Apple Silicon 上的 Gatekeeper 对“带隔离属性、
但仅 ad-hoc 签名且没有公证票据”的包，可能显示“已损坏，无法打开”。这不
等于文件真的损坏。

先确认上面两条校验命令均通过，然后把 `HARRY Translate.app` 拖入
「应用程序」，只对这一个应用执行：

```bash
xattr -dr com.apple.quarantine "/Applications/HARRY Translate.app"
```

之后可从 Applications 正常启动。也可以先尝试在 Finder 中按住 Control
点击应用并选择“打开”，或进入“系统设置 > 隐私与安全性”选择“仍要打开”。
如果两条哈希/结构校验失败，不要放行，重新下载。

**禁止关闭系统全局 Gatekeeper。** 上述命令只移除单个 HARRY 应用的隔离
属性，不修改系统安全开关。

该构建是 ad-hoc 签名，未经过 Apple notarization，因此必须保留上述
quarantine 说明，不得把它描述成已完成 Developer ID 公证的版本。

## 当前状态

- 源码、锁文件、构建脚本、测试和本地部署文档均已纳入仓库。
- macOS 正式版标签为 `v2.0-r18.1-ready`，GitHub Release 提供 arm64 `.dmg`。
- Windows 仍处于 R01-R17 建设期，当前没有可下载的 Windows 安装器、便携包
  或已验收客户端。
- Windows Stage 1（R01-R02）候选只包含跨平台防灾回滚、契约、卫生检查和
  Python 看门狗基线；它不会被描述为已交付 Windows 客户端。
- Stage 1 候选的固定提交、验证包哈希、CASE 和 Windows 真机边界见
  [阶段一报告](./docs/releases/windows/STAGE-1-R01-R02.md)。
- 当前 Windows 验证候选为 generation 5；旧 generation 报告不可复用。
- Windows 只有通过自动化门禁、Windows 10/11 物理机验证、独立验收、文档
  一致和用户接受后，才会进入 `main`；候选上传不等于阶段通过或正式发布。
- R18.1 修复历史 collapsed 配置导致浮窗无法调整大小的问题；安装后显示
  `0.2.1`，旧 `0.2.0` 安装包不能用于判断本修复是否存在。
- R18-01 至 R18-04 已于 2026-11-24 完成用户人工验收。
- 桌面入口使用可关闭、可最小化并可再次唤回的原生设置窗口；冷启动不再
  自动打开系统浏览器。
- 字幕浮窗可在 QuickTime、Safari 视频、Keynote、PowerPoint 等 macOS
  原生全屏 Space 上显示。
- 总结功能默认关闭；总结窗口是可关闭的普通 Tauri 窗口，不承诺显示在
  其他应用的全屏 Space 上。
- MD/SRT/JSON 的后台记录器、原子保存和格式化基础已保留，但**用户侧
  下载/打开仍未开放**，不计入当前已交付功能。
- 公开发布 `.dmg` 使用 ad-hoc 构建，尚未完成 Apple Developer 签名和
  notarization。

## 功能范围

以下运行能力描述的是已交付的 macOS 客户端。Windows 对等能力按 R01-R17
分阶段实现，未完成的平台能力不会因共享代码存在而视为 Windows 已交付。

### macOS 实时同传主链

- 16 kHz、800 样本、1600 字节、50 ms 音频切片。
- 有界发送队列，队列满时丢弃最旧帧，不阻塞麦克风采集。
- 单主字幕窗口和单一活跃上游 Qwen WebSocket。
- Qwen 3.8 安全握手、PING/PONG 健康检查、断线退避和 250 ms 收尾。
- 快速切语时发送 `session.finish`、发布 `session_reset` 并过滤旧语种残句。
- 物理麦克风使用温和 AGC；系统回环音频直通，不重复增益。

### macOS 字幕与原生窗口

- 原文、译文和双语三种显示模式，原/译字号与主次视觉可独立配置。
- 唯一原生字幕浮窗内部零按钮、零链接，保持纯黑背景和可拖动缩放。
- 全屏字幕浮窗使用真实非激活 `NSPanel`，不抢键盘焦点。
- 原生设置窗口是普通可聚焦 `NSWindow`，关闭后隐藏；Dock、Finder、托盘
  和 `Command + ,` 可重新唤回。
- 沉浸或锁定穿透后，通过 `harry-tray` 菜单栏或原生设置窗口恢复。
- 动态分区滚动、换行高度补偿和 1000 张历史卡片硬上限。

### 词库、纠错与总结

- 250 条精选词，默认 4096 B、硬上限 6144 B 的 UTF-8 热词预算。
- `asr_fixes`、`terms_trans`、`target_fixes` 三表隔离和区间锁 AC。
- `QuickTermBar` 支持会话临时词注入和单条原子升格。
- 静默纠错默认策略受控，使用 `source_hash` 乐观锁，不阻塞字幕主链。
- 隐藏式重点总结默认关闭，使用有界异步队列和纯规则降级。
- 全程零 Token、零 `usage`、零费用统计、零字幕标红和零 UI 音效。

## 架构

```mermaid
flowchart LR
    Launcher["macOS 启动入口<br/>当前已交付"] --> Bootstrap["bootstrap_macos.sh"]
    Bootstrap --> Sidecar["Python FastAPI Sidecar"]
    Sidecar --> Audio["音频采集与 50 ms 切片"]
    Sidecar --> Qwen["单一 Qwen WebSocket"]
    Sidecar --> Config["配置、热词与旁路 worker"]
    Sidecar --> Host["单一 Tauri v2 宿主"]
    Host --> Settings["原生设置窗口<br/>常规 NSWindow"]
    Host --> Overlay["HarrySubtitlePanel<br/>唯一字幕浮窗"]
    Host --> Summary["可选总结窗口"]
    Web["React 配置中心 / Web 控台"] --> Sidecar
    Windows["Windows Win32 / WASAPI / 安装器<br/>R01-R17 目标，尚未交付"] -. 后续阶段 .-> Sidecar
```

关键设计边界：

- `MAX_OVERLAY_WINDOWS=1`。
- 单一主会话、单一活跃上游 Qwen WebSocket。
- `qwen3.8*` 不发送顶层 `turn_detection`。
- 禁止 `useSubtitleTail` 的人为憋字路径。
- 无客户端时不推流，不产生空转云端请求。

更完整说明见 [TECHNICAL_ARCHITECTURE.md](./TECHNICAL_ARCHITECTURE.md)。

## macOS 部署前置条件

| 项目 | 要求 |
| :--- | :--- |
| 硬件 | Apple Silicon Mac |
| 系统 | macOS 13 或更高 |
| Python | 3.12.x，推荐使用 `uv` |
| Node.js | 24.x，npm 11.x；或满足 `frontend/package.json` 的 engines 范围 |
| Rust | 由 `rust-toolchain.toml` 固定的工具链 |
| 原生构建 | Xcode Command Line Tools 与 macOS SDK |
| 音频 | 麦克风；系统声音模式另需 BlackHole 2ch 等回环输入设备和多输出设备 |
| 云端翻译 | 可选，需要使用者自行准备 DashScope/Qwen API Key |

检查环境：

```bash
uname -m
sw_vers -productVersion
uv --version
node --version
npm --version
rustc --version
```

`uname -m` 应为 `arm64`，Python 应为 3.12.x。

Windows 当前只能按 R01-R17 参与开发和阶段验证，不能按本节安装成正式
客户端。Windows 验证必须使用 Windows 10/11 x64 物理机；GitHub Runner
只能证明自动构建与测试，不能替代真实 GUI、音频和安装卸载验收。

## 基础配置

仓库只提供安全的 `.env.example`，真实 `.env` 必须由使用者在本地创建，
且不得提交到 Git。

```bash
cp .env.example .env
chmod 600 .env
```

基础配置项：

| 变量 | 必填 | 用途 |
| :--- | :--- | :--- |
| `DASHSCOPE_API_KEY` | 真实云端连接时必填 | 阿里云百炼 API Key；示例文件只含占位值 |
| `QWEN_REALTIME_WS_URL` | 否 | 留空时使用公开 DashScope 默认端点 |
| `WORKSPACE_ID` | 私有 MaaS 时按需 | 由使用者在本机填写，不得提交实例专用主机名 |
| `SAMPLE_RATE` | 否 | V2 默认 `16000` |
| `CHUNK_SIZE` | 否 | V2 默认 `800` 样本，即 50 ms |

业务配置：

- `config/user_settings.json` 是本地用户配置，已被 Git 忽略。
- `config/glossary.json` 保存用户自定义词。
- `config/provider_catalog.json` 保存可公开的 provider 能力目录。
- `glossary_bank/00_base_emergency.json` 与
  `glossary_bank/01_curated_everyday.json` 是随仓库分发的 250 条精选词库。

没有 API Key 时，前端、Mock smoke、Rust 构建、原生窗口生命周期和本地
HTTP/WS 仍可验证；真实云端翻译结论必须由使用者用自己的 Key 单独完成。

## 需从仓库获取的文件

| 文件或目录 | 用途 |
| :--- | :--- |
| `启动同传系统.command` | Web 控台和浏览器浮窗入口 |
| `启动桌面悬浮窗.command` | Tauri 原生字幕浮窗入口 |
| `切换API_Key.command` | 本地密钥更新入口 |
| `.env.example` | 安全配置模板；不包含真实密钥 |
| `pyproject.toml`、`uv.lock`、`requirements.lock` | Python 3.12 依赖与可复现锁定 |
| `frontend/package.json`、`frontend/package-lock.json`、`frontend/.nvmrc` | 前端依赖和 Node 版本 |
| `rust-toolchain.toml`、`src-tauri/Cargo.toml`、`src-tauri/Cargo.lock` | Rust 工具链与 Tauri 依赖 |
| `config/provider_catalog.json` | Qwen 模型、语言和路由能力目录 |
| `config/glossary.json` | 可迁移的用户自定义词初始文件 |
| `glossary_bank/` | 运行时精选词库 |
| `src-tauri/icons/`、`src-tauri/Info.plist`、`src-tauri/Entitlements.plist` | macOS 应用元数据与权限边界 |
| `src-tauri/icons/icon.ico`、`src-tauri/icons/appearance/` | Windows 应用图标与运行时品牌资源 |
| `src-tauri/capabilities/` | Tauri 最小权限配置 |
| `scripts/` | 自举、构建、打包、回滚、压测、看门狗和 Windows 阶段验证脚本 |
| `scripts/rollback.ps1`、`scripts/rollback.bat` | Windows 可恢复回滚入口 |
| `scripts/windows/stage-validation/` | Windows 阶段验证包入口和 CASE 清单 |
| `tests/` | Python、前端原生集成、Mock 和 smoke 测试 |
| `legacy/v1/` | 显式应急回退；不是 V2 自动验收主链 |

`frontend/dist/`、`frontend/node_modules/`、`.venv-v2/`、`src-tauri/target/`
和 `src-tauri/gen/` 是可重建的本地构建产物，不需要从仓库获取。

## 快速开始

只准备环境、不启动服务：

```bash
HARRY_BOOTSTRAP_PREPARE_ONLY=1 ./启动同传系统.command
```

启动原生桌面浮窗：

```bash
./启动桌面悬浮窗.command
```

默认会显示原生设置窗口。如不希望自动显示：

```bash
./启动桌面悬浮窗.command --no-open-settings
```

设置页中的“浏览器大屏（辅助）”会通过系统默认浏览器打开辅助页面，不会
让原生设置窗口跳离 `/settings`。

仅启动 Web 控台与浏览器模式：

```bash
./启动同传系统.command
```

实际端口会写入 `.agents/runtime_port`，也可查看终端输出。

```bash
PORT_VALUE="$(cat .agents/runtime_port)"
open "http://127.0.0.1:${PORT_VALUE}/settings"
```

常用页面：

| 页面 | 用途 |
| :--- | :--- |
| `/` | Web 单窗同传工作台 |
| `/en`、`/zh` | 单路兼容大屏 |
| `/split` | 单窗双语监看 |
| `/settings` | 五栏配置中心 |
| `/hud?fallback=browser` | 浏览器浮窗预览和兜底 |

完整安装与构建步骤见 [INSTALL.md](./INSTALL.md)，人工复验见
[TUTORIAL.md](./TUTORIAL.md)，日常操作见 [USER_GUIDE.md](./USER_GUIDE.md)。

## 构建与验证

Python 环境：

```bash
UV_PROJECT_ENVIRONMENT=.venv-v2 uv sync --frozen --python 3.12
```

前端：

```bash
cd frontend
npm ci
npm run typecheck
npm test
npm run build
cd ..
```

Rust：

```bash
cargo test --offline --manifest-path src-tauri/Cargo.toml
cargo build --offline --features custom-protocol --manifest-path src-tauri/Cargo.toml
```

Python 与 Mock：

```bash
.venv-v2/bin/python -m pytest -q tests/
.venv-v2/bin/python -m pytest -q tests/core_regression/
.venv-v2/bin/python scripts/smoke_e2e.py --mock
.venv-v2/bin/python -m pytest -q -s tests/bench/test_soak_benchmark.py
```

静态检查：

```bash
.venv-v2/bin/python -m ruff check app scripts tests switch_key.py
.venv-v2/bin/python -m compileall -q app server.py switch_key.py scripts tests
./tests/check_markdown_links.sh
```

原生生命周期连续验证：

```bash
.venv-v2/bin/python -m pytest -q tests/unit/test_repro_r155s_native_lifecycle.py
for i in 1 2 3 4 5; do
  .venv-v2/bin/python tests/smoke/native_overlay_lifecycle.py
done
```

Windows Stage 1 验证包：

```bash
.venv-v2/bin/python scripts/release/build_windows_stage_validation.py \
  --stage 1 \
  --source-commit <commit-sha> \
  --output release/windows-stage-1-r01-r02-validation-<generation>.zip
```

验证包必须绑定新的源码提交和新的 SHA-256，由 Windows 物理机验证器回传
报告后再进入独立验收。不要复用旧 generation 的包或报告。

构建 arm64 `.dmg`：

```bash
./scripts/package-app.sh
```

默认输出：

```text
src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/HARRY Translate_0.2.1_aarch64.dmg
```

当前已验证产物 SHA-256：

```text
d63fa4db8e43ab65780f92262c1a54732d3837ba9ddea6871a0febea4fe4000a
```

构建产物不入 Git；重新构建后应重新记录哈希。

## 安全与隐私

- `.env`、`.envrc`、密钥、证书、私钥、令牌、用户配置、日志和导出文件
  均由 `.gitignore` 排除。
- 仓库只保留 `.env.example` 占位值，不包含真实 API Key。
- 不从终端、截图、Issue 或提交中公开 API Key、Workspace 实例主机名、
  本机绝对路径和运行 token。
- 前端只显示掩码；`user_settings.json` 拒绝敏感字段。
- API 与业务事件不包含 Token、`usage`、费用或账单字段。
- 提交前应执行 `gitleaks git --redact --no-banner --log-opts=--all .`
  以及 Git 跟踪文件检查。

漏洞报告和敏感信息处理方式见 [SECURITY.md](./SECURITY.md)。

## 仓库关系

- 当前唯一活动开发和发布仓：
  [xiaokunshi5-lang/harry-translate-v2](https://github.com/xiaokunshi5-lang/harry-translate-v2)。
- 该仓库承载 macOS 已验收源码、Windows R01-R17 阶段分支和最终单仓双平台
  发布入口。
- [xiaokunshi5-lang/harry-translate-v2-mac](https://github.com/xiaokunshi5-lang/harry-translate-v2-mac)
  是历史 Mac 发布镜像；不再作为双平台开发主线，也不接收本地过程材料。
- 过程日志、阶段 handoff、原始验收报告、构建产物和用户运行态不进入活动
  仓库。

## 文档索引

- [.agents/PROJECT_CONTRACT.md](./.agents/PROJECT_CONTRACT.md)：项目第一要义、
  双平台边界、核心不变量和当前稳定基线。
- [docs/README.md](./docs/README.md)：正式文档与发布记录总索引。
- [INSTALL.md](./INSTALL.md)：环境准备、从零安装、构建和自动验证。
- [TUTORIAL.md](./TUTORIAL.md)：按功能逐项人工验收。
- [USER_GUIDE.md](./USER_GUIDE.md)：日常启动、配置、浮窗和退出。
- [TECHNICAL_ARCHITECTURE.md](./TECHNICAL_ARCHITECTURE.md)：组件边界、
  生命周期、数据位置和开源依赖。
- [TROUBLESHOOTING.md](./TROUBLESHOOTING.md)：全屏、音频、端口、进程和
  已知限制排查。
- [docs/RELEASE_REPORT_v2.0.md](./docs/RELEASE_REPORT_v2.0.md)：R17 发布证据、
  AC 追溯和历史边界。
- [docs/RELEASE_REPORT_R18.md](./docs/RELEASE_REPORT_R18.md)：R18 人工验收和
  自动门禁记录。
- [docs/RELEASE_REPORT_R18.1.md](./docs/RELEASE_REPORT_R18.1.md)：当前 Mac
  正式版的浮窗缩放修复、安装同步和发布资产。
- [docs/MULTIPLATFORM_RELEASE.md](./docs/MULTIPLATFORM_RELEASE.md)：R01-R17
  七阶段、分支、真机验证和最终单仓多平台发布流程。
- [docs/releases/windows/STAGE-1-R01-R02.md](./docs/releases/windows/STAGE-1-R01-R02.md)：
  Windows Stage 1 候选状态、generation 5 和尚未完成的真机边界。
- [docs/workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md](./docs/workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md)：
  Windows 阶段验证包的生成、真机执行、CASE 和证据回传。
- [docs/MAC_EXECUTION_PLAN.md](./docs/MAC_EXECUTION_PLAN.md)：Mac-only
  历史实施边界和轮次总览。
- [docs/workflows/README.md](./docs/workflows/README.md)：开发与修复工作流。
- [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)：第三方来源与许可。
- [CONTRIBUTING.md](./CONTRIBUTING.md)：本地开发、测试和提交要求。

## 已知限制

- Windows 客户端、WASAPI 系统回环、原生单窗/托盘、NSIS 安装器、便携包、
  升级卸载和 Windows 真机体感仍未交付；Stage 1 候选不能作为 Windows Beta。
- MD/SRT/JSON 用户侧下载/打开尚未开放。
- R18 的原生窗口恢复、实时翻译滑钮与可控退出已在目标 Mac 人工验收，
  后续改动仍必须回归这些路径。
- 真实 DashScope 长时断连和真实模型纠错/总结质量需要本机联网复验。
- 真实物理麦克风 AGC 听感、BlackHole 和双音源环境需要本机复验。
- Mission Control、登录界面、屏保和独占游戏不在字幕浮窗全屏承诺内。
- 总结窗口不承诺加入其他应用的全屏 Space。
- 当前 `.dmg` 仍是 ad-hoc 签名，尚未使用 Apple Developer ID 证书和
  notarization；干净 Mac 双击零提示启动仍待证书环境验证。

## 许可证

项目自有代码采用 [MIT License](./LICENSE)。第三方组件和复用源码保留各自
许可，详见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
