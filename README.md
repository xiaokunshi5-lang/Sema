# HARRY Translate V2

[![macOS Release](https://img.shields.io/github/v/release/xiaokunshi5-lang/harry-translate-v2?label=macOS)](https://github.com/xiaokunshi5-lang/harry-translate-v2/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](./LICENSE)
[![Platforms](https://img.shields.io/badge/platform-macOS%20arm64%20%7C%20Windows%20in%20development-lightgrey)](./docs/MULTIPLATFORM_RELEASE.md)

HARRY Translate V2 是一个会议和视频场景的实时同声传译工具。默认模式采集麦克风或系统声音，按 50 ms 一帧送给 Qwen 实时语音模型，再把原文和译文显示在屏幕上唯一的原生悬浮窗里。当前实验分支另有一个仅支持中英的 Aidge 双向动态翻译模式，不属于已发布功能。

macOS 版本已经发布并在用，Windows 版本正在同一个源码树里开发：Python 后端、React 前端和 Tauri 宿主是共享的，平台差异集中在原生窗口和音频采集这两层。

## 当前状态

| 平台 | 状态 | 说明 |
| :--- | :--- | :--- |
| macOS 13+ / Apple Silicon | 已发布 `v2.0-r18.1-ready`（应用版本 `0.2.1`） | 有可下载的 DMG，已完成人工验收 |
| Windows 10/11 x64 | 开发中，未发布 | 没有安装包，也没有真机验收 |

macOS 上已经可用的部分：实时同传主链、全屏可用的原生字幕浮窗、原生设置窗口、250 条精选热词、静默纠错、默认关闭的重点总结、菜单栏恢复入口。

Windows 端已有部分前端与原生宿主代码，并配置了 Windows x64 CI 检查；这些实现仍在开发和验证中。Windows 安装包尚未完成，也没有 Windows 10/11 真机验收。阶段候选分支、CI 通过或 Mock 结果都不等于 Windows 交付。

当前实验分支包含“双向动态翻译（实验）”：它使用阿里云 Aidge，在一条上游连接中自动判断中文或英文，并反向翻译成另一种语言。它只支持中英，会把音频发送给所配置的云端服务，可能产生供应商费用。该模式尚未用真实阿里云账号、真实中英会议或 Windows 真机完成验收，也不是 `v2.0-r18.1-ready` DMG 的一部分。

这个仓库是 HARRY Translate V2 唯一的源码、测试、文档、CI 和发布仓库。旧的 `harry-translate-v2-mac` 地址会重定向到这里。历史 W1-W6 文档只作归档保留，不作为计划或验收依据。

## 下载与安装（macOS）

- Release 页面：<https://github.com/xiaokunshi5-lang/harry-translate-v2/releases/tag/v2.0-r18.1-ready>
- 安装包：[`HARRY.Translate_0.2.1_aarch64.dmg`](https://github.com/xiaokunshi5-lang/harry-translate-v2/releases/download/v2.0-r18.1-ready/HARRY.Translate_0.2.1_aarch64.dmg)（22,221,655 字节）
- SHA-256：`d63fa4db8e43ab65780f92262c1a54732d3837ba9ddea6871a0febea4fe4000a`

下载后先校验，再安装：

```bash
shasum -a 256 "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
hdiutil verify "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
```

第一条输出的哈希要与上面一致，第二条会检查磁盘映像结构。两者都通过后再双击 DMG，把 `HARRY Translate.app` 拖进「应用程序」，从那里启动。

日常操作看 [USER_GUIDE.md](./USER_GUIDE.md)，完整的安装、构建和自动验证步骤看 [INSTALL.md](./INSTALL.md)。

### 打开时提示「已损坏」

这个版本是 ad-hoc 签名，没有用付费的 Apple Developer ID 证书，也没有走 Apple 公证。浏览器下载会给 DMG 加上 `com.apple.quarantine`，这个属性会跟着应用一起进「应用程序」。Gatekeeper 遇到「有隔离属性、只做了 ad-hoc 签名、没有公证票据」的包，可能直接报「已损坏，无法打开」。文件本身通常没有坏。

先确认上面两条校验命令都通过，然后只对这一个应用去掉隔离属性：

```bash
xattr -dr com.apple.quarantine "/Applications/HARRY Translate.app"
```

也可以先在 Finder 里按住 Control 点击应用、选择「打开」，或者到「系统设置 > 隐私与安全性」里点「仍要打开」。**校验失败就不要放行，重新下载。**

不要关闭系统全局 Gatekeeper，上面的命令只处理 HARRY 这一个应用。

## 功能

### 实时同传

- 16 kHz 采样，800 个样本（1600 字节）一帧；发送队列有界，拥塞时丢最旧的帧，不阻塞麦克风采集。
- 单主会话、单条活跃的 Qwen WebSocket。断线按退避重连，PING/PONG 保活，收尾超时 250 ms。
- 快速切换语种时发送 `session.finish`，重置会话并过滤上一语种的残句。
- 物理麦克风走温和 AGC，系统回环音频直通，不做二次增益。

### 字幕悬浮窗

- 全屏只有一个原生面板（`MAX_OVERLAY_WINDOWS=1`），面板内部没有按钮和链接，纯黑背景，可拖动、可缩放。
- 原文、译文、双语三种显示模式，原文和译文的字号、主次视觉可以分开调。
- QuickTime、Safari 视频、Keynote、PowerPoint 这类 macOS 原生全屏 Space 上也能显示，且不抢键盘焦点。
- 开启锁定穿透后，用菜单栏的 `harry-tray` 或设置窗口恢复可点击状态。

### 设置与主窗口

- 原生设置窗口分五栏：模型与服务、声音与语言、字幕与外观、热词与总结、通用与诊断。
- 关掉设置窗口只是隐藏，Dock、Finder、托盘图标和 `Command + ,` 都能重新唤回。
- 退出应用会一起停掉后端服务和音频采集，不留后台进程。

### 词库、纠错与总结

- 随仓库带 250 条精选词。热词随请求下发，默认预算 4096 B，硬上限 6144 B。
- 会话中可以临时注入词条，单条词条能原子升格成正式词条。
- 静默纠错走 `source_hash` 乐观锁，在旁路队列里跑，不阻塞字幕主链。
- 重点总结默认关闭，用有界异步队列，模型不可用时降级成规则摘要。

产品数据和事件里不出现 Token、`usage` 或费用字段，也不做字幕标红和提示音。

### 实验性中英双向翻译（未发布）

默认和已发布的 Qwen 单向模式保持不变。实验模式支持两条中英路线，可在“设置 > 模型与服务 > 服务提供商”中切换：

- **阿里云 Aidge**：一体式实时语音同传，按服务规格计费，方向切换与语音翻译由同一实时服务处理。
- **Paraformer + Qwen-MT-Flash**：Paraformer 实时语音识别，再把稳定/最终识别文本流式提交给 Qwen-MT-Flash 翻译。识别和翻译分开计费；Paraformer 实时识别当前目录列出约 ¥0.0144/分钟的标准价格，Qwen-MT-Flash 另按翻译文本 token 计费，因此总价取决于实际讲话量和文本长度。账号符合活动条件时可能有实时识别免费额度，需以控制台为准。

分段路线使用 DashScope API Key 和 Workspace ID，Aidge 使用阿里云 AccessKey ID 和 Secret。连通性检查只验证 TLS 路由，不发送测试音频。双向模式仅输出文字字幕，不合成语音；不会同时向两条路线发送音频。完整步骤和验收边界见 [USER_GUIDE.md](./USER_GUIDE.md) 与 [TUTORIAL.md](./TUTORIAL.md)。

## 快速开始

### 环境

| 项目 | 要求 |
| :--- | :--- |
| 桌面版运行环境 | Apple Silicon Mac，macOS 13 及以上 |
| Python | 3.12.x，建议用 `uv` |
| Node.js | 24（见 `frontend/.nvmrc`）；`package.json` 的 engines 也接受 22.13+ 和 26+ |
| Rust | 由 `rust-toolchain.toml` 固定 |
| 原生构建 | Xcode Command Line Tools 和 macOS SDK |
| 音频 | 麦克风；系统声音模式另需 BlackHole 2ch 之类的回环设备和多输出设备 |
| 云端翻译 | 可选，需要自备 DashScope / Qwen API Key |

### 配置 Key

仓库里只有占位模板，真实 `.env` 由使用者自己创建，不要提交：

```bash
cp .env.example .env
chmod 600 .env
```

| 变量 | 必填 | 用途 |
| :--- | :--- | :--- |
| `DASHSCOPE_API_KEY` | 连真实云端时必填 | 阿里云百炼 API Key |
| `QWEN_REALTIME_WS_URL` | 否 | 留空用公开的 DashScope 默认端点 |
| `WORKSPACE_ID` | 私有 MaaS 时填 | 只在本地填写，不要写进仓库 |
| `SAMPLE_RATE` | 否 | 默认 `16000` |
| `CHUNK_SIZE` | 否 | 默认 `800` 个样本，即 50 ms |

没有 Key 也能跑：前端、Mock smoke、Rust 构建、原生窗口生命周期和本地 HTTP/WS 都可以验证，只有真实云端翻译需要用你自己的 Key 单独试。

### 启动

macOS 上直接用仓库根目录的脚本：

```bash
./启动同传系统.command        # Web 控台 + 浏览器浮窗
./启动桌面悬浮窗.command      # Tauri 原生悬浮窗，默认打开设置窗口
```

不想自动弹设置窗口就加 `--no-open-settings`。如果只想把环境装好、先不启动服务：

```bash
HARRY_BOOTSTRAP_PREPARE_ONLY=1 ./启动同传系统.command
```

实际端口写在 `.agents/runtime_port`：

```bash
PORT_VALUE="$(cat .agents/runtime_port)"
open "http://127.0.0.1:${PORT_VALUE}/settings"
```

不依赖 macOS 脚本的通用启动方式（Windows 开发机也是这样跑，只能起后端和网页，没有原生窗口）：

```bash
uv sync --frozen --python 3.12
npm ci --prefix frontend
npm --prefix frontend run build
.venv-v2/bin/python -m app.main
```

Windows 下把最后一行换成 `.venv-v2\Scripts\python.exe -m app.main`。默认监听 `127.0.0.1:8000`，可以用 `--port` 改。

### 页面

| 路径 | 用途 |
| :--- | :--- |
| `/` | Web 单窗同传工作台 |
| `/en`、`/zh` | 单路兼容大屏 |
| `/split` | 单窗双语监看 |
| `/settings` | 五栏配置中心 |
| `/hud?fallback=browser` | 浏览器浮窗，原生浮窗不可用时的兜底 |

## 目录结构

| 路径 | 内容 |
| :--- | :--- |
| `app/` | Python 后端：音频采集、Qwen 适配、会话状态、词库、纠错、总结 |
| `frontend/` | React 前端：设置中心、监看大屏、字幕浮窗画布 |
| `src-tauri/` | Tauri 宿主与 Rust 原生窗口、托盘、权限配置、打包配置 |
| `config/`、`glossary_bank/` | 公开默认配置和随仓库分发的词库；`config/user_settings.json` 是本地的 |
| `tests/` | Python 单元、核心回归、bench、smoke，以及前端与原生脚本测试 |
| `scripts/` | 自举、构建、打包、回滚、压测和发布校验脚本 |
| `docs/` | 产品与工程文档、已验收证据，以及标明归档的旧计划 |
| `legacy/v1/` | V1 应急回退，不在 V2 运行时路径上 |
| `logs/`、`exports/` | 本地运行输出，内容不进 Git |

`frontend/dist/`、`frontend/node_modules/`、`.venv-v2/`、`src-tauri/target/`、`src-tauri/gen/` 都是可重建的构建产物，不需要提交。

## 开发与测试

提交要求和 PR 规则见 [CONTRIBUTING.md](./CONTRIBUTING.md)。常用的本地检查：

```bash
uv sync --frozen --python 3.12

cd frontend
npm ci
npm run typecheck
npm test
npm run build
cd ..

cargo test --manifest-path src-tauri/Cargo.toml

.venv-v2/bin/python -m pytest -q tests/
.venv-v2/bin/python -m pytest -q tests/core_regression/
.venv-v2/bin/python scripts/smoke_e2e.py --mock
.venv-v2/bin/python -m ruff check app scripts tests switch_key.py
```

Windows 上用 `.venv-v2\Scripts\python.exe`。原生窗口生命周期需要 macOS，相关 smoke 和重复验证见 [INSTALL.md](./INSTALL.md)。

打 macOS arm64 DMG：

```bash
./scripts/package-app.sh
```

产物在 `src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/`，构建产物不入 Git，重新构建后要重新记录哈希。

## 文档

| 文档 | 内容 |
| :--- | :--- |
| [INSTALL.md](./INSTALL.md) | 从零安装、构建和自动验证 |
| [USER_GUIDE.md](./USER_GUIDE.md) | 日常启动、配置、浮窗和退出 |
| [TUTORIAL.md](./TUTORIAL.md) | 按功能逐项人工验收 |
| [TECHNICAL_ARCHITECTURE.md](./TECHNICAL_ARCHITECTURE.md) | 组件边界、生命周期、数据位置和依赖 |
| [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) | 全屏、音频、端口、进程等常见问题 |
| [CONTRIBUTING.md](./CONTRIBUTING.md) | 本地开发、检查项和提交规则 |
| [SECURITY.md](./SECURITY.md) | 漏洞报告和敏感信息处理 |
| [docs/README.md](./docs/README.md) | 完整文档索引 |
| [docs/MULTIPLATFORM_RELEASE.md](./docs/MULTIPLATFORM_RELEASE.md) | R01-R17 七阶段执行与多平台发布边界 |
| [docs/releases/README.md](./docs/releases/README.md) | 当前发布与阶段状态 |
| [docs/REPOSITORY_GOVERNANCE.md](./docs/REPOSITORY_GOVERNANCE.md) | 仓库地图和已知待清理项 |
| [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) | 第三方来源与许可 |

## 已知限制

- 用户侧的 MD/SRT/JSON 导出没有开放。后台记录器、原子保存和格式化还在，但下载和打开入口是暂缓状态。
- 当前 DMG 是 ad-hoc 签名，没有 Developer ID 证书和公证，干净 Mac 上双击零提示启动还没验证过。
- 真实 DashScope 的长时断连、真实模型的纠错和总结质量，需要各自用真实 Key 在联网状态复验。
- 物理麦克风的 AGC 听感、BlackHole 配置和双音源场景，需要在真机上复验。
- Mission Control、登录界面、屏保和独占全屏游戏，不在字幕浮窗的全屏承诺范围内。
- 总结窗口是普通窗口，不承诺出现在其他应用的全屏 Space 上。
- Aidge 双向模式仍是实验候选：仅支持中英，未完成真实账号、真实会议和 Windows 真机验收，不能作为正式版或 Windows 发布证据。

## 许可证

项目自有代码采用 [MIT License](./LICENSE)。第三方组件和复用源码保留各自许可，详见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
