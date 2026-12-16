import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { resolveApiUrl } from "../../lib/backendBridge";
import {
  ApiError,
  getAudioDevices,
  getConfig,
  getLatestSession,
  getOverlayStatus,
} from "../../shared/apiClient";
import type { OverlayStatus } from "../../shared/types";
import {
  ChannelSocket,
  type ChannelSocketOptions,
  type SocketPhase,
} from "../../shared/wsClient";
import {
  appendDiagnosticEvents,
  buildAudioDiagnosticsSample,
  buildDiagnosticReportText,
  buildSafeSettingsSummary,
  buildSessionDiagnostics,
  buildTransitionSnapshot,
  deriveAudioDiagnostics,
  deriveDiagnostics,
  diagnosticErrorMessage,
  diffDiagnosticTransitions,
  sanitizeDiagnosticText,
  toDiagnosticProbe,
  unavailableAudioSample,
  type AudioDiagnosticsSample,
  type DiagnosticBundle,
  type DiagnosticErrorMap,
  type DiagnosticHealth,
  type DiagnosticProbe,
  type DiagnosticTimelineEvent,
  type DiagnosticTransitionSnapshot,
  type ProviderDiagnosticsSummary,
  type SafeSettingsSummary,
  type SessionDiagnosticsSummary,
} from "./diagnosticsModel";

export interface DiagnosticsSocket {
  connect(): void;
  close(): void;
}

export type DiagnosticsSocketFactory = (
  options: ChannelSocketOptions,
) => DiagnosticsSocket;

export interface DiagnosticsFeedOptions {
  pollMs?: number;
  slowPollEvery?: number;
  socketFactory?: DiagnosticsSocketFactory;
  now?: () => number;
  monotonicNow?: () => number;
}

export interface DiagnosticsFeed {
  loading: boolean;
  paused: boolean;
  updatedAt: number | null;
  socketPhase: SocketPhase;
  probe: DiagnosticProbe | null;
  session: SessionDiagnosticsSummary | null;
  settings: SafeSettingsSummary | null;
  events: DiagnosticTimelineEvent[];
  errors: DiagnosticErrorMap;
  bundle: DiagnosticBundle;
  providerDiagnostics: ProviderDiagnosticsSummary | null;
  reportText: string;
  refreshNow: () => Promise<void>;
  pause: () => void;
  resume: () => void;
}

const defaultClock = () => Date.now();
const defaultMonotonicNow = () =>
  typeof performance !== "undefined" &&
  typeof performance.now === "function"
    ? performance.now()
    : Date.now();

const defaultSocketFactory: DiagnosticsSocketFactory = (options) =>
  new ChannelSocket("config", options);

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function safeNonNegativeNumber(value: unknown): number | null {
  const parsed =
    typeof value === "number"
      ? value
      : typeof value === "string" && value.trim()
        ? Number(value)
        : Number.NaN;
  if (!Number.isFinite(parsed) || parsed < 0) return null;
  return parsed;
}

function safeBoolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

export function buildProviderDiagnostics(
  health: DiagnosticHealth | null,
): ProviderDiagnosticsSummary | null {
  if (!health) return null;
  const root = health as unknown as Record<string, unknown>;
  const engineRoot = isObjectRecord(root.engine_diagnostics)
    ? root.engine_diagnostics
    : null;
  const main =
    engineRoot && isObjectRecord(engineRoot.main)
      ? engineRoot.main
      : null;
  const correction = isObjectRecord(root.correction_diagnostics)
    ? root.correction_diagnostics
    : null;
  if (!main && !correction) return null;

  const usage =
    main && isObjectRecord(main.usage) ? main.usage : null;
  const byType =
    usage && isObjectRecord(usage.by_type) ? usage.by_type : null;
  const segments =
    main && isObjectRecord(main.segments) ? main.segments : null;
  const finish =
    main && isObjectRecord(main.finish) ? main.finish : null;
  return {
    provider: sanitizeDiagnosticText(main?.provider ?? "", 64),
    state: sanitizeDiagnosticText(main?.state ?? "", 48),
    eventTotal: safeNonNegativeNumber(main?.event_total),
    reconnectCount: safeNonNegativeNumber(main?.reconnect_count),
    pendingSegments: safeNonNegativeNumber(segments?.pending),
    usageTotalSeconds: safeNonNegativeNumber(
      usage?.total_input_audio_seconds,
    ),
    usageTextSeconds: safeNonNegativeNumber(byType?.TEXT),
    usageAudioTextSeconds: safeNonNegativeNumber(byType?.AUDIO_TEXT),
    usageComplete: safeBoolean(finish?.usage_complete),
    finishReceived: safeBoolean(finish?.received),
    finishTimedOut: safeBoolean(finish?.timed_out),
    correctionEnabled: safeBoolean(correction?.enabled),
    correctionLlmCalls: safeNonNegativeNumber(
      correction?.llm_call_count,
    ),
    correctionNetworkRequests: safeNonNegativeNumber(
      correction?.network_request_count,
    ),
  };
}

async function fetchDiagnosticHealth(): Promise<DiagnosticHealth> {
  const url = await resolveApiUrl("/api/health?fast=1");
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  const payload = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;
  if (!response.ok) {
    throw new ApiError(
      response.status,
      String(payload.error || "health_request_failed"),
      String(payload.message || payload.error || `HTTP ${response.status}`),
    );
  }
  return payload as unknown as DiagnosticHealth;
}

interface OptionalAudioDiagnosticsResult {
  endpointFound: boolean;
  payload: unknown;
}

async function fetchOptionalAudioDiagnostics(): Promise<OptionalAudioDiagnosticsResult> {
  const url = await resolveApiUrl("/api/diagnostics/audio");
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if ([404, 405, 410, 501].includes(response.status)) {
    return { endpointFound: false, payload: null };
  }
  if (!response.ok) {
    throw new Error(`audio_diagnostics_http_${response.status}`);
  }
  const payload = await response.json().catch(() => null);
  return { endpointFound: true, payload };
}

export function useDiagnosticsFeed(
  options: DiagnosticsFeedOptions = {},
): DiagnosticsFeed {
  const pollMs = Math.max(500, options.pollMs ?? 3_000);
  const slowPollEvery = Math.max(1, Math.trunc(options.slowPollEvery ?? 4));
  const clock = options.now ?? defaultClock;
  const monotonicNow = options.monotonicNow ?? defaultMonotonicNow;
  const socketFactory = options.socketFactory ?? defaultSocketFactory;

  const [health, setHealth] = useState<DiagnosticHealth | null>(null);
  const [healthError, setHealthError] = useState("");
  const [probe, setProbe] = useState<DiagnosticProbe | null>(null);
  const [probeError, setProbeError] = useState("");
  const [overlay, setOverlay] = useState<OverlayStatus | null>(null);
  const [overlayError, setOverlayError] = useState("");
  const [session, setSession] = useState<SessionDiagnosticsSummary | null>(null);
  const [sessionError, setSessionError] = useState("");
  const [settings, setSettings] = useState<SafeSettingsSummary | null>(null);
  const [settingsError, setSettingsError] = useState("");
  const [audioSample, setAudioSample] = useState<AudioDiagnosticsSample | null>(
    null,
  );
  const [audioError, setAudioError] = useState("");
  const [audioChecked, setAudioChecked] = useState(false);
  const [socketPhase, setSocketPhase] = useState<SocketPhase>("idle");
  const [events, setEvents] = useState<DiagnosticTimelineEvent[]>([]);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [paused, setPaused] = useState(false);

  const mountedRef = useRef(true);
  const refreshSequenceRef = useRef(0);
  const appliedSequenceRef = useRef(0);
  const configRevisionRef = useRef(0);
  const overlayRevisionRef = useRef(0);
  const pausedRef = useRef(paused);
  const eventCounterRef = useRef(0);
  const previousAudioSampleRef = useRef<AudioDiagnosticsSample | null>(null);
  const transitionRef = useRef<DiagnosticTransitionSnapshot | null>(null);
  pausedRef.current = paused;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const socket = socketFactory({
      onPhase: (phase) => {
        if (active) setSocketPhase(phase);
      },
      onEvent: (event) => {
        if (!active) return;
        if (event.type === "config_updated" && event.settings) {
          configRevisionRef.current += 1;
          setSettings(buildSafeSettingsSummary(event.settings));
          setSettingsError("");
          return;
        }
        if (event.type === "overlay_status" && event.overlay) {
          overlayRevisionRef.current += 1;
          setOverlay(event.overlay);
          setOverlayError("");
        }
      },
    });
    socket.connect();
    return () => {
      active = false;
      socket.close();
    };
  }, [socketFactory]);

  const performRefresh = useCallback(
    async (includeSlow: boolean): Promise<void> => {
      if (!mountedRef.current) return;
      const requestId = refreshSequenceRef.current + 1;
      refreshSequenceRef.current = requestId;
      setLoading(true);

      const configRevisionAtStart = configRevisionRef.current;
      const overlayRevisionAtStart = overlayRevisionRef.current;

      const [
        healthResult,
        overlayResult,
        sessionResult,
        probeResult,
        configResult,
      ] = await Promise.allSettled([
        fetchDiagnosticHealth(),
        getOverlayStatus(),
        getLatestSession(),
        includeSlow ? getAudioDevices() : Promise.resolve(null),
        includeSlow ? getConfig() : Promise.resolve(null),
      ] as const);

      if (!mountedRef.current || requestId < appliedSequenceRef.current) return;
      appliedSequenceRef.current = requestId;
      const healthAudioSampleLocalMs = monotonicNow();

      if (healthResult.status === "fulfilled") {
        setHealth(healthResult.value);
        setHealthError("");
      } else {
        setHealthError(diagnosticErrorMessage(healthResult.reason));
      }

      if (overlayResult.status === "fulfilled") {
        if (overlayRevisionRef.current === overlayRevisionAtStart) {
          setOverlay(overlayResult.value);
        }
        setOverlayError("");
      } else if (
        overlayRevisionRef.current === overlayRevisionAtStart
      ) {
        setOverlayError(diagnosticErrorMessage(overlayResult.reason));
      }

      if (sessionResult.status === "fulfilled") {
        setSession(buildSessionDiagnostics(sessionResult.value, clock()));
        setSessionError("");
      } else {
        setSessionError(diagnosticErrorMessage(sessionResult.reason));
      }

      const healthAudioDiagnostics =
        healthResult.status === "fulfilled"
          ? healthResult.value.audio_diagnostics
          : undefined;
      if (
        healthAudioDiagnostics !== undefined &&
        healthAudioDiagnostics !== null
      ) {
        const sample = buildAudioDiagnosticsSample(
          healthAudioDiagnostics,
          clock(),
          previousAudioSampleRef.current,
          healthAudioSampleLocalMs,
        );
        previousAudioSampleRef.current = sample;
        setAudioSample(sample);
        setAudioError("");
        setAudioChecked(true);
      } else {
        try {
          const fallbackAudio = await fetchOptionalAudioDiagnostics();
          if (
            !mountedRef.current ||
            requestId < appliedSequenceRef.current
          ) {
            return;
          }
          const sample = fallbackAudio.endpointFound
            ? buildAudioDiagnosticsSample(
                fallbackAudio.payload,
                clock(),
                previousAudioSampleRef.current,
                monotonicNow(),
              )
            : unavailableAudioSample();
          previousAudioSampleRef.current = sample;
          setAudioSample(sample);
          setAudioError("");
          setAudioChecked(true);
        } catch (audioFetchError) {
          if (
            !mountedRef.current ||
            requestId < appliedSequenceRef.current
          ) {
            return;
          }
          setAudioError(diagnosticErrorMessage(audioFetchError));
          setAudioChecked(true);
        }
      }

      if (includeSlow) {
        if (probeResult.status === "fulfilled") {
          setProbe(toDiagnosticProbe(probeResult.value));
          setProbeError("");
        } else {
          setProbeError(diagnosticErrorMessage(probeResult.reason));
        }
        if (configResult.status === "fulfilled") {
          if (configRevisionRef.current === configRevisionAtStart) {
            const config = configResult.value;
            setSettings(
              buildSafeSettingsSummary(
                config?.user_settings || config?.settings || null,
              ),
            );
          }
          setSettingsError("");
        } else if (
          configRevisionRef.current === configRevisionAtStart
        ) {
          setSettingsError(diagnosticErrorMessage(configResult.reason));
        }
      }

      setUpdatedAt(clock());
      setLoading(false);
    },
    [clock, monotonicNow],
  );

  useEffect(() => {
    let tick = 0;
    void performRefresh(true);
    const handleVisibility = () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "visible" &&
        !pausedRef.current
      ) {
        void performRefresh(false);
      }
    };
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleVisibility);
    }
    const timer = window.setInterval(() => {
      if (pausedRef.current) return;
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "hidden"
      ) {
        return;
      }
      tick += 1;
      void performRefresh(tick % slowPollEvery === 0);
    }, pollMs);
    return () => {
      window.clearInterval(timer);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleVisibility);
      }
    };
  }, [performRefresh, pollMs, slowPollEvery]);

  const refreshNow = useCallback(
    () => performRefresh(true),
    [performRefresh],
  );
  const pause = useCallback(() => setPaused(true), []);
  const resume = useCallback(() => {
    setPaused(false);
    void performRefresh(false);
  }, [performRefresh]);

  const now = clock();
  const localMonotonicNow = monotonicNow();
  const audio = useMemo(
    () =>
      deriveAudioDiagnostics(
        audioSample,
        now,
        audioError,
        audioChecked,
        localMonotonicNow,
      ),
    [audioChecked, audioError, audioSample, localMonotonicNow, now],
  );
  const bundle = useMemo(
    () =>
      deriveDiagnostics({
        health,
        healthError,
        probe,
        probeError,
        overlay,
        overlayError,
        session,
        settings,
        audio,
        socketPhase,
        now,
      }),
    [
      health,
      healthError,
      probe,
      probeError,
      overlay,
      overlayError,
      session,
      settings,
      audio,
      socketPhase,
      now,
    ],
  );
  const providerDiagnostics = useMemo(
    () => buildProviderDiagnostics(health),
    [health],
  );
  const errors = useMemo<DiagnosticErrorMap>(
    () => ({
      健康接口: healthError,
      设备探测: probeError,
      实时状态: overlayError,
      会话记录: sessionError,
      配置读取: settingsError,
      音频遥测: audioError,
    }),
    [
      healthError,
      probeError,
      overlayError,
      sessionError,
      settingsError,
      audioError,
    ],
  );

  useEffect(() => {
    const snapshot = buildTransitionSnapshot({
      health,
      healthError,
      probe,
      probeError,
      overlay,
      overlayError,
      session,
      settings,
      audio,
      socketPhase,
      now: clock(),
      bundle,
      errors,
    });
    const additions = diffDiagnosticTransitions(
      transitionRef.current,
      snapshot,
      clock(),
      () => {
        eventCounterRef.current += 1;
        return `diagnostic-event-${eventCounterRef.current}`;
      },
    );
    transitionRef.current = snapshot;
    if (additions.length > 0) {
      setEvents((current) => appendDiagnosticEvents(current, additions));
    }
  }, [
    bundle,
    clock,
    errors,
    health,
    healthError,
    overlay,
    overlayError,
    probe,
    probeError,
    session,
    settings,
    audio,
    socketPhase,
  ]);

  const reportText = useMemo(
    () =>
      buildDiagnosticReportText({
        generatedAt: updatedAt ?? clock(),
        bundle,
        session,
        settings,
        socketPhase,
        events,
        errors,
        providerDiagnostics,
      }),
    [
      bundle,
      clock,
      errors,
      events,
      providerDiagnostics,
      session,
      settings,
      socketPhase,
      updatedAt,
    ],
  );

  return {
    loading,
    paused,
    updatedAt,
    socketPhase,
    probe,
    session,
    settings,
    events,
    errors,
    bundle,
    providerDiagnostics,
    reportText,
    refreshNow,
    pause,
    resume,
  };
}
