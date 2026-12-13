# 项目工作流（v2 拖入分发包）

把这个文件夹整个复制到目标项目的根目录，并改名为 **`项目工作流`**。目录结构保持不变，Codex 和本地脚本才能沿相对路径互相找到。

## 三步接入

1. **运行安装器（需 Bash 与 Perl）**：在目标项目根目录打开 Codex 发送「帮我接入这个项目的工作流」，或直接在根目录终端运行 [安装脚本](./scripts/install_codex_workflow.sh)：

   ```bash
   bash "./项目工作流/scripts/install_codex_workflow.sh"
   ```

2. **自动接入结果**：安装器会向项目根目录的 `AGENTS.md`（若已有 `AGENTS.override.md` 则优先写入它）注入直达 [核心守则](./核心守则.md) 的 **0-Hop 入口**（已接过旧版的项目会自动平滑升级），并在缺失时通过 [建档脚本](./scripts/init_project_contract.sh) 生成 `.agents/PROJECT_CONTRACT.md` 草稿与 `.agents/workflow.config`，保留原有规则与数据。安装完成后，从该项目根目录开一个新聊天。
3. **按任务风险直接开工**：
   - **局部小改（`R0 / E1`，如改按钮圆角或文案）**：在 [核心守则](./核心守则.md) 内 **0 跳转直接完成**，无需先建基线或写交接卡，改后由 [Diff 风险检查](./scripts/diff_risk_check.sh) 静默兜底。
   - **中大型或高风险改动（`R1–R3`、`M3/M4`、建档或 UI 改造）**：按 [核心守则](./核心守则.md) 路由表**单跳（1-Hop）**打开对应专项手册；`E3` 长程任务跨聊天时，发送「接着做」即可从交接卡恢复。

## 包里有什么（18 个同步文件 + 本说明）

| 位置 | 用途 |
| :--- | :--- |
| [核心守则.md](./核心守则.md) | 0-Hop 唯一常驻入口：四态裁决格、风险×工作量查表、`M1–M4` 模式、`R0` 零仪式直通与 1-Hop 路由表 |
| [工程交付手册.md](./工程交付手册.md) | `R1–R3 / E2–E3 / M1–M2`：因果链最小集、`V0–V4` 验证梯队、双层看门狗、4 轮熔断、子代理门禁与开源依赖红线 |
| [高标攻坚手册.md](./高标攻坚手册.md) | `M3` 独立重构与 `M4` 高标攻坚 4-Gate 科学闭环（100x 提速、删半代码、属性测试、隐式不变量与锁定 Oracle） |
| [项目契约手册.md](./项目契约手册.md)、[项目契约模板.md](./项目契约模板.md) | `L1` 用户规范 / `L2` 代码实测 / `L3` AI 推测三级认知契约建档、过时刷新与冲突裁决 |
| [UI工程与审美手册.md](./UI工程与审美手册.md) | 视觉设计系统、全局 Theme Token（`R2`）边界与可选微交互接入说明 |
| [任务交接卡模板.md](./任务交接卡模板.md)、[本地交接](./本地交接/) | `E3` 长程交接卡模板（≤40 行）；优先存 `.agents/TASK_CARD.md`，`.agents` 受写保护或非 Git 目录时落入 `项目工作流/本地交接/TASK_CARD.md` |
| [scripts](./scripts/) | `contract_check.sh`、`diff_risk_check.sh`、`capture_baseline.sh`、`watchdog_gate.sh`、`fix_attempt.sh`、`init_project_contract.sh`、`install_codex_workflow.sh`、`task_card.sh`、`rollback.sh`、`ui_tactile_kit.js` |

## Git 项目与普通目录说明

- **Git 代码项目（推荐用于 `R2/R3/M4`）**：先和 Agent 确认 `.agents/PROJECT_CONTRACT.md` 中的 `L1` 底线与 `L2` 保护路径/锚点，在 `.agents/workflow.config` 填写真实命令，再运行 `bash "./项目工作流/scripts/contract_check.sh" --require` 与 `bash "./项目工作流/scripts/capture_baseline.sh" --strict`。
- **普通非 Git 文件夹**：同样可用；跳过 Git Diff 与锚点过时对比，交接卡与排障日志保存在 [本地交接](./本地交接/)，回退使用目录快照，最终交付诚实标为 `PARTIAL`（永不伪报 `PASS`）。
- **命令与回滚提示**：门禁会执行 `.agents/workflow.config` 里配置的本地命令；执行任何回滚前必先用 `rollback.sh <target> --dry-run` 预览影响清单并获确认。

Codex 会在新会话启动时自动读取项目指令，说明见 [Codex 官方文档](https://learn.chatgpt.com/docs/agent-configuration/agents-md)。
