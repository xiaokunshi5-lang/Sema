import { Minimize2, MoonStar, Minus, Square, Sun, X } from "lucide-react";
import { useEffect, useState } from "react";

const DARK_SCHEME = "(prefers-color-scheme: dark)";

function isSystemDark() {
  return typeof window.matchMedia === "function" && window.matchMedia(DARK_SCHEME).matches;
}

function readAppearanceOverride() {
  const appearance = new URLSearchParams(window.location.search).get("appearance");
  return appearance === "dark" ? true : appearance === "light" ? false : null;
}

export function useWorkspaceAppearance() {
  const [override, setOverride] = useState(readAppearanceOverride);
  const [systemDark, setSystemDark] = useState(isSystemDark);
  const dark = override ?? systemDark;

  useEffect(() => {
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (!invoke || !/Windows/i.test(navigator.userAgent)) return;
    void invoke("set_brand_appearance", { appearance: dark ? "dark" : "light" }).catch((error) => {
      console.warn("Could not update the Windows brand icon for the current appearance:", error);
    });
  }, [dark]);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(DARK_SCHEME);
    const update = (event: MediaQueryListEvent) => setSystemDark(event.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  return {
    dark,
    appearance: dark ? "dark" : "light",
    workspaceHref: (path: string) => override === null
      ? path
      : `${path}?appearance=${override ? "dark" : "light"}`,
    toggleAppearance: () => {
      const nextDark = !dark;
      const url = new URL(window.location.href);
      url.searchParams.set("appearance", nextDark ? "dark" : "light");
      window.history.replaceState(window.history.state, "", url);
      setOverride(nextDark);
    },
  };
}

export function AppearanceButton({ id, dark, onToggle }: {
  id: string;
  dark: boolean;
  onToggle: () => void;
}) {
  const Icon = dark ? Sun : MoonStar;
  return (
    <button
      type="button"
      id={id}
      className="settings-appearance"
      aria-pressed={dark}
      aria-label="夜间模式"
      title={dark ? "切换到浅色外观" : "切换到夜间外观"}
      onClick={onToggle}
    >
      <Icon size={18} aria-hidden="true" />
      <span aria-hidden="true">{dark ? "浅色外观" : "夜间模式"}</span>
    </button>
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
      /Windows/i.test(navigator.userAgent),
  );

  if (!nativeWindow) return null;
  const invoke = (command: string) => {
    void window.__TAURI_INTERNALS__?.invoke?.(command);
  };
  const toggleMaximize = () => {
    invoke("settings_window_toggle_maximize");
    setMaximized((value) => !value);
  };

  return (
    <div className="windows-titlebar" aria-label="窗口控制">
      <button
        type="button"
        className="windows-titlebar__drag"
        aria-label="拖动窗口"
        onDoubleClick={toggleMaximize}
        onMouseDown={() => invoke("settings_window_start_dragging")}
      >
        <BrandMark />
        <span>HARRY Translate</span>
      </button>
      <div className="windows-titlebar__actions">
        <button type="button" aria-label="最小化" title="最小化" onClick={() => invoke("settings_window_minimize")}><Minus size={15} /></button>
        <button type="button" aria-label={maximized ? "还原" : "最大化"} title={maximized ? "还原" : "最大化"} onClick={toggleMaximize}>{maximized ? <Minimize2 size={13} /> : <Square size={12} />}</button>
        <button type="button" className="windows-titlebar__close" aria-label="关闭窗口" title="关闭窗口" onClick={() => invoke("settings_window_close")}><X size={16} /></button>
      </div>
    </div>
  );
}
