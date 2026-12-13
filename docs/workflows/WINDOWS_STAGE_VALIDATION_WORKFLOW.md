<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-098`
> - 状态：`现行`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准
> - 主题：Windows 分阶段真机验证与协作工作流
<!-- HT-DOC-METADATA END -->

# Windows 分阶段真机验证与协作工作流

> 状态：Active
> 生效日期：2026-12-04
> 适用范围：HARRY Translate V2 Windows R01-R17
> 上位约束：用户最新指令、`AGENTS.md`、`.agents/PROJECT_CONTRACT.md`、
> `ADR-024`、`ADR-025`、`ADR-026`、`ADR-027`

## 1. 核心决策

采用两段式验证：

```text
每个阶段：短时间 Windows 重点验证
R17：干净 Windows 10/11 完整终审
```

不采用以下两种极端：

1. 17 轮全部开发完成后才第一次做 Windows 验证。
2. 每个阶段都让 verifier 重复完整验收全部功能。

目标是尽早发现高返工风险，同时把人工验证总量控制在 4 至 6.5 小时。

### 1.1 候选上传与最终集成

用户已授权在 Windows 真机验收前上传阶段候选分支、验证包和草稿 PR。
候选上传不是阶段通过、Release 或最终合并，详见 `ADR-027`。

最终集成必须同时具备：

- Mac 与当前阶段 Windows Runner 门禁。
- Windows verifier 报告。
- 独立验收。
- 文档一致。
- 无 S0/S1。
- 用户接受。

只有最终集成合并到 `main` 后，才能创建下一阶段分支。

## 2. 角色

| 角色 | 职责 | 禁止事项 |
| :--- | :--- | :--- |
| 用户 / 产品 owner | 确认范围、阶段接受、暂缓决定 | 不用“最新版”代替准确 commit |
| 实现 owner | 编码、Mac 回归、门禁、根因修复 | 不自行宣称 Windows 真机已通过 |
| version-sync owner | 文档同步、脱敏、提交、上传、PR、阶段状态 | 不在实现仍在写分支时并行修改 |
| Windows verifier | 在真实 Windows 执行验证包并回传脱敏报告 | 不改代码、不猜测根因、不读取密钥 |
| independent acceptance | 独立核对门禁和阶段证据 | 不复用未验证口径 |
| adversarial QA | 对失败案例做对抗检查 | 只写指定测试或 QA 工具 |

## 3. 单一事实来源

每个阶段必须有一个阶段卡片，放在草稿 PR 描述或固定 issue 中。
阶段卡片必须包含：

- Stage ID
- R 轮次范围
- 分支
- `source_commit`
- `docs_commit`
- `artifact_commit`
- PR 链接
- CI 状态
- 验证包名称、`artifact_sha256` 和 `report_sha256`
- `write_lock` owner、token、范围、起始 HEAD
- 本轮应验证项
- 本轮明确不应验证项
- 已知限制
- verifier 报告
- 最终状态

聊天只通知状态变化，不作为唯一证据库。
阶段卡片与聊天冲突时，立即冻结操作，先补记事实并确认，不能选择有利口径。

## 4. 状态机

正常状态：

```text
planned
  -> implementing
  -> mac-ci-running
  -> docs-syncing
  -> windows-ready
  -> windows-running
  -> windows-passed
  -> independent-acceptance
  -> user-accepted
  -> merged
  -> next-stage
```

失败状态：

```text
windows-running -> windows-blocked -> implementing -> docs-syncing
```

有 S0/S1 时不得标记 `windows-passed`。S2 可以登记为 `deferred-s2`。

## 5. 阶段时间预算

| 阶段 | 轮次 | 人工时间 | 重点 |
| :---: | :--- | ---: | :--- |
| 1 | R01-R02 | 10-15 分钟 | PowerShell/CMD、回滚、行尾、看门狗 |
| 2 | R03-R05 | 25-40 分钟 | 启动、停止、麦克风、WASAPI、端口、无黑窗 |
| 3 | R06-R07 | 20-30 分钟 | WebView2、五页签、单开关、原生设置窗 |
| 4 | R08-R09 | 20-30 分钟 | BOM、词库、文件锁、断线恢复 |
| 5 | R10-R12 | 60-90 分钟 | Win32、焦点、穿透、DPI、多屏、系统声音 |
| 6 | R13-R15 | 30-40 分钟 | 1000 卡、滚动、长文本、纠错、总结 |
| 7 | R16-R17 | 90-120 分钟 | NSIS、便携 ZIP、安装卸载、SmartScreen、长稳 |

表中是每个阶段首次验证的人工预算，不含环境准备和失败复测。失败修复
涉及跨模块、音频、窗口生命周期或安装卸载时，必须扩大回归范围。

## 6. 阶段推进条件

进入下一阶段必须同时满足：

1. 当前阶段 Mac 门禁通过。
2. Windows Runner 的当前阶段检查通过。
3. version-sync owner 完成文档同步、脱敏和上传。
4. Windows verifier 没有发现 S0/S1。
5. 阶段报告已记录结果和未验证项。
6. 独立验收通过。
7. 用户确认接受。
8. 阶段 PR 已合并到 `main`，工作树干净。
9. 下一阶段从更新后的 `main` 创建。

必须停留修复：

- S0/S1。
- commit 或验证包哈希不一致。
- 文档与代码不一致。
- 上传失败。
- 测试被跳过或证据被修改。

可登记后继续：

- S2 视觉、间距或低频边缘问题。
- 外部凭据、真实 DashScope、商业签名等待项。
- 当前环境缺少硬件、但 Release 前必须补测的项目。

所有 deferred 项必须有 owner、目标阶段和关闭条件。

## 7. 问题分级

| 等级 | 定义 | 示例 | 阻断下一阶段 |
| :---: | :--- | :--- | :---: |
| S0 | 无法启动、安装、数据损坏、安全泄漏、崩溃 | 安装后打不开、回滚删文件、密钥入库 | 是 |
| S1 | Windows 核心体验或关键状态失效 | 抢焦点、DPI 跑偏、麦克风不可用、退出残留 | 是 |
| S2 | 非阻塞视觉、文案或低频交互差异 | 间距差 2px、少见状态提示不足 | 否 |
| S3 | 改进建议 | 增加辅助诊断 | 否 |

这里的 `S0-S3` 是缺陷严重度，不得与契约中的质量优先级 `P1 > P2 > P3`
混用。任何契约性能阈值、单窗、零推流、安全或零计量硬门禁失败，不论
人工感受如何，均为阻断项。

## 8. 验证包

优先通过 GitHub Actions artifact 提供，不要求 verifier 安装 Python、
Node.js 或 Rust。

同一个阶段只保留一个 current candidate。源码 commit、artifact 或验证包
发生变化时生成新的 generation，旧 generation 立即标记 `superseded`，
不得复用旧 PASS、旧 SHA 或旧报告。

验证包的 expected SHA-256 只从阶段卡片读取，不能用包内文件自证。下载
失败记 `BLOCKED-DOWNLOAD`，删除半包后最多重试两次并重新校验；不得手工
拼包、改名或沿用缓存。

```text
windows-stage-N-validation.zip
├── validate-stage.cmd
├── validate-stage.ps1
├── WINDOWS_VALIDATION.md
├── SHA256SUMS.txt
├── BUILD-METADATA.json
├── validation-cases.json
└── app/ 或 package/
```

`validate-stage.cmd` 是唯一人工入口，自动完成：

1. 核对 commit 和 artifact 哈希。
2. 记录 Windows 版本、build、架构、WebView2。
3. 记录显示器、工作区和缩放比例。
4. 记录音频设备名称，不读取音频内容。
5. 运行当前阶段自动检查。
6. 逐项引导人工 CASE。
7. S0/S1 失败立即停止高耗时检查。
8. 生成脱敏 `validation-report.zip`。

## 9. CASE 规范

每个 CASE 必须包含：

- 唯一 ID，例如 `S5-DPI-125-01`
- 前置环境
- 操作步骤
- 预期结果
- 实际结果
- PASS/FAIL/BLOCKED
- 证据类型
- 是否 S0/S1
- 自动或人工

高风险 CASE 先执行。普通视觉 CASE 后执行。

## 10. 标准执行顺序

### 10.1 实现 owner

1. 完成当前阶段。
2. 运行 Mac 回归和门禁。
3. 建立原子本地 commit。
4. 交付 branch、commit、变更、测试和未验证项。
5. 冻结分支。

### 10.2 version-sync owner

1. 核对工作树、commit 和门禁。
2. 更新 `README.md`、`TUTORIAL.md` 和全部相关 Windows 文档。
3. 创建阶段验证包和阶段报告。
4. 运行脱敏、Markdown、秘密和路径扫描。
5. 提交文档。
6. 在自动门禁和脱敏通过后上传阶段候选分支并创建草稿 PR；
   候选上传不计为用户 Release 或最终集成。
7. 发布阶段卡片。

### 10.3 Windows verifier

1. 下载指定 PR/commit 的验证包。
2. 核对阶段卡片中的 SHA-256、artifact commit 和 source commit。
   不一致时立即停止，文件隔离，状态回 `implementing`。
3. 双击 `validate-stage.cmd`。
4. 按 CASE 回答 PASS/FAIL/BLOCKED。
5. S0/S1 后立即停止。
6. 报告留在受控渠道；公开 PR 只放白名单摘要，不放原始报告。

### 10.4 失败处理

1. verifier 停止继续测试。
2. 记录 CASE ID、实际现象和证据。
3. 实现 owner 单根因修复。
4. 运行目标测试和 Mac 回归。
5. version-sync owner 更新文档。
6. 生成新 source commit、artifact commit、artifact SHA 和 generation。
7. verifier 至少复测失败 CASE、对应自动测试、受影响高风险 CASE 和 smoke。
8. 跨模块、音频、窗口生命周期或安装卸载修复必须重跑完整阶段。
9. S0/S1 关闭、独立验收通过并经用户接受后才进入下一阶段。

## 11. 对话协作与单写者锁

同一时刻只允许一个对话修改 Git 工作树。

阶段卡的 `write_lock` 必须记录 owner、conversation ID、token、路径范围、
起始 HEAD 和时间。每次 Git 写入前核验 token 和外部提交。交接必须由发送
方释放、接收方确认，禁止默认过期或静默接管。

实现阶段：

```text
implementation owner: write lock
version-sync owner: wait
```

同步阶段：

```text
implementation owner: frozen
version-sync owner: write lock
```

真机验证阶段：

```text
version-sync owner: frozen
verifier: read-only
implementation owner: wait for result
```

禁止两个对话同时 commit、rebase、force-push 或修改同一文档。

## 12. 交接消息

```text
Stage:
Branch:
Source commit:
Docs commit:
Artifact commit:
Artifact SHA-256:
Write lock owner/token:
Changed:
Tests:
Known limits:
Requested action:
```

不发送发散讨论和未经验证的“最新版本”。

## 13. 验证请求模板

```text
阶段：Windows Stage N（RXX-RYY）
预计时间：
分支：
准确 commit：
source / docs / artifact commit：
PR：
验证包：
artifact SHA-256：
generation：
本轮只验证：
本轮不要验证：
是否需要 API Key：否
是否需要真实声卡：是/否
是否需要多屏：是/否
失败时操作：停止测试，回传 validation-report.zip
```

## 14. 验证回复模板

```text
stage:
source_commit:
artifact_commit:
artifact_sha256:
generation:
result: PASS | FAIL | BLOCKED
os:
webview2:
display_layout:
audio_devices:
passed_cases:
failed_cases:
actual_observations:
report_sha256:
```

不能只回复“可以”“不行”或“有点问题”，必须包含 CASE ID。

## 15. 减少时间的规则

1. 自动检查先于人工检查。
2. 高风险 CASE 先于视觉细节。
3. S0/S1 失败立即停止后续测试。
4. S2 记录但不阻塞下一阶段。
5. 不重复执行 Mac/CI 已通过的整套测试。
6. 小修复复测失败 CASE 和 smoke；跨模块修复扩大回归。
7. 阶段五和 R17 分配最完整设备与时间。
8. 非高风险阶段不要求多台电脑。
9. 所有验证固定准确 commit。

## 16. 安全与隐私

- 不读取、打印、复制或提交 `.env*`、API Key、凭据。
- verifier 不需要用户 API Key。
- 没有本人 Key 的真实 DashScope 测试保持“尚未验证”。
- 报告自动遮蔽用户名、主目录、私有主机和本地端口。
- 截图只包含 HARRY 窗口，不拍整个桌面。
- 不关闭 Defender、SmartScreen、防火墙或 Gatekeeper。
- 未签名包先核对 SHA-256，只对单个程序执行最小信任操作。
- 原始验证报告不提交 Git，也不直接放入公开 PR；公开区只放白名单摘要。
- 报告脱敏采用默认拒绝，覆盖用户名、主机名、SID、IP/MAC、路径、设备
  别名和命令参数。附件前执行扫描且不得打印命中值。

## 17. 阶段完成定义

阶段只有同时满足以下条件才能标记 `user-accepted`：

- commit 可追溯。
- Mac 门禁通过。
- Windows Runner 当前阶段检查通过。
- 文档与代码一致。
- 报告绑定 source/artifact commit 与哈希。
- 无 S0/S1。
- S2 和未验证项已登记。
- 独立验收通过。
- 用户接受后完成最终合并。
- 未打阶段标签、未发布 Release。

## 18. 例外

朋友暂时无时间时可以继续文档、测试准备、只读分析和无依赖设计，但不得把
未验证基础合并到 `main`，不得宣称 Windows 已通过，也不得无用户豁免跳过
S0/S1。

只有一台 Windows 电脑时：

- 阶段一至六使用同一台电脑。
- 阶段五尽量接外接显示器。
- R17 补干净 Windows 10/11 环境。

只有 Windows 11 时：

- 开发阶段先覆盖 Windows 11。
- Release 前必须补 Windows 10；若用户要修改 Windows 10 支持声明，必须
  正式修订发布支持矩阵，否则保持 `release-blocked`。

Stage 7 开始前必须指定主、备 verifier 和可用的干净 Windows 10/11 x64
主机。任一声明支持的 OS 没有真机记录时，不得进入用户最终验收。

## 19. 效率指标

每阶段记录：

- verifier 实际耗时。
- 自动 CASE 比例。
- 人工 CASE 数量。
- S0/S1/S2 数量。
- 报告到修复的时间。
- 是否完整重测。
- 文档返工次数。
- 环境不一致导致的无效报告数量。

## 20. 协调反模式

1. 只发“最新版”不发 commit。
2. 朋友测试时继续修改同一分支。
3. 上传后才补 README/Tutorial。
4. 只写“有问题”没有 CASE ID。
5. 让 verifier 重复跑 CI 已覆盖的完整测试。
6. 让 verifier 关闭全局安全软件。
7. 把未签名测试包描述成正式 Release。
8. 用 Mac 通过替代 Windows 真机通过。
9. 修复 S2 时顺手重构无关代码。
10. 同一阶段维护多个“最终版本”。
