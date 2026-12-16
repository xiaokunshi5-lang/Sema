import {
  BookOpenText,
  Captions,
  CheckCircle2,
  Download,
  MonitorPlay,
  PictureInPicture2,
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
import type { CSSProperties, KeyboardEvent, PointerEvent } from "react";
import { AppearanceButton, BrandMark, WindowsTitlebarControls, useWorkspaceAppearance } from "../components/WorkspaceChrome";
import { AudioLanguagePanel } from "../components/settings/AudioLanguagePanel";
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
import { SubtitlePanel } from "../components/settings/SubtitlePanel";
import { LanguageStatusCapsule } from "../components/status/LanguageStatusCapsule";
import {
  isTauriRuntime,
  listenTauriEvent,
  resolveApiUrl,
  tauriInvoke,
} from "../lib/backendBridge";
import {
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

type TabId =
  | "subtitles"
  | "audio"
  | "providers"
  | "glossary"
  | "export"
  | "general";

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

type ProjectionCatalogState = "loading" | "empty" | "ready" | "error";

type RealtimeEngineEvent = EngineEvent & {
  channel_id?: string;
};

type RealtimeEnginePhase =
  | "idle"
  | "connecting"
  | "ready"
  | "reconnecting"
  | "error"
  | "stopping";

const PROJECTION_SCALES = [1, 1.25, 1.5, 2, 2.5] as const;
const FAST_HEALTH_PATH = "/api/health?fast=true";
const FAST_HEALTH_TIMEOUT_MS = 2_000;
const OVERLAY_CONTROL_TIMEOUT_MS = 8_000;
const OVERLAY_STATUS_TIMEOUT_MS = 2_000;
const OVERLAY_START_WAIT_MS = 8_000;
const OVERLAY_STOP_WAIT_MS = 4_000;
const OVERLAY_WAIT_STEP_MS = 250;
const HEALTH_POLL_IDLE_MS = 5_000;
const HEALTH_POLL_ACTIVE_MS = 3_000;
const HEALTH_POLL_TRANSITION_MS = 1_500;
const HEALTH_POLL_DISCONNECTED_MS = 2_000;
const ENGINE_ERROR_STATES = new Set([
  "error",
  "failed",
  "auth_error",
  "quota_error",
  "closed",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function firstString(...values: unknown[]): string {
  for (const value of values) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

function finiteNumberOrUndefined(value: unknown): number | undefined {
  if (typeof value !== "number" || !Number.isFinite(value)) return undefined;
  return value;
}

function normalizeEngineToken(value: unknown): string {
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

function extractMainEngineEvent(
  value: unknown,
  fallbackChannel = "",
): RealtimeEngineEvent | null {
  if (!isRecord(value)) return null;
  const nested = isRecord(value.engine_state) ? value.engine_state : null;
  const source =
    nested && typeof nested.state === "string" ? nested : value;
  const state = normalizeEngineToken(source.state);
  if (!state) return null;
  const channel = firstString(
    source.channel,
    source.channel_id,
    source.window_id,
    value.channel,
    value.channel_id,
    value.window_id,
    fallbackChannel,
  ).toLowerCase();
  if (channel && channel !== "main") return null;
  const healthStatus =
    normalizeEngineToken(source.health_status ?? source.healthStatus) || state;
  const event: RealtimeEngineEvent = {
    type: "engine_state",
    state,
    health_status: healthStatus,
    reason: firstString(source.reason),
  };
  if (source.corpus_suspended === true) event.corpus_suspended = true;
  const reconnectAttempt = finiteNumberOrUndefined(source.reconnect_attempt);
  if (reconnectAttempt !== undefined) {
    event.reconnect_attempt = reconnectAttempt;
  }
  const backoffSeconds = finiteNumberOrUndefined(source.backoff_seconds);
  if (backoffSeconds !== undefined) event.backoff_seconds = backoffSeconds;
  if (channel) event.channel = channel;
  const channelId = firstString(source.channel_id, value.channel_id);
  if (channelId) event.channel_id = channelId;
  return event;
}

function engineEventsEqual(
  current: EngineEvent | null,
  next: RealtimeEngineEvent | null,
): boolean {
  if (current === next) return true;
  if (!current || !next) return false;
  return (
    normalizeEngineToken(current.state) === normalizeEngineToken(next.state) &&
    normalizeEngineToken(current.health_status) ===
      normalizeEngineToken(next.health_status) &&
    firstString(current.reason) === firstString(next.reason) &&
    (current.reconnect_attempt ?? -1) === (next.reconnect_attempt ?? -1) &&
    (current.backoff_seconds ?? -1) === (next.backoff_seconds ?? -1) &&
    Boolean(current.corpus_suspended) === Boolean(next.corpus_suspended)
  );
}

function enginePhaseFor(event: EngineEvent | null): RealtimeEnginePhase {
  const state = normalizeEngineToken(event?.state);
  const healthStatus = normalizeEngineToken(event?.health_status);
  if (ENGINE_ERROR_STATES.has(state)) return "error";
  if (state === "stopping") return "stopping";
  if (state === "reconnecting") return "reconnecting";
  if (state === "connecting") return "connecting";
  if (state === "ready" || healthStatus === "connected") return "ready";
  if (healthStatus.includes("reconnecting")) return "reconnecting";
  if (healthStatus.includes("error") || healthStatus === "failed") {
    return "error";
  }
  return "idle";
}

function engineStatusDetail(
  event: EngineEvent | null,
  phase: RealtimeEnginePhase,
): string {
  if (!event) return "";
  const state = normalizeEngineToken(event.state);
  const reason = firstString(event.reason);
  if (phase === "error") {
    const labels: Record<string, string> = {
      auth_error: "鉴权失败",
      quota_error: "限流或额度异常",
      closed: "连接已关闭",
      error: "连接失败",
      failed: "连接失败",
    };
    const label = labels[state] || (state ? `连接异常（${state}）` : "连接失败");
    const detail =
      reason && reason !== state
        ? `：${reason}`
        : !labels[state] && state
          ? `（${state}）`
          : "";
    return `${label}${detail}`;
  }
  if (phase === "reconnecting") {
    const attempt =
      typeof event.reconnect_attempt === "number" &&
      event.reconnect_attempt > 0
        ? `第 ${event.reconnect_attempt} 次`
        : "";
    const backoff =
      typeof event.backoff_seconds === "number" && event.backoff_seconds > 0
        ? `${event.backoff_seconds.toFixed(1)}s 后重试`
        : "";
    const reasonDetail =
      reason && reason !== "reconnecting" && reason !== state
        ? `（${reason}）`
        : "";
    const details = [attempt, backoff].filter(Boolean).join(" · ");
    return `重连中${details ? ` · ${details}` : ""}${
      !details ? reasonDetail : ""
    }`;
  }
  return "";
}

function formatRequestError(error: unknown, fallback = "请求失败"): string {
  if (error instanceof Error) {
    const code = firstString((error as Error & { code?: unknown }).code);
    const message = firstString(error.message);
    if (message && code && message !== code && !message.includes(code)) {
      return `${message}（${code}）`;
    }
    return message || code || fallback;
  }
  if (isRecord(error)) {
    const code = firstString(error.code);
    const message = firstString(error.message);
    const status = finiteNumberOrUndefined(error.status);
    if (message && code && message !== code && !message.includes(code)) {
      return `${message}（${code}）`;
    }
    if (message) return message;
    if (code) return code;
    if (status) return `HTTP ${status}`;
  }
  if (typeof error === "string" && error.trim()) return error.trim();
  return fallback;
}

function withRequestTimeout<T>(
  promise: Promise<T>,
  timeoutMs: number,
  code: string,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      reject(new Error(code));
    }, timeoutMs);
    promise.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        window.clearTimeout(timer);
        reject(error);
      },
    );
  });
}

async function fetchFastMainEngineState(): Promise<RealtimeEngineEvent | null> {
  const url = await resolveApiUrl(FAST_HEALTH_PATH);
  const controller = new AbortController();
  const timeout = window.setTimeout(() => {
    controller.abort();
  }, FAST_HEALTH_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: controller.signal,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) throw new Error(`health_http_${response.status}`);
    if (!isRecord(payload)) return null;
    const engineStates = isRecord(payload.engine_states)
      ? payload.engine_states
      : null;
    return (
      extractMainEngineEvent(engineStates?.main, "main") ||
      extractMainEngineEvent(payload.engine_state, "main")
    );
  } finally {
    window.clearTimeout(timeout);
  }
}

function normalizeProjectionMonitors(value: unknown): ProjectionMonitor[] | null {
  if (!Array.isArray(value)) return null;
  const monitors: ProjectionMonitor[] = [];
  for (const item of value) {
    if (typeof item !== "object" || item === null) continue;
    const candidate = item as Partial<Record<keyof ProjectionMonitor, unknown>>;
    if (typeof candidate.id !== "string" || !candidate.id) continue;
    if (typeof candidate.name !== "string" || !candidate.name) continue;
    if (
      typeof candidate.width !== "number" ||
      !Number.isFinite(candidate.width) ||
      candidate.width <= 0
    ) {
      continue;
    }
    if (
      typeof candidate.height !== "number" ||
      !Number.isFinite(candidate.height) ||
      candidate.height <= 0
    ) {
      continue;
    }
    if (
      typeof candidate.scaleFactor !== "number" ||
      !Number.isFinite(candidate.scaleFactor) ||
      candidate.scaleFactor <= 0
    ) {
      continue;
    }
    monitors.push({
      id: candidate.id,
      name: candidate.name,
      width: candidate.width,
      height: candidate.height,
      scaleFactor: candidate.scaleFactor,
      primary: candidate.primary === true,
    });
  }
  return monitors;
}

function normalizeProjectionStatus(value: unknown): ProjectionStatus | null {
  if (typeof value !== "object" || value === null) return null;
  const candidate = value as Partial<Record<keyof ProjectionStatus, unknown>>;
  if (typeof candidate.active !== "boolean") return null;
  const fontScale =
    typeof candidate.fontScale === "number" &&
    (PROJECTION_SCALES as readonly number[]).includes(candidate.fontScale)
      ? candidate.fontScale
      : 1;
  return {
    active: candidate.active,
    monitorId:
      typeof candidate.monitorId === "string" && candidate.monitorId
        ? candidate.monitorId
        : null,
    fontScale,
  };
}

const TABS: Array<{
  id: TabId;
  label: string;
  icon: typeof SlidersHorizontal;
}> = [
  { id: "subtitles", label: "字幕与外观", icon: Captions },
  { id: "audio", label: "声音与语言", icon: Mic2 },
  { id: "providers", label: "模型与服务", icon: SlidersHorizontal },
  { id: "glossary", label: "热词与总结", icon: BookOpenText },
  { id: "export", label: "保存与导出", icon: Download },
  { id: "general", label: "通用与诊断", icon: Gauge },
];

// Mirrors Mimi's hash-addressable settings categories while keeping HARRY's
// own section ids stable for existing deep links and tests.
const TAB_HASH_ALIASES: Record<string, TabId> = {
  subtitles: "subtitles",
  "subtitle-settings": "subtitles",
  captions: "subtitles",
  audio: "audio",
  voice: "audio",
  "voice-settings": "audio",
  providers: "providers",
  service: "providers",
  models: "providers",
  glossary: "glossary",
  hotwords: "glossary",
  export: "export",
  "save-export": "export",
  "session-export": "export",
  general: "general",
  diagnostics: "general",
  "application-settings": "general",
};

function tabFromHash(hash: string): TabId | null {
  const normalized = hash.replace(/^#/, "").trim().toLowerCase();
  return TAB_HASH_ALIASES[normalized] || null;
}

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
  const opened = targetWindow.open(url, "harry-translate-browser-fallback");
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

const SIDEBAR_DEFAULT_WIDTH = 184;
const SIDEBAR_MIN_WIDTH = 152;
const SIDEBAR_MAX_WIDTH = 264;
const SIDEBAR_WIDTH_PARAMETER = "sidebarWidth";

function projectionMessage(message: string, ...values: Array<string | number>) {
  return message.replace(/\{(\d+)\}/g, (token, index: string) =>
    values[Number(index)] === undefined ? token : String(values[Number(index)]),
  );
}

function clampSidebarWidth(width: number) {
  return Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_MIN_WIDTH, Math.round(width)));
}

function readSidebarWidth() {
  const saved = Number(new URLSearchParams(window.location.search).get(SIDEBAR_WIDTH_PARAMETER));
  return Number.isFinite(saved) && saved >= SIDEBAR_MIN_WIDTH && saved <= SIDEBAR_MAX_WIDTH
    ? Math.round(saved)
    : SIDEBAR_DEFAULT_WIDTH;
}

export function SettingsView() {
  const { dark, appearance, toggleAppearance, workspaceHref } = useWorkspaceAppearance();
  const [sidebarWidth, setSidebarWidth] = useState(readSidebarWidth);
  const sidebarDrag = useRef<{ pointerId: number; startX: number; startWidth: number } | null>(null);

  function resizeSidebar(width: number, remember = false) {
    const nextWidth = clampSidebarWidth(width);
    setSidebarWidth(nextWidth);
    if (remember) {
      const url = new URL(window.location.href);
      if (nextWidth === SIDEBAR_DEFAULT_WIDTH) {
        url.searchParams.delete(SIDEBAR_WIDTH_PARAMETER);
      } else {
        url.searchParams.set(SIDEBAR_WIDTH_PARAMETER, String(nextWidth));
      }
      window.history.replaceState(window.history.state, "", url);
    }
  }

  function startSidebarDrag(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || sidebarDrag.current) return;
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
    sidebarDrag.current = { pointerId: event.pointerId, startX: event.clientX, startWidth: sidebarWidth };
  }

  function moveSidebar(event: PointerEvent<HTMLDivElement>, finish = false) {
    const drag = sidebarDrag.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    resizeSidebar(drag.startWidth + event.clientX - drag.startX, finish);
    if (finish) sidebarDrag.current = null;
  }

  function cancelSidebarDrag(event: PointerEvent<HTMLDivElement>) {
    const drag = sidebarDrag.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    resizeSidebar(drag.startWidth);
    sidebarDrag.current = null;
  }

  function resizeSidebarWithKeyboard(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 24 : 8;
    const widths: Record<string, number> = {
      ArrowLeft: sidebarWidth - step,
      ArrowRight: sidebarWidth + step,
      Home: SIDEBAR_MIN_WIDTH,
      End: SIDEBAR_MAX_WIDTH,
      Enter: SIDEBAR_DEFAULT_WIDTH,
    };
    if (!Object.hasOwn(widths, event.key)) return;
    event.preventDefault();
    resizeSidebar(widths[event.key], true);
  }

  const [activeTab, setActiveTab] = useState<TabId>(
    () => tabFromHash(window.location.hash) || "providers",
  );
  const initialCategoryResolved = useRef(false);
  const nativeRuntime = isTauriRuntime();
  const t = projectionMessage;
  const [overlayStatus, setOverlayStatus] = useState<OverlayStatus>(
    INITIAL_OVERLAY_STATUS,
  );
  const [overlayAction, setOverlayAction] = useState<"launch" | "hide" | null>(
    null,
  );
  const [overlayError, setOverlayError] = useState("");
  const [liveEngineState, setLiveEngineState] =
    useState<RealtimeEngineEvent | null>(null);
  const [auxiliaryError, setAuxiliaryError] = useState("");
  const [projectionMonitors, setProjectionMonitors] = useState<ProjectionMonitor[] | null>(
    nativeRuntime ? null : [],
  );
  const [projectionCatalogState, setProjectionCatalogState] =
    useState<ProjectionCatalogState>(nativeRuntime ? "loading" : "ready");
  const [projectionMonitorId, setProjectionMonitorId] = useState("");
  const [projectionFontScale, setProjectionFontScale] = useState(1);
  const [projectionActive, setProjectionActive] = useState(false);
  const [projectionBusy, setProjectionBusy] = useState(false);
  const [projectionError, setProjectionError] = useState("");
  const [appQuitBusy, setAppQuitBusy] = useState(false);
  const [appQuitError, setAppQuitError] = useState("");
  const [configSocketPhase, setConfigSocketPhase] =
    useState<SocketPhase>("idle");
  const [latestSessionId, setLatestSessionId] = useState<string | null>(null);
  const [exportMessage, setExportMessage] = useState("");
  const initialized = useRef(false);
  const mountedRef = useRef(true);
  const overlayBusyRef = useRef(false);
  const overlayStatusRequestId = useRef(0);
  const projectionRequestId = useRef(0);
  const engineStateRevisionRef = useRef(0);
  const healthRefreshInFlightRef = useRef(false);
  const healthRefreshQueuedRef = useRef(false);
  const lastHealthAttemptAtRef = useRef(0);
  const configSocketPhaseRef = useRef<SocketPhase>("idle");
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

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    void init();
  }, [init]);

  const selectTab = useCallback((tab: TabId) => {
    setActiveTab(tab);
    const url = new URL(window.location.href);
    if (url.hash !== `#${tab}`) {
      url.hash = tab;
      window.history.replaceState(window.history.state, "", url);
    }
  }, []);

  useEffect(() => {
    const syncFromHash = () => {
      const next = tabFromHash(window.location.hash);
      if (next) setActiveTab(next);
    };
    window.addEventListener("hashchange", syncFromHash);
    return () => window.removeEventListener("hashchange", syncFromHash);
  }, []);

  useEffect(() => {
    if (status !== "ready" || initialCategoryResolved.current) return;
    initialCategoryResolved.current = true;
    if (tabFromHash(window.location.hash)) return;
    selectTab((config?.needs_setup ?? true) ? "providers" : "subtitles");
  }, [config?.needs_setup, selectTab, status]);

  const refreshOverlayStatus =
    useCallback(async (): Promise<OverlayStatus | null> => {
      const requestId = ++overlayStatusRequestId.current;
      try {
        const nextStatus = await withRequestTimeout(
          getOverlayStatus(),
          OVERLAY_STATUS_TIMEOUT_MS,
          "overlay_status_timeout",
        );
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

  const refreshRealtimeEngineState = useCallback(async (): Promise<void> => {
    if (!mountedRef.current) return;
    if (healthRefreshInFlightRef.current) {
      healthRefreshQueuedRef.current = true;
      return;
    }
    healthRefreshInFlightRef.current = true;
    lastHealthAttemptAtRef.current = Date.now();
    try {
      do {
        healthRefreshQueuedRef.current = false;
        const revisionAtStart = engineStateRevisionRef.current;
        try {
          const next = await fetchFastMainEngineState();
          if (!mountedRef.current) return;
          if (
            next &&
            revisionAtStart === engineStateRevisionRef.current
          ) {
            setLiveEngineState((current) =>
              engineEventsEqual(current, next) ? current : next,
            );
          }
        } catch {
          // Fast health is a best-effort fallback; passive socket pushes remain authoritative.
        }
      } while (healthRefreshQueuedRef.current && mountedRef.current);
    } finally {
      healthRefreshInFlightRef.current = false;
    }
  }, []);

  const requestRealtimeEngineStateRefresh = useCallback(
    (minIntervalMs = 0) => {
      if (
        minIntervalMs > 0 &&
        Date.now() - lastHealthAttemptAtRef.current < minIntervalMs
      ) {
        return;
      }
      void refreshRealtimeEngineState();
    },
    [refreshRealtimeEngineState],
  );

  useEffect(() => {
    mountedRef.current = true;
    void refreshOverlayStatus();
    return () => {
      mountedRef.current = false;
    };
  }, [refreshOverlayStatus]);

  useEffect(() => {
    if (status !== "ready") return;
    void refreshRealtimeEngineState();
  }, [refreshRealtimeEngineState, status]);

  const pollEngineSnapshot = extractMainEngineEvent(
    liveEngineState ?? config?.engine_states?.main,
    "main",
  );
  const pollEnginePhase = enginePhaseFor(pollEngineSnapshot);
  const pollRealtimeActive = isOverlayRealtimeActive(overlayStatus);
  const healthPollDelay =
    configSocketPhase === "closed"
      ? HEALTH_POLL_DISCONNECTED_MS
      : overlayAction !== null ||
          pollEnginePhase === "connecting" ||
          pollEnginePhase === "reconnecting" ||
          (pollRealtimeActive && pollEnginePhase === "idle")
        ? HEALTH_POLL_TRANSITION_MS
        : pollRealtimeActive
          ? HEALTH_POLL_ACTIVE_MS
          : HEALTH_POLL_IDLE_MS;

  useEffect(() => {
    if (status !== "ready") return;
    let disposed = false;
    let timer: number | null = null;
    const schedule = () => {
      if (disposed) return;
      timer = window.setTimeout(async () => {
        timer = null;
        if (disposed) return;
        if (
          typeof document === "undefined" ||
          document.visibilityState !== "hidden"
        ) {
          await refreshRealtimeEngineState();
        }
        schedule();
      }, healthPollDelay);
    };
    schedule();
    return () => {
      disposed = true;
      if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
    };
  }, [healthPollDelay, refreshRealtimeEngineState, status]);

  const refreshProjectionState = useCallback(async () => {
    if (!nativeRuntime) return;
    const requestId = ++projectionRequestId.current;
    setProjectionCatalogState((current) =>
      current === "ready" || current === "empty" ? current : "loading",
    );
    setProjectionError("");
    try {
      const [monitorPayload, projectionPayload] = await Promise.all([
        tauriInvoke<unknown>("overlay_list_projection_monitors"),
        tauriInvoke<unknown>("overlay_get_projection_state"),
      ]);
      const monitors = normalizeProjectionMonitors(monitorPayload);
      const projection = normalizeProjectionStatus(projectionPayload);
      if (!monitors || !projection) {
        throw new Error(t("无法读取显示器信息"));
      }
      if (!mountedRef.current || requestId !== projectionRequestId.current) return;
      setProjectionMonitors(monitors);
      setProjectionCatalogState(monitors.length === 0 ? "empty" : "ready");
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
      if (!mountedRef.current || requestId !== projectionRequestId.current) return;
      setProjectionCatalogState("error");
      let errorMessage = t("无法读取显示器信息");
      if (requestError instanceof Error && requestError.message) {
        errorMessage = requestError.message;
      } else if (typeof requestError === "string" && requestError) {
        errorMessage = requestError;
      }
      setProjectionError(errorMessage);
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
      if (
        document.visibilityState !== "visible" &&
        !document.hasFocus()
      ) {
        return;
      }
      if (status === "ready") void refreshRealtimeEngineState();
      if (!overlayBusyRef.current) void refreshOverlayStatus();
    };
    window.addEventListener("focus", refreshWhenActive);
    document.addEventListener("visibilitychange", refreshWhenActive);
    return () => {
      window.removeEventListener("focus", refreshWhenActive);
      document.removeEventListener("visibilitychange", refreshWhenActive);
    };
  }, [refreshOverlayStatus, refreshRealtimeEngineState, status]);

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
    let active = true;
    const applyEnginePush = (value: unknown, fallbackChannel = "") => {
      const pushed = extractMainEngineEvent(value, fallbackChannel);
      if (!pushed) return;
      engineStateRevisionRef.current += 1;
      setLiveEngineState((current) =>
        engineEventsEqual(current, pushed) ? current : pushed,
      );
    };
    const socket = new ChannelSocket(CONFIG_SOCKET_CHANNEL, {
      onPhase: (phase) => {
        if (!active) return;
        const previousPhase = configSocketPhaseRef.current;
        configSocketPhaseRef.current = phase;
        setConfigSocketPhase(phase);
        if (phase === "open" && previousPhase === "closed") {
          requestRealtimeEngineStateRefresh();
        }
      },
      onEvent: (event) => {
        if (!active) return;
        if (event.type === "engine_state") {
          applyEnginePush(event);
        }
        if (event.type === "config_updated" && event.settings) {
          syncExternalSettings(event.settings, configSyncOptions(event));
          if (isRecord(event) && isRecord(event.engine_states)) {
            applyEnginePush(event.engine_states.main, "main");
          }
        }
        if (
          event.type === "overlay_status" &&
          event.overlay &&
          !overlayBusyRef.current
        ) {
          overlayStatusRequestId.current += 1;
          setOverlayStatus((current) => ({ ...current, ...event.overlay }));
          setOverlayError("");
          if (
            event.overlay.visible === true ||
            event.overlay.realtime_enabled === true
          ) {
            requestRealtimeEngineStateRefresh(500);
          }
        }
      },
    });
    socket.connect();
    return () => {
      active = false;
      socket.close();
    };
  }, [requestRealtimeEngineStateRefresh, syncExternalSettings]);

  if (status === "loading" || status === "idle") {
    return (
      <main className="settings-loading" data-appearance={appearance}>
        <LoaderCircle size={24} className="spin" />
        <span>正在读取本地配置</span>
      </main>
    );
  }

  if (status === "error" || !draft) {
    return (
      <main className="settings-loading" data-appearance={appearance}>
        <strong>配置读取失败</strong>
        <span>{error || "request_failed"}</span>
        <button type="button" className="settings-button" onClick={() => void init()}>
          重试
        </button>
      </main>
    );
  }

  const needsSetup = config?.needs_setup ?? true;
  const projectionMonitorList = projectionMonitors ?? [];
  const projectionCatalogUnavailable =
    projectionCatalogState === "loading" ||
    projectionCatalogState === "error" ||
    projectionMonitorList.length === 0;
  const selectedProjectionMonitorAvailable = projectionMonitorList.some(
    (monitor) => monitor.id === projectionMonitorId,
  );
  const apiKeyMask = config?.api_key_masked || config?.key_mask || "";
  const activeLabel = TABS.find((tab) => tab.id === activeTab)?.label || "";
  const configMainEngine = extractMainEngineEvent(
    config?.engine_states?.main,
    "main",
  );
  const mainEngine = liveEngineState ?? configMainEngine;
  const rawEngineState = normalizeEngineToken(mainEngine?.state);
  const rawEnginePhase = enginePhaseFor(mainEngine);
  const overlayBusy = overlayAction !== null;
  const isRealtimeOn = isOverlayRealtimeActive(overlayStatus);
  const connectionPhase: RealtimeEnginePhase =
    overlayAction === "hide"
      ? "stopping"
      : overlayAction === "launch"
        ? "connecting"
        : !isRealtimeOn
          ? "idle"
          : rawEnginePhase === "idle"
            ? "connecting"
            : rawEnginePhase;
  const connectionDetail = engineStatusDetail(mainEngine, connectionPhase);
  const capsuleEngineState =
    connectionPhase === "idle"
      ? "idle"
      : connectionPhase === "stopping"
        ? "closed"
        : connectionPhase === "error"
          ? rawEngineState && ENGINE_ERROR_STATES.has(rawEngineState)
            ? rawEngineState
            : "error"
          : connectionPhase;
  const rawHealthStatus =
    normalizeEngineToken(mainEngine?.health_status) || rawEngineState;
  const capsuleHealthStatus =
    connectionPhase === "idle"
      ? "idle"
      : connectionPhase === "stopping"
        ? "closed"
        : connectionPhase === "error"
          ? rawEngineState || "error"
          : connectionPhase === "connecting" &&
              (rawEnginePhase === "idle" || overlayAction === "launch")
            ? "connecting"
            : rawHealthStatus || connectionPhase;
  const capsuleReason = needsSetup
    ? "needs_setup"
    : connectionPhase === "idle"
      ? "realtime_disabled"
      : firstString(mainEngine?.reason);
  const connectionError =
    !needsSetup && isRealtimeOn && connectionPhase === "error"
      ? connectionDetail || "连接失败"
      : "";
  const overlayStateText = needsSetup
    ? "配置密钥后可开启实时翻译"
    : overlayAction === "hide"
      ? "正在停止实时翻译…"
      : overlayAction === "launch"
        ? "正在连接实时翻译…"
        : isRealtimeOn
          ? connectionPhase === "ready"
            ? "实时翻译已开启 · 已连接"
            : connectionPhase === "reconnecting"
              ? `实时翻译已开启 · ${connectionDetail || "重连中"}`
              : connectionPhase === "error"
                ? `实时翻译出错 · ${connectionDetail || "连接失败"}`
                : connectionPhase === "stopping"
                  ? "正在停止实时翻译…"
                  : "实时翻译已开启 · 正在连接"
          : overlayStatus.visible
            ? "实时翻译已关闭，悬浮窗仍可见"
            : "实时翻译已停止 · 已待机（悬浮窗已隐藏）";

  const waitForAuthoritativeStatus = async (
    expectedEnabled: boolean,
    waitForStart: boolean,
  ): Promise<OverlayStatus | null> => {
    const timeoutMs = expectedEnabled
      ? waitForStart
        ? OVERLAY_START_WAIT_MS
        : 1_500
      : OVERLAY_STOP_WAIT_MS;
    const deadline = Date.now() + timeoutMs;
    let latest: OverlayStatus | null = null;
    while (mountedRef.current) {
      latest = await refreshOverlayStatus();
      if (!mountedRef.current) return null;
      const confirmed = latest
        ? expectedEnabled
          ? isOverlayRealtimeActive(latest)
          : latest.visible !== true && latest.realtime_enabled === false
        : false;
      if (confirmed) return latest;
      const remaining = deadline - Date.now();
      if (remaining <= 0) return latest;
      await new Promise<void>((resolve) => {
        window.setTimeout(resolve, Math.min(OVERLAY_WAIT_STEP_MS, remaining));
      });
    }
    return latest;
  };

  const toggleRealtimeTranslation = async (nextEnabled: boolean) => {
    if (overlayBusyRef.current) return;
    if (needsSetup) {
      setOverlayError("配置密钥后才可开启实时翻译");
      return;
    }

    overlayBusyRef.current = true;
    setOverlayAction(nextEnabled ? "launch" : "hide");
    setOverlayError("");
    try {
      const result = nextEnabled
        ? await withRequestTimeout(
            launchOverlay(),
            OVERLAY_CONTROL_TIMEOUT_MS,
            "overlay_launch_timeout",
          )
        : await withRequestTimeout(
            hideOverlay(),
            OVERLAY_CONTROL_TIMEOUT_MS,
            "overlay_hide_timeout",
          );
      if (!mountedRef.current) return;
      const browserFallbackUrl = nextEnabled
        ? fallbackUrlForLaunch(result)
        : null;
      if (result.ok === false) {
        const current = await refreshOverlayStatus();
        if (!mountedRef.current) return;
        const truthDetail =
          current === null
            ? ""
            : isOverlayRealtimeActive(current)
              ? "；服务端当前为开启状态"
              : current.visible
                ? "；悬浮窗仍可见"
                : "；服务端仍为关闭状态";
        const stopDetail = current?.stop_error
          ? `；停止错误：${current.stop_error}`
          : "";
        const failureCode =
          firstString(result.stop_error, result.action) ||
          "realtime_switch_failed";
        const rawMessage =
          firstString(result.message) || "实时翻译切换未完成";
        const failureMessage = rawMessage.includes(failureCode)
          ? rawMessage
          : `${rawMessage}（${failureCode}）`;
        setOverlayError(
          `${nextEnabled ? "开启" : "关闭"}实时翻译失败：${failureMessage}${truthDetail}${stopDetail}`,
        );
        return;
      }

      if (browserFallbackUrl) {
        const opened = openBrowserFallback(browserFallbackUrl);
        await refreshOverlayStatus();
        if (!mountedRef.current) return;
        setOverlayError(
          opened === "new_tab"
            ? "原生壳不可用，已打开浏览器辅助大屏；实时翻译开关未开启"
            : opened === "same_tab"
              ? "原生壳不可用，已切换到浏览器辅助大屏；实时翻译开关未开启"
              : "浏览器拦截了辅助窗口，请使用“浏览器大屏（辅助）”链接",
        );
        return;
      }

      const current = await waitForAuthoritativeStatus(
        nextEnabled,
        nextEnabled && result.action === "starting",
      );
      if (!mountedRef.current) return;
      if (!current) {
        throw new Error("无法读取实时翻译真实状态");
      }
      const confirmed = nextEnabled
        ? isOverlayRealtimeActive(current)
        : current.visible !== true && current.realtime_enabled === false;
      if (!confirmed) {
        const failureCode = nextEnabled
          ? result.action === "starting"
            ? "realtime_start_timeout"
            : "realtime_launch_unconfirmed"
          : "realtime_stop_unconfirmed";
        const stopDetail = current.stop_error
          ? `；停止错误：${current.stop_error}`
          : "";
        setOverlayError(
          nextEnabled
            ? `实时翻译未能开启，开关仍保持后端真实状态（${failureCode}）`
            : `实时翻译未能完全关闭，请检查悬浮窗与音频状态（${failureCode}）${stopDetail}`,
        );
        return;
      }
      setOverlayError("");
      requestRealtimeEngineStateRefresh();
    } catch (requestError) {
      const current = await refreshOverlayStatus();
      if (!mountedRef.current) return;
      const truthDetail =
        current === null
          ? "；无法确认服务端状态"
          : isOverlayRealtimeActive(current)
            ? "；服务端当前为开启状态"
            : current.visible
              ? "；悬浮窗仍可见"
              : "；已回退到关闭状态";
      const message = formatRequestError(requestError);
      const stopDetail = current?.stop_error
        ? `；停止错误：${current.stop_error}`
        : "";
      setOverlayError(
        `${nextEnabled ? "开启" : "关闭"}实时翻译失败：${message}${truthDetail}${stopDetail}`,
      );
    } finally {
      overlayBusyRef.current = false;
      if (mountedRef.current) setOverlayAction(null);
    }
  };
  const syncTitle =
    saveState === "error"
      ? error || "实时同步失败"
      : saveState === "saving"
        ? "正在实时同步设置"
        : saveState === "saved"
          ? "已同步"
          : "自动同步已连接";
  const syncDetail =
    saveState === "saving"
      ? "正在合并连续操作并串行写入本机配置。"
      : saveState === "saved"
        ? "更改已推送到控制台与原生悬浮窗。"
        : saveState === "error"
          ? "本地草稿已保留，可继续操作后重试同步。"
          : "开关、选项与滑块会自动同步，无需手动保存。";
  const socketConnected = configSocketPhase === "open";
  const syncStatus = (
    <div className="settings-sync" data-state={saveState} data-connected={socketConnected}>
      <span className="settings-sync__status" role="status" aria-describedby="settings-sync-help">
        {saveState === "error" ? <WifiOff size={15} /> : saveState === "saving" ? (
          <LoaderCircle size={15} className="spin" />
        ) : socketConnected ? <CheckCircle2 size={15} /> : <Wifi size={15} />}
        {saveState === "idle" && !socketConnected ? "正在连接实时配置" : syncTitle}
      </span>
      <span id="settings-sync-help" className="sr-only">{syncDetail}</span>
      {saveState === "error" ? (
        <button type="button" className="settings-button settings-savebar__retry" onClick={flush}>重试同步</button>
      ) : null}
    </div>
  );
  const exportSessionId =
    transcriptSessionRecorder.count > 0
      ? transcriptSessionRecorder.currentSessionId
      : latestSessionId;

  const downloadSession = async (format: SessionExportFormat) => {
    if (!exportSessionId) {
      setExportMessage("还没有可导出的会话");
      return;
    }
    try {
      const url = await getSessionExportUrl(exportSessionId, format);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.rel = "noopener";
      anchor.click();
      setExportMessage(`已准备下载 ${format.toUpperCase()} 文件`);
    } catch (requestError) {
      setExportMessage(
        requestError instanceof Error ? requestError.message : "导出失败",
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
          : "无法打开浏览器辅助大屏",
      );
    }
  };

  const updateProjectionFontScale = async (value: string) => {
    const scale = Number(value);
    if (!(PROJECTION_SCALES as readonly number[]).includes(scale)) return;
    setProjectionFontScale(scale);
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
      "退出 HARRY Translate？实时翻译将立即停止，本地服务也会关闭。",
    );
    if (!confirmed) return;
    setAppQuitBusy(true);
    setAppQuitError("");
    try {
      await tauriInvoke("app_quit");
    } catch (requestError) {
      setAppQuitBusy(false);
      setAppQuitError(
        requestError instanceof Error ? requestError.message : "退出请求失败",
      );
    }
  };

  return (
    <Tabs.Root
      className="settings-tabs-root"
      value={activeTab}
      onValueChange={(value) => selectTab(value as TabId)}
    >
    <main
      className="settings-shell"
      data-appearance={appearance}
      style={{ "--settings-sidebar-width": `${sidebarWidth}px` } as CSSProperties}
    >
      <aside className="settings-sidebar" id="settings-sidebar">
        <div className="settings-brand" aria-label="HARRY Translate">
          <BrandMark />
          <span>
            <strong>HARRY</strong>
            <small>Translate</small>
          </span>
        </div>

        <Tabs.List className="settings-nav" aria-label="配置中心">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            return (
              <Tabs.Trigger
                key={tab.id}
                value={tab.id}
                className={activeTab === tab.id ? "is-selected" : ""}
              >
                <Icon size={18} aria-hidden="true" />
                <strong>{tab.label}</strong>
              </Tabs.Trigger>
            );
          })}
        </Tabs.List>

        <AppearanceButton id="settings-appearance" dark={dark} onToggle={toggleAppearance} />
        {nativeRuntime ? (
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
                {appQuitBusy ? "正在退出…" : "退出应用"}
              </button>
              <small id="settings-native-exit-help">
                停止实时翻译并关闭本地服务
              </small>
              {appQuitError ? (
                <small role="alert" className="settings-native-exit__error">
                  {appQuitError}
                </small>
              ) : null}
            </div>
          </div>
        ) : null}
      </aside>
      <div
        id="settings-sidebar-resize"
        className="settings-sidebar-resize"
        role="separator"
        aria-label="调整设置侧栏宽度"
        aria-orientation="vertical"
        aria-controls="settings-sidebar"
        aria-valuemin={SIDEBAR_MIN_WIDTH}
        aria-valuemax={SIDEBAR_MAX_WIDTH}
        aria-valuenow={sidebarWidth}
        aria-valuetext={`${sidebarWidth} 像素`}
        title="拖动调整侧栏宽度，双击恢复默认"
        tabIndex={0}
        onPointerDown={startSidebarDrag}
        onPointerMove={moveSidebar}
        onPointerUp={(event) => moveSidebar(event, true)}
        onLostPointerCapture={cancelSidebarDrag}
        onDoubleClick={() => resizeSidebar(SIDEBAR_DEFAULT_WIDTH, true)}
        onKeyDown={resizeSidebarWithKeyboard}
      />

      <section className="settings-content">
        <WindowsTitlebarControls />
        <header className="settings-topbar">
          <div className="settings-topbar__title">
            <h1>{activeLabel}</h1>
          </div>
          <div className="settings-realtime-actions">
            <div
              className="settings-topbar__status"
              data-engine-state={connectionPhase}
            >
              <span className="settings-engine-pill">
                <LanguageStatusCapsule
                  compact
                  engineState={capsuleEngineState}
                  healthStatus={capsuleHealthStatus}
                  reason={capsuleReason}
                  backoffSeconds={mainEngine?.backoff_seconds}
                  reconnectAttempt={mainEngine?.reconnect_attempt}
                  needsSetup={needsSetup}
                />
              </span>
            </div>
            <div className="settings-realtime-switch">
              <span className="settings-realtime-switch__copy">
                <strong>实时翻译</strong>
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
                label="实时翻译"
                ariaDescribedBy={
                  [
                    "realtime-switch-state",
                    overlayError ? "realtime-switch-error" : "",
                    connectionError ? "realtime-engine-error" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")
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
                className="settings-back settings-back--auxiliary settings-overlay-launch"
                disabled={overlayBusy || (needsSetup && !overlayStatus.visible)}
                aria-pressed={overlayStatus.visible}
                onClick={() => void toggleRealtimeTranslation(!overlayStatus.visible)}
              >
                <PictureInPicture2 size={17} aria-hidden="true" />
                {overlayStatus.visible ? "隐藏字幕悬浮窗" : "显示字幕悬浮窗"}
              </button>
            ) : null}
            {nativeRuntime ? (
              <button
                type="button"
                className="settings-back settings-back--auxiliary"
                onClick={() => void openAuxiliaryMonitor()}
              >
                <MonitorPlay size={18} aria-hidden="true" />
                浏览器大屏
              </button>
            ) : (
              <a href={workspaceHref("/")} className="settings-back settings-back--auxiliary">
                <MonitorPlay size={18} aria-hidden="true" />
                浏览器大屏
              </a>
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
          {connectionError ? (
            <small
              id="realtime-engine-error"
              role="alert"
              className="settings-action-feedback settings-action-feedback--error"
            >
              翻译服务连接出错：{connectionError}
            </small>
          ) : null}
        </div>

        <div className="settings-scroll">
          <div className="settings-workspace" data-tab={activeTab}>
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
                            disabled={projectionBusy || projectionCatalogUnavailable}
                            ariaLabel={t("投屏屏幕")}
                          >
                            {projectionCatalogState === "loading" ? (
                              <option value="">{t("正在读取显示器…")}</option>
                            ) : projectionCatalogState === "error" ? (
                              <option value="">{t("显示器信息不可用")}</option>
                            ) : projectionMonitorList.length === 0 ? (
                              <option value="">{t("没有可用显示器")}</option>
                            ) : projectionMonitorList.map((monitor) => (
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
                              disabled={
                                projectionBusy ||
                                (!projectionActive &&
                                  (projectionCatalogUnavailable ||
                                    !selectedProjectionMonitorAvailable))
                              }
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
                        {projectionCatalogState === "loading" ? (
                          <small role="status" className="settings-action-feedback">
                            {t("正在读取显示器…")}
                          </small>
                        ) : null}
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
                {activeTab === "export" ? (
                  <div className="settings-export">
                    <div>
                      <strong>会话导出</strong>
                      <small>仅导出当前唯一主会话，不包含 Token 或费用字段。</small>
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
                ) : null}
                {activeTab === "general" ? (
                  <GeneralDiagnosticsPanel headerAction={syncStatus} health={health} needsSetup={needsSetup} />
                ) : null}
              </Tabs.Content>
            </div>
            <aside className="settings-preview-rail" aria-label="字幕预览">
              {activeTab === "subtitles" ? (
                <PreviewStage draft={draft} needsSetup={needsSetup} />
              ) : (
                <details className="settings-preview-disclosure">
                  <summary>预览字幕</summary>
                  <PreviewStage draft={draft} needsSetup={needsSetup} />
                </details>
              )}
            </aside>
          </div>
        </div>


      </section>
    </main>
    </Tabs.Root>
  );
}
