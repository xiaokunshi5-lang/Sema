<p align="center">
  <img src="./frontend/public/brand/sema-lockup.svg" alt="Sema" width="320">
</p>

<p align="center">
  <strong>实时语音同传，安静地留在屏幕之上。</strong><br>
  Sema 把会议与视频里的声音，变成清晰、可读、可跟随的双语字幕。
</p>

<p align="center">
  <a href="https://github.com/xiaokunshi5-lang/Sema/releases"><img alt="macOS Release" src="https://img.shields.io/github/v/release/xiaokunshi5-lang/Sema?label=macOS"></a>
  <a href="./LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <a href="./docs/MULTIPLATFORM_RELEASE.md"><img alt="Platforms" src="https://img.shields.io/badge/platform-macOS%20arm64%20%7C%20Windows%20in%20development-lightgrey"></a>
</p>

## 认识 Sema

Sema 是一个面向会议、访谈和视频播放的实时同声传译桌面应用。它从麦克风或系统声音采集音频，每 50 ms 送入实时翻译链路，再把原文与译文放进屏幕上唯一的原生悬浮窗。

产品由共享的 Python 后端、React 前端和 Tauri 宿主组成。macOS 与 Windows 共用同一套业务源码，平台差异集中在原生窗口、托盘、权限与音频采集层。

## 当前状态

| 平台 | 状态 | 说明 |
| :--- | :--- | :--- |
| macOS 13+ / Apple Silicon | 已有 Sema 品牌公开发布 | Releases 提供 `Sema.app` 与 Sema 命名的 DMG；历史验收证据继续保留 |
| Windows 10/11 x64 | R01-R17 开发中 | 尚未完成全部阶段、Windows 真机验证和用户验收，不描述为正式交付 |

当前源码树、桌面产物、窗口标题和安装包统一使用 **Sema**。GitHub 仓库为 [`xiaokunshi5-lang/Sema`](https://github.com/xiaokunshi5-lang/Sema)。

## 品牌与升级兼容

Sema 是当前产品品牌，旧 HARRY 名称只保留在不可变的历史 Release、验收记录和必要的兼容层中。

为了不破坏既有安装的签名、权限、数据与覆盖升级关系：

- macOS 与 Windows 的底层 bundle identifier 保持 `com.harry.translate.mac` / `com.harry.translate.windows`；
- 首次启动会把旧数据目录迁移到 Sema 数据目录；
- 安装器和进程管理继续识别旧 sidecar 名称，并在升级时清理遗留进程；
- 历史 tag、Release 资产和已验收归档不改名、不移动、不覆盖。

## 主要能力

- **实时同传主链**：16 kHz 采样，800 样本 / 50 ms 一帧；有界队列不阻塞采集，单会话保持一条活跃翻译 WebSocket。
- **安静的悬浮字幕**：只使用一个原生 overlay，支持原文、译文和双语模式；全屏翻译投影复用同一 overlay、会话与 WebSocket。
- **完整工作台**：模型与服务、声音与语言、字幕与外观、热词与总结、通用与诊断五个设置分区，支持中文 / English 界面。
- **术语与语义工具**：随仓库提供 250 条精选热词，支持会话中临时纠错、原子升格和默认关闭的重点总结。
- **无计量负担**：产品数据、事件和界面不包含 Token、`usage`、计费或费用字段。

## 下载与安装

前往 [Releases](https://github.com/xiaokunshi5-lang/Sema/releases) 获取当前的 Sema 构建。macOS 产物使用 `Sema.app` 和 `Sema_*.dmg` 命名；历史验收归档保留原文件名和校验值，只用于追溯与升级兼容。

### macOS 首次打开

如果 macOS 提示「已损坏，无法打开」，先确认下载完整，再只清理这个应用的隔离属性：

```bash
shasum -a 256 "$HOME/Downloads/Sema_0.2.1_aarch64-account.dmg"
hdiutil verify "$HOME/Downloads/Sema_0.2.1_aarch64-account.dmg"
xattr -dr com.apple.quarantine "/Applications/Sema.app"
```

**不要关闭系统全局 Gatekeeper。** 如果哈希或磁盘映像校验失败，应重新下载，不要放行。未配置 Developer ID 与公证的构建使用 ad-hoc 签名，详细说明见 [INSTALL.md](./INSTALL.md) 和 [TROUBLESHOOTING.md](./TROUBLESHOOTING.md)。

## 快速开始

### 环境

| 项目 | 要求 |
| :--- | :--- |
| 桌面运行 | Apple Silicon、macOS 13+；Windows 10/11 x64 仍在阶段开发中 |
| Python | 3.12.x，推荐 `uv` |
| Node.js | 24（见 `frontend/.nvmrc`） |
| Rust | 由 `rust-toolchain.toml` 固定 |
| 音频 | 麦克风；系统声音模式还需 BlackHole 2ch 等回环设备 |
| 云端翻译 | 可选，自备 DashScope / Qwen API Key |

真实凭据只写入本机 `.env`，不要提交或分享。仓库中的 `.env.example` 只有占位值；不配置 Key 也可以运行前端、Mock、Rust、本地 HTTP/WS 和窗口生命周期验证。

### 从源码启动

```bash
cp .env.example .env
chmod 600 .env
uv sync --frozen --python 3.12
npm ci --prefix frontend
npm --prefix frontend run build
```

macOS 桌面悬浮窗：

```bash
./启动桌面悬浮窗.command
```

Web 控台：

```bash
./启动同传系统.command
```

通用后端启动方式：

```bash
.venv-v2/bin/python -m app.main
```

Windows 开发机使用 `.venv-v2\Scripts\python.exe -m app.main`。默认监听 `127.0.0.1:8000`，也可以由启动脚本自动选择端口并写入 `.agents/runtime_port`。

## 项目结构

| 路径 | 内容 |
| :--- | :--- |
| `app/` | 音频、会话、翻译引擎、词库、纠错、总结与本地 API |
| `frontend/` | React 工作台、五栏设置中心、字幕画布和浮窗界面 |
| `src-tauri/` | Tauri 宿主、原生窗口、托盘、权限、升级与打包配置 |
| `config/`、`glossary_bank/` | 公开默认配置与随仓库分发的术语库 |
| `tests/` | Python 单元、核心回归、Mock smoke、前端与原生契约测试 |
| `scripts/` | 引导、构建、打包、回滚、压测与发布校验 |
| `docs/` | 当前文档、Windows R01-R17 记录与历史归档 |
| `legacy/v1/` | 历史回退材料，不在 V2 / Sema 运行路径上 |

构建产物、虚拟环境、用户设置、日志、导出与本地快照均不进入 Git。

## 开发与验证

提交前先阅读 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [AGENTS.md](./AGENTS.md)。常用检查：

```bash
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build

.venv-v2/bin/python -m pytest -q tests/core_regression/
.venv-v2/bin/python -m pytest -q tests/
.venv-v2/bin/python scripts/smoke_e2e.py --mock
.venv-v2/bin/python -m ruff check app scripts tests switch_key.py

RUSTUP_TOOLCHAIN=stable-x86_64-pc-windows-msvc cargo test --offline --manifest-path src-tauri/Cargo.toml --lib windows
```

macOS 原生窗口生命周期与打包验证需要 macOS；Windows 真机结论只能来自 Windows 10/11 x64 设备。CI、Mock 或候选安装包不等同于平台交付。

## 文档

| 文档 | 内容 |
| :--- | :--- |
| [INSTALL.md](./INSTALL.md) | 安装、环境、构建与验证 |
| [USER_GUIDE.md](./USER_GUIDE.md) | 日常启动、设置、浮窗与退出 |
| [TUTORIAL.md](./TUTORIAL.md) | 按功能执行的人工验收步骤 |
| [TECHNICAL_ARCHITECTURE.md](./TECHNICAL_ARCHITECTURE.md) | 组件边界、生命周期与依赖 |
| [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) | 全屏、音频、端口、签名与进程排查 |
| [CONTRIBUTING.md](./CONTRIBUTING.md) | 分支、提交、检查与 PR 规则 |
| [docs/README.md](./docs/README.md) | 完整文档索引 |
| [docs/MULTIPLATFORM_RELEASE.md](./docs/MULTIPLATFORM_RELEASE.md) | R01-R17 阶段与多平台发布边界 |
| [docs/releases/README.md](./docs/releases/README.md) | 当前发布与阶段状态 |
| [SECURITY.md](./SECURITY.md) | 安全问题与敏感信息处理 |
| [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) | 第三方来源与许可 |

## 已知限制

- 用户侧 MD / SRT / JSON 导出尚未开放。
- 未配置 Developer ID 与公证的 macOS 包需要按安装说明处理首次打开提示。
- Windows 尚未完成 R01-R17、真机验收与用户签收。
- 独占全屏游戏、登录界面、屏保和 Mission Control 不在悬浮窗承诺范围内。
- 真实模型质量、长时断连、物理麦克风与系统回环效果需要对应设备复验。

## 许可证

项目自有代码采用 [MIT License](./LICENSE)。第三方组件与复用来源保留各自许可，详见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
