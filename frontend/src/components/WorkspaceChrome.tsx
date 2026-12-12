import { useLocale, type Message } from "../i18n/Locale";
import { Check, Minimize2, Minus, Settings2, Square, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

const DARK_SCHEME = "(prefers-color-scheme: dark)";
const MODE_KEY = "harry.interface-appearance";
const THEME_KEY = "harry.interface-theme";
const SIDEBAR_CONTRAST_KEY = "harry.sidebar-contrast";

const MODES = [
  { id: "system", label: "跟随系统" },
  { id: "light", label: "浅色外观" },
  { id: "dark", label: "夜间模式" },
] as const satisfies ReadonlyArray<{ id: string; label: Message }>;

const SIDEBAR_CONTRAST_OPTIONS = [
  { id: "contrast", label: "对比侧栏" },
  { id: "integrated", label: "同色侧栏" },
] as const satisfies ReadonlyArray<{ id: string; label: Message }>;

const THEME_GROUPS = [
  { label: "绿色系", themes: [{ id: "lime", label: "青柠" }, { id: "pine", label: "松绿" }] },
  { label: "中性色", themes: [{ id: "graphite", label: "石墨" }] },
  { label: "冷色系", themes: [{ id: "ice", label: "冰蓝" }, { id: "prism", label: "虹彩玻璃" }] },
] as const satisfies ReadonlyArray<{ label: Message; themes: ReadonlyArray<{ id: string; label: Message }> }>;

type SidebarContrast = typeof SIDEBAR_CONTRAST_OPTIONS[number]["id"];

type Mode = typeof MODES[number]["id"];
type Theme = typeof THEME_GROUPS[number]["themes"][number]["id"];

function parseMode(value: string | null): Mode | undefined {
  return MODES.find(({ id }) => id === value)?.id;
}

function parseSidebarContrast(value: string | null): SidebarContrast | undefined {
  return SIDEBAR_CONTRAST_OPTIONS.find(({ id }) => id === value)?.id;
}

function parseTheme(value: string | null): Theme | undefined {
  for (const group of THEME_GROUPS) {
    const theme = group.themes.find(({ id }) => id === value);
    if (theme) return theme.id;
  }
  return undefined;
}

function initialPreference<T>(query: string, key: string, parse: (value: string | null) => T | undefined, fallback: T): T {
  const fromUrl = parse(new URLSearchParams(window.location.search).get(query));
  if (fromUrl) return fromUrl;
  try {
    return parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function storePreference(query: string, key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Keep the current window usable without browser storage.
  }
  const url = new URL(window.location.href);
  if (url.searchParams.has(query)) {
    url.searchParams.set(query, value);
    window.history.replaceState(window.history.state, "", url);
  }
}

export function useWorkspaceAppearance() {
  const [mode, setMode] = useState(() => initialPreference("appearance", MODE_KEY, parseMode, "system"));
  const [theme, setTheme] = useState(() => initialPreference("theme", THEME_KEY, parseTheme, "lime"));
  const [sidebarContrast, setSidebarContrast] = useState(() =>
    initialPreference("sidebarContrast", SIDEBAR_CONTRAST_KEY, parseSidebarContrast, "contrast"),
  );
  const [systemDark, setSystemDark] = useState(() => window.matchMedia?.(DARK_SCHEME)?.matches ?? false);
  const appearance = mode === "system" ? (systemDark ? "dark" : "light") : mode;

  useEffect(() => {
    const media = window.matchMedia?.(DARK_SCHEME);
    if (!media) return;
    const update = () => setSystemDark(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (!invoke || !/\bWindows\b/i.test(navigator.userAgent)) return;
    void invoke("set_brand_appearance", { appearance }).catch((error) => {
      console.warn("Could not update the Windows brand icon for the current appearance:", error);
    });
  }, [appearance]);

  useEffect(() => {
    const update = (event: StorageEvent) => {
      const query = new URLSearchParams(window.location.search);
      if (event.key === MODE_KEY && !parseMode(query.get("appearance"))) setMode(parseMode(event.newValue) ?? "system");
      if (event.key === THEME_KEY && !parseTheme(query.get("theme"))) setTheme(parseTheme(event.newValue) ?? "lime");
      if (event.key === SIDEBAR_CONTRAST_KEY && !parseSidebarContrast(query.get("sidebarContrast"))) {
        setSidebarContrast(parseSidebarContrast(event.newValue) ?? "contrast");
      }
    };
    window.addEventListener("storage", update);
    return () => window.removeEventListener("storage", update);
  }, []);

  return {
    mode, theme, appearance, sidebarContrast,
    chooseMode(next: Mode) {
      setMode(next);
      storePreference("appearance", MODE_KEY, next);
    },
    chooseTheme(next: Theme) {
      setTheme(next);
      storePreference("theme", THEME_KEY, next);
    },
    chooseSidebarContrast(next: SidebarContrast) {
      setSidebarContrast(next);
      storePreference("sidebarContrast", SIDEBAR_CONTRAST_KEY, next);
    },
    workspaceHref(path: string) {
      const query = new URLSearchParams(window.location.search);
      const next = new URLSearchParams();
      if (parseMode(query.get("appearance"))) next.set("appearance", mode);
      if (parseTheme(query.get("theme"))) next.set("theme", theme);
      if (parseSidebarContrast(query.get("sidebarContrast"))) next.set("sidebarContrast", sidebarContrast);
      return next.size ? `${path}?${next}` : path;
    },
  };
}

export function WorkspacePreferences({ preferences, showSidebarContrast = false }: {
  preferences: ReturnType<typeof useWorkspaceAppearance>;
  showSidebarContrast?: boolean;
}) {
  const { locale, setLocale, t } = useLocale();
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const { mode, appearance, theme, sidebarContrast, chooseMode, chooseTheme, chooseSidebarContrast } = preferences;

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
        {showSidebarContrast ? <span className="workspace-preferences-trigger__compact">{t("偏好设置")}</span> : null}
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
            <fieldset>
              <legend>{t("深浅模式")}</legend>
              <div className="workspace-preferences__options">
                {MODES.map(({ id, label }) => (
                  <label key={id}><input type="radio" name={`${titleId}-mode`} checked={mode === id} onChange={() => chooseMode(id)} /><span>{t(label)}</span></label>
                ))}
              </div>
            </fieldset>
            {showSidebarContrast && (
              <fieldset>
                <legend>{t("左栏对比度")}</legend>
                <div className="workspace-preferences__options">
                  {SIDEBAR_CONTRAST_OPTIONS.map(({ id, label }) => (
                    <label key={id}>
                      <input
                        type="radio"
                        name={`${titleId}-sidebar-contrast`}
                        checked={sidebarContrast === id}
                        onChange={() => chooseSidebarContrast(id)}
                      />
                      <span>{t(label)}</span>
                    </label>
                  ))}
                </div>
              </fieldset>
            )}
            <fieldset className="workspace-preferences__themes" data-preview-appearance={appearance}>
              <legend>{t("主题色系")}</legend>
              {THEME_GROUPS.map((group) => (
                <div key={group.label} className="workspace-preferences__family">
                  <h3>{t(group.label)}</h3>
                  <div className="workspace-preferences__swatches">
                    {group.themes.map(({ id, label }) => (
                      <label className="workspace-preferences__theme" key={id}>
                        <input type="radio" name={`${titleId}-theme`} checked={theme === id} onChange={() => chooseTheme(id)} />
                        <span className="workspace-preferences__tile">
                          <span aria-hidden="true" className="workspace-preferences__sample" data-theme-sample={id}><i /><b /></span>
                          <span className="workspace-preferences__name">{t(label)}<Check size={15} aria-hidden="true" /></span>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              ))}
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
