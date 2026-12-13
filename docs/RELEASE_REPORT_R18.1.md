<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-079`
> - 状态：`历史归档`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：历史归档；仅用于追溯和验收证据，不作为当前计划或交付声明
> - 主题：HARRY Translate V2 Mac R18.1 发布记录
<!-- HT-DOC-METADATA END -->

# HARRY Translate V2 Mac R18.1 发布记录

> **目标平台**：Apple Silicon Mac，macOS 13 及以上
> **发布日期**：2026-12-01
> **应用内部版本**：`0.2.1`
> **公开发布标签**：`v2.0-r18.1-ready`
> **发布类型**：R18 原生悬浮窗缩放修复补丁

R18.1 是 R18 之后的兼容性修复版本。R18 的历史验收标签、提交和下载记录
保持不动；本版本只处理原生字幕浮窗在历史 `collapsed` 几何状态下无法调整
大小的问题，并把源码修复同步到实际安装包和公开源码。

## 1. 修复内容

### 1.1 根因

历史 `config/user_settings.json` 可能保存：

```json
{
  "hud_geometry": {
    "mode": "collapsed"
  }
}
```

原生宿主将该值加载为 `OverlayMode::Collapsed`，并把真实窗口压成
`280x54`。浏览器兜底页面确实支持 collapsed 迷你条，但原生页面只使用
expanded 呈现；同时 `OverlayState::resize_by_edge()` 在 collapsed 状态下
只修改 `user_frame`，没有同步 `presentation_frame`。因此拖动产生了状态
变化，但 AppKit 一直应用旧尺寸。

私有开发历史中的 `git bisect` 将首个坏变化定位为 R12 的 resize 状态回归；
公开仓库不依赖该私有提交号。

### 1.2 永久修复

- 原生启动读取历史 geometry 时，将 collapsed 迁移为 expanded，同时保留
  用户保存的宽高。
- 原生真实缩放始终进入 expanded，并把 `presentation_frame` 同步为新的
  `user_frame`。
- 浏览器兜底模式仍可独立使用自己的 collapsed 预览。
- 不修改 `NSPanel` 类、窗口层级、全屏 Space、点击穿透、零按钮约束、启动
  或退出流程。

详细病历：
[fixes/ISSUE-OVERLAY-RESIZE.md](./fixes/ISSUE-OVERLAY-RESIZE.md)。

架构决策：
[ADR-023](../.agents/decisions/ADR-023-native-overlay-resize-state.md)。

## 2. 安装同步

仅修复源码不等于用户实际使用的应用已经更新。R18.1 同时完成：

1. 重新构建 arm64 `.app` 与 DMG；
2. 原子替换 `/Applications/HARRY Translate.app`；
3. 从未修改的安装位置启动原生生命周期与真实拖拽测试；
4. 确认进程实际来自 `/Applications`，而不是源码 debug 二进制。

安装验证结果：

| 项目 | 结果 |
| :--- | :--- |
| 历史 collapsed 配置启动 | expanded `580x240` |
| 系统鼠标拖拽右边缘 | 真实 AppKit 宽度 `580 -> 720` |
| 原生类 | `HarrySubtitlePanel` |
| 窗口层级 | `1000` |
| 全屏 Space | layer `1000` |
| 隐藏状态 | `visible=false` |
| 退出码 | `0` |
| 安装应用生命周期 | PASS |

## 3. 发布资产

- Release：`v2.0-r18.1-ready`
- 资产：`HARRY.Translate_0.2.1_aarch64.dmg`
- 文件大小：`22,221,655` 字节
- SHA-256：
  `d63fa4db8e43ab65780f92262c1a54732d3837ba9ddea6871a0febea4fe4000a`
- 校验文件：`HARRY.Translate_0.2.1_aarch64.dmg.sha256`
- 应用内部版本：`0.2.1`
- 签名分类：`adhoc_local`
- Apple 公证：未完成

使用前必须同时核对 SHA-256 和 `hdiutil verify`。带 quarantine 时仍可能
出现“已损坏”提示；只允许对单个 HARRY 应用清除 quarantine，禁止关闭系统
全局 Gatekeeper。

## 4. 自动验证

| 门禁 | 结果 |
| :--- | :--- |
| Python 全量 | `278 passed, 474 subtests passed` |
| Python 核心回归 | `120 passed, 101 subtests passed` |
| 前端 TypeScript | PASS |
| 前端 Vitest | `83 passed` |
| 前端 Vite build | PASS |
| Rust | `31 passed` |
| 浮窗缩放永久回归 | `2 passed` |
| 长稳、WS、词库 | `7 passed` |
| Mock smoke | PASS |
| Ruff / compileall | PASS |
| Markdown links / fences | PASS |
| 原生生命周期 | 连续 `5/5` PASS |
| 安装包 `PACKAGE-CHECK` | PASS |
| 安装包 `PACKAGE-LIFECYCLE` | PASS |
| Gitleaks | 无泄漏 |
| 独立看门狗 0 至 5 | PASS，无豁免 |

### 4.1 基线可复现性

R18.1 将 `scripts/bench_latency.py` 的单样本帧重复从 `10` 提高到 `100`。
这是为了让 `process_time_ns()` 的 P99 超过 macOS 调度噪声，不是放宽性能
门槛：

- 性能指标仍是每帧 P99 毫秒；
- `BENCH_THRESHOLD` 仍为 `3%`；
- `PERF_CRITICAL` 仍为 `1`；
- 音频、路由和广播业务代码不变。

更新后 5 次连续结果为 `0.000609–0.000632 ms`。随后在与公开发布源码一致的
最终收口树上重新捕获全套可信基线：

```text
captured_at=2026-12-01T07:56:41Z
baseline=0.000593 ms
current=0.000604 ms
threshold=3%
```

独立看门狗五道门禁全部 PASS，无豁免。

## 5. 版本与基线封口

- 公开发布：`v2.0-r18.1-ready`
- 内部版本：`0.2.1`
- 基线证据由 `scripts/capture_baseline.sh` 在公开发布源码上重新生成。
- `.agents/baseline/` 属于本地过程证据，不随公开仓库分发。

## 6. 安全与公开同步

- 公开仓库只同步源码、测试、ADR、发布记录和文档；
- `.env`、`config/user_settings.json`、运行状态、日志、构建产物和本地
  `fix-log` 不进入公开 Git；
- 不携带私有开发仓库的提交历史；
- 提交前执行 Gitleaks、敏感路径白名单审计和 Git 跟踪文件检查；
- 真实 DashScope Key 仍只由操作者在本地 `.env` 提供。

## 7. 保持不变

- `MAX_OVERLAY_WINDOWS=1`；
- 一个主字幕窗、一个主会话、一条活跃上游 Qwen WebSocket；
- `qwen3.8*` 不发送顶层 `turn_detection`；
- 50 ms 音频切片、有界队列和无客户端停流；
- 零 Token、`usage`、费用统计、字幕标红和 UI 音效；
- 安静启动、单一实时翻译滑钮、设置窗口恢复和受控退出；
- MD/SRT/JSON 用户侧下载/打开仍不属于已交付能力。

## 8. 尚未验证

- Developer ID 签名、Apple 公证和干净 Mac 零提示启动仍需要真实商业证书
  环境；
- 真实 DashScope 长时间断连、真实麦克风和系统回环设备需要使用者本机
  复验；
- R18.1 浮窗缩放修复需要用户通过正式安装包完成最终视觉与手感确认。
