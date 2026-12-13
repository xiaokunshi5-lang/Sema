<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-088`
> - 状态：`历史归档`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：历史归档；仅用于追溯和验收证据，不作为当前计划或交付声明
> - 主题：HARRY Translate V2 双平台发布（`v2.0-dual-platform-ready`）
<!-- HT-DOC-METADATA END -->

# HARRY Translate V2 双平台发布（`v2.0-dual-platform-ready`）

> 状态：待 W1–W6 完成并验收后发布
> 内部版本：`0.2.1`
> Mac 基线：`v2.0-r18.1-ready`
> Windows 基线：`win-w6-ok`

## 1. 本次发布包含

- **macOS Apple Silicon**：已人工验收的 R18.1 DMG（ad-hoc 签名、未公证）。
- **Windows 10/11 x64**：W1–W6 完成后的 NSIS 安装器与便携 ZIP。
- 两个平台共用同一源码树、同一单窗架构、同一 250 词线与零 Token/零标红约束。

## 2. 资产

| 平台 | 资产 | 说明 |
| :--- | :--- | :--- |
| macOS | `HARRY.Translate_0.2.1_aarch64.dmg` | 拖入 Applications；需核对 SHA-256 与 `hdiutil verify` |
| Windows | `HARRY.Translate_0.2.1_x64-setup.exe` | NSIS 当前用户安装；默认 unsigned_local |
| Windows | `HARRY.Translate_0.2.1_x64-portable.zip` | 解压即用；数据留在本机目录 |
| 通用 | `SHA256SUMS.txt` | 全部资产的 SHA-256 |
| 通用 | `BUILD-METADATA.json` | 提交、标签、runner、签名模式与验证边界 |

## 3. 验证状态

### macOS

- R18.1 已由用户人工验收：安静启动、单实时翻译滑钮、原生设置窗口恢复、可控退出、历史 `collapsed` 浮窗缩放修复。
- 发布包为 ad-hoc 签名，未经过 Apple 公证；带 quarantine 时可能提示“已损坏”。先核对哈希与 `hdiutil verify`，只对单个 HARRY 应用移除 quarantine，禁止关闭全局 Gatekeeper。

### Windows

- W1–W6 的自动化项在 GitHub Actions `windows-2022` 执行：MSVC 编译、单测/契约、PyInstaller Sidecar、NSIS/便携打包、无音频生命周期冒烟。
- W1–W6 的真机项必须在 Windows 10/11 x64 桌面完成：WebView2/Win32 GUI、浮窗穿透/置顶/DPI、WASAPI 硬件采集、安装/卸载、SmartScreen 冷启动。
- 发布说明必须按实际验收结果填写；不得用 CI 结果冒充真机结论。

## 4. 安装与校验

macOS：

```bash
shasum -a 256 "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
hdiutil verify "$HOME/Downloads/HARRY.Translate_0.2.1_aarch64.dmg"
```

Windows PowerShell：

```powershell
Get-FileHash -Path .\HARRY.Translate_0.2.1_x64-setup.exe -Algorithm SHA256
Get-FileHash -Path .\HARRY.Translate_0.2.1_x64-portable.zip -Algorithm SHA256
```

与 `SHA256SUMS.txt` 不一致时不要安装，重新下载。

## 5. 已知边界

- R16 的 MD/SRT/JSON 用户侧下载/打开仍为暂缓开放；后台原子保存基础保留。
- macOS 原生 Core Audio Process Tap 与 Windows 原生单应用 WASAPI Process Loopback 仍为待实施；双端使用环回输入设备探测与 `loopback_missing` 回退。
- Windows 包默认未做商业 Authenticode 签名，SmartScreen 可能提示；不得建议关闭系统级防护。
- Mac 包未做 Developer ID 签名与 Apple 公证。

## 6. 回滚

- 代码：检出 `win-w6-ok` 或上一轮标签。
- 发布：保留历史标签与 Release，不移动、不强制覆盖。
