<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-085`
> - 状态：`历史归档`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：历史归档；仅用于追溯和验收证据，不作为当前计划或交付声明
> - 主题：悬浮窗口无法调整大小修复记录
<!-- HT-DOC-METADATA END -->

# 悬浮窗口无法调整大小修复记录

## 0. 文档状态

- **问题编号**：`ISSUE-OVERLAY-RESIZE`
- **修复类型**：B 类状态流转回归
- **任务等级**：M
- **修复前快照**：`pre-fix-overlay-resize-20261129`（私有开发历史）
- **修复尝试**：`fix-attempt/OVERLAY-RESIZE/1`（私有开发历史）
- **首个坏变化**：R12 原生浮窗 resize 状态回归
- **功能结论**：PASS
- **安装同步**：PASS；`/Applications/HARRY Translate.app` 已替换为
  `0.2.1` release
- **看门狗结论**：PASS；五道门禁全绿，无豁免
- **用户人工视觉验收**：待用户最终确认

本记录遵循 [`程序修复工作流.md`](../workflows/程序修复工作流.md)
`v2.1-Project-Aware`，包括契约门、可信基线、红灯复现、二分定位、
微创修复、防篡改审计、全量回归、核心链路、原生生命周期和病历归档。

## 1. 项目文档阅读结论

### 1.1 必须读取的入口

1. `AGENTS.md`：项目级 Agent 入口。
2. `.agents/PROJECT_CONTRACT.md`：已确认的项目契约、质量排序、核心链路、
   设计意图和证据命令。
3. `.agents/decisions/ADR-008-r095-single-window-wire-budget.md`：
   单窗、单主会话、单上游 WebSocket、250 词和 Qwen 线预算。
4. `.agents/decisions/ADR-009-r10-r12-phase4-closeout.md`：
   原生单悬浮窗、托盘逃生、点击穿透和阶段边界。
5. `docs/RELEASE_REPORT_v2.0.md`：R01-R17 发布证据、自动门禁和已知限制。
6. 当前任务提供的 `程序修复工作流.md`：本次修复的执行流程。
7. 当任务附带当前 handoff 或 fix record 时才读取；本次未提供，未把历史
   过程材料重新引入活动仓库。

### 1.2 因触碰原生窗口生命周期而追加读取

- `ADR-015`：真 `NSPanel` 转换、`orderFrontRegardless` / `orderOut`、
  全屏 Space 和 summary 禁改路径。
- `ADR-019`：安静启动、原生可见性权威状态和实时翻译门控。
- `ADR-020`：单一后端权威实时翻译滑钮和被动 `/ws/config`。
- `ADR-021`：普通 settings `NSWindow`、隐藏/恢复、受控退出和 Sidecar 回收。
- `ADR-022`：ad-hoc 签名、公证双轨和 quarantine 边界。
- `ADR-016`：公开、本地可部署、许可兼容和“不依赖仓库密钥”的复用约束。
- `TECHNICAL_ARCHITECTURE.md`：组件拓扑、关键文件地图和不可破坏边界。

### 1.3 全局总体要求

- 质量排序固定为 `P1 稳定性/可复现/数据安全 > P2 低延迟 > P3 悬浮体验`。
- 任意时刻只允许一个主字幕窗、一个主会话、一条活跃上游 Qwen WebSocket。
- 原生字幕浮窗保持零按钮、零链接、零音效、零标红和零异常徽章。
- 关闭或隐藏悬浮窗必须停止主实时链路；冷启动不得静默采音或建立上游。
- `MAX_OVERLAY_WINDOWS=1`；不得恢复多窗口、双 `en`/`zh` 上游或 18k 词包。
- `.env`、密钥、证书和本机私有状态不得读取、打印或提交。
- 新代码必须优先使用仓库内现有能力、标准库或合规开源方案，不增加私有服务。
- 历史稳定标签不可移动；MD/SRT/JSON 用户侧导出仍不得描述为已交付。
- 当前 DMG 仍是 ad-hoc 签名，不得写成已完成 Developer ID 公证。

### 1.4 各代码模块的全局作用

| 模块 | 全局作用 | 本次相关性 |
| :--- | :--- | :--- |
| `app/main.py` | FastAPI 组合根、路由、实时门控与生命周期 | 浮动窗显示/隐藏的后端状态边界 |
| `app/session_manager.py` | 单主会话、客户端门控、广播和语种纯度 | 关闭/隐藏必须停止客户端链路 |
| `app/engines/qwen_realtime.py` | 唯一 Qwen WebSocket、TLS、队列和健康检查 | 本次不修改，必须保持单上游 |
| `app/audio/` | 50 ms 采集切片、有界队列、AGC 与设备降级 | 本次不修改，避免把窗口问题扩散到主链 |
| `app/glossary/`、`app/bypass/` | 热词、纠错与总结旁路 | 本次不修改；不得借修复重排主链 |
| `src-tauri/src/lib.rs` | Tauri 组合根、命令注册、启动和退出事件 | 窗口状态来源与受控退出边界 |
| `src-tauri/src/windows/native.rs` | `HarrySubtitlePanel` 转换、层级、Space 集合 | 保持真 `NSPanel` 与全屏行为 |
| `src-tauri/src/windows/overlay.rs` | 唯一浮窗状态机、几何持久化和缩放计算 | **根因与修复所在模块** |
| `src-tauri/src/windows/controls.rs` | Tauri 命令、控制服务与 presentation 应用 | 将状态 frame 写入真实窗口 |
| `frontend/src/windows/overlay/` | 字幕画布、拖动、八方向缩放与 Timeline | 拖拽入口，行为保持不变 |
| `src-tauri/src/windows/settings.rs` | 常规设置窗口与恢复路由 | 本次只做回归，不修改 |
| `src-tauri/src/windows/tray.rs` | 穿透后的菜单栏逃生口 | 本次只做回归，不修改 |
| `tests/` 与 `.agents/decisions/` | 可执行不变量、证据和长期决策 | 新增永久回归与 ADR |

## 2. 分诊与影响面

- **现象**：悬浮窗可打开、可悬浮、可关闭，但无法调整大小。
- **分类**：B 类逻辑偏差；不是审美问题，也不是崩溃。
- **触发条件**：持久化配置 `hud_geometry.mode=collapsed`，历史配置中实际出现。
- **受影响契约**：`C-06` 原生单悬浮窗必须可拖动缩放；
  `ADR-015` 的 native presentation 与用户 geometry 分离。
- **风险**：只重置本机配置只能掩盖一个状态，其他存在 collapsed 历史状态的
  用户仍会复现，因此必须修状态机和迁移路径。

## 3. 稳定复现

新增 `src-tauri/tests/repro_overlay_resize.rs`，覆盖：

1. 将状态设为 collapsed 后执行 `resize_by_edge()`，必须离开浏览器专用模式
   并让 `presentation_frame` 收到新尺寸。
2. 原生启动读取遗留 `mode=collapsed` 时，必须保留 saved width/height，
   但以 expanded presentation 启动。

修复前连续执行 `3/3` 均为红灯：

```text
left: Collapsed
right: Expanded
```

## 4. 根因

### 4.1 表面症状

用户拖动缩放边缘后，前端发出 `overlay_resize`，但真实 AppKit 窗口尺寸不变。

### 4.2 状态链路

```text
config/user_settings.json
  -> OverlayState::from_settings_file()
  -> OverlayMode::Collapsed
  -> presentation_frame = 280x54
  -> apply_presentation_frame()
  -> 用户拖动
  -> OverlayState::resize_by_edge()
  -> user_frame 改变
  -> presentation_frame 不变
  -> AppKit set_size() 收到旧尺寸
```

### 4.3 首个坏提交

`git bisect` 在 R11 与 R12 的私有开发历史之间运行，定位首坏变化为 R12。
该变化把 resize 从“始终同步 presentation frame”改为只在 expanded 下
同步，于是 collapsed 可永久锁住真实窗口尺寸。公开仓库只保留最终源码，
不依赖该私有提交号。

原生 React 页面同时只在浏览器兜底模式承认 collapsed，因此也没有可用的
“从迷你条展开”控件来逃离该状态。

## 5. 永久修复

| 文件 | 关键改动 |
| :--- | :--- |
| `src-tauri/src/windows/overlay.rs` | 原生启动将遗留 collapsed 归一为 expanded；`resize_by_edge()` 始终提升为 expanded 并同步 `presentation_frame = user_frame` |
| `src-tauri/tests/repro_overlay_resize.rs` | 新增两条永久回归测试 |
| `.agents/decisions/ADR-023-native-overlay-resize-state.md` | 固化 collapsed 的浏览器专用语义和原生 resize 不变量 |
| `docs/fixes/ISSUE-OVERLAY-RESIZE.md` | 本修复记录与四栏交付 |
| `docs/README.md` | 文档索引 |

修复没有：

- 修改或删除用户配置来“碰巧恢复”；
- 把 `NSPanel` 改回普通窗口；
- 改变窗口层级、全屏 Space、穿透公式或零按钮约束；
- 新增依赖、私有服务、环境变量或密钥；
- 修改测试阈值、跳过测试或弱化断言。

## 6. 打开、悬浮、缩放、关闭验证

| 流程 | 证据 | 结果 |
| :--- | :--- | :--- |
| 打开 | 后端 `/api/overlay/launch` 返回 `visible=true`；原生探针启动遗留 collapsed 配置后得到 `580x240` | PASS |
| 悬浮 | `HarrySubtitlePanel`，window level `1000`，collection behavior `262481`；全屏 fixture 中仍在 layer `1000` | PASS |
| 调整大小 | 原生探针 `3/3` 以系统鼠标拖拽右边缘，真实 AppKit 宽度 `580 -> 720` | PASS |
| 关闭/隐藏 | `/api/overlay/hide` 返回 `visible=false`；health 收敛；control shutdown exit code `0` | PASS |
| 生命周期稳定性 | `tests/smoke/native_overlay_lifecycle.py` 连续 `5/5` PASS | PASS |
| 单实例与后端回收 | 重复实例 exit `0`；受控 shutdown 和后端断开均无残留 | PASS |

## 7. 回归证据

| 检查 | 结果 |
| :--- | :--- |
| 新红灯测试修复前 | `3/3` FAIL，Exit `101` |
| 新红灯测试修复后 | `3/3` PASS |
| Rust 全量 | `31` unit + `2` integration PASS |
| TypeScript | PASS |
| Frontend Vitest | `83 passed` |
| Frontend Vite build | PASS |
| Python 全量 | `278 passed, 473 subtests passed` |
| Python 核心回归 | `120 passed, 101 subtests passed` |
| Mock smoke | PASS |
| 原生生命周期 | `5/5` PASS |
| 真实窗口缩放探针 | `3/3` PASS |

## 8. 安装产物同步

代码修复和源码目录内的 debug 验证不等于用户桌面启动的正式应用已经更新。
首次交付后，`/Applications/HARRY Translate.app` 仍为 2026-11-24 的旧
release，因此用户继续看到旧行为。这是发布同步遗漏，不是修复逻辑回退。

本次重新执行正式打包并原子替换安装应用：

| 项目 | 新值 |
| :--- | :--- |
| 安装位置 | `/Applications/HARRY Translate.app` |
| 安装主程序 SHA-256 | `d948ee7b1ed955a4276dd5a5c30a322b2ff0adb654c965277358833189d6be54` |
| 安装 DMG | `src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/HARRY Translate_0.2.1_aarch64.dmg` |
| DMG SHA-256 | `d63fa4db8e43ab65780f92262c1a54732d3837ba9ddea6871a0febea4fe4000a` |
| 打包门禁 | `PACKAGE-CHECK PASS`、`PACKAGE-LIFECYCLE PASS` |

随后直接使用安装后的主程序，而不是源码 debug：

- 原生生命周期 smoke：PASS；
- `HarrySubtitlePanel`，level `1000`，全屏 Space layer `1000`；
- 历史 collapsed 配置启动为 `580×240`；
- 真实鼠标拖拽后为 `720×240`；
- 隐藏返回 `visible=false`；
- 退出码 `0`。

发布后必须同时验证“源码构建”和“用户实际启动的安装应用”两条路径。

## 9. 看门狗最终结果

看门狗已验证：

- 门禁 0：契约与可信基线一致；
- 门禁 1：目标回归转绿；
- 门禁 2：无测试、契约或基线篡改；
- 门禁 3：全量测试零新增失败；
- 门禁 4a/4b：核心回归与 Mock smoke 通过；
- 门禁 4c：性能对照通过；
- 门禁 5：静态与语法检查通过。

```text
baseline=0.000593
current=0.000604
threshold=3%
```

此前单次小样本在 Apple Silicon 性能核/能效核调度下出现约 10% 波动。
R18.1 将 `scripts/bench_latency.py` 的单样本帧重复从 `10` 提高到 `100`，
让每次 P99 样本覆盖更长的实际工作，但保持原指标、原命令和 `3%` 阈值。
最终可信基线为：

- 基线范围：与公开发布源码一致的最终收口树；
- 基线捕获时间：`2026-12-01T07:56:41Z`；
- 性能基线：`0.000593 ms`；
- 当前：`0.000604 ms`；
- 看门狗结论：`PASS`，无豁免。

## 10. 交付四栏

### 已修复

- 历史 collapsed 配置不再锁死原生浮窗。
- 原生 resize 会同步真实 presentation frame。
- 打开、悬浮、调整大小、隐藏/关闭均有自动或真实 AppKit 证据。
- `/Applications/HARRY Translate.app` 已替换为包含修复的正式 release。

### 保持不变

- `MAX_OVERLAY_WINDOWS=1`、单主会话、单上游 Qwen WebSocket。
- `HarrySubtitlePanel`、level `1000`、全屏 Space 和点击穿透公式。
- 零按钮、零链接、零音效、零字幕标红。
- 安静启动、设置窗恢复、受控退出和 Sidecar 回收。

### 尚未验证

- 用户对修复后浮窗的最终视觉和手感人工验收。

### 已拒绝建议及理由

- **只删除本机 `mode=collapsed`**：拒绝；无法迁移其他受影响用户，属于环境绕过。
- **直接把 Tauri `resizable` 改成 true**：拒绝；当前透明无边框 `NSPanel`
  使用自绘八方向缩放，根因是 presentation frame 未同步，改原生 resize 位
  会扩大窗口行为面但不修状态根因。
- **改回普通 `NSWindow`**：拒绝；会破坏 ADR-015 已验收的非激活面板和全屏
  Space 行为。
- **放宽 3% 性能阈值或注入豁免**：拒绝；违反证据契约，且本任务没有用户授权。

## 11. 回滚与后续

- 开发回滚基线：`pre-fix-overlay-resize-20261129`（私有开发历史）。
- 修复尝试：`fix-attempt/OVERLAY-RESIZE/1`（私有开发历史）。
- 公开发布：`v2.0-r18.1-ready`。
- 基线证据：由 `scripts/capture_baseline.sh` 在公开发布源码上重捕。
- 后续变更必须从该发布基线重新捕获证据。
