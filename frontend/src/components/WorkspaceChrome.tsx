import { useLocale } from "../i18n/Locale";
import { Minimize2, Minus, Settings2, Square, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type PointerEvent } from "react";

// 界面固定为浅色青柠一套（2026-12-12 定版）：夜间模式、多配色、
// 左栏对比度选项已删除。旧版本地偏好在此清理，避免残留值生效。
const LEGACY_PREFERENCE_KEYS = [
  "sema.interface-appearance",
  "sema.interface-theme",
  "sema.sidebar-contrast",
];

export function useWorkspaceAppearance() {
  useEffect(() => {
    try {
      for (const key of LEGACY_PREFERENCE_KEYS) localStorage.removeItem(key);
    } catch {
      // Keep the current window usable without browser storage.
    }
  }, []);

  useEffect(() => {
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (!invoke || !/\bWindows\b/i.test(navigator.userAgent)) return;
    void invoke("set_brand_appearance", { appearance: "light" }).catch((error) => {
      console.warn("Could not update the Windows brand icon for the fixed light appearance:", error);
    });
  }, []);

  return {
    appearance: "light" as const,
    theme: "lime" as const,
    workspaceHref(path: string) {
      return path;
    },
  };
}

export function WorkspacePreferences({ compactLabel = false }: { compactLabel?: boolean }) {
  const { locale, setLocale, t } = useLocale();
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const titleId = useId();

  return (
    <>
      <button
        type="button"
        ref={trigger}
        className="settings-appearance workspace-preferences-trigger"
        aria-haspopup="dialog"
        aria-label={t("界面偏好")}
        title={t("界面偏好")}
        onClick={() => dialog.current?.showModal()}
      >
        <Settings2 size={18} aria-hidden="true" />
        <span className="workspace-preferences-trigger__label">{t("界面偏好")}</span>
        {compactLabel ? <span className="workspace-preferences-trigger__compact">{t("偏好设置")}</span> : null}
      </button>
      <dialog
        ref={dialog}
        className="workspace-preferences"
        aria-labelledby={titleId}
        onClose={() => trigger.current?.focus({ preventScroll: true })}
        onClick={(event) => {
          const bounds = event.currentTarget.getBoundingClientRect();
          if (event.target === event.currentTarget && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) {
            event.currentTarget.close();
          }
        }}
      >
        <div className="workspace-preferences__panel">
          <header className="workspace-preferences__header">
            <h2 id={titleId}>{t("界面偏好")}</h2>
            <button type="button" aria-label={t("关闭界面偏好")} onClick={() => dialog.current?.close()}>
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          <div className="workspace-preferences__body">
            <fieldset>
              <legend>{t("界面语言")}</legend>
              <div className="workspace-preferences__options">
                <label><input type="radio" name={`${titleId}-language`} checked={locale === "zh-CN"} onChange={() => setLocale("zh-CN")} /><span lang="zh-CN">简体中文</span></label>
                <label><input type="radio" name={`${titleId}-language`} checked={locale === "en"} onChange={() => setLocale("en")} /><span lang="en">English</span></label>
              </div>
            </fieldset>
          </div>
          <footer className="workspace-preferences__footer"><button type="button" onClick={() => dialog.current?.close()}>{t("完成")}</button></footer>
        </div>
      </dialog>
    </>
  );
}

export function BrandMark({ compact = false }: { compact?: boolean } = {}) {
  return (
    <span className="settings-brand__mark" aria-hidden="true" data-sema-brand-mark>
      <svg
        className="brand-mark__art"
        viewBox="0 0 64 64"
        fill="none"
        width="100%"
        height="100%"
        preserveAspectRatio="xMidYMid meet"
        shapeRendering="geometricPrecision"
        focusable="false"
      >
        <g transform="translate(1.53 1.07) scale(.23)" stroke="currentColor" strokeWidth={compact ? 12.4 : 10.5} strokeLinecap="round" strokeLinejoin="round">
          <path d="M196 17 C186 13 171 14 161 16 C150 18 136 22 125 26 C113 30 102 34 92 38 C80 44 73 50 66 58 C59 66 53 73 48 80 C43 87 39 93 35 100 C32 107 29 113 26 120 C23 127 21 134 19 140 C17 147 16 154 16 160 C16 167 16 173 16 180 C16 187 18 193 20 200 C23 210 28 222 36 223 C40 222 33 208 35 198 C37 189 42 180 50 170 C59 158 72 149 87 140 C101 131 116 120 130 112 C147 102 162 91 172 79 C182 67 189 51 193 38 C196 29 198 20 196 17 Z" />
          <path d="M194 54 C208 47 227 46 237 53 C246 61 251 79 249 98 C249 116 248 133 243 149 C237 169 226 185 211 200 C195 218 176 231 156 241 C140 248 120 255 101 255 C87 256 76 253 72 244 C74 229 82 213 94 196 C105 179 120 166 142 154 C162 144 182 132 200 116 C216 102 229 89 234 73 C237 62 231 51 222 50 C212 48 202 50 194 54 Z" />
        </g>
        <ellipse cx="134" cy="136" rx={compact ? 29.5 : 28} ry={compact ? 26.5 : 25} transform="translate(1.53 1.07) scale(.23) rotate(-38 134 136)" fill="currentColor" />
      </svg>
    </span>
  );
}

export function WindowsTitlebarControls() {
  const [maximized, setMaximized] = useState(false);
  const [nativeWindow] = useState(
    () =>
      typeof window !== "undefined" &&
      typeof window.__TAURI_INTERNALS__?.invoke === "function" &&
      /\bWindows\b/i.test(navigator.userAgent),
  );

  if (!nativeWindow) return null;

  const invoke = (command: string) => {
    void window.__TAURI_INTERNALS__?.invoke?.(command);
  };
  const toggleMaximize = () => {
    invoke("settings_window_toggle_maximize");
    setMaximized((value) => !value);
  };
  const startDragging = (event: PointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    if (event.pointerType === "touch" && event.isPrimary === false) return;
    if (event.pointerType === "touch") event.preventDefault();
    invoke("settings_window_start_dragging");
  };

  return (
    <div className="windows-titlebar" aria-label="窗口控制">
      <button
        type="button"
        className="windows-titlebar__drag"
        aria-label="拖动窗口"
        title="拖动窗口"
        onDoubleClick={toggleMaximize}
        onPointerDown={startDragging}
      >
        <BrandMark compact />
        <span>Sema</span>
      </button>
      <div className="windows-titlebar__actions">
        <button type="button" aria-label="最小化" title="最小化" onClick={() => invoke("settings_window_minimize")}>
          <Minus size={15} />
        </button>
        <button type="button" aria-label={maximized ? "还原" : "最大化"} title={maximized ? "还原" : "最大化"} onClick={toggleMaximize}>
          {maximized ? <Minimize2 size={13} /> : <Square size={12} />}
        </button>
        <button
          type="button"
          className="windows-titlebar__close"
          aria-label="关闭窗口"
          title="关闭窗口"
          onClick={() => invoke("settings_window_close")}
        >
          <X size={16} />
        </button>
      </div>
    </div>
  );
}
