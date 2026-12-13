<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-DOC-20261213-083`
> - 状态：`已旧`
> - 修改日期：`2026-12-13`
> - 基线锚点：`cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7`
> - 关系：被 `docs/BASELINE_INDEX.md` 与 `docs/releases/README.md` 的当前状态口径取代；仅保留历史审计
> - 主题：Windows 后端现状与修复基线
<!-- HT-DOC-METADATA END -->

# Windows 后端现状与修复基线

- 日期：2026-12-05
- 范围：Python Sidecar、平台文件 I/O、音频、Tauri 宿主与 Windows 验证
- 当前结论：Windows 11 x64 已验证安装版、便携版、Sidecar 与 WASAPI 回环。完整跨平台发布验收仍在进行。首次审计的结论和结果保留在下文。

## 已修复

| 问题 | 修复 | 验证 |
| --- | --- | --- |
| `app/main.py` 与 `app/transcript_exporter.py` 顶层依赖 `fcntl`，Windows 导入 Sidecar 失败 | 新增 `app/platform_lock.py`：Windows 用 `msvcrt` 锁定专用锁文件首字节，POSIX 保留 `fcntl.flock`；运行态锁和会话保存共用实现 | Windows Python 3.12：导出/Sidecar/锁测试 13 项通过；完整 R17 soak 7 项通过；Sidecar lifecycle PASS |
| R17 soak 固定调用 `.venv-v2/bin/python`，且在 Windows 调用 macOS 包检查 | 改用 `sys.executable`；将 macOS bundle 检查限定为 macOS gate，Windows 不冒充该检查 | Windows R17 soak 7/7 PASS |
| 两个词库回归夹具要求 Windows 默认不可用的目录 symlink 权限 | 用临时目录复制词库 fixture | 相关原子持久化及优先级测试通过 |

## 阻断 Windows 桌面交付

| 严重度 | 现状 | 结果 |
| --- | --- | --- |
| S0 | `src-tauri/src/lib.rs` 组合根无条件装配 macOS 菜单、NSPanel、Space 观察器和 native window 控制；错误信息也按 Mac 标识 | 没有独立的 Windows 原生窗口/托盘/焦点/退出实现，现状不能证明可构建或运行 Windows 桌面宿主 |
| S0 | `src-tauri/tauri.conf.json` 使用 POSIX shell 构建命令、macOS bundle target、macOS identifier 和 `macOSPrivateApi` | 缺少完整、可执行的 Windows Tauri 配置与打包入口 |
| S0 | Sidecar 默认目录在 Rust 中固定为 `HOME/Library/Application Support`；项目和二进制名称仍带 `mac` | Windows 安装态持久化目录、安装后资源定位和原生程序发现未闭环 |
| S1 | 音频目前通过通用 `sounddevice` 输入流；loopback 主要按设备名猜测，错误提示硬编码 macOS 隐私设置/BlackHole | 未实现或验证 Windows WASAPI loopback 捕获、设备热插拔和真实回环状态；不能宣称系统音频可用 |
| S1 | 配置/导出文件通过 `chmod(0600)` 表达 Unix 权限 | Windows ACL 保密性没有被这些调用证明；密钥文件 ACL 需要单独实现和测试 |
| S1 | `tests/` 全量 Windows 执行结果为 257 passed、41 failed | 测试集混有 macOS-only shell/native/权限/窗口断言、Unix 路径和 Windows 管道读取不兼容；尚无干净的 Windows CI gate |

## 本轮验证

- Windows Python：`tests/unit/test_platform_lock.py`、`tests/unit/test_exporter.py`、`tests/unit/test_smoke_bootstrap.py`、`tests/core_regression/test_glossary_atomic_persist.py`、`tests/core_regression/test_glossary_priority.py`：19 passed。
- `tests/bench/test_soak_benchmark.py`：7 passed。Windows `process_time_ns()` 下逐条采样会量化成 0.15625ms 台阶，导致比值偶发 `1.25x`/`1.333x`；已改为对首尾各 100 条整体计时后除以 100，保留 `1.2x` 门槛。同一机器实测 `0.625/0.625ms`，比值 `1.000x`。
- `scripts/smoke_e2e.py --mock`：PASS。
- Sidecar 启动/健康/保存/关闭生命周期：PASS。
- `scripts/watchdog_gate.py --self-test`：PASS。
- Ruff（本轮修改文件）：PASS。
- 全量 Python 测试：257 passed、41 failed。全量结果不是 Windows 发布门禁；失败详情必须逐项分类，不能笼统忽略，也不能归咎于本轮跨平台锁改动。
- 未执行 Tauri Windows 编译、WebView2/Win32 验收、WASAPI 真设备验收、NSIS/便携包或 Windows 10/11 安装卸载验收。

## 首次审计提出的技术建议

实施与验收顺序以 R01–R17 七阶段和 ADR-027 为准。

1. 拆分 Tauri 组合根与平台能力：共享命令/状态接口，macOS 和 Windows 分别实现原生窗口、托盘、退出与应用数据路径；给 Windows 增加明确 config、依赖和构建目标。先让空音频的 Windows 桌面垂直切片能干净构建、启动、退出。
2. 建立平台 I/O 层：Windows 用户数据目录、ACL、原子写、进程/锁语义；删除业务模块对 OS API 的直接假设。
3. 实现并验收 WASAPI 麦克风及系统回环捕获、设备丢失恢复和状态上报。没有真实设备证据前保持能力为未验证。
4. 把测试拆为共享、macOS-only、Windows-only 三组；修复 Windows 子进程输出读取和权限断言，隔离 Unix venv、shell 与 GUI 夹具。
5. 加入 Windows x64 sidecar、Tauri、NSIS 与 portable 构建，再执行 Windows 10/11 真机安装、升级、卸载和长会话验收。

前端当前正在重构，本轮没有改动前端业务、样式或交互。

## 修复后复审（2026-12-05）

本轮按 R01–R17 的阶段顺序完成阶段一可验证的修复和诊断。验证环境为
Windows 11 x64（26200）、Python 3.12.10、Windows PowerShell 5.1。
上一节保留首次审计的观察值。本轮全量在独立检出中安装锁定依赖并构建
前端后执行，运行条件与首次审计有差异。

### 已修复并复验

| 范围 | 缺陷与验证 |
| --- | --- |
| Sidecar 进程所有权 | `app/main.py::_pid_is_alive` 过去在 Windows 上调用 `os.kill(pid, 0)`。一次性子进程实测当场退出，退出 PID 也被报为存活。Windows 分支使用 `OpenProcess(SYNCHRONIZE)` 和零等待查询状态，并释放句柄。复验时存活子进程保持运行、退出后被识别，运行态文件拒绝覆盖活的所有者。回滚副本恢复了原始哈希，并复现旧行为。 |
| 跨进程文件锁 | `app/platform_lock.py` 在 Windows 上直接锁定专用空文件首字节，同步前无需写入占位字节。含空格路径上的独立子进程实测锁持有时拒绝、解锁后立即取得。导出 JSON 和运行态锁共用该实现。 |
| R01 回滚边界 | `scripts/rollback.ps1` 以仓库路径为边界识别原生进程和 Python Sidecar。两条同名测试进程分别位于项目和相邻目录。实测停止前者、保留后者，回滚退出码为 `0`。 |
| Windows 验证器 | `validate-stage.cmd` 显式给 Windows PowerShell 5.1 传入本机模块目录，解决从 PowerShell 7 继承模块路径后 `Get-FileHash` 不可用的问题。从 PowerShell 7 启动修正版 CMD 实测 9/9 个 CASE 通过，生成报告 ZIP 和 SHA-256。 |
| 跨平台测试与 CI | Sidecar、HUD、设置页及总结页测试使用适用于 Windows 管道的有限等待；使用 stdin EOF 触发正常关闭。浏览器测试在 Windows 上可选已安装的 Chromium、Chrome 或 Edge。阶段一用 Git for Windows 的 Bash 检查每个脚本，PowerShell 解析测试兼容含空格路径。Windows CI 增加 Sidecar 回归并检查阶段门禁子命令的退出码。 |

### 本机证据

- Stage 1 Windows 契约为 **40 passed、220 subtests passed**。针对 Sidecar、锁、导出、启动握手、HUD 和脚本的组合为 **25 passed、44 subtests passed**。
- Windows 浏览器冒烟为 **3 passed**，覆盖 HUD 持久化、设置页和总结页。Mock smoke、Ruff、watchdog 自检和验证包构建器静态检查均通过。
- 上一次本机 Windows verifier 在当时的源码候选上通过 9/9。同步主分支后的候选按阶段报告重新生成对应证据。
- Python 全量为 **280 passed、20 failed、532 subtests passed**。以下清单按失败来源统计，合计 20 项。

| 失败项 | 数量 | 复审结论 |
| --- | ---: | --- |
| 文件权限断言 | 3 | Windows 实测模式值与 POSIX `0600` 不同。配置和导出 ACL 仍需 Windows 专项实现及访问权限测试。 |
| macOS 启动、打包／签名及 macOS 浏览器路径夹具 | 11 | 失败涉及 macOS 启动、目录软链接、POSIX 脚本直启、DMG 或 Mac 浏览器路径。须在对应阶段拆分平台门禁。 |
| POSIX 回滚入口 | 4 | Windows `CreateProcess` 直启 `.sh` 失败，Windows 自己的 PowerShell／CMD 回滚已通过验证器。 |
| V1 兼容夹具 | 1 | 硬编码 `.venv/bin/python`，需在 legacy 门禁中按运行环境配置。 |
| 桌面宿主 Rust 检查 | 1 | x64 MSVC `cargo check` 实际失败，见下方实测编译错误。 |

### R17 长会话计时复查

Windows 11 x64 上，`process_time_ns()` 的实测最小非零增量为
15.625 ms。即使首尾各累计 100 条，一次增量也会令 0.625 ms/条变成
0.78125 ms/条，使比值从 1.00 变为 1.25。旧测试在 10 次独立重跑中
复现 1 次。改用高分辨率墙钟后，单次样本仍会受调度波动影响。
Windows 现在采集 5 次独立的 2,000 条长会话，按配对首尾比值的中位数
判定，门槛仍为 1.2。每次运行都检查卡片和内存断言。macOS 的 CPU
计时方式和采样次数保持原样。

### 仍阻断 Windows 桌面交付

1. **S0，原生宿主。** x64 MSVC 首先报 `icons/icon.ico` 缺失。在隔离目录中加入仅供诊断的临时 ICO 后，编译进一步在 `src-tauri/src/lib.rs` 的 `tauri_plugin_single_instance` 和 `tauri_nspanel` 插件注册处报 `E0433`。原项目需要明确的 Windows 组合根、资源配置和 WebView2、Win32 焦点、托盘及受控退出验证。
2. **S0，安装态入口。** `resolve_project_root` 仍使用 macOS 应用目录；Windows 用户目录、Sidecar 二进制定位、安装升级、卸载和签名需对等实现。当前 Windows 包工作流引用了未入库的 NSIS 与便携打包脚本。
3. **S1，音频和私有数据。** 设备探测仍依赖通用输入与名称回环识别，错误提示包含 BlackHole。WASAPI 系统回环、热插拔、真实状态及 Windows ACL 等待对应轮次的实现和真机证据。
4. **阶段门禁。** 本机阶段一 PowerShell／CMD 证据已生成，远端 Runner、macOS 新候选回归、正式独立验收和用户签收待完成。ADR-027 要求阶段一最终合并后才开启下一阶段。

DeepSeek 补充复核复现了验证器模块冲突。当前代理入口的 DeepSeek
推理档位为 `high`，仓库要求的 `xhigh` 待正式验收使用。`hy4-free` 入口
未找到。Agent2API 列出了 `glm-5.3-flash`，模型调用返回 HTTP 401，要求启用
网关 Key。

## Windows 11 集成候选复审（2026-12-05）

| 范围 | 本机结果 |
| --- | --- |
| Tauri x64 | MSVC Rust 测试 33 项通过。Common Controls v6 manifest 修复了测试程序装载失败。Windows 使用独立 NSIS 配置，macOS 仍使用原有的私有菜单和窗口能力配置。 |
| Python Windows 门禁 | 早期集成候选的全量 345 通过、8 跳过、6 取消选择。平台脚本夹具和锁定 MSVC 工具链已接入 CI。 |
| 持久化与 ACL | Windows 定向覆盖保护 DACL、现存文件收紧、原子替换与目录边界。联同 WASAPI 定向测试 32 通过，系统未授予创建文件符号链接权限，相关用例跳过。 |
| 打包输入 | 发布收集脚本按版本选择 NSIS 安装器和便携 ZIP，并支持自定义 `CARGO_TARGET_DIR`。回放先后返回 1、0、1，回滚恢复基线文件哈希。Windows 构建缺少 WASAPI 依赖时会失败。 |
| 安装与数据 | 本机候选的 NSIS 和便携包均在 Windows 11 x64 26200 启动。HTTP 200、运行记录 PID 和 `LOCALAPPDATA/HARRY Translate Data` 一致。通过实际 Win32 菜单退出，进程返回 0 并清除端口／运行记录。静默卸载清除安装程序和注册表条目并保留测试用户数据。 |
| 异常退出与重启 | 便携宿主被强制终止后，两个 PyInstaller 进程都退出，无关探针进程仍存活。重启返回 HTTP 200，使用新的 PID 和实例令牌。本项覆盖已就绪宿主。 |
| WASAPI | 本机候选的打包产物内包含 `pyaudiowpatch` 和 x64 原生扩展。修正能力检测后，安装版和便携版的音频设备接口均返回 `wasapi` 和 `loopback=true`。硬件探针验证 16kHz、50ms、1600 字节帧和回环流恢复。 |

剩余受阻或待验证项包括 Windows 10 x64、物理麦克风录音、双音源及设备热插拔、升级和 SmartScreen 冷启动，以及当前候选的远程 macOS arm64 和发布门禁。此次 NSIS 测试为同机单用户安装。阶段一项目基线的已知失败、CI 结果和后续候选验收各自独立记录。

### Windows 11 真机复验与 CI 回归

2026-12-05 在 Windows 11 x64 26200 对源码 **首轮 Windows 11 复验候选** 的新构建产物完成复验。

| 项目 | 观察值 |
| --- | --- |
| NSIS 和便携版 | 两种产物均通过 HTTP 200、Sidecar PID 对照、应用数据目录、原生菜单退出与运行记录清理。NSIS 卸载清理安装文件和注册项，保留用户测试数据。 |
| 同版本覆盖安装 | **上一轮 Windows 候选** 和 **首轮 Windows 11 复验候选** 的应用版本均为 `0.2.1`。覆盖安装替换了 Sidecar 并保留测试数据，替换后健康接口和原生退出通过。 |
| 宿主就绪后被终止 | 宿主被终止后两个 Sidecar 进程均退出，无关探针存活。重启使用新 PID 和实例令牌。 |
| 打包版 WASAPI | 板载麦克风可独立打开。双路模式同时打开板载麦克风和系统回环，并产生 43 个 1600 字节的混合帧，丢帧计数为 0。测试使用回环地址作为模拟上游，仅保留诊断计数。 |
| ACL 与 R17 | CI 的 ACL 测试夹具先移除可能预存的显式 LocalSystem 条目，继续检查移除 Everyone 后仅所有者具备访问权限。保留另一项显式 LocalSystem 权限用例。R17 将耗时与内存分开测量，保留原 1.2 倍和内存门槛。 |
| 候选打包门禁 | Windows 阶段 PR 的打包依赖 Windows 契约，打包检出使用候选提交，元数据从实际检出读取 SHA。 |

源码 **首轮 Windows 11 复验候选** 的 NSIS SHA-256 为
`18cb321e40d60e5094819ec180545b5682f7ee1da09b908383cc887c4bdcb5e2`，便携 ZIP SHA-256 为
`3b66b56bbed31b0813e0bf50fecdb9f40b4f769fb530b28a1c3e21e0fa359b2c`。

还需完成 Windows 10 x64、真实设备热插拔与运行中切换默认播放端点、跨版本升级、
SmartScreen 冷启动及打包版启动极早期的 Sidecar 进程归属验证。

### Windows 11 复验与后端复审

提交 **首轮通过完整 CI 的候选** 的远端 Windows 契约、Windows 打包、macOS arm64、前端和发布卫生检查全部通过。该提交在 Windows 11 x64 `26200` 上重复验证了 NSIS 和便携启动、HTTP 200、Sidecar PID、数据目录、原生菜单退出及卸载保留测试数据。

| 真机用例 | 观察值 |
| --- | --- |
| 就绪前终止宿主 | 8/8 次在运行记录产生前终止，均未留下所属 Sidecar 或运行记录。 |
| 就绪后终止宿主 | 宿主所属的两个 Sidecar 进程退出，无关进程继续运行，重启接管旧记录。 |
| Win32 字幕窗口 | 窗口依次隐藏、显示、隐藏，实时开关状态同步。 |
| 打包版麦克风与回环 | 板载麦克风独立打开。双路产生 40 个 1600 字节混合帧，本次丢帧计数为 0，设备刷新计数为 0。 |

**首轮通过完整 CI 的候选** 的安装器 SHA-256 为 `40a9f4d2b7c81d9c032095f256a895a8ec9636c8ac1b21a04b0217227be7bdaf`，便携 ZIP SHA-256 为 `bbc7bb711aeee9be15f714a95455c18969de4b02ecedd4909af4becadb3a6ffe`。5 份原始日志和探针随同提交产物保存在本机验收包中。外层包 SHA-256 为 `46b55ebd1d263010c06b179756daf90f07281dab17b4d68312f812dbd791be5d`。

后续复审修复了失效流等待期间无法发现默认输出、同名播放端点无法区分，以及重枚举时旧 PortAudio 序号被另一麦克风占用导致误切。Windows 11 的 88 项定向音频回归、6 项发布资产及打包测试均通过，WASAPI 真实输出回环探针另通过 2 项。便携打包在替换旧 ZIP 前复开并校验四个根条目，输入不一致时保留上一份产物。后续候选需绑定自身提交、安装器与便携资产哈希重新验收。

真机仍需覆盖 Windows 10 x64、实时默认输出切换、指定麦克风断开和重新连接、跨版本升级和 SmartScreen 冷启动。Windows 11 的无硬件模拟回归不作为物理设备热插拔记录。

### 2026-12-05 安装和运行态补验

- **私有 ACL 复验候选** 的 Windows 11 x64 真机复验覆盖安装包、便携包、卸载保留数据、字幕窗显示与隐藏、初始就绪前 8 次和就绪后 1 次宿主终止。打包版双路采集产生 41 个 1600 字节混合帧，本次丢帧计数为 0。运行态端口、所有权记录、锁及自定义词库应用 Windows 私有 DACL。
- 相同提交的源码运行时通过真实默认播放端点切换。端点索引 `22 → 23 → 22`，回环流成功重建两次，系统默认播放设置恢复。验收 ZIP 包含源码探针日志、安装及便携产物和各日志哈希。ZIP SHA-256 为 `9d69b22b174c6665ddca5e1059dfd96674a42eb83abd0e6e5b7af4713c7cdd2f`。
- 独立编译的版本夹具验证了 `0.2.0 → 0.2.1` 升级。Tauri 配置单独使用时，旧版静默覆盖了新版本。加入安装前注册版本检查后，静默降级退出 `3`，注册版本及 Sidecar 文件保持原值。单独运行 Sidecar 时安装和卸载均退出 `2`，Sidecar 仍存活。停止 Sidecar 后卸载清除测试程序和注册项。
- Windows 10 x64、指定麦克风物理热插拔、卸载选框交互和 SmartScreen 冷启动尚需验收。

### Windows 11 集成复验与文件写入修复（2026-12-05）

候选 **安装器与双路采集复验候选** 在 Windows 11 x64
（26200）构建了 NSIS 和便携包。安装、启动、字幕窗显隐、原生菜单退出、
运行记录清理、卸载保留测试数据均通过。卸载确认页显示仅清理 Tauri/WebView2
缓存，选框状态实测为未选、选中、未选，以未选状态完成卸载。

- 宿主就绪前终止 8/8 通过。就绪后终止回收 2/2 个所属 Sidecar，无关进程存活，
  重启后 HTTP 返回 200，PID 与实例令牌更新。
- 打包版双路采集产生 39 个 1600 字节混合帧，本轮丢帧计数为 0。默认播放端点
  `22 → 23 → 22` 切换触发两次打包版回环刷新，测试结束恢复初始端点，Sidecar
  退出 0。禁用并恢复指定录音端点后，回到同一麦克风，`refresh_count=1`，错误清除。
- 首轮崩溃探针曾在读运行记录时收到 `EACCES`。并发文件夹具确认 Windows 上普通
  读句柄和原子替换会发生短暂冲突，前后 ACL 均符合预期。共享写入层对 `os.replace`
  的 WinError 5/32 采用有界重试，持续失败仍抛出异常。100ms 读句柄对照中，
  基线及回滚均在首次写入返回 WinError 5 并保留旧内容，修复版重试后写入新内容，
  DACL 保持私有，回滚字节哈希等于基线。持续占用仍会在重试耗尽时返回错误。定向回归 49 通过、1 跳过，另有 31
  个子测试通过。跳过项为测试机创建文件符号链接的权限限制。

NSIS SHA-256 `6de9477fdef90b5fa49083f793e15cf2b4e824ba396249b6a02cbd9436b1f0b0`。
便携 ZIP SHA-256 `bc854385804c92f8f51cd3cf2b74d16c62a75cb053b78141444ae3d875bcc15d`。
Windows 11 验收 ZIP SHA-256 `2f2ab211b631e67625f584be4189991662b5ecb34b5a909b088e598d10813fac`，
含候选资产、探针脚本和 8 份带哈希的原始日志。卸载交互和文件写入回滚记录纳入汇总证据包。本地看门狗 Gate 0–5 全部通过。独立复审核对了候选资产和 8 份运行日志的哈希。

发布验收还需要 Windows 10 x64、可拔插麦克风、启用 SmartScreen 的干净 Windows
环境及签收。当前机的 SmartScreen 策略为 Off，清理真实缓存的选框分支留在干净环境验证。

### 安装态升级与词库权限补验（2026-12-05）

Windows 11 x64（26200）使用 CI 安装包完成合成版本 `0.2.0 → 0.2.1`
升级，退出 `0`，保留数据。静默降级退出 `3`，保留注册版本、Sidecar 和数据。
Sidecar 存活时重装和卸载均退出 `2`，进程继续运行。正常卸载退出 `0`，删除注册项，
保留 HARRY 数据。被测安装器的 SHA-256 为
`cd4396ad361e1358ee6c92a645157414ebb5f111b1762ccc66048e071af714a6`。

同一候选的安装版、便携版和 WebView2 设置重启夹具均显示，运行记录锁和用户设置文件
具有私有 DACL，首次启动生成的自定义词库却继承了目录权限。
`_bootstrap_runtime_assets` 的 Windows 分支现通过共享私有原子写入创建词库，并在启动时
收紧已有词库的 DACL，保留原有字节和默认词包。源码对照和回滚均观察到新旧词库文件
缺少私有 DACL，修复版两条路径均通过。回滚后的源码哈希与基线一致。
Windows 定向回归 43 项通过，另有 23 项子测试通过。文件符号链接用例因本机
`WinError 1314` 跳过，工程虚拟环境布局用例由 CI 执行。


### WASAPI 快速切回恢复（2026-12-05）

Windows 11 打包复验时，等待每次流重建完成再切换可稳定恢复。允许在中间端点刚出现、流仍在重建时立即切回，旧版遇到多次超时。超时快照确认默认端点和回环索引均已回到原设备，PortAudio 仍报告 `-9999`，同一实例在 15 秒内既未完成本地重建，也未请求重新枚举。

`WasapiBackend._recover_until_ready` 在同一回环连续三次重开失败后请求宿主重新枚举，使用现有协调流程重置共享 PortAudio，保持麦克风的现有恢复逻辑。源码对照与回滚在三次注入失败后继续进行第四次本地重开，修复版在第三次失败后发出一次协调重枚举请求。60 项 WASAPI 和 Windows 音频运行态回归通过。
