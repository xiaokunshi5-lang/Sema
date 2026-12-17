<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261217-086`
> - 状态：`现行`
> - 修改日期：`2026-12-17`
> - 基线锚点：`3d1b932a49381204b10b11ecce9ffd20c4653c59`
> - 关系：由 Release Actions 使用的双平台、双版本发布说明
> - 主题：Sema 双平台双版本发布说明
<!-- HT-DOC-METADATA END -->

# Sema Dual-Platform Release

本次发布从同一份主线源码构建 Windows x64 与 macOS Apple Silicon 产物，并分别提供账号专用版和本地 Key 版。所有安装包使用 Sema 品牌，保留既有技术 identifier 与服务兼容别名，并自动迁移既有用户数据。

## 发布内容

- 桌面稳定性热修复：Windows 设置窗口移除标题栏里重复的小 Logo 与居中 “Sema” 文本；运行中切换麦克风设备会立即重开实体输入流，不再沿用旧的静音虚拟麦克风；设置页在实时翻译开启后持续同步真实引擎状态，不再卡在“等待连接”；macOS 账号版与本地 Key 版先后启动时，第二个 sidecar 使用独立端口继续服务，不再因共享运行目录的实例锁退出并显示 `request_failed`。
- 实时翻译稳定性加固：Qwen 3.8 改由服务端自动断句，不再在本地静音或长句计时后发送会触发 `no active inference` 的客户端 `input_audio_buffer.commit`；Aidge 双向同传允许 ASR 转录比翻译分段提前数百毫秒到达，避免短句“谢谢。”等被误判为未匹配而过期丢失；sidecar 首次保存凭据后立即同步会话管理器的就绪状态，无需重启即可开始翻译。
- 真实链路回归：已用真实 DashScope 私有 MaaS、阿里云 Aidge 与 Paraformer + Qwen-MT 链路验证中英双向与中英混合连续语音、短句、开关翻译、热切换和实体麦克风采集；就绪后的实时麦克风帧保持 0 丢帧、0 采集错误，并在停止后释放音频与上游会话。
- 音频采集与会话生命周期加固：实体麦克风优先、原生采样率采集与重采样、双源降级、串行打开/关闭屏障、快速切换不重叠旧会话，并保留帧级诊断计数。
- Aidge 双向同传修复：连续语音分段边界不再复用上一段原文，流式更新同步原文与译文，译文先到时延迟定稿并接收后置字幕，重连与关闭时排空尾段并清空旧音频。
- 本地诊断能力：提供 `/diagnostics` 与监控页诊断入口，显示采集、路由、引擎阶段、待定段、重连和关闭状态；报告不包含正文、音频或密钥。
- 原生全屏翻译投影：用户可在设置页选择显示器与 1×–2.5× 字号倍率，将同一 overlay/会话切入全屏投影并可用 Esc 或设置页退出；不创建第二会话或第二上游连接。
- 低成本双向实验路线：支持 Paraformer 流式识别 + Qwen-MT-Flash 文本翻译，保留 DashScope API Key/Workspace 配置，并将上游额度与 HTTP 错误收敛为可本地化诊断，不回传任意上游响应正文或密钥。
- 账号专用版与本地 Key 版：账号版强制登录并由账号下发托管 Key，隐藏本地 Key 表单；本地 Key 版跳过账号门禁，不访问账号服务，保留 DashScope API Key、Workspace ID 与阿里云 Aidge AccessKey 配置。
- 账号多 Key 与云管理面板：同一账号可追加、切换、解绑、停用与轮换多组 Key，管理员可查看并同步账号当前 Key，设置页显示当前 Key 来源。
- 品牌边界：四组产物统一使用 Sema 命名；底层 bundle identifier 与旧环境变量/服务身份仅作为升级兼容别名保留。
- 反 AI 反向工程声明与上报：发布包附带公开 `AI_USAGE_NOTICE.txt` 和 `BUILD-AI-NOTICE.json`；sidecar 提供限流的 `/api/ai-usage/report` 与管理员鉴权读取接口，记录服务端时间、客户端 IP、User-Agent、工具、模型和完整提示词，并以认证加密保存、默认保留 30 天。该能力为公开合同声明和审计留痕，不宣称技术上绝对无法反编译。
- 发布加固：Rust release 启用 LTO、单 codegen unit、panic abort 与符号剥离；PyInstaller 启用字节码优化与 macOS 符号剥离，并按规定版本嵌入构建元数据与声明。

## 下载资产

Windows 提供 NSIS 安装器与便携 ZIP，macOS 提供 DMG。`account` 为账号专用版，`local-key` 为本地 Key 版。

| 平台 | 版本 | 资产 |
| :--- | :--- | :--- |
| Windows x64 | 账号专用版 | `Sema_<ver>_x64-account-setup.exe`、`Sema_<ver>_x64-account-portable.zip` |
| Windows x64 | 本地 Key 版 | `Sema_<ver>_x64-local-key-setup.exe`、`Sema_<ver>_x64-local-key-portable.zip` |
| macOS Apple Silicon | 账号专用版 | `Sema_<ver>_aarch64-account.dmg` |
| macOS Apple Silicon | 本地 Key 版 | `Sema_<ver>_aarch64-local-key.dmg` |

每个平台版本单独生成 `BUILD-METADATA-<platform>-<edition>.json`、`AI_USAGE_NOTICE-<platform>-<edition>.txt`、`BUILD-AI-NOTICE-<platform>-<edition>.json` 与逐文件 SHA-256 校验文件，发布时再生成覆盖全部安装资产和声明的 `SHA256SUMS.txt`。

## 验证与边界

- 自动构建在 Windows 2022 x64 与 Apple Silicon macOS（`macos-26` arm64）上分别运行；发布作业只收集四个发布资产组，在创建 Release 前校验四个平台/版本元数据组和六个资产的 SHA-256。
- macOS Developer ID 签名与公证取决于仓库 Secrets 是否配置；未配置时只生成 ad-hoc 签名包，不代表已完成商用签名验收。
- Windows 未配置代码签名证书时产物为未签名包，可能触发 SmartScreen 提示。
- 首次启动会把旧的 `HARRY Translate` / `HARRY Translate Data` 数据安全迁移到 `Sema` / `Sema Data`；切换账号版与本地 Key 版前仍建议关闭实时翻译。
- 面向用户的 MD/SRT/JSON 导出与此前约定保持一致，不因本次构建矩阵而改变交付状态。
