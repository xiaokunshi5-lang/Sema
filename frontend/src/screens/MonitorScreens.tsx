import {
  AlertTriangle,
  ArrowRight,
  BookmarkPlus,
  Captions,
  ChevronDown,
  Languages,
  LoaderCircle,
  Maximize,
  Minimize,
  Palette,
  Radio,
  RefreshCw,
  Settings2,
  WifiOff,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { QuickTermBar } from "../components/glossary/QuickTermBar";
import { DiagnosticsDock } from "../components/diagnostics/DiagnosticsDock";
import { Select } from "../components/settings/Controls";
import { LanguageStatusCapsule } from "../components/status/LanguageStatusCapsule";
import { SummaryWidget } from "../components/summary/SummaryWidget";
import {
  BrandMark,
  WorkspacePreferences,
  useWorkspaceAppearance,
} from "../components/WorkspaceChrome";
import { useLocale, type Message, type Translate } from "../i18n/Locale";
import { formatTranslationError } from "../lib/translationError";
import { sanitizeTargetForLang } from "../lib/subtitles/languagePurity";
import {
  applySubtitleEvent,
  applySubtitlePatch,
  createSubtitlePipelineState,
  type SubtitlePipelineState,
} from "../lib/subtitles/subtitlePipeline";
import { getConfig, getHealth, switchSession } from "../shared/apiClient";
import type {
  ConfigResponse,
  EngineEvent,
  HealthResponse,
  LanguageCode,
  SubtitleDisplayMode,
  SummarySnapshot,
  UserSettings,
} from "../shared/types";
import { ChannelSocket, type SocketPhase } from "../shared/wsClient";
import { Timeline } from "../windows/overlay/timeline/Timeline";

type Channel = "main" | "en" | "zh";

interface ChannelState {
  phase: SocketPhase;
  engineState: string;
  healthStatus: string;
  backoffSeconds: number;
  reconnectAttempt: number;
  reason: string;
  source: string;
  target: string;
  translationError: string;
  sourceLang: string;
  targetLang: string;
  direction: string;
  final: boolean;
  sentId: number | null;
  sourceHash: string;
  paraId: string;
  patchVersion: number;
  windowId: "main";
}

const INITIAL_CHANNEL: ChannelState = {
  phase: "idle",
  engineState: "idle",
  healthStatus: "idle",
  backoffSeconds: 0,
  reconnectAttempt: 0,
  reason: "",
  source: "",
  target: "",
  translationError: "",
  sourceLang: "",
  targetLang: "",
  direction: "",
  final: false,
  sentId: null,
  sourceHash: "",
  paraId: "",
  patchVersion: 0,
  windowId: "main",
};

const TARGET_LANGUAGES: Array<{
  value: Exclude<LanguageCode, "auto">;
  label: Message;
}> = [
  { value: "en", label: "英语" },
  { value: "zh", label: "中文" },
  { value: "ja", label: "日语" },
  { value: "ko", label: "韩语" },
  { value: "fr", label: "法语" },
  { value: "es", label: "西班牙语" },
  { value: "de", label: "德语" },
  { value: "it", label: "意大利语" },
];

const MONITOR_BACKDROPS = [
  { id: "graphite", label: "石墨灰" },
  { id: "black", label: "纯黑" },
  { id: "slate", label: "深灰蓝" },
] as const satisfies ReadonlyArray<{ id: string; label: Message }>;

type MonitorBackdrop = (typeof MONITOR_BACKDROPS)[number]["id"];

const CAPTION_MODES = [
  { value: "original", label: "原文" },
  { value: "translation", label: "译文" },
  { value: "bilingual", label: "双语" },
] as const satisfies ReadonlyArray<{ value: SubtitleDisplayMode; label: Message }>;

const CAPTION_SCALES = [
  { value: 0.8, label: "较小" },
  { value: 1, label: "跟随设置" },
  { value: 1.5, label: "较大" },
  { value: 2, label: "特大" },
  { value: 2.5, label: "超大" },
] as const satisfies ReadonlyArray<{ value: number; label: Message }>;

function defaultCaptionScale(): number {
  try {
    const stored = Number(localStorage.getItem("harry.monitor.captionScale"));
    if (CAPTION_SCALES.some(({ value }) => value === stored)) return stored;
  } catch {
    // Storage may be disabled in private or embedded contexts.
  }
  if (typeof window === "undefined") return 1;
  if (window.innerWidth >= 1600) return 2.5;
  if (window.innerWidth >= 1100) return 2;
  if (window.innerWidth >= 700) return 1.5;
  return 1;
}

function storedCaptionMode(): SubtitleDisplayMode | null {
  try {
    const stored = localStorage.getItem("harry.monitor.captionMode");
    return CAPTION_MODES.some(({ value }) => value === stored)
      ? (stored as SubtitleDisplayMode)
      : null;
  } catch {
    return null;
  }
}

function storedBackdrop(): MonitorBackdrop {
  try {
    const stored = localStorage.getItem("harry.monitor.backdrop");
    return MONITOR_BACKDROPS.some(({ id }) => id === stored)
      ? (stored as MonitorBackdrop)
      : "graphite";
  } catch {
    return "graphite";
  }
}

function languageName(code: string, t: Translate): string {
  const normalized = code.toLowerCase().split(/[-_]/, 1)[0];
  if (normalized === "auto") return t("自动识别");
  if (normalized === "en") return t("英语");
  if (normalized === "zh") return t("中文");
  if (normalized === "ja") return t("日语");
  if (normalized === "ko") return t("韩语");
  if (normalized === "fr") return t("法语");
  if (normalized === "es") return t("西班牙语");
  if (normalized === "de") return t("德语");
  if (normalized === "it") return t("意大利语");
  return code || t("自动识别");
}

function directionLabel(state: ChannelState, t: Translate): string {
  if (!state.sourceLang || !state.targetLang) return "";
  return `${languageName(state.sourceLang, t)} → ${languageName(state.targetLang, t)}`;
}

function useChannel(
  channel: Channel,
  needsSetup: boolean,
  targetLang: string,
  enabled = true,
  onSummaryUpdate?: (snapshot: SummarySnapshot) => void,
  onConfigUpdate?: (settings: UserSettings) => void,
): ChannelState & { pipeline: SubtitlePipelineState } {
  const { t } = useLocale();
  const [state, setState] = useState<ChannelState>(INITIAL_CHANNEL);
  const translateRef = useRef(t);
  translateRef.current = t;
  const [pipeline, setPipeline] = useState<SubtitlePipelineState>(
    createSubtitlePipelineState,
  );
  const pipelineRef = useRef(pipeline);
  const targetLangRef = useRef(targetLang);
  targetLangRef.current = targetLang;
  const summaryUpdateRef = useRef(onSummaryUpdate);
  summaryUpdateRef.current = onSummaryUpdate;
  const configUpdateRef = useRef(onConfigUpdate);
  configUpdateRef.current = onConfigUpdate;

  useEffect(() => {
    setState(INITIAL_CHANNEL);
    const freshPipeline = createSubtitlePipelineState();
    pipelineRef.current = freshPipeline;
    setPipeline(freshPipeline);
    if (!enabled) return;
    if (needsSetup) {
      setState({ ...INITIAL_CHANNEL, reason: "needs_setup" });
      return;
    }
    const socket = new ChannelSocket(channel, {
      onPhase: (phase) => setState((current) => ({ ...current, phase })),
      onEvent: (event: EngineEvent) => {
        if (event.type === "config_updated" && event.settings) {
          configUpdateRef.current?.(event.settings);
          return;
        }
        if (event.type === "summary.update") {
          summaryUpdateRef.current?.({
            enabled: event.enabled === true,
            mode: event.mode,
            model: event.model,
            engine_used: event.engine_used,
            pending_words: Number(event.pending_words || 0),
            pinned: Array.isArray(event.pinned) ? event.pinned : [],
            archived: Array.isArray(event.archived) ? event.archived : [],
          });
          return;
        }
        if (event.type === "transcript.patch") {
          const patchedSource =
            typeof event.patched_source === "string" ? event.patched_source : "";
          const rawPatchedTarget =
            typeof event.patched_target === "string" ? event.patched_target : "";
          const patchTargetLang = String(
            event.target_lang || targetLangRef.current,
          );
          const patchedTarget = sanitizeTargetForLang(
            rawPatchedTarget,
            patchedSource,
            patchTargetLang,
          );
          if (patchedSource && patchedTarget) {
            const result = applySubtitlePatch(pipelineRef.current, {
              ...event,
              patched_source: patchedSource,
              patched_target: patchedTarget,
            });
            if (result.applied) {
              pipelineRef.current = result.state;
              setPipeline(result.state);
            }
          }
          setState((current) => {
            const patchSentId = event.sent_id;
            const hasPatchPayload =
              event.window_id === "main" &&
              typeof event.patched_source === "string" &&
              typeof event.patched_target === "string" &&
              typeof event.new_source_hash === "string";
            if (
              !hasPatchPayload ||
              !current.final ||
              current.patchVersion > 0 ||
              current.sentId !== patchSentId ||
              current.sourceHash !== event.source_hash
            ) {
              return current;
            }
            return {
              ...current,
              source: patchedSource,
              target: patchedTarget,
              sourceLang: event.source_lang ?? event.source_language ?? current.sourceLang,
              targetLang: event.target_lang ?? event.target_language ?? current.targetLang,
              direction: event.direction ?? current.direction,
              sourceHash: event.new_source_hash as string,
              patchVersion: current.patchVersion + 1,
            };
          });
          return;
        }
        if (event.type === "session_reset") {
          summaryUpdateRef.current?.({
            enabled: true,
            pinned: [],
            archived: [],
          });
          const resetPipeline = createSubtitlePipelineState();
          pipelineRef.current = resetPipeline;
          setPipeline(resetPipeline);
          setState((current) => ({
            ...current,
            source: "",
            target: "",
            translationError: "",
            sourceLang: "",
            targetLang: "",
            direction: "",
            final: false,
            sentId: null,
            sourceHash: "",
            paraId: "",
            patchVersion: 0,
          }));
          return;
        }
        if (event.type === "engine_error") {
          const translationError = formatTranslationError(event, translateRef.current);
          setState((current) => ({ ...current, translationError }));
          return;
        }
        if (event.type === "engine_state") {
          const reason = event.reason || "";
          const clearStaleSubtitles =
            reason === "realtime_disabled" || reason === "overlay_hidden";
          if (clearStaleSubtitles) {
            const resetPipeline = createSubtitlePipelineState();
            pipelineRef.current = resetPipeline;
            setPipeline(resetPipeline);
          }
          setState((current) => ({
            ...current,
            engineState: event.state || "idle",
            healthStatus: event.health_status || event.state || "idle",
            backoffSeconds: Number(event.backoff_seconds || 0),
            reconnectAttempt: Number(event.reconnect_attempt || 0),
            reason,
            ...(clearStaleSubtitles
              ? {
                  source: "",
                  target: "",
                  translationError: "",
                  sourceLang: "",
                  targetLang: "",
                  direction: "",
                  final: false,
                  sentId: null,
                  sourceHash: "",
                  paraId: "",
                  patchVersion: 0,
                }
              : {}),
          }));
          return;
        }
        if (
          event.type === "subtitle" ||
          event.type === "subtitle.final" ||
          event.type === "subtitle.snapshot"
        ) {
          const incomingSource = event.source_text ?? event.source;
          const incomingTarget = event.target_text ?? event.target;
          const subtitleTargetLang = String(
            event.target_lang || targetLangRef.current,
          );
          const sourceForPipeline = String(
            incomingSource ?? pipelineRef.current.draft?.source ?? "",
          );
          const pipelineEvent: EngineEvent = {
            ...event,
            ...(event.type === "subtitle.snapshot"
              ? { type: "subtitle.final", is_final: true }
              : {}),
          };
          if (incomingSource !== undefined) {
            pipelineEvent.source_text = String(incomingSource);
          }
          if (incomingTarget !== undefined) {
            pipelineEvent.target_text = sanitizeTargetForLang(
              String(incomingTarget),
              sourceForPipeline,
              subtitleTargetLang,
            );
          }
          const nextPipeline = applySubtitleEvent(
            pipelineRef.current,
            pipelineEvent,
          );
          if (nextPipeline !== pipelineRef.current) {
            pipelineRef.current = nextPipeline;
            setPipeline(nextPipeline);
          }
          setState((current) => {
            const nextSource = String(incomingSource ?? current.source);
            const hasIncomingTarget = incomingTarget !== undefined;
            const rawTarget = String(incomingTarget ?? "");
            const nextTarget = hasIncomingTarget
              ? sanitizeTargetForLang(
                  rawTarget,
                  nextSource,
                  subtitleTargetLang,
                )
              : current.target;
            const final = Boolean(
              event.is_final ||
                event.type === "subtitle.final" ||
                event.type === "subtitle.snapshot",
            );
            const idValue = final
              ? event.merged_with_prev_id ?? event.sent_id
              : event.sent_id;
            return {
              ...current,
              source: nextSource,
              target: nextTarget,
              translationError: nextTarget.trim() ? "" : current.translationError,
              sourceLang:
                event.source_lang ?? event.source_language ?? current.sourceLang,
              targetLang:
                event.target_lang ?? event.target_language ?? current.targetLang,
              direction: event.direction ?? current.direction,
              final,
              sentId:
                idValue === undefined || !Number.isFinite(Number(idValue))
                  ? current.sentId
                  : Math.trunc(Number(idValue)),
              sourceHash: event.source_hash ?? current.sourceHash,
              paraId: event.para_id ?? current.paraId,
              patchVersion: final ? 0 : current.patchVersion,
            };
          });
        }
      },
    });
    socket.connect();
    return () => socket.close();
  }, [channel, enabled, needsSetup]);

  return { ...state, pipeline };
}

function Frame({
  children,
  quickOptionId,
  theme,
}: {
  children: ReactNode;
  quickOptionId: string;
  theme: ReturnType<typeof useWorkspaceAppearance>;
}) {
  const { t } = useLocale();
  const [quickOpen, setQuickOpen] = useState(false);
  const { appearance, theme: themeName, workspaceHref } = theme;

  return (
    <main
      className="monitor-shell workspace-theme broadcast-shell"
      data-appearance={appearance}
      data-theme={themeName}
    >
      <header className="monitor-topbar broadcast-topbar">
        <a href={workspaceHref("/")} className="monitor-brand">
          <BrandMark />
          <strong>Sema</strong>
        </a>
        <button
          type="button"
          className={`monitor-quick-toggle${quickOpen ? " is-active" : ""}`}
          aria-expanded={quickOpen}
          onClick={() => setQuickOpen((value) => !value)}
        >
          <BookmarkPlus size={16} aria-hidden="true" />
          {t("快捷词条")}
        </button>
        <WorkspacePreferences />
        <DiagnosticsDock placement="monitor" />
        <a href={workspaceHref("/settings")} className="monitor-settings">
          <Settings2 size={17} aria-hidden="true" />
          {t("设置")}
        </a>
      </header>
      <div className="monitor-quick-drawer broadcast-quick-drawer">
        <QuickTermBar
          compact
          open={quickOpen}
          defaultOptionId={quickOptionId}
          onOpenChange={setQuickOpen}
        />
      </div>
      {children}
    </main>
  );
}

function BroadcastState({
  tone = "neutral",
  icon,
  title,
  description,
  action,
}: {
  tone?: "neutral" | "attention" | "error";
  icon: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="broadcast-state" data-tone={tone}>
      <span className="broadcast-state__icon" aria-hidden="true">
        {icon}
      </span>
      <h2>{title}</h2>
      <p>{description}</p>
      {action ? <div className="broadcast-state__action">{action}</div> : null}
    </div>
  );
}

export function MonitorScreens() {
  const { t } = useLocale();
  const theme = useWorkspaceAppearance();
  const path = window.location.pathname;
  const captionFrame = useRef<HTMLElement>(null);
  const captionDialog = useRef<HTMLDialogElement>(null);
  const [captionMode, setCaptionMode] = useState<SubtitleDisplayMode | null>(
    storedCaptionMode,
  );
  const [captionScale, setCaptionScale] = useState<number>(
    defaultCaptionScale,
  );
  const [backdrop, setBackdrop] = useState<MonitorBackdrop>(storedBackdrop);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [windowExpanded, setWindowExpanded] = useState(false);
  const [fullscreenBusy, setFullscreenBusy] = useState(false);
  const presentationExpanded = isFullscreen || windowExpanded;
  const [loadError, setLoadError] = useState("");
  const [reloadSequence, setReloadSequence] = useState(0);

  useEffect(() => {
    try {
      if (captionMode) {
        localStorage.setItem("harry.monitor.captionMode", captionMode);
      } else {
        localStorage.removeItem("harry.monitor.captionMode");
      }
      localStorage.setItem("harry.monitor.backdrop", backdrop);
    } catch {
      // Preferences still work for the current page when storage is unavailable.
    }
  }, [backdrop, captionMode]);

  useEffect(() => {
    const syncFullscreen = () => {
      setIsFullscreen(document.fullscreenElement === captionFrame.current);
    };
    document.addEventListener("fullscreenchange", syncFullscreen);
    return () => document.removeEventListener("fullscreenchange", syncFullscreen);
  }, []);

  useEffect(() => {
    if (!presentationExpanded) return;
    const exitOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || captionDialog.current?.open) return;
      if (document.fullscreenElement) {
        void document.exitFullscreen().catch(() => undefined);
      } else {
        setWindowExpanded(false);
      }
    };
    window.addEventListener("keydown", exitOnEscape);
    return () => window.removeEventListener("keydown", exitOnEscape);
  }, [presentationExpanded]);

  async function toggleFullscreen() {
    const frame = captionFrame.current;
    if (!frame || fullscreenBusy) return;
    if (windowExpanded) {
      setWindowExpanded(false);
      return;
    }
    if (!document.fullscreenEnabled) {
      setWindowExpanded(true);
      return;
    }
    setFullscreenBusy(true);
    try {
      if (document.fullscreenElement === frame) {
        await document.exitFullscreen();
      } else {
        await frame.requestFullscreen();
      }
    } catch {
      if (document.fullscreenElement !== frame) setWindowExpanded(true);
    } finally {
      setFullscreenBusy(false);
    }
  }

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const [summarySnapshot, setSummarySnapshot] =
    useState<SummarySnapshot | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      let lastError: unknown;
      for (const delay of [0, 300, 700, 1_500]) {
        if (delay > 0) {
          await new Promise((resolve) => window.setTimeout(resolve, delay));
        }
        if (cancelled) return;
        try {
          const [nextHealth, nextConfig] = await Promise.all([
            getHealth(),
            getConfig(),
          ]);
          if (cancelled) return;
          setHealth(nextHealth);
          setConfig(nextConfig);
          setLoadError("");
          return;
        } catch (error) {
          lastError = error;
        }
      }
      if (!cancelled) {
        setHealth(null);
        setConfig(null);
        console.warn("Browser monitor could not load configuration:", lastError);
        setLoadError(t("无法连接到本地翻译服务，请确认应用正在运行后重试。"));
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [reloadSequence, t]);

  const loading = !config && !loadError;
  const needsSetup = health?.needs_setup ?? config?.needs_setup ?? true;
  const settings = config?.user_settings || config?.settings || null;
  const selectedChannel: Channel =
    path === "/en" ? "en" : path === "/zh" ? "zh" : "main";
  const effectiveTarget: Exclude<LanguageCode, "auto"> =
    path === "/en"
      ? "en"
      : path === "/zh"
        ? "zh"
        : settings?.target_lang || "zh";
  const channelActive = Boolean(config) && !needsSetup;

  const handleConfigUpdate = useCallback((nextSettings: UserSettings) => {
    setConfig((current) =>
      current
        ? {
            ...current,
            settings: nextSettings,
            user_settings: nextSettings,
          }
        : current,
    );
    if (!nextSettings.summary_enabled) {
      setSummarySnapshot({ enabled: false, pinned: [], archived: [] });
    }
  }, []);

  const channelState = useChannel(selectedChannel, needsSetup, effectiveTarget, channelActive, setSummarySnapshot, handleConfigUpdate);

  const routeTitle = useMemo(() => {
    if (path === "/en") return t("中译英单窗大屏");
    if (path === "/zh") return t("英译中单窗大屏");
    if (path === "/split") return t("单窗双语监看");
    return t("实时同传控制台");
  }, [path, t]);

  const routeEyebrow = useMemo(() => {
    if (path === "/en") return t("兼容大屏 · 中译英");
    if (path === "/zh") return t("兼容大屏 · 英译中");
    if (path === "/split") return t("兼容大屏 · 双语监看");
    return t("浏览器大屏 · 实时同传");
  }, [path, t]);

  const canSwitchTarget = path !== "/en" && path !== "/zh";
  const quickOptionId =
    effectiveTarget === "zh"
      ? "terms_trans:en->zh"
      : effectiveTarget === "fr"
        ? "terms_trans:zh->fr"
        : effectiveTarget === "ja"
          ? "terms_trans:zh->ja"
          : "terms_trans:zh->en";

  const changeTarget = async (targetLang: string) => {
    if (!settings || targetLang === effectiveTarget) return;
    setSwitching(true);
    setSwitchError("");
    try {
      const response = await switchSession({
        source_lang: settings.source_lang,
        target_lang: targetLang,
      });
      setConfig((current) =>
        current
          ? {
              ...current,
              settings: response.user_settings,
              user_settings: response.user_settings,
            }
          : current,
      );
    } catch (error) {
      setSwitchError(error instanceof Error ? error.message : t("切换失败"));
    } finally {
      setSwitching(false);
    }
  };

  const handleSummaryDisabled = useCallback(() => {
    setSummarySnapshot({ enabled: false, pinned: [], archived: [] });
    setConfig((current) =>
      current
        ? {
            ...current,
            settings: { ...current.settings, summary_enabled: false },
            user_settings: { ...current.user_settings, summary_enabled: false },
          }
        : current,
    );
  }, []);

  const displaySettings = useMemo(
    () =>
      settings
        ? {
            ...settings,
            subtitle_display_mode:
              captionMode ?? settings.subtitle_display_mode,
          }
        : null,
    [captionMode, settings],
  );

  const entryCount =
    channelState.pipeline.entries.length +
    (channelState.pipeline.draft ? 1 : 0);
  const directionText =
    directionLabel(channelState, t) ||
    `${languageName(settings?.source_lang || "auto", t)} → ${languageName(effectiveTarget, t)}`;
  const engineFailed = ["auth_error", "quota_error", "closed"].includes(
    channelState.engineState,
  );
  const reconnecting =
    channelState.engineState === "reconnecting" ||
    channelState.healthStatus === "reconnecting(backoff)";
  const hasSubtitles =
    entryCount > 0 ||
    Boolean(channelState.source.trim() || channelState.target.trim());

  let sessionLabel = t("等待字幕");
  let sessionTone = "idle";
  if (loading) {
    sessionLabel = t("正在读取配置");
    sessionTone = "attention";
  } else if (loadError) {
    sessionLabel = t("配置读取失败");
    sessionTone = "error";
  } else if (needsSetup) {
    sessionLabel = t("需要配置");
    sessionTone = "attention";
  } else if (
    channelState.reason === "realtime_disabled" ||
    channelState.reason === "overlay_hidden"
  ) {
    sessionLabel = t("实时翻译未开启");
    sessionTone = "attention";
  } else if (engineFailed) {
    sessionLabel = t("连接异常");
    sessionTone = "error";
  } else if (switching || reconnecting) {
    sessionLabel = switching ? t("正在切换语言") : t("正在重连");
    sessionTone = "attention";
  } else if (channelState.phase === "open") {
    sessionLabel = hasSubtitles ? t("正在接收字幕") : t("已连接 · 等待字幕");
    sessionTone = "ready";
  } else if (channelState.phase === "connecting") {
    sessionLabel = t("正在连接");
  } else if (channelState.phase === "closed") {
    sessionLabel = t("连接已断开");
    sessionTone = "error";
  }

  let stageContent: ReactNode;
  if (loading) {
    stageContent = (
      <BroadcastState
        icon={<LoaderCircle size={24} className="spin" />}
        title={t("正在连接字幕服务")}
        description={t("正在读取当前语言、字幕样式与实时通道配置。")}
      />
    );
  } else if (loadError) {
    stageContent = (
      <BroadcastState
        tone="error"
        icon={<WifiOff size={24} />}
        title={t("无法读取大屏配置")}
        description={loadError}
        action={
          <button
            type="button"
            className="broadcast-state__button"
            onClick={() => setReloadSequence((value) => value + 1)}
          >
            <RefreshCw size={15} aria-hidden="true" />
            {t("重新加载")}
          </button>
        }
      />
    );
  } else if (needsSetup) {
    stageContent = (
      <BroadcastState
        tone="attention"
        icon={<Settings2 size={24} />}
        title={t("先完成翻译服务配置")}
        description={t("配置好翻译服务凭据后，大屏会自动连接并显示实时字幕。")}
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            {t("前往设置")}
            <ArrowRight size={15} aria-hidden="true" />
          </a>
        }
      />
    );
  } else if (displaySettings && entryCount > 0) {
    stageContent = (
      <Timeline
        pipeline={channelState.pipeline}
        settings={displaySettings}
        immersive={false}
        browserFallback
        fontScale={captionScale}
      />
    );
  } else if (
    channelState.reason === "realtime_disabled" ||
    channelState.reason === "overlay_hidden"
  ) {
    stageContent = (
      <BroadcastState
        tone="attention"
        icon={<Radio size={24} />}
        title={t("实时翻译当前未开启")}
        description={t("在设置中打开实时翻译后，这里会自动开始显示字幕，无需刷新页面。")}
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            {t("前往设置")}
            <ArrowRight size={15} aria-hidden="true" />
          </a>
        }
      />
    );
  } else if (engineFailed) {
    stageContent = (
      <BroadcastState
        tone="error"
        icon={<AlertTriangle size={24} />}
        title={t("字幕服务连接异常")}
        description={t("页面会继续自动重试。可以前往设置检查模型、密钥与连接状态，详细原因保留在页面底部。")}
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            {t("检查设置")}
            <ArrowRight size={15} aria-hidden="true" />
          </a>
        }
      />
    );
  } else if (
    channelState.phase === "connecting" ||
    channelState.phase === "idle"
  ) {
    stageContent = (
      <BroadcastState
        icon={<LoaderCircle size={24} className="spin" />}
        title={t("正在连接实时字幕")}
        description={t("连接成功后会自动开始跟随当前同传会话。")}
      />
    );
  } else if (channelState.phase === "closed") {
    stageContent = (
      <BroadcastState
        icon={<LoaderCircle size={24} className="spin" />}
        title={t("字幕通道已断开")}
        description={t("页面正在自动重连，不需要刷新浏览器。")}
      />
    );
  } else {
    stageContent = (
      <BroadcastState
        icon={<Captions size={24} />}
        title={t("已连接，等待第一句字幕")}
        description={t("开始说话或播放音频后，译文与最近上下文会显示在这里。")}
      />
    );
  }

  return (
    <Frame quickOptionId={quickOptionId} theme={theme}>
      <section className="monitor-focus monitor-focus--single broadcast-focus">
        <section
          ref={captionFrame}
          className="monitor-caption-frame broadcast-frame"
          data-backdrop={backdrop}
          data-expanded={windowExpanded || undefined}
          aria-labelledby="monitor-route-title"
        >
          <header className="monitor-caption-frame__header broadcast-toolbar">
            <div className="broadcast-toolbar__identity">
              <span className="broadcast-toolbar__icon" aria-hidden="true">
                <Captions size={19} />
              </span>
              <div className="broadcast-toolbar__copy">
                <span className="broadcast-toolbar__eyebrow">{routeEyebrow}</span>
                <div className="broadcast-toolbar__headline">
                  <h1 id="monitor-route-title">{routeTitle}</h1>
                  <span
                    className="monitor-session-state"
                    data-tone={sessionTone}
                    role="status"
                  >
                    {sessionLabel}
                  </span>
                </div>
              </div>
            </div>
            <div className="monitor-caption-frame__tools broadcast-toolbar__tools">
              {canSwitchTarget ? (
                <div className="monitor-language-switch">
                  <Languages size={15} aria-hidden="true" />
                  <span>{t("目标语言")}</span>
                  <Select
                    ariaLabel={t("目标语言快速切换")}
                    value={effectiveTarget}
                    disabled={!settings || switching}
                    onChange={(next) => void changeTarget(next)}
                  >
                    {TARGET_LANGUAGES.map((language) => (
                      <option key={language.value} value={language.value}>
                        {t(language.label)}
                      </option>
                    ))}
                  </Select>
                </div>
              ) : null}
              <div className="monitor-display-control" title={t("字幕区背景")}>
                <Palette size={16} aria-hidden="true" />
                <Select
                  id="monitor-background"
                  ariaLabel={t("字幕区背景")}
                  value={backdrop}
                  onChange={(next) => {
                    const choice = MONITOR_BACKDROPS.find(({ id }) => id === next);
                    if (choice) setBackdrop(choice.id);
                  }}
                >
                  {MONITOR_BACKDROPS.map(({ id, label }) => (
                    <option value={id} key={id}>
                      {t(label)}
                    </option>
                  ))}
                </Select>
              </div>
              <button
                type="button"
                className="monitor-display-control monitor-caption-settings-trigger"
                aria-haspopup="dialog"
                aria-label={t("大屏字幕设置")}
                title={t("大屏字幕设置")}
                disabled={!settings}
                onClick={() => captionDialog.current?.showModal()}
              >
                <Captions size={16} aria-hidden="true" />
                <span>{t("大屏字幕设置")}</span>
              </button>
              <button
                type="button"
                id="monitor-fullscreen"
                className="monitor-display-control"
                aria-disabled={fullscreenBusy || undefined}
                onClick={() => void toggleFullscreen()}
              >
                {presentationExpanded ? (
                  <Minimize size={16} aria-hidden="true" />
                ) : (
                  <Maximize size={16} aria-hidden="true" />
                )}
                {presentationExpanded ? t("退出全屏") : t("全屏")}
              </button>
            </div>
          </header>

          <div className="broadcast-canvas">
            <div className="broadcast-canvas__meta">
              <span className="broadcast-live" data-tone={sessionTone}>
                <i aria-hidden="true" />
                {t("实时字幕")}
              </span>
              <span className="broadcast-direction">{directionText}</span>
              <span className="broadcast-context-count">
                <Captions size={14} aria-hidden="true" />
                {entryCount > 0
                  ? t("{0} 条上下文", entryCount)
                  : t("自动跟随最新字幕")}
              </span>
            </div>
            {switchError ? (
              <p className="broadcast-switch-error" role="alert">
                {switchError}
              </p>
            ) : null}
            {channelState.translationError ? (
              <p className="monitor-translation-error" role="alert">
                {channelState.translationError}
              </p>
            ) : null}
            {channelState.reason &&
            sessionTone === "error" &&
            entryCount > 0 ? (
              <p className="broadcast-runtime-notice" role="status">
                {t("连接异常，当前保留已显示的字幕并自动重试")}
              </p>
            ) : null}
            <div className="broadcast-canvas__body">{stageContent}</div>
            {presentationExpanded ? (
              <span className="broadcast-exit-hint">{t("按 Esc 退出全屏")}</span>
            ) : null}
          </div>

          {settings ? (
            <dialog
              ref={captionDialog}
              className="workspace-preferences monitor-caption-settings"
              aria-labelledby="monitor-caption-settings-title"
            >
              <div className="workspace-preferences__panel">
                <header className="workspace-preferences__header">
                  <h2 id="monitor-caption-settings-title">
                    {t("大屏字幕设置")}
                  </h2>
                  <button
                    type="button"
                    aria-label={t("关闭字幕设置")}
                    onClick={() => captionDialog.current?.close()}
                  >
                    <X size={18} aria-hidden="true" />
                  </button>
                </header>
                <div className="workspace-preferences__body">
                  <fieldset>
                    <legend>{t("字幕模式")}</legend>
                    <div className="workspace-preferences__options">
                      <label>
                        <input
                          type="radio"
                          name="monitor-caption-mode"
                          checked={captionMode === null}
                          onChange={() => setCaptionMode(null)}
                        />
                        <span>{t("跟随设置")}</span>
                      </label>
                      {CAPTION_MODES.map(({ value, label }) => (
                        <label key={value}>
                          <input
                            type="radio"
                            name="monitor-caption-mode"
                            checked={captionMode === value}
                            onChange={() => setCaptionMode(value)}
                          />
                          <span>{t(label)}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                  <fieldset>
                    <legend>{t("字幕字号")}</legend>
                    <div className="workspace-preferences__options">
                      {CAPTION_SCALES.map(({ value, label }) => (
                        <label key={value}>
                          <input
                            type="radio"
                            name="monitor-caption-scale"
                            checked={captionScale === value}
                            onChange={() => {
                              setCaptionScale(value);
                              try {
                                localStorage.setItem(
                                  "harry.monitor.captionScale",
                                  String(value),
                                );
                              } catch {
                                // The current page still uses the selected size.
                              }
                            }}
                          />
                          <span>{t(label)}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                </div>
              </div>
            </dialog>
          ) : null}
        </section>

        {!presentationExpanded ? (
          <footer className="monitor-focus__footer broadcast-footer">
            <span className="broadcast-footer__note">
              <Radio size={14} aria-hidden="true" />
              {t("自动跟随最新字幕，可向上滚动查看最近上下文")}
            </span>
            <div className="broadcast-footer__actions">
              <nav className="broadcast-compat-links" aria-label={t("兼容视图")}>
                <span>{t("兼容视图")}</span>
                <a href={theme.workspaceHref("/en")}>{t("中译英")}</a>
                <a href={theme.workspaceHref("/zh")}>{t("英译中")}</a>
                <a href={theme.workspaceHref("/split")}>{t("双语监看")}</a>
              </nav>
              <details className="monitor-connection-details">
                <summary>
                  {t("连接详情")}
                  <ChevronDown size={14} aria-hidden="true" />
                </summary>
                <div className="monitor-connection-details__body">
                  <LanguageStatusCapsule
                    engineState={channelState.engineState}
                    healthStatus={channelState.healthStatus}
                    reason={channelState.reason}
                    backoffSeconds={channelState.backoffSeconds}
                    reconnectAttempt={channelState.reconnectAttempt}
                    needsSetup={needsSetup}
                    switching={switching}
                  />
                  <span>
                    {channelState.phase === "open"
                      ? t("本地字幕通道已连接")
                      : t("本地字幕通道未连接")}
                  </span>
                  {health?.port ? (
                    <span>
                      {t("本地端口")} {health.port}
                    </span>
                  ) : null}
                  {channelState.reason === "waiting_for_client" ? (
                    <span>{t("等待字幕客户端")}</span>
                  ) : null}
                </div>
              </details>
            </div>
          </footer>
        ) : null}
      </section>
      <SummaryWidget
        enabled={settings?.summary_enabled === true}
        liveSnapshot={summarySnapshot}
        onDisabled={handleSummaryDisabled}
      />
    </Frame>
  );
}
