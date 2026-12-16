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
  MonitorPlay,
  Palette,
  Radio,
  RefreshCw,
  Settings2,
  SlidersHorizontal,
  WifiOff,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { QuickTermBar } from "../components/glossary/QuickTermBar";
import { Segmented, Select } from "../components/settings/Controls";
import { LanguageStatusCapsule } from "../components/status/LanguageStatusCapsule";
import { SummaryWidget } from "../components/summary/SummaryWidget";
import {
  AppearanceButton,
  BrandMark,
  useWorkspaceAppearance,
} from "../components/WorkspaceChrome";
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
type ConfigPhase = "loading" | "ready" | "error";

interface ChannelState {
  phase: SocketPhase;
  engineState: string;
  healthStatus: string;
  backoffSeconds: number;
  reconnectAttempt: number;
  reason: string;
  source: string;
  target: string;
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
  label: string;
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
  { id: "graphite", label: "石墨灰", swatch: "#181a1f" },
  { id: "black", label: "纯黑", swatch: "#050608" },
  { id: "slate", label: "深灰蓝", swatch: "#14263a" },
] as const;

const DISPLAY_MODES: Array<{ value: SubtitleDisplayMode; label: string }> = [
  { value: "bilingual", label: "双语" },
  { value: "translation", label: "译文" },
  { value: "original", label: "原文" },
];

const DISPLAY_SCALES = [1, 1.25, 1.5, 1.75, 2] as const;

type MonitorBackdrop = (typeof MONITOR_BACKDROPS)[number]["id"];

interface MonitorRouteInfo {
  channel: Channel;
  title: string;
  eyebrow: string;
  fixedTarget?: Exclude<LanguageCode, "auto">;
  defaultDisplayMode?: SubtitleDisplayMode;
}

function monitorRouteInfo(path: string): MonitorRouteInfo {
  const normalized = path.replace(/\/+$/, "") || "/";
  if (normalized === "/en") {
    return {
      channel: "en",
      title: "中译英单窗大屏",
      eyebrow: "兼容大屏 · 中译英",
      fixedTarget: "en",
    };
  }
  if (normalized === "/zh") {
    return {
      channel: "zh",
      title: "英译中单窗大屏",
      eyebrow: "兼容大屏 · 英译中",
      fixedTarget: "zh",
    };
  }
  if (normalized === "/split") {
    return {
      channel: "main",
      title: "单窗双语监看",
      eyebrow: "兼容大屏 · 双语监看",
      defaultDisplayMode: "bilingual",
    };
  }
  return {
    channel: "main",
    title: "实时同传控制台",
    eyebrow: "浏览器大屏 · 实时同传",
  };
}

function defaultDisplayScale(): number {
  if (typeof window === "undefined") return 1.25;
  if (window.innerWidth >= 1600) return 2;
  if (window.innerWidth >= 1200) return 1.75;
  if (window.innerWidth >= 1000) return 1.5;
  if (window.innerWidth >= 700) return 1.25;
  return 1;
}

function useChannel(
  channel: Channel,
  needsSetup: boolean,
  targetLang: string,
  enabled = true,
  onSummaryUpdate?: (snapshot: SummarySnapshot) => void,
  onConfigUpdate?: (settings: UserSettings) => void,
): ChannelState & { pipeline: SubtitlePipelineState } {
  const [state, setState] = useState<ChannelState>(INITIAL_CHANNEL);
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
      setState({
        ...INITIAL_CHANNEL,
        reason: "needs_setup",
      });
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
          const patchedTarget = sanitizeTargetForLang(
            rawPatchedTarget,
            patchedSource,
            targetLangRef.current,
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
              sourceLang:
                event.source_lang ?? event.source_language ?? current.sourceLang,
              targetLang:
                event.target_lang ?? event.target_language ?? current.targetLang,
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
        if (event.type === "engine_state") {
          setState((current) => ({
            ...current,
            engineState: event.state || "idle",
            healthStatus: event.health_status || event.state || "idle",
            backoffSeconds: Number(event.backoff_seconds || 0),
            reconnectAttempt: Number(event.reconnect_attempt || 0),
            reason: event.reason || "",
          }));
          return;
        }
        if (event.type === "subtitle" || event.type === "subtitle.final") {
          const incomingSource = event.source_text ?? event.source;
          const incomingTarget = event.target_text ?? event.target;
          const sourceForSanitize = String(
            incomingSource ?? pipelineRef.current.draft?.source ?? "",
          );
          const pipelineEvent: EngineEvent = { ...event };
          if (incomingSource !== undefined) {
            pipelineEvent.source_text = String(incomingSource);
          }
          if (incomingTarget !== undefined) {
            pipelineEvent.target_text = sanitizeTargetForLang(
              String(incomingTarget),
              sourceForSanitize,
              targetLangRef.current,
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
                  targetLangRef.current,
                )
              : current.target;
            const final = Boolean(
              event.is_final || event.type === "subtitle.final",
            );
            const idValue = final
              ? event.merged_with_prev_id ?? event.sent_id
              : event.sent_id;
            return {
              ...current,
              source: nextSource,
              target: nextTarget,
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

function languageName(code: string): string {
  const normalized = code.toLowerCase().split(/[-_]/, 1)[0];
  if (normalized === "auto") return "自动识别";
  if (normalized === "en") return "英语";
  if (normalized === "zh") return "中文";
  if (normalized === "ja") return "日语";
  if (normalized === "ko") return "韩语";
  if (normalized === "fr") return "法语";
  if (normalized === "es") return "西班牙语";
  if (normalized === "de") return "德语";
  if (normalized === "it") return "意大利语";
  return code || "未识别";
}

function directionLabel(state: ChannelState): string {
  if (!state.sourceLang || !state.targetLang) return "";
  return `${languageName(state.sourceLang)} → ${languageName(state.targetLang)}`;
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
  const [quickOpen, setQuickOpen] = useState(false);
  const { dark, appearance, toggleAppearance, workspaceHref } = theme;

  return (
    <main
      className="monitor-shell broadcast-shell"
      data-appearance={appearance}
    >
      <header className="monitor-topbar broadcast-topbar">
        <a href={workspaceHref("/")} className="monitor-brand">
          <BrandMark />
          <strong>HARRY Translate</strong>
        </a>
        <button
          type="button"
          className={`monitor-quick-toggle${quickOpen ? " is-active" : ""}`}
          aria-expanded={quickOpen}
          onClick={() => setQuickOpen((value) => !value)}
        >
          <BookmarkPlus size={16} aria-hidden="true" />
          快捷词条
        </button>
        <AppearanceButton
          id="monitor-appearance"
          dark={dark}
          onToggle={toggleAppearance}
        />
        <a href={workspaceHref("/settings")} className="monitor-settings">
          <Settings2 size={17} aria-hidden="true" />
          设置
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
  const theme = useWorkspaceAppearance();
  const route = useMemo(
    () => monitorRouteInfo(window.location.pathname),
    [],
  );
  const captionFrame = useRef<HTMLElement>(null);
  const [backdrop, setBackdrop] = useState<MonitorBackdrop>("graphite");
  const [displayScale, setDisplayScale] = useState(defaultDisplayScale);
  const [displayModeOverride, setDisplayModeOverride] =
    useState<SubtitleDisplayMode | null>(route.defaultDisplayMode ?? null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [windowExpanded, setWindowExpanded] = useState(false);
  const [fullscreenBusy, setFullscreenBusy] = useState(false);
  const presentationExpanded = isFullscreen || windowExpanded;

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [configPhase, setConfigPhase] = useState<ConfigPhase>("loading");
  const [loadError, setLoadError] = useState("");
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const [summarySnapshot, setSummarySnapshot] =
    useState<SummarySnapshot | null>(null);

  const loadMonitorData = useCallback(async () => {
    setConfigPhase("loading");
    setLoadError("");
    try {
      const [nextHealth, nextConfig] = await Promise.all([
        getHealth(),
        getConfig(),
      ]);
      setHealth(nextHealth);
      setConfig(nextConfig);
      setConfigPhase("ready");
    } catch {
      setHealth(null);
      setConfig(null);
      setLoadError("无法连接到本地翻译服务，请确认应用正在运行后重试。");
      setConfigPhase("error");
    }
  }, []);

  useEffect(() => {
    void loadMonitorData();
  }, [loadMonitorData]);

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
      if (event.key !== "Escape") return;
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

  const settings = config?.user_settings || config?.settings || null;
  const needsSetup =
    health?.needs_setup === true || config?.needs_setup === true;
  const effectiveTarget: Exclude<LanguageCode, "auto"> =
    route.fixedTarget || settings?.target_lang || "zh";
  const effectiveDisplayMode: SubtitleDisplayMode =
    displayModeOverride ??
    route.defaultDisplayMode ??
    settings?.subtitle_display_mode ??
    "bilingual";
  const displaySettings = useMemo(
    () =>
      settings
        ? {
            ...settings,
            subtitle_display_mode: effectiveDisplayMode,
          }
        : null,
    [effectiveDisplayMode, settings],
  );
  const channelReady = configPhase === "ready" && !needsSetup;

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

  const selectedChannel: Channel = route.channel;
  const channelState = useChannel(selectedChannel, needsSetup, effectiveTarget, channelReady, setSummarySnapshot, handleConfigUpdate);

  const entryCount =
    channelState.pipeline.entries.length +
    (channelState.pipeline.draft ? 1 : 0);
  const directionText =
    directionLabel(channelState) ||
    `${languageName(settings?.source_lang || "auto")} → ${languageName(effectiveTarget)}`;
  const canSwitchTarget = !route.fixedTarget;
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
      setSwitchError(error instanceof Error ? error.message : "切换失败");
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

  const engineFailed = ["auth_error", "quota_error", "closed"].includes(
    channelState.engineState,
  );
  const reconnecting =
    channelState.engineState === "reconnecting" ||
    channelState.healthStatus === "reconnecting(backoff)";
  const hasSubtitles =
    entryCount > 0 || Boolean(channelState.source.trim() || channelState.target.trim());

  let sessionLabel = "等待字幕";
  let sessionTone = "idle";
  if (configPhase === "loading") {
    sessionLabel = "正在读取配置";
    sessionTone = "attention";
  } else if (configPhase === "error") {
    sessionLabel = "配置读取失败";
    sessionTone = "error";
  } else if (needsSetup) {
    sessionLabel = "需要配置";
    sessionTone = "attention";
  } else if (channelState.reason === "realtime_disabled") {
    sessionLabel = "实时翻译未开启";
    sessionTone = "attention";
  } else if (engineFailed) {
    sessionLabel = "连接异常";
    sessionTone = "error";
  } else if (switching || reconnecting) {
    sessionLabel = switching ? "正在切换语言" : "正在重连";
    sessionTone = "attention";
  } else if (channelState.phase === "open") {
    sessionLabel = hasSubtitles ? "正在同传" : "已连接 · 等待字幕";
    sessionTone = "ready";
  } else if (channelState.phase === "connecting") {
    sessionLabel = "正在连接";
  } else if (channelState.phase === "closed") {
    sessionLabel = "连接已断开";
    sessionTone = "error";
  }

  let stageContent: ReactNode;
  if (configPhase === "loading") {
    stageContent = (
      <BroadcastState
        icon={<LoaderCircle size={24} className="spin" />}
        title="正在连接字幕服务"
        description="正在读取当前语言、字幕样式与实时通道配置。"
      />
    );
  } else if (configPhase === "error") {
    stageContent = (
      <BroadcastState
        tone="error"
        icon={<WifiOff size={24} />}
        title="无法读取大屏配置"
        description={loadError || "请确认本地翻译服务正在运行，然后重试。"}
        action={
          <button
            type="button"
            className="broadcast-state__button"
            onClick={() => void loadMonitorData()}
          >
            <RefreshCw size={15} aria-hidden="true" />
            重新加载
          </button>
        }
      />
    );
  } else if (needsSetup) {
    stageContent = (
      <BroadcastState
        tone="attention"
        icon={<Settings2 size={24} />}
        title="先完成翻译服务配置"
        description="配置好翻译服务凭据后，大屏会自动连接并显示实时字幕。"
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            前往设置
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
        fontScale={displayScale}
      />
    );
  } else if (channelState.reason === "realtime_disabled") {
    stageContent = (
      <BroadcastState
        tone="attention"
        icon={<Radio size={24} />}
        title="实时翻译当前未开启"
        description="在设置中打开实时翻译后，这里会自动开始显示字幕，无需刷新页面。"
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            前往设置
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
        title="字幕服务连接异常"
        description="页面会继续自动重试。可以前往设置检查模型、密钥与连接状态，详细原因保留在页面底部。"
        action={
          <a
            href={theme.workspaceHref("/settings")}
            className="broadcast-state__button"
          >
            检查设置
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
        title="正在连接实时字幕"
        description="连接成功后会自动开始跟随当前同传会话。"
      />
    );
  } else if (channelState.phase === "closed") {
    stageContent = (
      <BroadcastState
        icon={<LoaderCircle size={24} className="spin" />}
        title="字幕通道已断开"
        description="页面正在自动重连，不需要刷新浏览器。"
      />
    );
  } else {
    stageContent = (
      <BroadcastState
        icon={<Captions size={24} />}
        title="已连接，等待第一句字幕"
        description="开始说话或播放音频后，译文与最近上下文会显示在这里。"
      />
    );
  }

  return (
    <Frame quickOptionId={quickOptionId} theme={theme}>
      <section className="monitor-focus broadcast-focus">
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
                <MonitorPlay size={19} />
              </span>
              <div className="broadcast-toolbar__copy">
                <span className="broadcast-toolbar__eyebrow">{route.eyebrow}</span>
                <div className="broadcast-toolbar__headline">
                  <h1 id="monitor-route-title">{route.title}</h1>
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
                  <span>目标语言</span>
                  <Select
                    ariaLabel="目标语言快速切换"
                    value={effectiveTarget}
                    disabled={!settings || switching}
                    onChange={(next) => void changeTarget(next)}
                  >
                    {TARGET_LANGUAGES.map((language) => (
                      <option key={language.value} value={language.value}>
                        {language.label}
                      </option>
                    ))}
                  </Select>
                </div>
              ) : null}

              <div className="broadcast-mode-control">
                <Segmented<SubtitleDisplayMode>
                  label="大屏字幕模式"
                  value={effectiveDisplayMode}
                  options={DISPLAY_MODES}
                  onChange={setDisplayModeOverride}
                />
              </div>

              <div className="monitor-display-control broadcast-scale-control">
                <SlidersHorizontal size={15} aria-hidden="true" />
                <span>字号</span>
                <Select
                  ariaLabel="大屏字号"
                  value={String(displayScale)}
                  onChange={(next) => {
                    const parsed = Number(next);
                    if (Number.isFinite(parsed)) setDisplayScale(parsed);
                  }}
                >
                  {DISPLAY_SCALES.map((scale) => (
                    <option key={scale} value={String(scale)}>
                      {Math.round(scale * 100)}%
                    </option>
                  ))}
                </Select>
              </div>

              <div className="broadcast-backdrops" role="group" aria-label="字幕区背景">
                <Palette size={15} aria-hidden="true" />
                {MONITOR_BACKDROPS.map(({ id, label, swatch }) => (
                  <button
                    key={id}
                    type="button"
                    className={`broadcast-swatch${
                      backdrop === id ? " is-selected" : ""
                    }`}
                    style={{ "--swatch-color": swatch } as CSSProperties}
                    aria-label={`${label}背景`}
                    aria-pressed={backdrop === id}
                    title={label}
                    onClick={() => setBackdrop(id)}
                  />
                ))}
              </div>

              <button
                type="button"
                id="monitor-fullscreen"
                className="monitor-display-control broadcast-fullscreen"
                aria-disabled={fullscreenBusy || undefined}
                onClick={() => void toggleFullscreen()}
              >
                {presentationExpanded ? (
                  <Minimize size={16} aria-hidden="true" />
                ) : (
                  <Maximize size={16} aria-hidden="true" />
                )}
                {presentationExpanded ? "退出全屏" : "全屏"}
              </button>
            </div>
          </header>

          <div className="broadcast-canvas">
            <div className="broadcast-canvas__meta">
              <span className="broadcast-live" data-tone={sessionTone}>
                <i aria-hidden="true" />
                实时字幕
              </span>
              <span className="broadcast-direction">{directionText}</span>
              <span className="broadcast-context-count">
                <Captions size={14} aria-hidden="true" />
                {entryCount > 0 ? `${entryCount} 条上下文` : "自动跟随最新字幕"}
              </span>
            </div>

            {switchError ? (
              <p className="broadcast-switch-error" role="alert">
                {switchError}
              </p>
            ) : null}
            {channelState.reason &&
            sessionTone === "error" &&
            entryCount > 0 ? (
              <p className="broadcast-runtime-notice" role="status">
                连接异常，当前保留已显示的字幕并自动重试
              </p>
            ) : null}

            <div className="broadcast-canvas__body">{stageContent}</div>

            {presentationExpanded ? (
              <span className="broadcast-exit-hint">按 Esc 退出全屏</span>
            ) : null}
          </div>
        </section>

        {!presentationExpanded ? (
          <footer className="monitor-focus__footer broadcast-footer">
            <span className="broadcast-footer__note">
              <Radio size={14} aria-hidden="true" />
              自动跟随最新字幕，可向上滚动查看最近上下文
            </span>
            <div className="broadcast-footer__actions">
              <nav className="broadcast-compat-links" aria-label="兼容视图">
                <span>兼容视图</span>
                <a href={theme.workspaceHref("/en")}>中译英</a>
                <a href={theme.workspaceHref("/zh")}>英译中</a>
                <a href={theme.workspaceHref("/split")}>双语监看</a>
              </nav>
              <details className="monitor-connection-details">
                <summary>
                  连接详情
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
                      ? "本地字幕通道已连接"
                      : "本地字幕通道未连接"}
                  </span>
                  {health?.port ? <span>本地端口 {health.port}</span> : null}
                  {channelState.reason === "waiting_for_client" ? (
                    <span>等待字幕客户端</span>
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
