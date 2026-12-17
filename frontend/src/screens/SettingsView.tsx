import { useLocale, type Message } from "../i18n/Locale";
import {
  BookOpenText,
  Captions,
  CheckCircle2,
  Download,
  MonitorPlay,
  Gauge,
  LoaderCircle,
  LogOut,
  Mic2,
  SlidersHorizontal,
  Wifi,
  WifiOff,
} from "lucide-react";
import * as Tabs from "@radix-ui/react-tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  BrandMark,
  WindowsTitlebarControls,
  WorkspacePreferences,
  useWorkspaceAppearance,
} from "../components/WorkspaceChrome";
import { AudioLanguagePanel } from "../components/settings/AudioLanguagePanel";
import { AccountControl } from "../components/settings/AccountControl";
import {
  Select,
  SettingsField,
  SettingsSection,
  Toggle,
} from "../components/settings/Controls";
import { GeneralDiagnosticsPanel } from "../components/settings/GeneralDiagnosticsPanel";
import { GlossaryInsightsPanel } from "../components/settings/GlossaryInsightsPanel";
import { PreviewStage } from "../components/settings/PreviewStage";
import { ProvidersPanel } from "../components/settings/ProvidersPanel";
import { SettingsSplitHandle, useSettingsSplit } from "../components/settings/SettingsSplit";
import { SubtitlePanel } from "../components/settings/SubtitlePanel";
import { LanguageStatusCapsule } from "../components/status/LanguageStatusCapsule";
import {
  isTauriRuntime,
  listenTauriEvent,
  tauriInvoke,
} from "../lib/backendBridge";
import {
  getConfig,
  getOverlayStatus,
  getLatestSession,
  getSessionExportUrl,
  hideOverlay,
  isOverlayRealtimeActive,
  launchOverlay,
} from "../shared/apiClient";
import type {
  EngineEvent,
  OverlayControlResponse,
  OverlayStatus,
} from "../shared/types";
import { ChannelSocket, type SocketPhase } from "../shared/wsClient";
import {
  transcriptSessionRecorder,
  type SessionExportFormat,
} from "../shared/wsClient";
import { useSettingsStore } from "../store/settingsStore";
import { useAccountStore } from "../store/accountStore";
import { IS_ACCOUNT_EDITION } from "../shared/buildEdition";

type TabId = "providers" | "audio" | "subtitles" | "glossary" | "general";

interface ProjectionMonitor {
  id: string;
  name: string;
  width: number;
  height: number;
  scaleFactor: number;
  primary: boolean;
}

interface ProjectionStatus {
  active: boolean;
  monitorId: string | null;
  fontScale: number;
}

const PROJECTION_SCALES = [1, 1.25, 1.5, 2, 2.5] as const;

function storedProjectionScale(): number {
  try {
    const stored = Number(localStorage.getItem("harry.projection.fontScale"));
    if ((PROJECTION_SCALES as readonly number[]).includes(stored)) return stored;
  } catch {
    // Keep the default when browser storage is unavailable.
  }
  return 1;
}

function storedProjectionMonitor(): string {
  try {
    return localStorage.getItem("harry.projection.monitorId") || "";
  } catch {
    return "";
  }
}

const TABS: Array<{
  id: TabId;
  label: Message;
  compactLabel: Message;
  icon: typeof SlidersHorizontal;
}> = [
  { id: "providers", label: "模型与服务", compactLabel: "模型", icon: SlidersHorizontal },
  { id: "audio", label: "声音与语言", compactLabel: "声音", icon: Mic2 },
  { id: "subtitles", label: "字幕与外观", compactLabel: "字幕", icon: Captions },
  { id: "glossary", label: "热词与总结", compactLabel: "热词", icon: BookOpenText },
  { id: "general", label: "通用与诊断", compactLabel: "通用", icon: Gauge },
];

// Settings only subscribes to the passive /ws/config feed, never /ws/main.
const CONFIG_SOCKET_CHANNEL = "config";
const DEFAULT_BROWSER_FALLBACK_URL = "/hud?fallback=browser";
const INITIAL_OVERLAY_STATUS: OverlayStatus = {
  running: false,
  visible: false,
  realtime_enabled: false,
  stop_error: null,
  registered: false,
  binary_available: false,
  fallback: null,
  control_url: null,
};

type BrowserFallbackHost = {
  open: (
    url?: string | URL,
    target?: string,
    features?: string,
  ) => Window | null;
  location: { assign: (url: string) => void };
};

export function configSyncOptions(
  event: Pick<
    EngineEvent,
    "needs_setup" | "key_mask" | "aidge_credentials"
  >,
): {
  needsSetup?: boolean;
  keyMask?: string;
  aidgeCredentials?: NonNullable<EngineEvent["aidge_credentials"]>;
} {
  const options: {
    needsSetup?: boolean;
    keyMask?: string;
    aidgeCredentials?: NonNullable<EngineEvent["aidge_credentials"]>;
  } = {
    needsSetup: event.needs_setup,
    keyMask: event.key_mask,
  };
  if (event.aidge_credentials) {
    options.aidgeCredentials = event.aidge_credentials;
  }
  return options;
}

export function fallbackUrlForLaunch(
  result: Pick<OverlayControlResponse, "action" | "fallback_url">,
): string | null {
  if (result.action !== "browser_fallback") return null;
  return result.fallback_url || DEFAULT_BROWSER_FALLBACK_URL;
}

export function openBrowserFallback(
  url: string,
  browserWindow?: BrowserFallbackHost,
): "new_tab" | "same_tab" | "unavailable" {
  const targetWindow =
    browserWindow ||
    (typeof window === "undefined"
      ? null
      : (window as unknown as BrowserFallbackHost));
  if (!targetWindow) return "unavailable";
  const opened = targetWindow.open(url, "sema-translate-browser-fallback");
  if (opened) {
    try {
      opened.opener = null;
      opened.focus();
    } catch {
      // The window is already usable even if opener hardening is unavailable.
    }
    return "new_tab";
  }
  try {
    targetWindow.location.assign(url);
    return "same_tab";
  } catch {
    return "unavailable";
  }
}

const COMPACT_SETTINGS = "(max-width: 520px)";

function useCompactSettings() {
  const [compact, setCompact] = useState(() => window.matchMedia?.(COMPACT_SETTINGS)?.matches ?? false);
  useEffect(() => {
    const media = window.matchMedia?.(COMPACT_SETTINGS);
    if (!media) return;
    const update = () => setCompact(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, []);
  return compact;
}

export function SettingsView() {
  const { t } = useLocale();
  const accountKeyLabel = useAccountStore(
    (state) => state.session?.credential?.label || "",
  );
  const accountKeyMask = useAccountStore(
    (state) => state.session?.credential?.key_mask || "",
  );
  const accountCredentialProvider = useAccountStore(
    (state) => state.session?.credential?.provider || "",
  );
  const preferences = useWorkspaceAppearance();
  const { appearance, theme, workspaceHref } = preferences;
  const sidebar = useSettingsSplit("sidebar");
  const preview = useSettingsSplit("preview");
  const [previewChoices, setPreviewChoices] = useState<Partial<Record<TabId, boolean>>>({});
  const [activeTab, setActiveTab] = useState<TabId>("providers");
  const compact = useCompactSettings();
  const previewOpen = previewChoices[activeTab] ?? (activeTab === "subtitles" && !compact);
  const nativeRuntime = isTauriRuntime();
  const [overlayStatus, setOverlayStatus] = useState<OverlayStatus>(
    INITIAL_OVERLAY_STATUS,
  );
  const [overlayAction, setOverlayAction] = useState<"launch" | "hide" | null>(
    null,
  );
  const [overlayError, setOverlayError] = useState("");
  const [auxiliaryError, setAuxiliaryError] = useState("");
  const [projectionMonitors, setProjectionMonitors] = useState<ProjectionMonitor[]>([]);
  const [projectionMonitorId, setProjectionMonitorId] = useState(storedProjectionMonitor);
  const [projectionFontScale, setProjectionFontScale] = useState(storedProjectionScale);
  const [projectionActive, setProjectionActive] = useState(false);
  const [projectionBusy, setProjectionBusy] = useState(false);
  const [projectionError, setProjectionError] = useState("");
  const [appQuitBusy, setAppQuitBusy] = useState(false);
  const [appQuitError, setAppQuitError] = useState("");
  const [configSocketPhase, setConfigSocketPhase] =
    useState<SocketPhase>("idle");
  const [liveMainEngine, setLiveMainEngine] = useState<EngineEvent | null>(null);
  const [latestSessionId, setLatestSessionId] = useState<string | null>(null);
  const [exportMessage, setExportMessage] = useState("");
  const initialized = useRef(false);
  const mountedRef = useRef(true);
  const overlayBusyRef = useRef(false);
  const overlayStatusRequestId = useRef(0);
  const {
    status,
    saveState,
    error,
    config,
    draft,
    catalog,
    health,
    testState,
    testResult,
    init,
    flush,
    applyImmediate,
    syncExternalSettings,
    saveSecret,
    saveAlibabaSecret,
    runConnectionTest,
  } = useSettingsStore();
  const realtimeActive = isOverlayRealtimeActive(overlayStatus);

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    void init();
  }, [init]);

  const refreshOverlayStatus =
    useCallback(async (): Promise<OverlayStatus | null> => {
      const requestId = ++overlayStatusRequestId.current;
      try {
        const nextStatus = await getOverlayStatus();
        if (
          mountedRef.current &&
          requestId === overlayStatusRequestId.current
        ) {
          setOverlayStatus((current) => ({ ...current, ...nextStatus }));
        }
        return nextStatus;
      } catch {
        return null;
      }
    }, []);

  useEffect(() => {
    mountedRef.current = true;
    void refreshOverlayStatus();
    return () => {
      mountedRef.current = false;
    };
  }, [refreshOverlayStatus]);

  const refreshProjectionState = useCallback(async () => {
    if (!nativeRuntime) return;
    try {
      const [monitorsResponse, projectionResponse] = await Promise.all([
        tauriInvoke<ProjectionMonitor[]>("overlay_list_projection_monitors"),
        tauriInvoke<ProjectionStatus>("overlay_get_projection_state"),
      ]);
      const monitors = Array.isArray(monitorsResponse) ? monitorsResponse : [];
      const projection =
        projectionResponse && typeof projectionResponse === "object"
          ? projectionResponse
          : { active: false, monitorId: null, fontScale: 1 };
      setProjectionMonitors(monitors);
      setProjectionActive(projection.active);
      if (projection.active) setProjectionFontScale(projection.fontScale);
      if (
        projection.active &&
        projection.monitorId &&
        monitors.some((monitor) => monitor.id === projection.monitorId)
      ) {
        setProjectionMonitorId(projection.monitorId);
      } else {
        setProjectionMonitorId((current) =>
          monitors.some((monitor) => monitor.id === current)
            ? current
            : monitors.find((monitor) => monitor.primary)?.id || monitors[0]?.id || "",
        );
      }
      setProjectionError("");
    } catch (requestError) {
      setProjectionError(
        requestError instanceof Error
          ? requestError.message
          : t("无法读取显示器信息"),
      );
    }
  }, [nativeRuntime, t]);

  useEffect(() => {
    if (!nativeRuntime) return;
    void refreshProjectionState();
    let active = true;
    let dispose: () => void = () => undefined;
    void listenTauriEvent<ProjectionStatus>("overlay-projection-changed", (projection) => {
      if (!active) return;
      setProjectionActive(projection.active);
      setProjectionFontScale(projection.fontScale);
      if (projection.monitorId) setProjectionMonitorId(projection.monitorId);
    })
      .then((off) => {
        if (!active) off();
        else dispose = off;
      })
      .catch(() => undefined);
    const refreshOnFocus = () => void refreshProjectionState();
    window.addEventListener("focus", refreshOnFocus);
    return () => {
      active = false;
      dispose();
      window.removeEventListener("focus", refreshOnFocus);
    };
  }, [nativeRuntime, refreshProjectionState]);

  useEffect(() => {
    const refreshWhenActive = () => {
      if (overlayBusyRef.current) return;
      if (
        document.visibilityState === "visible" ||
        document.hasFocus()
      ) {
        void refreshOverlayStatus();
      }
    };
    window.addEventListener("focus", refreshWhenActive);
    document.addEventListener("visibilitychange", refreshWhenActive);
    return () => {
      window.removeEventListener("focus", refreshWhenActive);
      document.removeEventListener("visibilitychange", refreshWhenActive);
    };
  }, [refreshOverlayStatus]);

  useEffect(() => {
    let active = true;
    getLatestSession()
      .then((result) => {
        if (active) setLatestSessionId(result.session?.id || null);
      })
      .catch(() => {
        // Export remains available for the current recorder when the API is unavailable.
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const socket = new ChannelSocket(CONFIG_SOCKET_CHANNEL, {
      onPhase: setConfigSocketPhase,
      onEvent: (event) => {
        if (event.type === "config_updated" && event.settings) {
          syncExternalSettings(event.settings, configSyncOptions(event));
        }
        if (
          event.type === "overlay_status" &&
          event.overlay &&
          !overlayBusyRef.current
        ) {
          overlayStatusRequestId.current += 1;
          setOverlayStatus((current) => ({ ...current, ...event.overlay }));
          setOverlayError("");
        }
      },
    });
    socket.connect();
    return () => socket.close();
  }, [syncExternalSettings]);

  useEffect(() => {
    const configured = config?.engine_states?.main;
    if (configured) setLiveMainEngine(configured);
  }, [config?.engine_states?.main]);

  useEffect(() => {
    if (!realtimeActive) return;
    let active = true;
    const refreshEngine = async () => {
      try {
        const latest = await getConfig();
        if (active) setLiveMainEngine(latest.engine_states?.main ?? null);
      } catch {
        // Keep the last observed state; overlay status remains authoritative.
      }
    };
    void refreshEngine();
    const timer = window.setInterval(() => void refreshEngine(), 750);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [realtimeActive]);

  if (status === "loading" || status === "idle") {
    return (
      <main className="settings-loading workspace-theme" data-appearance={appearance} data-theme={theme}>
        <LoaderCircle size={24} className="spin" />
        <span>{t("正在读取本地配置")}</span>
      </main>
    );
  }

  if (status === "error" || !draft) {
    return (
      <main className="settings-loading workspace-theme" data-appearance={appearance} data-theme={theme}>
        <strong>{t("配置读取失败")}</strong>
        <span>{error || "request_failed"}</span>
        <button type="button" className="settings-button" onClick={() => void init()}>{t("重试")}</button>
      </main>
    );
  }

  const needsSetup = config?.needs_setup ?? true;
  const apiKeyMask =
    config?.account_managed && accountKeyMask
      ? accountKeyMask
      : config?.api_key_masked || config?.key_mask || "";
  const activeLabel = t((TABS.find((tab) => tab.id === activeTab) ?? TABS[0]).label);
  const mainEngine = liveMainEngine ?? config?.engine_states?.main;
  const overlayBusy = overlayAction !== null;
  const isRealtimeOn = realtimeActive;
  const overlayStateText = overlayBusy
    ? t("正在切换…")
    : isRealtimeOn
      ? t("实时翻译已开启")
      : needsSetup
        ? t("配置密钥后可开启实时翻译")
        : overlayStatus.visible
          ? t("实时翻译已关闭，悬浮窗仍可见")
          : t("已待机（悬浮窗已隐藏）");

  const waitForAuthoritativeStatus = async (
    expectedEnabled: boolean,
    allowStarting: boolean,
  ): Promise<OverlayStatus | null> => {
    const attempts = allowStarting ? 13 : 1;
    let latest: OverlayStatus | null = null;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      latest = await refreshOverlayStatus();
      if (!latest) return null;
      const confirmed = expectedEnabled
        ? isOverlayRealtimeActive(latest)
        : latest.visible !== true && latest.realtime_enabled === false;
      if (confirmed || attempt === attempts - 1) return latest;
      await new Promise<void>((resolve) => {
        window.setTimeout(resolve, 150);
      });
    }
    return latest;
  };

  const toggleRealtimeTranslation = async (nextEnabled: boolean) => {
    if (overlayBusyRef.current) return;
    if (needsSetup) {
      setOverlayError(t("配置密钥后才可开启实时翻译"));
      return;
    }

    overlayBusyRef.current = true;
    setOverlayAction(nextEnabled ? "launch" : "hide");
    setOverlayError("");
    try {
      const result = nextEnabled ? await launchOverlay() : await hideOverlay();
      const browserFallbackUrl = nextEnabled
        ? fallbackUrlForLaunch(result)
        : null;
      if (result.ok === false) {
        const current = await refreshOverlayStatus();
        const truthDetail =
          current === null
            ? ""
            : isOverlayRealtimeActive(current)
              ? t("；服务端当前为开启状态")
              : current.visible
                ? t("；悬浮窗仍可见")
                : t("；服务端仍为关闭状态");
        const stopDetail = current?.stop_error
          ? t("；停止错误：{0}", current.stop_error)
          : "";
        setOverlayError(
          t("{0}实时翻译失败：{1}{2}{3}", nextEnabled ? "开启" : "关闭", result.message || "实时翻译切换未完成", truthDetail, stopDetail),
        );
        return;
      }

      if (browserFallbackUrl) {
        const opened = openBrowserFallback(browserFallbackUrl);
        await refreshOverlayStatus();
        setOverlayError(
          opened === "new_tab"
            ? t("原生壳不可用，已打开浏览器辅助大屏；实时翻译开关未开启")
            : opened === "same_tab"
              ? t("原生壳不可用，已切换到浏览器辅助大屏；实时翻译开关未开启")
              : t("浏览器拦截了辅助窗口，请使用“浏览器大屏（辅助）”链接"),
        );
        return;
      }

      const current = await waitForAuthoritativeStatus(
        nextEnabled,
        nextEnabled && result.action === "starting",
      );
      if (!current) {
        throw new Error(t("无法读取实时翻译真实状态"));
      }
      const confirmed = nextEnabled
        ? isOverlayRealtimeActive(current)
        : current.visible !== true && current.realtime_enabled === false;
      if (!confirmed) {
        setOverlayError(
          nextEnabled
            ? t("实时翻译未能开启，开关仍保持后端真实状态")
            : t("实时翻译未能完全关闭，请检查悬浮窗与音频状态"),
        );
      }
    } catch (requestError) {
      const current = await refreshOverlayStatus();
      const truthDetail =
        current === null
          ? t("；无法确认服务端状态")
          : isOverlayRealtimeActive(current)
            ? t("；服务端当前为开启状态")
            : current.visible
              ? t("；悬浮窗仍可见")
              : t("；已回退到关闭状态");
      const message =
        requestError instanceof Error
          ? requestError.message
          : t("请求失败");
      const stopDetail = current?.stop_error
        ? t("；停止错误：{0}", current.stop_error)
        : "";
      setOverlayError(
        t("{0}实时翻译失败：{1}{2}{3}", t(nextEnabled ? "开启" : "关闭"), message, truthDetail, stopDetail),
      );
    } finally {
      overlayBusyRef.current = false;
      setOverlayAction(null);
    }
  };
  const syncTitle =
    saveState === "error"
      ? error || t("实时同步失败")
      : saveState === "saving"
        ? t("正在实时同步设置")
        : saveState === "saved"
          ? t("已同步")
          : t("自动同步已连接");
  const syncDetail =
    saveState === "saving"
      ? t("正在合并连续操作并串行写入本机配置。")
      : saveState === "saved"
        ? t("更改已推送到控制台与原生悬浮窗。")
        : saveState === "error"
          ? t("本地草稿已保留，可继续操作后重试同步。")
          : t("开关、选项与滑块会自动同步，无需手动保存。");
  const socketConnected = configSocketPhase === "open";
  const syncStatus = (
    <div className="settings-sync" data-state={saveState} data-connected={socketConnected}>
      <span className="settings-sync__status" role="status" aria-describedby="settings-sync-help">
        {saveState === "error" ? <WifiOff size={15} /> : saveState === "saving" ? (
          <LoaderCircle size={15} className="spin" />
        ) : socketConnected ? <CheckCircle2 size={15} /> : <Wifi size={15} />}
        {saveState === "idle" && !socketConnected ? t("正在连接实时配置") : syncTitle}
      </span>
      <span id="settings-sync-help" className="sr-only">{syncDetail}</span>
      {saveState === "error" ? (
        <button type="button" className="settings-button settings-savebar__retry" onClick={flush}>{t("重试同步")}</button>
      ) : null}
    </div>
  );
  const exportSessionId =
    transcriptSessionRecorder.count > 0
      ? transcriptSessionRecorder.currentSessionId
      : latestSessionId;

  const downloadSession = async (format: SessionExportFormat) => {
    if (!exportSessionId) {
      setExportMessage(t("还没有可导出的会话"));
      return;
    }
    try {
      const url = await getSessionExportUrl(exportSessionId, format);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.rel = "noopener";
      anchor.click();
      setExportMessage(t("已准备下载 {0} 文件", format.toUpperCase()));
    } catch (requestError) {
      setExportMessage(
        requestError instanceof Error ? requestError.message : t("导出失败"),
      );
    }
  };

  const openAuxiliaryMonitor = async () => {
    setAuxiliaryError("");
    try {
      await tauriInvoke("open_auxiliary_monitor_in_browser");
    } catch (requestError) {
      setAuxiliaryError(
        requestError instanceof Error
          ? requestError.message
          : t("无法打开浏览器辅助大屏"),
      );
    }
  };

  const updateProjectionFontScale = async (value: string) => {
    const scale = Number(value);
    if (!(PROJECTION_SCALES as readonly number[]).includes(scale)) return;
    setProjectionFontScale(scale);
    try {
      localStorage.setItem("harry.projection.fontScale", String(scale));
    } catch {
      // The active projection can still use this value for the current run.
    }
    if (!nativeRuntime) return;
    try {
      const projection = await tauriInvoke<ProjectionStatus>(
        "overlay_set_projection_font_scale",
        { scale },
      );
      setProjectionActive(projection.active);
    } catch (requestError) {
      setProjectionError(
        requestError instanceof Error
          ? requestError.message
          : t("无法更新投屏字号"),
      );
    }
  };

  const updateProjectionMonitor = async (monitorId: string) => {
    setProjectionMonitorId(monitorId);
    try {
      localStorage.setItem("harry.projection.monitorId", monitorId);
    } catch {
      // The selection remains active for the current settings window.
    }
    if (!projectionActive || projectionBusy) return;
    setProjectionBusy(true);
    setProjectionError("");
    try {
      const projection = await tauriInvoke<ProjectionStatus>(
        "overlay_enter_projection",
        { monitorId, fontScale: projectionFontScale },
      );
      setProjectionActive(projection.active);
    } catch (requestError) {
      setProjectionError(
        requestError instanceof Error
          ? requestError.message
          : t("投屏模式切换失败"),
      );
      void refreshProjectionState();
    } finally {
      setProjectionBusy(false);
    }
  };

  const toggleProjection = async () => {
    if (projectionBusy) return;
    setProjectionBusy(true);
    setProjectionError("");
    try {
      const projection = projectionActive
        ? await tauriInvoke<ProjectionStatus>("overlay_exit_projection")
        : await tauriInvoke<ProjectionStatus>("overlay_enter_projection", {
            monitorId: projectionMonitorId,
            fontScale: projectionFontScale,
          });
      setProjectionActive(projection.active);
      setProjectionFontScale(projection.fontScale);
      if (projection.monitorId) setProjectionMonitorId(projection.monitorId);
    } catch (requestError) {
      setProjectionError(
        requestError instanceof Error
          ? requestError.message
          : t("投屏模式切换失败"),
      );
      void refreshProjectionState();
    } finally {
      setProjectionBusy(false);
    }
  };

  const quitApplication = async () => {
    if (appQuitBusy) return;
    const confirmed = window.confirm(
      t("退出 Sema？实时翻译将立即停止，本地服务也会关闭。"),
    );
    if (!confirmed) return;
    setAppQuitBusy(true);
    setAppQuitError("");
    try {
      await tauriInvoke("app_quit");
    } catch (requestError) {
      setAppQuitBusy(false);
      setAppQuitError(
        requestError instanceof Error ? requestError.message : t("退出请求失败"),
      );
    }
  };

  const isWindows = health?.audio_backend === "wasapi" || /\bWindows\b/i.test(navigator.userAgent);

  return (
    <Tabs.Root
      className="settings-tabs-root"
      value={activeTab}
      onValueChange={(value) => setActiveTab(value as TabId)}
    >
    <main
      className="settings-shell workspace-theme"
      data-appearance={appearance}
      data-theme={theme}
      data-build-edition={IS_ACCOUNT_EDITION ? "account" : "local_key"}
      style={sidebar.style}
    >
      <aside className="settings-sidebar" id="settings-sidebar">
        <div className="settings-brand" aria-label="Sema">
          <BrandMark />
          <span>
            <strong>Sema</strong>
            <small>{t("AI 同声传译")}</small>
          </span>
        </div>

        <Tabs.List className="settings-nav" aria-label={t("配置中心")}>
          {TABS.map((tab) => {
            const Icon = tab.icon;
            return (
              <Tabs.Trigger
                key={tab.id}
                value={tab.id}
                aria-label={t(tab.label)}
                title={t(tab.label)}
                className={activeTab === tab.id ? "is-selected" : ""}
              >
                <Icon size={18} aria-hidden="true" />
                <strong className="settings-nav__label">{t(tab.label)}</strong>
                <strong className="settings-nav__compact-label">{t(tab.compactLabel)}</strong>
              </Tabs.Trigger>
            );
          })}
        </Tabs.List>

        {IS_ACCOUNT_EDITION ? <AccountControl /> : null}
        <div className="settings-sidebar__preferences">
          <WorkspacePreferences compactLabel />
        </div>
        {nativeRuntime && !isWindows ? (
          <div className="settings-sidebar__footer settings-sidebar__footer--native">
            <div className="settings-native-exit">
              <button
                type="button"
                className="settings-native-exit__button"
                disabled={appQuitBusy}
                aria-busy={appQuitBusy || undefined}
                aria-describedby="settings-native-exit-help"
                onClick={() => void quitApplication()}
              >
                <LogOut size={14} />
                {appQuitBusy ? t("正在退出…") : t("退出应用")}
              </button>
              <small id="settings-native-exit-help">{t("停止实时翻译并关闭本地服务")}</small>
              {appQuitError ? (
                <small role="alert" className="settings-native-exit__error">
                  {appQuitError}
                </small>
              ) : null}
            </div>
          </div>
        ) : null}
      </aside>
      <SettingsSplitHandle split="sidebar" handle={sidebar.handle} />

      <section className="settings-content">
        <WindowsTitlebarControls />
        <header className="settings-topbar">
          <div className="settings-topbar__title">
            <h1>{activeLabel}</h1>
          </div>
          <div className="settings-realtime-actions">
            <div className="settings-realtime-switch">
              <span className="settings-realtime-switch__copy">
                <span className="settings-realtime-switch__heading">
                  <strong>{t("实时翻译")}</strong>
                  <span className="settings-topbar__status">
                    <span className="settings-engine-pill">
                      <LanguageStatusCapsule
                        compact
                        engineState={mainEngine?.state || "idle"}
                        healthStatus={mainEngine?.health_status || mainEngine?.state || "idle"}
                        reason={mainEngine?.reason || (needsSetup ? "needs_setup" : "")}
                        backoffSeconds={mainEngine?.backoff_seconds}
                        reconnectAttempt={mainEngine?.reconnect_attempt}
                        needsSetup={needsSetup}
                      />
                    </span>
                  </span>
                </span>
                <small
                  id="realtime-switch-state"
                  aria-live="polite"
                >
                  {overlayStateText}
                </small>
              </span>
              <Toggle
                id="realtime-translation-switch"
                checked={isRealtimeOn}
                disabled={needsSetup || overlayBusy}
                busy={overlayBusy}
                label={t("实时翻译")}
                ariaDescribedBy={
                  overlayError
                    ? "realtime-switch-state realtime-switch-error"
                    : "realtime-switch-state"
                }
                className="settings-realtime-switch__toggle"
                onChange={(nextEnabled) => {
                  void toggleRealtimeTranslation(nextEnabled);
                }}
              />
            </div>
          </div>
          <div className="settings-auxiliary-action">
            {nativeRuntime ? (
              <button
                type="button"
                className="settings-back settings-back--auxiliary"
                onClick={() => void openAuxiliaryMonitor()}
              >
                <MonitorPlay size={18} aria-hidden="true" />{t("浏览器大屏")}</button>
            ) : (
              <a href={workspaceHref("/")} className="settings-back settings-back--auxiliary">
                <MonitorPlay size={18} aria-hidden="true" />{t("浏览器大屏")}</a>
            )}
          </div>
        </header>
        <div className="settings-realtime-feedback">
          {auxiliaryError ? (
            <small role="alert" className="settings-action-feedback settings-action-feedback--error">
              {auxiliaryError}
            </small>
          ) : null}
          {overlayError ? (
            <small
              id="realtime-switch-error"
              role="alert"
              className="settings-action-feedback settings-action-feedback--error"
            >
              {overlayError}
            </small>
          ) : null}
        </div>

        <div className="settings-scroll">
          <div className="settings-workspace" data-tab={activeTab} data-preview-open={previewOpen} style={preview.style}>
            <div className="settings-preview-actions">
              <button
                type="button"
                className="settings-button settings-button--quiet"
                aria-expanded={previewOpen}
                aria-controls="settings-preview"
                onClick={() => setPreviewChoices((previous) => ({ ...previous, [activeTab]: !previewOpen }))}
              >
                <Captions size={16} aria-hidden="true" />
                {t(previewOpen ? "收起字幕预览" : "预览字幕")}
              </button>
            </div>
            <div className="settings-main-column">
              <Tabs.Content
                value={activeTab}
                className="settings-panel"
                aria-label={activeLabel}
              >
                {activeTab === "providers" ? (
                  <ProvidersPanel
                    headerAction={syncStatus}
                    draft={draft}
                    catalog={catalog}
                    apiKeyMask={apiKeyMask}
                    aidgeCredentials={config?.aidge_credentials ?? null}
                    needsSetup={needsSetup}
                    saveState={saveState}
                    error={error}
                    testState={testState}
                    testResult={testResult}
                    onImmediate={applyImmediate}
                    onSaveSecret={saveSecret}
                    onSaveAlibabaSecret={saveAlibabaSecret}
                    onTest={runConnectionTest}
                    accountManaged={
                      IS_ACCOUNT_EDITION && config?.account_managed === true
                    }
                    accountKeyLabel={accountKeyLabel}
                    accountCredentialProvider={accountCredentialProvider}
                  />
                ) : null}
                {activeTab === "audio" ? (
                  <AudioLanguagePanel
                    headerAction={syncStatus}
                    draft={draft}
                    catalog={catalog}
                    health={health}
                    onImmediate={applyImmediate}
                    onExternalSettings={syncExternalSettings}
                    isWindows={isWindows}
                  />
                ) : null}
                {activeTab === "subtitles" ? (
                  <>
                    <SubtitlePanel headerAction={syncStatus} draft={draft} onImmediate={applyImmediate} />
                    {nativeRuntime ? (
                      <SettingsSection title={t("原生全屏投屏")}>
                        <SettingsField label={t("投屏屏幕")} help={t("显示器分辨率与系统缩放") }>
                          <Select
                            value={projectionMonitorId}
                            onChange={(value) => void updateProjectionMonitor(value)}
                            disabled={projectionBusy || projectionMonitors.length === 0}
                            ariaLabel={t("投屏屏幕")}
                          >
                            {projectionMonitors.length === 0 ? (
                              <option value="">{t("没有可用显示器")}</option>
                            ) : projectionMonitors.map((monitor) => (
                              <option key={monitor.id} value={monitor.id}>
                                {t("显示器 {0} · {1} × {2} · {3}%", monitor.name, monitor.width, monitor.height, Math.round(monitor.scaleFactor * 100))}
                                {monitor.primary ? ` · ${t("主显示器")}` : ""}
                              </option>
                            ))}
                          </Select>
                        </SettingsField>
                        <SettingsField label={t("投屏字号倍率")} help={t("按显示距离调整字幕大小") }>
                          <Select
                            value={projectionFontScale}
                            onChange={(value) => void updateProjectionFontScale(value)}
                            disabled={projectionBusy}
                            ariaLabel={t("投屏字号倍率")}
                          >
                            {PROJECTION_SCALES.map((scale) => (
                              <option key={scale} value={scale}>
                                {t("{0} 倍", scale)}
                              </option>
                            ))}
                          </Select>
                        </SettingsField>
                        <div className="settings-field">
                          <span className="settings-field__copy">
                            <strong>{t("投屏控制")}</strong>
                          </span>
                          <span className="settings-field__control">
                            <button
                              type="button"
                              className="settings-button settings-button--quiet"
                              disabled={projectionBusy || (!projectionActive && !projectionMonitorId)}
                              onClick={() => void toggleProjection()}
                            >
                              {projectionBusy
                                ? t("正在切换…")
                                : projectionActive
                                  ? t("退出投屏")
                                  : t("开始投屏")}
                            </button>
                          </span>
                        </div>
                        {projectionError ? (
                          <small role="alert" className="settings-action-feedback settings-action-feedback--error">
                            {projectionError}
                          </small>
                        ) : null}
                      </SettingsSection>
                    ) : null}
                  </>
                ) : null}
                {activeTab === "glossary" ? (
                  <GlossaryInsightsPanel
                    headerAction={syncStatus}
                    draft={draft}
                    onImmediate={applyImmediate}
                  />
                ) : null}
                {activeTab === "general" ? (
                  <>
                    <GeneralDiagnosticsPanel headerAction={syncStatus} health={health} needsSetup={needsSetup} />
                    <div className="settings-export">
                      <div>
                        <strong>{t("会话导出")}</strong>
                        <small>{t("仅导出当前唯一主会话，不包含 Token 或费用字段。")}</small>
                      </div>
                      <div className="settings-export__actions">
                        {(["md", "srt", "json"] as const).map((format) => (
                          <button
                            key={format}
                            type="button"
                            className="settings-button settings-button--quiet"
                            disabled={!exportSessionId}
                            onClick={() => void downloadSession(format)}
                          >
                            <Download size={15} />
                            {format.toUpperCase()}
                          </button>
                        ))}
                      </div>
                      {exportMessage ? (
                        <small className="settings-action-feedback" aria-live="polite">
                          {exportMessage}
                        </small>
                      ) : null}
                    </div>
                  </>
                ) : null}
              </Tabs.Content>
            </div>
            {previewOpen ? <SettingsSplitHandle split="preview" handle={preview.handle} /> : null}
            <aside id="settings-preview" className="settings-preview-rail" aria-label={t("字幕预览")} hidden={!previewOpen}>
              {previewOpen ? <PreviewStage draft={draft} needsSetup={needsSetup} /> : null}
            </aside>
          </div>
        </div>


      </section>
    </main>
    </Tabs.Root>
  );
}
