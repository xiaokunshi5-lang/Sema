---
contract_version: 2.0
contract_status: CONFIRMED
confirmed_at: "2026-12-13"
confirmed_by: "user"
project_name: "Sema"
last_audit_commit: "fd11ef0"
last_audit_date: "2026-12-13"
perf_critical: true
audio_sensitive: true
ui_contract_enabled: true
---

# 项目专属契约（PROJECT_CONTRACT）

> **状态**：v2 迁移契约，L1 已由用户在 2026-12-13 明确确认并锁定。
> **来源**：仓库既有已确认方向、当前代码实测，以及用户本次对单窗约束的修订。

## L1. 用户规范约束（强门禁，未获用户决定不得突破）

| id | authority | source | anchor | last_verified | statement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| L1-01 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `在同一源码树中维护可复现的实时同传产品；保留已验收的 Apple Silicon macOS 基线与历史发布证据，并按 R01-R17 七阶段建设 Windows 对等客户端。` |
| L1-02 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `质量优先级固定为 P1 稳定性、可复现与数据安全 > P2 极速低延迟 > P3 悬浮显示与语义体验；冲突时低级优先项不得损害高级优先项。Windows 应保持已验收 macOS 的信息架构、交互、状态语义、文案与用户体感对等，仅允许文档化 OS 差异。` |
| L1-03 | L1 | user | HT-2026.12.17-001 | 2026-12-17 | `默认保持单 overlay、单主会话、单条活跃翻译 WebSocket；用户已于 2026-12-17 明确接受原生全屏翻译投影，该投影必须复用同一 overlay、同一会话与同一 WebSocket，由用户显式开始/退出（含 Esc），不得借此并行创建第二 overlay、第二会话或第二上游连接。` |
| L1-04 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `音频主链保持 16 kHz、每帧 800 样本/50 ms、有界队列且慢端不得阻塞采集；无有效客户端、密钥、引擎就绪或会话门闸时必须停止推流与上游空转。` |
| L1-05 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `产品数据、事件和导出不得包含 Token、usage、计费或费用字段；字幕画面不得自动标红、加异常徽章或播放 UI 音效；不得恢复 useSubtitleTail。` |
| L1-06 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `不得读取、打印、复制或提交 .env、密钥、用户配置、日志和本地导出；真实 Qwen 连接必须是可选的运行时集成，Mock 与本地工程验证不得依赖仓库秘密。` |
| L1-07 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `保留已验收 macOS 的安静启动、原生设置窗口、单一权威实时翻译控件、隐藏不停止翻译、显式退出全量回收 Sidecar/音频，以及单 overlay 托盘恢复与穿透生命周期。用户侧 MD/SRT/JSON 下载与打开仍为暂缓能力，不得宣称已交付。` |
| L1-08 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `Windows 只有完成其阶段要求、Windows 10/11 x64 真机证据和用户明确验收后才可描述为交付；候选代码、Mock、CI 或安装包不得替代真机验收。不得移动或覆盖历史标签、Releases 与已验收资产。` |
| L1-09 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `新增代码、依赖与复用必须公开可获取、可本地部署、许可兼容并更新第三方声明；不得引入私有控制面、商业许可要求或复制 AGPL-3.0 与许可不明确的 hayamimi 源码。` |
| L1-10 | L1 | user | HT-2026.12.13-107 | 2026-12-13 | `用户最新明确指令优先；不得撤销、覆盖或提交现有旧分支 ui/light-lime-only 的未提交改动。文档治理、工作流迁移与后续 UI 改动必须按用户授权的串行步骤执行，不自行 push、开 PR、合并或发布。` |

## L2. 代码与实测事实（机械核验，锚点变动自动标 STALE）

| id | authority | source | anchor | last_verified | statement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| L2-PATH-01 | L2 | code | `app/session_manager.py,app/engines/qwen_realtime.py` | fd11ef0, 2026-12-13 | `主会话、客户端门控、语种纯度、单一上游和 Qwen 收尾协议属于高影响保护路径。` |
| L2-PATH-02 | L2 | code | `app/audio/pipeline.py,app/audio/backend.py,app/audio/device_probe.py` | fd11ef0, 2026-12-13 | `50 ms 音频帧、有界队列、设备探测和麦克风/回环分支属于实时主链保护路径。` |
| L2-PATH-03 | L2 | code | `src-tauri/src/windows/overlay.rs,src-tauri/src/windows/settings.rs,src-tauri/src/sidecar.rs` | fd11ef0, 2026-12-13 | `单 overlay 状态、原生设置窗口、Sidecar 生命周期和受控退出属于桌面宿主保护路径。` |
| L2-PATH-04 | L2 | code | `frontend/src/windows/overlay/**,frontend/src/store/settingsStore.ts,frontend/src/shared/wsClient.ts` | fd11ef0, 2026-12-13 | `字幕画布、1000 卡时间流、设置状态投影和 WebSocket 客户端属于共享 UI 与状态保护路径。` |
| L2-PATH-05 | L2 | code | `.agents/decisions/**` | fd11ef0, 2026-12-13 | `已接受 ADR 属于长期治理保护路径；新增或改写重大决策须审查其与 L1/L2 的一致性。` |
| L2-PATH-06 | L2 | code | `.github/workflows/ci.yml,.github/workflows/release.yml` | fd11ef0, 2026-12-13 | `自动测试路由和最终双平台发布边界属于高影响保护路径。` |
| L2-CMD-01 | L2 | test | `cmd:CORE_REGRESSION_CMD` | fd11ef0, 2026-12-13 | `.venv-v2/bin/python -m pytest -q tests/core_regression/` |
| L2-CMD-02 | L2 | test | `cmd:SMOKE_CMD` | fd11ef0, 2026-12-13 | `.venv-v2/bin/python scripts/smoke_e2e.py --mock` |
| L2-CMD-03 | L2 | test | `cmd:BENCH_CMD` | fd11ef0, 2026-12-13 | `.venv-v2/bin/python scripts/bench_latency.py`，最后一行必须只输出数值。 |
| L2-CMD-04 | L2 | test | `cmd:LINT_CMD` | fd11ef0, 2026-12-13 | `.venv-v2/bin/python -m ruff check app scripts tests switch_key.py && .venv-v2/bin/python -m compileall -q app server.py switch_key.py scripts tests` |
| L2-ARCH-01 | L2 | code | `app/main.py` | fd11ef0, 2026-12-13 | `FastAPI 组合根拥有配置、overlay 控制、音频与服务装配；/ws/config 必须保持被动，启动默认 realtime_enabled=false。` |
| L2-ARCH-02 | L2 | code | `app/config_store.py` | fd11ef0, 2026-12-13 | `Python 配置服务是持久业务状态事实源；默认 summary_enabled=false、overlay_immersive=false、overlay_click_through=true。` |
| L2-ARCH-03 | L2 | code | `src-tauri/src/windows/overlay.rs` | fd11ef0, 2026-12-13 | `MAX_OVERLAY_WINDOWS=1；有效穿透条件为 immersive，或 locked 与 click_through 同时为真。` |
| L2-ARCH-04 | L2 | code | `frontend/src/lib/subtitles/subtitlePipeline.ts` | fd11ef0, 2026-12-13 | `MAX_TIMELINE_ENTRIES=1000；字幕卡使用稳定 ID、source_hash 和 sent_id 维持增量更新边界。` |
| L2-ARCH-05 | L2 | code | `frontend/src/App.tsx` | fd11ef0, 2026-12-13 | `summary、settings、hud 与 monitor 路由由共享 App 组件分流；设置页只连接 /ws/config。` |
| L2-ARCH-06 | L2 | test | `tests/unit/test_contract_and_config.py,tests/unit/test_public_release_hygiene.py` | fd11ef0, 2026-12-13 | `契约、入口、发布卫生与禁止项由仓库单测持续校验；不得删除或弱化断言。` |

## L3. AI 推测与待核实假设（物理隔离，永不作为硬门禁）

| id | authority | source | anchor | last_verified | statement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| L3-01 | L3 | ai | `src-tauri/src/windows/controls.rs` | UNVERIFIED | `原生全屏投影已获用户接受并复用当前 overlay 与会话；若未来需要独立第二窗口或独立会话，仍须新的明确决策与契约更新。` |
| L3-02 | L3 | ai | `src-tauri/src/windows/` | UNVERIFIED | `Windows Stage 2 之后可能需要进一步收口平台窗口适配层，但当前不得预设新接口或迁移共享模块。` |
| L3-03 | L3 | ai | `docs/releases/archive/windows-w1-w6/` | UNVERIFIED | `旧 W1-W6 文档可能保留少量平台技术线索，但任何线索都需在当前代码与真机验证后升入 L2。` |

## 兼容基线索引

以下条目只把仓库既有测试要求的已确认基线用语保留在当前契约中，不新增或
改变 L1 语义：

- 质量顺序：P1 稳定性、可复现与数据安全 > P2 极速低延迟 > P3 Mac 悬浮体验与语义精修。
- 目标基线：Apple Silicon、macOS 13，R01-R17 按七阶段逐轮建设。
- 精选词库与线预算：R09.5、250 词、默认 4096 B、硬上限 6144 B。
- 协议与生命周期：MAX_OVERLAY_WINDOWS=1、qwen3.8* 禁顶层 turn_detection、session.finish、source_font_size。
- 桌面与交互：Tauri v2、Mimi 14 项、QuickTermBar、零 Token 计量。

## 确认边界

- UI 只留浅色青柠的视觉重写属于后续第 4 步，不因本次契约迁移而视为已实现。
- Windows Stage 1 的代码存在不等于真机验收或交付。
- 全屏投影与 Sema 品牌已由用户于 2026-12-17 明确接受；投影复用现有 overlay/会话/WebSocket，独立第二窗口或多会话仍未经授权。
- L2/L3 已按现行代码和测试填写，仍需完成交接卡、v2 安装和门禁验收。

## 证据与豁免记录

公开来源锚点遵循协作者统一规则，见
[DOCUMENT_NUMBERING_POLICY.md](../docs/DOCUMENT_NUMBERING_POLICY.md)。


- `2026-12-13 | HT-2026.12.13-107（用户运行记录） | v2 契约迁移；用户确认 L1 并修订单窗条款 | user | 本契约`
- `2026-12-13 | 本地快照提交标识已省略 | 工作流迁移前快照 | user | sema-translate-workflow-pre-v2-20261213.tar.gz`
- `2026-12-17 | HT-2026.12.17-001（用户决定） | 主线统一为 Sema，并接受复用同一 overlay/会话的原生全屏翻译投影与已有待合并功能 | user | 本契约、AGENTS.md、ADR-029`
