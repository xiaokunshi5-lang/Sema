# UI 工程与审美手册（1-Hop 专项）

> **1-Hop 按需加载**：仅当任务涉及 UI/UX 设计、组件架构、全局 Theme Token / 共享原语改造（触及即升 **`R2`**），或借鉴开源 UI 组件时，从 [核心守则.md](核心守则.md) 单跳进入本手册。
> **R0 零跳转分流**：局部单点样式微调（如改 1 个按钮圆角/间距/文案，`<=3` 叶子文件且不碰全局 Token/共享原语）属 **`R0`**，留在 `核心守则.md` 0-Hop 闭环，无需加载本手册。

## 1. 需求对齐与审美边界（向深做透，不向宽扩项）

- **契约与主性能优先**：先核 `.agents/PROJECT_CONTRACT.md` 的 `L1`（第一要义、`P1 > P2 > P3`）与 `L2-PATH-*`（全局 Token/共享组件路径命中即升 `R2`）。与 `P1`、性能预算或既有设计系统冲突的装饰性规则一律裁剪。
- **按风险复述对齐**：改前用自己的话复述视觉目标、改动页面/组件边界、保持不变区域与验收标准（`R1` 4 行紧凑对齐；`R2+` 强制确认门）。
- **模糊视觉词先拆解**：遇“现代 / 高级 / 丝滑 / 克制”等主观词，先拆成可验证维度（字阶层级、留白比例、1px 边框细腻度、动效时长与幅度）再实施。
- **用户决策权与专家补全**：视觉风格、布局重构范围、是否启用交互音效由用户拍板；AI 从专家视角补齐语义标签、`aria-*`、`:focus-visible` 焦点环、响应式断点与 `prefers-reduced-motion` 降级，**禁私自增删业务功能**。

## 2. 视觉工程与动效物理标尺

- **去 AI 廉价感与克制美学**：优先沿用项目现有 Design Token；拒绝堆砌霓虹渐变、无意义发光与大面积重模糊，靠字阶对比、稳定间距尺度、`1px` 微边框与呼吸留白建立秩序。
- **GPU 合成层与原生优先**：动效仅操作 `transform` 与 `opacity`，严禁对 `width`/`height`/`top`/`left`/`margin`/`padding` 做高频重排动画；优先原生 Web API（`<dialog>`、`@starting-style`、CSS 变量、单 `<div>` 指示器），禁为常规交互引入重型 JS 动画包。
- **时序与曲线标尺**：
  - 曲线：`--ease-out-snappy: cubic-bezier(0.16, 1, 0.3, 1)`（急停缓出）、`--ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1)`（轻弹过冲）、`--ease-in-out-soft: cubic-bezier(0.4, 0, 0.2, 1)`。
  - 时长：离散状态过渡 `100ms–260ms`（按压 `:active` 统一 `120ms`，主按钮 `scale(0.97)` / 大卡片 `0.99` / 小图标 `0.94`，次级按钮 `0.98`）；浮层从 `scale(0.95)` 起步（禁从 `0` 缩放），入场 `<= 300ms`。异步按钮点击锁定 `disabled` 与 `min-width` 防宽度抖动。
  - **显式豁免**：单次悬浮微光扫过（`600ms` `110deg`）、异步旋转器（`650ms linear`）与高危长按确认填充（`800ms linear`，中途松手 `150ms` 归零）；禁无豁免的 `500ms+` 拖沓过渡或无限装饰性循环动画。

## 3. 触感 CSS 候选配方（优先继承项目 Token，按需采纳）

```css
:root {
  --ui-surface: #18181b; --ui-border: rgba(255, 255, 255, 0.14);
  --ui-text: #fafafa; --ui-text-muted: #a1a1aa;
  --ui-primary: #3b82f6; --ui-danger: #ef4444; --ui-success: #10b981;
  --ui-radius: 10px; --ui-press-duration: 120ms;
  --ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1);
  --ease-out-snappy: cubic-bezier(0.16, 1, 0.3, 1);
  --ease-in-out-soft: cubic-bezier(0.4, 0, 0.2, 1);
}
.agy-btn {
  position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  padding: 10px 18px; min-height: 40px; font-size: 14px; font-weight: 500; cursor: pointer; overflow: hidden;
  color: var(--ui-text); background: var(--ui-surface); border: 1px solid var(--ui-border); border-radius: var(--ui-radius);
  transition: transform var(--ui-press-duration) var(--ease-out-snappy), opacity var(--ui-press-duration) var(--ease-out-snappy),
              background-color 150ms var(--ease-in-out-soft), border-color 150ms var(--ease-in-out-soft);
}
.agy-btn-primary { background: linear-gradient(180deg, #3b82f6 0%, #2563eb 100%); border-color: rgba(255, 255, 255, 0.2); }
.agy-btn-primary:hover:not(:disabled) { transform: translateY(-1px); }
.agy-btn:active:not(:disabled) { transform: scale(0.97); }
.agy-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.agy-btn-primary::after {
  content: ""; position: absolute; inset: 0; transform: translateX(-100%);
  background: linear-gradient(110deg, transparent 25%, rgba(255, 255, 255, 0.28) 50%, transparent 75%);
  transition: transform 600ms var(--ease-out-snappy);
}
.agy-btn-primary:hover:not(:disabled)::after { transform: translateX(100%); }
.agy-btn-secondary { background: transparent; color: var(--ui-text-muted); }
.agy-btn-secondary:hover:not(:disabled) { background: rgba(255, 255, 255, 0.06); border-color: rgba(255, 255, 255, 0.28); color: var(--ui-text); }
.agy-btn-secondary:active:not(:disabled) { transform: scale(0.98); }
.agy-btn-danger-hold { border-color: rgba(239, 68, 68, 0.4); color: #fca5a5; }
.agy-btn-danger-hold::before {
  content: ""; position: absolute; inset: 0; background: rgba(239, 68, 68, 0.35);
  transform: scaleX(0); transform-origin: left center; transition: transform 150ms var(--ease-out-snappy);
}
.agy-btn-danger-hold.is-holding::before { transform: scaleX(1); transition: transform 800ms linear; }
.agy-toggle { /* role="switch" + aria-checked */
  --thumb-x: 0px; position: relative; width: 44px; height: 24px; padding: 2px;
  background: #27272a; border: 1px solid var(--ui-border); border-radius: 999px; cursor: pointer;
  transition: background-color 180ms var(--ease-in-out-soft);
}
.agy-toggle[aria-checked="true"], .agy-toggle.is-on { --thumb-x: 20px; background: var(--ui-success); }
.agy-toggle-thumb {
  display: block; width: 18px; height: 18px; background: #ffffff; border-radius: 50%;
  transform: translateX(var(--thumb-x)); transition: transform 220ms var(--ease-spring);
}
.agy-toggle:active .agy-toggle-thumb { transform: translateX(var(--thumb-x)) scaleX(1.08); }
.agy-spinner {
  width: 16px; height: 16px; border: 2px solid rgba(255, 255, 255, 0.25);
  border-top-color: currentColor; border-radius: 50%; animation: agy-spin 650ms linear infinite;
}
@keyframes agy-spin { to { transform: rotate(360deg); } }
@keyframes agy-shake-x { 0%, 100% { transform: translateX(0); } 20% { transform: translateX(-4px); } 45% { transform: translateX(4px); } 70% { transform: translateX(-2px); } 85% { transform: translateX(2px); } }
.is-error-shake { animation: agy-shake-x 180ms var(--ease-out-snappy); border-color: var(--ui-danger) !important; }
:where(button, a, input, select, textarea, [tabindex]):focus-visible { outline: 2px solid var(--ui-primary); outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; } }
```

## 4. 默认禁音与 `ui_tactile_kit.js`（Opt-In Only）

- **默认锁死 `'disabled'`**：使用 [ui_tactile_kit.js](scripts/ui_tactile_kit.js) 时默认保持 `'disabled'`。声学敏感项目（`audio_sensitive`、ASR/同传、录音、音视频通话、媒体播放、专注写作）**永久禁音**，不询问、不挂载音频逻辑。
- **按需授权约束**：非敏感项目须由用户决定模式（`disabled`[默认] / `subtle`[仅开关与成败] / `immersive`）并通过用户手势开关切换。开启后硬约束：零外部 `.mp3/.wav/.ogg` 文件（仅 Web Audio API 实时合成）、按压/浮层绑 `pointerdown`（禁 `click`）、音频包络 `<= 0.35 * 视觉时长`、滚动/打字/悬停/轮询严禁发声。

```html
<button class="agy-btn agy-btn-primary" data-ui-sound="click">保存</button>
<button id="sound-toggle" class="agy-btn agy-btn-secondary" type="button" aria-pressed="false">提示音</button>
<script type="module">
  import { uiSound, bindDeclarativeUISounds } from './项目工作流/scripts/ui_tactile_kit.js'; // 若已复制到业务源码目录请改为对应路径
  bindDeclarativeUISounds(document); // 初始化保持 'disabled'
  document.getElementById('sound-toggle')?.addEventListener('click', (e) => {
    const on = uiSound.mode === 'disabled';
    uiSound.setMode(on ? 'subtle' : 'disabled');
    e.currentTarget.setAttribute('aria-pressed', String(on));
  });
</script>
```

## 5. 开源 UI 借鉴：内联 SPDX 与依赖卫生（无二次跳转）

- **复用五阶（剥壳取核）**：项目既有 UI/Token → 原生 Web/CSS 能力 → 现有 Lockfile 依赖 → `<=50` 行零依赖实现 → **用户明确批准后**引入外部包（只抽轻量 HTML/CSS 片段，禁装黑盒动画巨包）。
- **候选采风核验提示**：`Shadcn/ui`、`Ibelick`、`Magic UI`、`Easings.net`、`CSS-Loaders` 多为 `MIT`；`21st.dev`、`Uiverse.io`、`Motion Primitives`（区分免费/Pro）、`Animista` 须逐组件核验许可，**严禁把站点整体误作统一许可**。
- **SPDX 矩阵与防幻觉包（Slopsquatting）**：
  - 允许：`MIT`/`Apache-2.0`/`BSD-2/3-Clause`/`ISC`/`0BSD`（留 Copyright 与 `Apache-2.0` `NOTICE`）；条件隔离：`MPL-2.0`/`LGPL`（仅独立包/隔离文件，禁混入闭源核心）；默认禁入：`AGPL-3.0`/`SSPL`/`Commons Clause`/无 `LICENSE` 仓库（`GPL` 仅限兼容 GPL 宿主）。
  - 新包必在官方注册表（如 npm）逐字核名防抢注，跑 `npm audit` / `osv-scanner` 确认零未修高危 CVE，并锁定 Lockfile 精确版本；复制 `>10` 行外部代码必留溯源头（`Source URL / Commit/Ver / License / Copyright / Modifications`）。

## 6. UI 四项检查与诚实交付

- **四项核查（按改动范围裁剪，未适用标 `[不适用]`）**：① 状态与无障碍（`:hover/:active/:focus-visible/:disabled`、`aria-*`、`prefers-reduced-motion`、无溢出/裁切）；② GPU 合成层与合规溯源（仅 `transform/opacity`、无未授权重包）；③ 时序规范与显式豁免；④ 默认禁音与声画约束。
- **机械门禁与诚实裁决**：改后先运行 `bash "./项目工作流/scripts/diff_risk_check.sh" --declared <R0|R1|R2>`（触及全局 Token/共享原语退 **`110`** 时立即升 **`R2`** 并补齐基线与洁净室对抗）；`R1+` 运行 `bash "./项目工作流/scripts/watchdog_gate.sh" --risk <R1|R2> --mode <M1|M2|M3> [--repro-cmd "<cmd>"]`（`R2` 下 `M1/M2` 必填 `--repro-cmd`，`M3` 可选）。缺失浏览器/真机实测或仅静态目检时，裁决最高为 **`PARTIAL`**（永不报 `PASS`），交付须列清裁决、最终 `Risk/Effort/Mode`、实测证据与未验证缺口。
