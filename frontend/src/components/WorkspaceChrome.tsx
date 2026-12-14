import { useLocale } from "../i18n/Locale";
import { Minimize2, Minus, Settings2, Square, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type PointerEvent } from "react";

// 界面固定为浅色青柠一套（2026-12-12 定版）：夜间模式、多配色、
// 左栏对比度选项已删除。旧版本地偏好在此清理，避免残留值生效。
const LEGACY_PREFERENCE_KEYS = [
  "harry.interface-appearance",
  "harry.interface-theme",
  "harry.sidebar-contrast",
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

export function BrandMark() {
  return (
    <span className="settings-brand__mark" aria-hidden="true">
      <svg viewBox="0 0 32 32" fill="none" width="28" height="28">
        <path d="M5 9h13M5 14h9M5 20h17M5 25h13" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
        <path d="m22 9 5 5-5 5" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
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
      />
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
