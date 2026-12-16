import type {
  AudioInputProbe,
  EngineEvent,
  HealthResponse,
  OverlayStatus,
  UserSettings,
} from "../../shared/types";
import type { SocketPhase } from "../../shared/wsClient";

export const ACTIVE_OUTPUT_WINDOW_MS = 15_000;
export const MAX_DIAGNOSTIC_EVENTS = 40;
export const STALE_AUDIO_WINDOW_MS = 4_000;
export const SILENCE_RMS_THRESHOLD = 8;

export type DiagnosticTone = "neutral" | "good" | "warn" | "error";

export interface DiagnosticHealth extends HealthResponse {
  engine_states?: Record<string, EngineEvent>;
  audio_diagnostics?: unknown;
}

export interface DiagnosticProbe {
  backend: string;
  status: string;
  loopbackAvailable: boolean;
  loopbackDeviceCount: number;
  inputDeviceCount: number;
  hint: string;
}

export interface SafeSettingsSummary {
  activeProvider: string;
  activeModel: string;
  translationMode: string;
  sourceLang: string;
  targetLang: string;
  audioInput: string;
  inputDevice: string;
}

export interface ProviderDiagnosticsSummary {
  provider: string;
  state: string;
  eventTotal: number | null;
  reconnectCount: number | null;
  pendingSegments: number | null;
  usageTotalSeconds: number | null;
  usageTextSeconds: number | null;
  usageAudioTextSeconds: number | null;
  usageComplete: boolean | null;
  finishReceived: boolean | null;
  finishTimedOut: boolean | null;
  correctionEnabled: boolean | null;
  correctionLlmCalls: number | null;
  correctionNetworkRequests: number | null;
}

export interface SessionDiagnosticsSummary {
  available: boolean;
  entryCount: number;
  lastActivityAt: number | null;
  sinceLastActivityMs: number | null;
  sourceLang: string;
  targetLang: string;
  audioSource: string;
}

export interface CaptureDiagnostics {
  tone: DiagnosticTone;
  headline: string;
  detail: string;
  backend: string;
  inputMode: string;
  inputDevice: string;
  probeStatus: string;
  loopbackStatus: string;
  errorCode: string;
  errorHint: string;
}

export interface ConnectionDiagnostics {
  tone: DiagnosticTone;
  headline: string;
  detail: string;
  engineChannel: string;
  engineState: string;
  healthStatus: string;
  reason: string;
  retryAttempt: number;
  backoffSeconds: number;
  overlayActive: boolean;
  overlayVisible: boolean;
  overlayRunning: boolean;
  overlayStopError: string;
  socketPhase: SocketPhase;
  socketLabel: string;
  needsSetup: boolean;
  realtimeActive: boolean;
}

export interface OutputDiagnostics {
  tone: DiagnosticTone;
  headline: string;
  detail: string;
  entryCount: number;
  ageMs: number | null;
  recent: boolean;
}

export type AudioFlowState =
  | "flowing"
  | "silent"
  | "stalled"
  | "idle"
  | "error"
  | "unavailable"
  | "unknown";

export interface SampledMonotonicClock {
  backendNowSeconds: number;
  sampledAtLocalMs: number;
  confirmed: boolean;
  lastObservedBackendSeconds: number | null;
}

export interface AudioSourceDiagnostics {
  id: string;
  label: string;
  state: string;
  errorCode: string;
  callbacks: number | null;
  callbacksDelta: number | null;
  callbackBytes: number | null;
  droppedInputChunks: number | null;
  droppedInputChunksDelta: number | null;
  framesIn: number | null;
  framesInDelta: number | null;
  lastCallbackMonotonic: number | null;
  lastErrorMonotonic: number | null;
}

export type AudioSourceDiagnosticsMap = Record<string, AudioSourceDiagnostics>;

export interface AudioDiagnosticsSample {
  available: boolean;
  reported: boolean;
  status: string;
  backendState: string;
  source: string;
  backend: string;
  device: string;
  running: boolean | null;
  active: boolean | null;
  streamActive: boolean | null;
  framesCaptured: number | null;
  framesProcessed: number | null;
  framesAccepted: number | null;
  framesDropped: number | null;
  captureCallbacks: number | null;
  captureErrors: number | null;
  callbackErrors: number | null;
  callbackOverflows: number | null;
  callbackStatusEvents: number | null;
  silentFrames: number | null;
  framesDelta: number | null;
  processedDelta: number | null;
  acceptedDelta: number | null;
  callbacksDelta: number | null;
  captureErrorsDelta: number | null;
  callbackErrorsDelta: number | null;
  overflowDelta: number | null;
  statusEventsDelta: number | null;
  silentFramesDelta: number | null;
  lastCallbackMonotonic: number | null;
  lastStatusMonotonic: number | null;
  lastOverflowMonotonic: number | null;
  lastCaptureErrorMonotonic: number | null;
  lastFrameGeneratedMonotonic: number | null;
  lastFrameRoutedMonotonic: number | null;
  lastEventMonotonic: number | null;
  monotonicClock: SampledMonotonicClock | null;
  rms: number | null;
  peak: number | null;
  reportedLevel: number | null;
  silent: boolean | null;
  lastFrameAt: number | null;
  errorCode: string;
  observedAt: number | null;
  sources: AudioSourceDiagnosticsMap;
}

export interface AudioDiagnosticsSnapshot {
  available: boolean;
  endpointFound: boolean;
  flow: AudioFlowState;
  tone: DiagnosticTone;
  headline: string;
  detail: string;
  status: string;
  backendState: string;
  source: string;
  backend: string;
  device: string;
  running: boolean | null;
  active: boolean | null;
  streamActive: boolean | null;
  framesCaptured: number | null;
  framesProcessed: number | null;
  framesAccepted: number | null;
  framesDropped: number | null;
  captureCallbacks: number | null;
  captureErrors: number | null;
  callbackErrors: number | null;
  callbackOverflows: number | null;
  callbackStatusEvents: number | null;
  silentFrames: number | null;
  framesDelta: number | null;
  processedDelta: number | null;
  acceptedDelta: number | null;
  callbacksDelta: number | null;
  captureErrorsDelta: number | null;
  callbackErrorsDelta: number | null;
  overflowDelta: number | null;
  statusEventsDelta: number | null;
  silentFramesDelta: number | null;
  rms: number | null;
  peak: number | null;
  recentLevel: number | null;
  silent: boolean | null;
  lastFrameAt: number | null;
  lastFrameAgeMs: number | null;
  lastGeneratedAgeMs: number | null;
  lastRoutedAgeMs: number | null;
  lastEventAgeMs: number | null;
  recoveredFromDegraded: boolean;
  errorCode: string;
  observedAt: number | null;
  sources: AudioSourceDiagnosticsMap;
}

export interface DiagnosticFlowStage {
  id: "capture" | "connection" | "output";
  label: string;
  value: string;
  tone: DiagnosticTone;
}

export interface DiagnosticBundle {
  tone: DiagnosticTone;
  headline: string;
  nextStep: string;
  capture: CaptureDiagnostics;
  audio: AudioDiagnosticsSnapshot;
  connection: ConnectionDiagnostics;
  output: OutputDiagnostics;
  stages: DiagnosticFlowStage[];
}

export interface DiagnosticTimelineEvent {
  id: string;
  at: number;
  tone: DiagnosticTone;
  title: string;
  detail: string;
}

export interface DiagnosticErrorMap {
  "健康接口": string;
  "设备探测": string;
  "实时状态": string;
  "会话记录": string;
  "配置读取": string;
  "音频遥测": string;
}

export interface DiagnosticTransitionSnapshot {
  socketPhase: SocketPhase;
  socketLabel: string;
  captureKey: string;
  captureLabel: string;
  captureTone: DiagnosticTone;
  audioKey: string;
  audioLabel: string;
  audioTone: DiagnosticTone;
  engineKey: string;
  engineLabel: string;
  engineTone: DiagnosticTone;
  activeKey: string;
  activeLabel: string;
  activityKey: string;
  activityLabel: string;
  activityAt: number | null;
  errors: Record<string, string>;
}

export interface DiagnosticsDerivationInput {
  health: DiagnosticHealth | null;
  healthError: string;
  probe: DiagnosticProbe | null;
  probeError: string;
  overlay: OverlayStatus | null;
  overlayError: string;
  session: SessionDiagnosticsSummary | null;
  settings: SafeSettingsSummary | null;
  audio: AudioDiagnosticsSnapshot;
  socketPhase: SocketPhase;
  now: number;
}

export interface DiagnosticReportInput {
  generatedAt: number;
  bundle: DiagnosticBundle;
  session: SessionDiagnosticsSummary | null;
  settings: SafeSettingsSummary | null;
  socketPhase: SocketPhase;
  events: DiagnosticTimelineEvent[];
  errors: DiagnosticErrorMap;
  providerDiagnostics?: ProviderDiagnosticsSummary | null;
}

function finiteNumber(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function sanitizeDiagnosticText(value: unknown, maxLength = 160): string {
  if (value === null || value === undefined) return "";
  let text = String(value)
    .replace(/[\u0000-\u001f\u007f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  text = text
    .replace(/sk-[A-Za-z0-9_-]{6,}/gi, "[redacted]")
    .replace(/\b(Bearer\s+)[A-Za-z0-9._~+/=-]+/gi, "$1[redacted]")
    .replace(
      /\b((?:api[_-]?key|access[_-]?key(?:[_-]?(?:id|secret))?|token|secret|password|authorization)\s*[=:]\s*)[^\s&,;]+/gi,
      "$1[redacted]",
    )
    .replace(/([?&](?:token|key|secret|code|signature)=)[^&\s]+/gi, "$1[redacted]")
    .replace(/(https?:\/\/[^/\s?#]+)[^\s]*/gi, "$1/[redacted]");
  const limit = Math.max(8, Math.trunc(maxLength));
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}

export function sanitizeDiagnosticCode(value: unknown, maxLength = 64): string {
  const text = sanitizeDiagnosticText(value, maxLength)
    .replace(/[^A-Za-z0-9_.:/() +-]/g, "_")
    .replace(/\s+/g, "_")
    .replace(/_+/g, "_")
    .replace(/^_+|_+$/g, "");
  return text || "unknown";
}

export function diagnosticErrorMessage(error: unknown): string {
  if (isRecord(error)) {
    const status = finiteNumber(error.status);
    const code = typeof error.code === "string" ? error.code : "";
    if (status !== null && code) {
      return sanitizeDiagnosticText(`http_${Math.trunc(status)}:${code}`, 96);
    }
    if (code) return sanitizeDiagnosticCode(code, 96);
    if (error.name === "TypeError") return "network_unavailable";
    if (typeof error.message === "string") {
      if (/failed to fetch|networkerror|load failed/i.test(error.message)) {
        return "network_unavailable";
      }
      return sanitizeDiagnosticText(error.message, 120);
    }
  }
  if (typeof error === "string") {
    if (/failed to fetch|networkerror|load failed/i.test(error)) {
      return "network_unavailable";
    }
    return sanitizeDiagnosticText(error, 120);
  }
  return "request_failed";
}

export function socketPhaseLabel(phase: SocketPhase): string {
  const labels: Record<SocketPhase, string> = {
    idle: "未连接",
    connecting: "连接中",
    open: "已连接",
    closed: "已断开（自动重连）",
  };
  return labels[phase] || phase;
}

export function audioInputLabel(mode: string): string {
  const labels: Record<string, string> = {
    microphone: "仅麦克风",
    system: "仅系统声音",
    both: "麦克风 + 系统声音",
  };
  return labels[mode] || sanitizeDiagnosticText(mode || "未知", 32);
}

export function translationModeLabel(mode: string): string {
  if (mode === "bidirectional") return "双向翻译";
  if (mode === "single") return "单向翻译";
  return sanitizeDiagnosticText(mode || "未知", 32);
}

export function formatDurationShort(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "暂无";
  const bounded = Math.max(0, Math.round(ms));
  if (bounded < 1_000) return "刚刚";
  if (bounded < 60_000) return `${Math.round(bounded / 1_000)} 秒前`;
  if (bounded < 3_600_000) return `${Math.floor(bounded / 60_000)} 分钟前`;
  if (bounded < 86_400_000) return `${Math.floor(bounded / 3_600_000)} 小时前`;
  return `${Math.floor(bounded / 86_400_000)} 天前`;
}

export function formatClockTime(at: number): string {
  if (!Number.isFinite(at)) return "--:--:--";
  const date = new Date(at);
  const hours = String(date.getHours()).padStart(2, "0");
  const minutes = String(date.getMinutes()).padStart(2, "0");
  const seconds = String(date.getSeconds()).padStart(2, "0");
  return `${hours}:${minutes}:${seconds}`;
}

export function toDiagnosticProbe(
  probe: AudioInputProbe | null | undefined,
): DiagnosticProbe | null {
  if (!probe) return null;
  return {
    backend: sanitizeDiagnosticText(probe.backend || "unknown", 48),
    status: sanitizeDiagnosticText(probe.status || "unknown", 48),
    loopbackAvailable: probe.loopback_available === true,
    loopbackDeviceCount: Array.isArray(probe.loopback_devices)
      ? probe.loopback_devices.length
      : 0,
    inputDeviceCount: Array.isArray(probe.input_devices)
      ? probe.input_devices.length
      : 0,
    hint: sanitizeDiagnosticText(probe.hint || "", 180),
  };
}

export function buildSafeSettingsSummary(
  settings: UserSettings | null | undefined,
): SafeSettingsSummary | null {
  if (!settings) return null;
  return {
    activeProvider: sanitizeDiagnosticText(
      settings.active_provider || settings.provider || "unknown",
      48,
    ),
    activeModel: sanitizeDiagnosticText(
      settings.active_model || settings.model || "unknown",
      72,
    ),
    translationMode: sanitizeDiagnosticText(
      settings.translation_mode || "single",
      32,
    ),
    sourceLang: sanitizeDiagnosticText(settings.source_lang || "auto", 24),
    targetLang: sanitizeDiagnosticText(settings.target_lang || "zh", 24),
    audioInput: sanitizeDiagnosticText(settings.audio_input || "microphone", 32),
    inputDevice: sanitizeDiagnosticText(settings.input_device || "", 96),
  };
}

export function buildSessionDiagnostics(
  payload: unknown,
  now: number,
): SessionDiagnosticsSummary {
  const clock = Number.isFinite(now) ? now : Date.now();
  const empty: SessionDiagnosticsSummary = {
    available: false,
    entryCount: 0,
    lastActivityAt: null,
    sinceLastActivityMs: null,
    sourceLang: "",
    targetLang: "",
    audioSource: "",
  };
  if (!isRecord(payload)) return empty;
  const rawSession =
    isRecord(payload.session) ? payload.session : payload;
  if (!isRecord(rawSession)) return empty;

  const entries = Array.isArray(rawSession.entries) ? rawSession.entries : [];
  let maximumEndMs: number | null = null;
  for (const entry of entries) {
    if (!isRecord(entry)) continue;
    const endMs = finiteNumber(entry.end_ms);
    if (endMs === null) continue;
    maximumEndMs =
      maximumEndMs === null ? Math.max(0, endMs) : Math.max(maximumEndMs, endMs);
  }

  const createdAt =
    typeof rawSession.created_at === "string"
      ? Date.parse(rawSession.created_at)
      : Number.NaN;
  const clientSavedAt = finiteNumber(rawSession.clientSavedAt);
  let lastActivityAt: number | null = null;
  if (entries.length > 0) {
    if (Number.isFinite(createdAt) && maximumEndMs !== null) {
      lastActivityAt = createdAt + Math.max(0, maximumEndMs);
    } else if (clientSavedAt !== null && clientSavedAt > 0) {
      lastActivityAt = clientSavedAt;
    }
  }

  return {
    available: true,
    entryCount: entries.length,
    lastActivityAt,
    sinceLastActivityMs:
      lastActivityAt === null ? null : Math.max(0, Math.round(clock - lastActivityAt)),
    sourceLang: sanitizeDiagnosticText(rawSession.source_lang || "", 24),
    targetLang: sanitizeDiagnosticText(rawSession.target_lang || "", 24),
    audioSource: sanitizeDiagnosticText(rawSession.audio_source || "", 32),
  };
}

const AUDIO_CONTAINER_KEYS = [
  "audio",
  "audio_diagnostics",
  "audioDiagnostics",
  "capture",
  "stream",
  "input",
  "pipeline",
  "snapshot",
  "data",
  "diagnostics",
  "status",
  "metrics",
  "audio_metrics",
  "audioMetrics",
  "capture_stats",
  "captureStats",
  "frames",
  "frame",
  "frame_stats",
  "frameStats",
  "levels",
  "level_stats",
  "levelStats",
] as const;

function collectAudioContainers(payload: Record<string, unknown>): Record<string, unknown>[] {
  const containers: Record<string, unknown>[] = [];
  const seen = new Set<Record<string, unknown>>();
  const walk = (record: Record<string, unknown>, depth: number) => {
    if (seen.has(record) || depth > 3) return;
    seen.add(record);
    containers.push(record);
    for (const key of AUDIO_CONTAINER_KEYS) {
      const child = record[key];
      if (isRecord(child) && !Array.isArray(child)) {
        walk(child, depth + 1);
      }
    }
  };
  walk(payload, 0);
  return containers;
}

function pickAudioValue(
  containers: Record<string, unknown>[],
  keys: string[],
  extraPaths: string[] = [],
): unknown {
  for (const key of keys) {
    for (const container of containers) {
      const value = container[key];
      if (value !== undefined && value !== null) return value;
    }
  }
  for (const path of extraPaths) {
    const segments = path.split(".");
    for (const container of containers) {
      let current: unknown = container;
      let valid = true;
      for (const segment of segments) {
        if (!isRecord(current) || !(segment in current)) {
          valid = false;
          break;
        }
        current = current[segment];
      }
      if (valid && current !== undefined && current !== null) return current;
    }
  }
  return undefined;
}

function readBooleanValue(value: unknown): boolean | null {
  if (typeof value === "boolean") return value;
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (
      [
        "true",
        "yes",
        "on",
        "running",
        "active",
        "capturing",
        "streaming",
        "ready",
        "live",
      ].includes(normalized)
    ) {
      return true;
    }
    if (
      [
        "false",
        "no",
        "off",
        "stopped",
        "idle",
        "closed",
        "error",
        "failed",
        "paused",
        "inactive",
        "unavailable",
        "disabled",
        "offline",
        "missing",
      ].includes(normalized)
    ) {
      return false;
    }
  }
  return null;
}

function readCountValue(value: unknown): number | null {
  const numberValue = finiteNumber(value);
  if (numberValue === null || numberValue < 0) return null;
  return Math.trunc(numberValue);
}

function readLevelValue(value: unknown): number | null {
  const numberValue = finiteNumber(value);
  if (numberValue === null || numberValue < 0) return null;
  return Math.round(numberValue * 100) / 100;
}

function readMonotonicSeconds(value: unknown): number | null {
  const numberValue = finiteNumber(value);
  if (numberValue === null || numberValue < 0) return null;
  return numberValue;
}

function maxMonotonic(values: Array<number | null>): number | null {
  let maximum: number | null = null;
  for (const value of values) {
    if (value === null) continue;
    maximum = maximum === null ? value : Math.max(maximum, value);
  }
  return maximum;
}

function parseTimestampMs(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    if (value <= 0) return null;
    if (value >= 1_000_000_000_000) return Math.trunc(value);
    if (value >= 1_000_000_000) return Math.trunc(value * 1_000);
    return null;
  }
  if (typeof value === "string" && value.trim()) {
    const numeric = Number(value);
    if (Number.isFinite(numeric)) return parseTimestampMs(numeric);
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function readAudioErrorCode(containers: Record<string, unknown>[]): string {
  const explicit = pickAudioValue(containers, [
    "error_code",
    "errorCode",
    "last_error_code",
    "lastErrorCode",
    "capture_error_code",
    "captureErrorCode",
  ]);
  if (explicit !== undefined) {
    return sanitizeDiagnosticText(explicit, 80);
  }
  const rawError = pickAudioValue(containers, [
    "error",
    "last_error",
    "lastError",
    "capture_error",
    "captureError",
  ]);
  if (isRecord(rawError)) {
    const code = rawError.code ?? rawError.error_code ?? rawError.errorCode;
    if (code !== undefined) return sanitizeDiagnosticText(code, 80);
    return "";
  }
  if (typeof rawError === "string") {
    const trimmed = rawError.trim();
    if (!trimmed || /^(none|null|ok|false)$/i.test(trimmed)) return "";
    return sanitizeDiagnosticText(trimmed, 80);
  }
  return "";
}

const AUDIO_SOURCE_LABELS: Record<string, string> = {
  microphone: "麦克风",
  system: "系统声音",
};

function audioSourceLabel(id: string): string {
  return AUDIO_SOURCE_LABELS[id] || sanitizeDiagnosticText(id, 32);
}

function readSourceList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const sources: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") continue;
    const id = sanitizeDiagnosticCode(item, 32);
    if (id && id !== "unknown" && !sources.includes(id)) {
      sources.push(id);
    }
  }
  return sources;
}

function normalizeAudioSources(
  backendDetails: Record<string, unknown> | null,
  previousSources: AudioSourceDiagnosticsMap | null | undefined,
): {
  backendState: string;
  sources: AudioSourceDiagnosticsMap;
} {
  if (!backendDetails) {
    return { backendState: "", sources: {} };
  }
  const backendStateValue = backendDetails.state ?? backendDetails.status;
  const backendState =
    backendStateValue === undefined || backendStateValue === null
      ? ""
      : sanitizeDiagnosticCode(backendStateValue, 24).toLowerCase();
  const rawSources = isRecord(backendDetails.sources)
    ? backendDetails.sources
    : {};
  const rawBySource = new Map<
    string,
    { raw: Record<string, unknown> | null; state: string }
  >();

  for (const [rawId, rawSource] of Object.entries(rawSources)) {
    const id = sanitizeDiagnosticCode(rawId, 32);
    if (!id || id === "unknown") continue;
    const source = isRecord(rawSource) && !Array.isArray(rawSource)
      ? rawSource
      : null;
    const rawState = source
      ? source.state ?? source.status ?? source.capture_state ?? source.captureState
      : undefined;
    const state =
      rawState === undefined || rawState === null
        ? ""
        : sanitizeDiagnosticCode(rawState, 24).toLowerCase();
    rawBySource.set(id, { raw: source, state });
  }

  const stateLists: Array<[string, string]> = [
    ["active_sources", "active"],
    ["stalled_sources", "stalled"],
    ["failed_sources", "failed"],
    ["usable_sources", "usable"],
  ];
  for (const [key, inferredState] of stateLists) {
    for (const id of readSourceList(backendDetails[key])) {
      const existing = rawBySource.get(id);
      if (!existing) {
        rawBySource.set(id, { raw: null, state: inferredState });
      } else if (
        key === "failed_sources" ||
        key === "stalled_sources" ||
        !existing.state ||
        existing.state === "unknown"
      ) {
        existing.state = inferredState;
      }
    }
  }

  const sources: AudioSourceDiagnosticsMap = {};
  for (const [id, entry] of rawBySource.entries()) {
    const raw = entry.raw;
    const callbacks = readCountValue(
      raw ? raw.callbacks ?? raw.callback_count ?? raw.callbackCount : null,
    );
    const callbackBytes = readCountValue(
      raw ? raw.callback_bytes ?? raw.callbackBytes : null,
    );
    const droppedInputChunks = readCountValue(
      raw
        ? raw.dropped_input_chunks ??
            raw.droppedInputChunks ??
            raw.dropped_chunks ??
            raw.droppedChunks
        : null,
    );
    const framesIn = readCountValue(
      raw ? raw.frames_in ?? raw.framesIn : null,
    );
    const previous = previousSources?.[id] ?? null;
    sources[id] = {
      id,
      label: audioSourceLabel(id),
      state: entry.state || "unknown",
      errorCode: raw ? readAudioErrorCode([raw]) : "",
      callbacks,
      callbacksDelta: counterDelta(callbacks, previous?.callbacks),
      callbackBytes,
      droppedInputChunks,
      droppedInputChunksDelta: counterDelta(
        droppedInputChunks,
        previous?.droppedInputChunks,
      ),
      framesIn,
      framesInDelta: counterDelta(framesIn, previous?.framesIn),
      lastCallbackMonotonic: raw
        ? readMonotonicSeconds(
            raw.last_callback_monotonic ?? raw.lastCallbackMonotonic,
          )
        : null,
      lastErrorMonotonic: raw
        ? readMonotonicSeconds(
            raw.last_error_monotonic ?? raw.lastErrorMonotonic,
          )
        : null,
    };
  }
  return { backendState, sources };
}

export function unavailableAudioSample(): AudioDiagnosticsSample {
  return {
    available: false,
    reported: false,
    status: "",
    backendState: "",
    source: "",
    backend: "",
    device: "",
    running: null,
    active: null,
    streamActive: null,
    framesCaptured: null,
    framesProcessed: null,
    framesAccepted: null,
    framesDropped: null,
    captureCallbacks: null,
    captureErrors: null,
    callbackErrors: null,
    callbackOverflows: null,
    callbackStatusEvents: null,
    silentFrames: null,
    framesDelta: null,
    processedDelta: null,
    acceptedDelta: null,
    callbacksDelta: null,
    captureErrorsDelta: null,
    callbackErrorsDelta: null,
    overflowDelta: null,
    statusEventsDelta: null,
    silentFramesDelta: null,
    lastCallbackMonotonic: null,
    lastStatusMonotonic: null,
    lastOverflowMonotonic: null,
    lastCaptureErrorMonotonic: null,
    lastFrameGeneratedMonotonic: null,
    lastFrameRoutedMonotonic: null,
    lastEventMonotonic: null,
    monotonicClock: null,
    rms: null,
    peak: null,
    reportedLevel: null,
    silent: null,
    lastFrameAt: null,
    errorCode: "",
    observedAt: null,
    sources: {},
  };
}

function counterDelta(
  current: number | null,
  previous: number | null | undefined,
): number | null {
  if (current === null || previous === null || previous === undefined) {
    return null;
  }
  return current >= previous ? current - previous : null;
}

export function buildAudioDiagnosticsSample(
  payload: unknown,
  now: number,
  previous?: AudioDiagnosticsSample | null,
  localMonotonicMs?: number,
): AudioDiagnosticsSample {
  if (!isRecord(payload) || Array.isArray(payload)) {
    return unavailableAudioSample();
  }
  const containers = collectAudioContainers(payload);
  const availableFlag = readBooleanValue(payload.available);
  const okFlag = readBooleanValue(payload.ok);
  const available = availableFlag !== false && okFlag !== false;
  const rawStatus = pickAudioValue(containers, [
    "status",
    "capture_status",
    "captureStatus",
    "stream_status",
    "streamStatus",
  ]);
  const status =
    rawStatus === undefined
      ? ""
      : sanitizeDiagnosticCode(rawStatus, 48);
  const running = readBooleanValue(
    pickAudioValue(containers, [
      "running",
      "is_running",
      "isRunning",
      "capture_running",
      "captureRunning",
      "stream_running",
      "streamRunning",
      "capture_active",
      "captureActive",
      "capture_state",
      "captureState",
      "stream_state",
      "streamState",
    ]),
  );
  const active = readBooleanValue(
    pickAudioValue(containers, [
      "active",
      "is_active",
      "isActive",
      "capturing",
      "is_capturing",
      "isCapturing",
      "receiving_audio",
      "receivingAudio",
      "has_audio",
      "hasAudio",
      "flowing",
    ]),
  );
  const streamActive = readBooleanValue(
    pickAudioValue(containers, [
      "stream_active",
      "streamActive",
      "input_stream_active",
      "inputStreamActive",
    ]),
  );
  const source = sanitizeDiagnosticText(
    pickAudioValue(containers, [
      "audio_source",
      "audioSource",
      "input_mode",
      "inputMode",
      "source_mode",
      "sourceMode",
      "mode",
      "source",
    ]) ?? "",
    32,
  );
  let backend = sanitizeDiagnosticText(
    pickAudioValue(containers, ["audio_backend", "audioBackend", "backend"]) ?? "",
    48,
  );
  const rawBackendDetails = pickAudioValue(containers, [
    "backend_details",
    "backendDetails",
  ]);
  const backendDetails =
    isRecord(rawBackendDetails) && !Array.isArray(rawBackendDetails)
      ? rawBackendDetails
      : null;
  const { backendState, sources } = normalizeAudioSources(
    backendDetails,
    previous?.sources,
  );
  if (backend === "dual-source" && Object.keys(sources).length > 0) {
    const sourceStatus = (key: string, label: string) => {
      const source = sources[key];
      if (!source) return `${label} --`;
      return `${label} ${source.state}${
        source.droppedInputChunks !== null
          ? ` 丢帧 ${source.droppedInputChunks}`
          : ""
      }`;
    };
    backend = sanitizeDiagnosticText(
      [
        backend,
        sourceStatus("microphone", "麦克风"),
        sourceStatus("system", "系统声音"),
      ].join(" · "),
      120,
    );
  }
  const rawDevice = pickAudioValue(containers, [
    "device_name",
    "deviceName",
    "input_device",
    "inputDevice",
    "device",
  ]);
  const device = sanitizeDiagnosticText(
    isRecord(rawDevice) ? rawDevice.name ?? rawDevice.label ?? "" : rawDevice ?? "",
    96,
  );
  const framesCaptured = readCountValue(
    pickAudioValue(
      containers,
      [
        "frames_generated",
        "framesGenerated",
        "frames_captured",
        "framesCaptured",
        "frames_received",
        "framesReceived",
        "captured_frames",
        "capturedFrames",
        "audio_frames",
        "audioFrames",
        "total_frames",
        "totalFrames",
        "frames_total",
        "framesTotal",
        "frame_count",
        "frameCount",
        "frames_seen",
        "framesSeen",
      ],
      ["frames.received", "frames.captured", "frame_stats.received"],
    ),
  );
  const framesProcessed = readCountValue(
    pickAudioValue(
      containers,
      [
        "frames_routed",
        "framesRouted",
        "frames_accepted",
        "framesAccepted",
        "frames_processed",
        "framesProcessed",
        "processed_frames",
        "processedFrames",
        "frames_sent",
        "framesSent",
      ],
      ["frames.processed", "frames.sent", "frame_stats.processed"],
    ),
  );
  const framesAccepted = readCountValue(
    pickAudioValue(containers, [
      "frames_accepted",
      "framesAccepted",
      "accepted_frames",
      "acceptedFrames",
    ]),
  );
  const framesDropped = readCountValue(
    pickAudioValue(
      containers,
      [
        "frames_dropped",
        "framesDropped",
        "dropped_frames",
        "droppedFrames",
        "dropped_audio_frames",
        "droppedAudioFrames",
        "tx_dropped_frames",
        "txDroppedFrames",
        "dropped_count",
        "droppedCount",
        "drop_count",
        "dropCount",
      ],
      ["frames.dropped", "frame_stats.dropped"],
    ),
  );
  const captureCallbacks = readCountValue(
    pickAudioValue(containers, [
      "capture_callbacks",
      "captureCallbacks",
      "callback_count",
      "callbackCount",
    ]),
  );
  const captureErrors = readCountValue(
    pickAudioValue(containers, ["capture_errors", "captureErrors"]),
  );
  const callbackErrors = readCountValue(
    pickAudioValue(containers, ["callback_errors", "callbackErrors"]),
  );
  const callbackOverflows = readCountValue(
    pickAudioValue(containers, [
      "callback_overflows",
      "callbackOverflows",
      "overflows",
      "overflow_count",
      "overflowCount",
    ]),
  );
  const callbackStatusEvents = readCountValue(
    pickAudioValue(containers, [
      "callback_status_events",
      "callbackStatusEvents",
      "status_events",
      "statusEvents",
    ]),
  );
  const silentFrames = readCountValue(
    pickAudioValue(containers, ["silent_frames", "silentFrames"]),
  );
  const framesDelta = counterDelta(framesCaptured, previous?.framesCaptured);
  const processedDelta = counterDelta(
    framesProcessed,
    previous?.framesProcessed,
  );
  const acceptedDelta = counterDelta(
    framesAccepted,
    previous?.framesAccepted,
  );
  const callbacksDelta = counterDelta(
    captureCallbacks,
    previous?.captureCallbacks,
  );
  const captureErrorsDelta = counterDelta(
    captureErrors,
    previous?.captureErrors,
  );
  const callbackErrorsDelta = counterDelta(
    callbackErrors,
    previous?.callbackErrors,
  );
  const overflowDelta = counterDelta(
    callbackOverflows,
    previous?.callbackOverflows,
  );
  const statusEventsDelta = counterDelta(
    callbackStatusEvents,
    previous?.callbackStatusEvents,
  );
  const silentFramesDelta = counterDelta(
    silentFrames,
    previous?.silentFrames,
  );

  const lastCallbackMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, ["last_callback_monotonic", "lastCallbackMonotonic"]),
  );
  const lastStatusMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, ["last_status_monotonic", "lastStatusMonotonic"]),
  );
  const lastOverflowMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, [
      "last_overflow_monotonic",
      "lastOverflowMonotonic",
    ]),
  );
  const lastCaptureErrorMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, [
      "last_capture_error_monotonic",
      "lastCaptureErrorMonotonic",
    ]),
  );
  const lastFrameGeneratedMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, [
      "last_frame_generated_monotonic",
      "lastFrameGeneratedMonotonic",
    ]),
  );
  const lastFrameRoutedMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, [
      "last_frame_routed_monotonic",
      "lastFrameRoutedMonotonic",
    ]),
  );
  const lastEventMonotonic = readMonotonicSeconds(
    pickAudioValue(containers, ["last_event_monotonic", "lastEventMonotonic"]),
  );
  const observedBackendSeconds = maxMonotonic([
    lastCallbackMonotonic,
    lastStatusMonotonic,
    lastOverflowMonotonic,
    lastCaptureErrorMonotonic,
    lastFrameGeneratedMonotonic,
    lastFrameRoutedMonotonic,
    lastEventMonotonic,
  ]);
  const sampledLocalMs =
    localMonotonicMs !== undefined && Number.isFinite(localMonotonicMs)
      ? localMonotonicMs
      : null;
  const previousClock = previous?.monotonicClock ?? null;
  let monotonicClock: SampledMonotonicClock | null = previousClock;
  if (sampledLocalMs !== null) {
    if (observedBackendSeconds !== null) {
      if (previousClock) {
        const elapsedSeconds = Math.max(
          0,
          (sampledLocalMs - previousClock.sampledAtLocalMs) / 1_000,
        );
        const estimatedNow = previousClock.backendNowSeconds + elapsedSeconds;
        const previousObserved =
          previousClock.lastObservedBackendSeconds ??
          previousClock.backendNowSeconds;
        const advanced = observedBackendSeconds > previousObserved + 1e-6;
        monotonicClock = {
          backendNowSeconds: Math.max(estimatedNow, observedBackendSeconds),
          sampledAtLocalMs: sampledLocalMs,
          confirmed: previousClock.confirmed || advanced,
          lastObservedBackendSeconds: Math.max(
            previousObserved,
            observedBackendSeconds,
          ),
        };
      } else {
        monotonicClock = {
          backendNowSeconds: observedBackendSeconds,
          sampledAtLocalMs: sampledLocalMs,
          confirmed: false,
          lastObservedBackendSeconds: observedBackendSeconds,
        };
      }
    } else if (previousClock) {
      const elapsedSeconds = Math.max(
        0,
        (sampledLocalMs - previousClock.sampledAtLocalMs) / 1_000,
      );
      monotonicClock = {
        ...previousClock,
        backendNowSeconds: previousClock.backendNowSeconds + elapsedSeconds,
        sampledAtLocalMs: sampledLocalMs,
      };
    }
  }
  const rms = readLevelValue(
    pickAudioValue(
      containers,
      [
        "last_rms",
        "lastRms",
        "current_rms",
        "currentRms",
        "input_rms",
        "inputRms",
        "audio_rms",
        "audioRms",
        "rms_level",
        "rmsLevel",
        "rms",
      ],
      ["levels.rms", "level.rms"],
    ),
  );
  const peak = readLevelValue(
    pickAudioValue(
      containers,
      [
        "last_peak",
        "lastPeak",
        "input_peak",
        "inputPeak",
        "audio_peak",
        "audioPeak",
        "peak_level",
        "peakLevel",
        "peak",
      ],
      ["levels.peak", "level.peak"],
    ),
  );
  let reportedLevel = readLevelValue(
    pickAudioValue(
      containers,
      [
        "normalized_level",
        "normalizedLevel",
        "input_level",
        "inputLevel",
        "meter_level",
        "meterLevel",
        "meter",
        "level",
      ],
      ["levels.level", "level.normalized"],
    ),
  );
  const levelPercent = readLevelValue(
    pickAudioValue(containers, [
      "level_percent",
      "levelPercent",
      "input_level_percent",
      "inputLevelPercent",
    ]),
  );
  if (reportedLevel !== null && reportedLevel > 1 && reportedLevel <= 100) {
    reportedLevel = reportedLevel / 100;
  } else if (reportedLevel !== null && reportedLevel > 100) {
    reportedLevel = null;
  }
  if (levelPercent !== null) {
    reportedLevel = Math.min(1, levelPercent / 100);
  }

  const explicitSilent = readBooleanValue(
    pickAudioValue(containers, [
      "silence_detected",
      "silenceDetected",
      "silence",
      "is_silent",
      "isSilent",
      "silent",
    ]),
  );
  const silent =
    explicitSilent ??
    (rms !== null
      ? rms <= SILENCE_RMS_THRESHOLD
      : framesDelta !== null &&
          framesDelta > 0 &&
          silentFramesDelta !== null
        ? silentFramesDelta >= framesDelta
        : null);

  const observedAt = parseTimestampMs(
    pickAudioValue(containers, [
      "snapshot_at",
      "snapshotAt",
      "captured_at",
      "capturedAt",
      "diagnostics_at",
      "diagnosticsAt",
      "generated_at",
      "generatedAt",
      "reported_at",
      "reportedAt",
      "as_of",
      "asOf",
      "timestamp",
    ]),
  );
  let lastFrameAt = parseTimestampMs(
    pickAudioValue(containers, [
      "last_frame_at",
      "lastFrameAt",
      "last_audio_at",
      "lastAudioAt",
      "last_frame_time",
      "lastFrameTime",
      "last_audio_time",
      "lastAudioTime",
      "last_audio_frame_at",
      "lastAudioFrameAt",
      "last_packet_at",
      "lastPacketAt",
      "last_capture_at",
      "lastCaptureAt",
    ]),
  );
  const ageMs = readLevelValue(
    pickAudioValue(containers, [
      "last_frame_age_ms",
      "lastFrameAgeMs",
      "since_last_frame_ms",
      "sinceLastFrameMs",
      "ms_since_last_frame",
      "msSinceLastFrame",
      "last_frame_ago_ms",
      "lastFrameAgoMs",
      "time_since_last_frame_ms",
      "timeSinceLastFrameMs",
      "age_ms",
      "ageMs",
    ]),
  );
  const ageSeconds = readLevelValue(
    pickAudioValue(containers, [
      "last_frame_age_sec",
      "lastFrameAgeSec",
      "last_frame_age_s",
      "lastFrameAgeS",
      "since_last_frame_sec",
      "sinceLastFrameSec",
      "since_last_frame_s",
      "sinceLastFrameS",
      "seconds_since_last_frame",
      "secondsSinceLastFrame",
      "age_seconds",
      "ageSeconds",
    ]),
  );
  const clock = Number.isFinite(now) ? now : Date.now();
  if (lastFrameAt === null && ageMs !== null) {
    lastFrameAt = clock - ageMs;
  } else if (lastFrameAt === null && ageSeconds !== null) {
    lastFrameAt = clock - ageSeconds * 1_000;
  }

  return {
    available,
    reported: true,
    status,
    backendState,
    source,
    backend,
    device,
    running,
    active,
    streamActive,
    framesCaptured,
    framesProcessed,
    framesAccepted,
    framesDropped,
    captureCallbacks,
    captureErrors,
    callbackErrors,
    callbackOverflows,
    callbackStatusEvents,
    silentFrames,
    framesDelta,
    processedDelta,
    acceptedDelta,
    callbacksDelta,
    captureErrorsDelta,
    callbackErrorsDelta,
    overflowDelta,
    statusEventsDelta,
    silentFramesDelta,
    lastCallbackMonotonic,
    lastStatusMonotonic,
    lastOverflowMonotonic,
    lastCaptureErrorMonotonic,
    lastFrameGeneratedMonotonic,
    lastFrameRoutedMonotonic,
    lastEventMonotonic,
    monotonicClock,
    rms,
    peak,
    reportedLevel,
    silent,
    lastFrameAt,
    errorCode: readAudioErrorCode(containers),
    observedAt,
    sources,
  };
}

function normalizedAudioLevel(sample: AudioDiagnosticsSample): number | null {
  if (sample.reportedLevel !== null) {
    return Math.max(0, Math.min(1, sample.reportedLevel));
  }
  const raw = sample.rms ?? sample.peak;
  if (raw === null) return null;
  const normalized = raw <= 1 ? raw : raw / 32768;
  return Math.round(Math.max(0, Math.min(1, normalized)) * 1000) / 1000;
}

function audioDetailParts(
  sample: AudioDiagnosticsSample,
  ageMs: number | null,
  source: string,
): string[] {
  const parts: string[] = [];
  if (source) parts.push(source);
  if (sample.framesCaptured !== null) {
    parts.push(`已生成 ${sample.framesCaptured} 帧`);
  }
  if (sample.framesDelta !== null && sample.framesDelta > 0) {
    parts.push(`本轮 +${sample.framesDelta} 帧`);
  }
  if (sample.framesProcessed !== null) {
    parts.push(`已路由 ${sample.framesProcessed} 帧`);
  }
  if (sample.framesDropped !== null && sample.framesDropped > 0) {
    parts.push(`丢弃 ${sample.framesDropped} 帧`);
  }
  if (sample.captureErrors !== null && sample.captureErrors > 0) {
    parts.push(`采集错误 ${sample.captureErrors}`);
  }
  if (
    sample.silentFramesDelta !== null &&
    sample.silentFramesDelta > 0
  ) {
    parts.push(`静音帧 +${sample.silentFramesDelta}`);
  }
  if (ageMs !== null) parts.push(`最近帧 ${formatDurationShort(ageMs)}`);
  if (sample.rms !== null) parts.push(`RMS ${sample.rms}`);
  if (sample.peak !== null) parts.push(`峰值 ${sample.peak}`);
  return parts;
}

interface AudioSourceHealthSummary {
  failed: AudioSourceDiagnostics[];
  stalled: AudioSourceDiagnostics[];
  working: AudioSourceDiagnostics[];
  allFlowing: boolean;
  degraded: boolean;
  allFailed: boolean;
}

function sourceHasFlow(source: AudioSourceDiagnostics): boolean {
  if (source.state !== "active") return false;
  const callbacksMoving =
    source.callbacksDelta === null || source.callbacksDelta > 0;
  const framesMoving =
    source.framesInDelta === null || source.framesInDelta > 0;
  return callbacksMoving && framesMoving;
}

function summarizeAudioSources(
  sources: AudioSourceDiagnosticsMap,
): AudioSourceHealthSummary {
  const entries = Object.values(sources);
  const failed = entries.filter((source) => source.state === "failed");
  const stalled = entries.filter(
    (source) =>
      source.state === "stalled" ||
      (source.state === "active" && !sourceHasFlow(source)),
  );
  const working = entries.filter(sourceHasFlow);
  return {
    failed,
    stalled,
    working,
    allFlowing: entries.length === 0 || working.length === entries.length,
    degraded: failed.length > 0 || stalled.length > 0,
    allFailed: entries.length > 0 && failed.length === entries.length,
  };
}

function formatAudioSourceState(source: AudioSourceDiagnostics): string {
  return `${source.label} ${source.state}${
    source.errorCode ? `（${source.errorCode}）` : ""
  }`;
}

function audioSourceOverview(sources: AudioSourceDiagnosticsMap): string {
  const entries = Object.values(sources);
  if (!entries.length) return "";
  return `逐源 ${entries.map(formatAudioSourceState).join(" · ")}`;
}

function audioSourceIssueDetail(summary: AudioSourceHealthSummary): string {
  const parts: string[] = [];
  if (summary.failed.length) {
    parts.push(
      `failed 音源 ${summary.failed
        .map(formatAudioSourceState)
        .join("、")}`,
    );
  }
  if (summary.stalled.length) {
    parts.push(
      `stalled 音源 ${summary.stalled
        .map(formatAudioSourceState)
        .join("、")}`,
    );
  }
  return parts.join(" · ");
}

function minimumAge(values: Array<number | null>): number | null {
  let minimum: number | null = null;
  for (const value of values) {
    if (value === null) continue;
    minimum = minimum === null ? value : Math.min(minimum, value);
  }
  return minimum;
}

function monotonicAgeMs(
  clock: SampledMonotonicClock | null,
  backendTimestampSeconds: number | null,
  localMonotonicNowMs: number | null,
): number | null {
  if (
    !clock ||
    !clock.confirmed ||
    backendTimestampSeconds === null ||
    localMonotonicNowMs === null
  ) {
    return null;
  }
  const elapsedSinceSampleSeconds = Math.max(
    0,
    (localMonotonicNowMs - clock.sampledAtLocalMs) / 1_000,
  );
  const backendNowSeconds =
    clock.backendNowSeconds + elapsedSinceSampleSeconds;
  return Math.max(
    0,
    Math.round((backendNowSeconds - backendTimestampSeconds) * 1_000),
  );
}

function deriveAudioAgeSummary(
  sample: AudioDiagnosticsSample,
  now: number,
  localMonotonicNowMs?: number,
): {
  lastFrameAgeMs: number | null;
  lastGeneratedAgeMs: number | null;
  lastRoutedAgeMs: number | null;
  lastEventAgeMs: number | null;
} {
  const localNow =
    localMonotonicNowMs !== undefined && Number.isFinite(localMonotonicNowMs)
      ? localMonotonicNowMs
      : sample.monotonicClock?.sampledAtLocalMs ?? null;
  const lastGeneratedAgeMs = monotonicAgeMs(
    sample.monotonicClock,
    sample.lastFrameGeneratedMonotonic,
    localNow,
  );
  const lastRoutedAgeMs = monotonicAgeMs(
    sample.monotonicClock,
    sample.lastFrameRoutedMonotonic,
    localNow,
  );
  const lastEventAgeMs = monotonicAgeMs(
    sample.monotonicClock,
    sample.lastEventMonotonic,
    localNow,
  );
  const wallFrameAgeMs =
    sample.lastFrameAt === null
      ? null
      : Math.max(0, Math.round(now - sample.lastFrameAt));
  return {
    lastFrameAgeMs: minimumAge([
      lastGeneratedAgeMs,
      lastRoutedAgeMs,
      wallFrameAgeMs,
    ]),
    lastGeneratedAgeMs,
    lastRoutedAgeMs,
    lastEventAgeMs,
  };
}

export function deriveAudioDiagnostics(
  sample: AudioDiagnosticsSample | null,
  now: number,
  error = "",
  checked = true,
  localMonotonicNowMs?: number,
): AudioDiagnosticsSnapshot {
  const empty = unavailableAudioSample();
  const base: AudioDiagnosticsSnapshot = {
    available: false,
    endpointFound: false,
    flow: "unavailable",
    tone: "neutral",
    headline: checked ? "实时音频遥测不可用" : "等待音频遥测",
    detail: checked
      ? "后端未提供 /api/diagnostics/audio，继续使用设备探测与会话活动线索"
      : "正在读取可选实时音频遥测",
    status: "",
    backendState: "",
    source: "",
    backend: "",
    device: "",
    running: null,
    active: null,
    streamActive: null,
    framesCaptured: null,
    framesProcessed: null,
    framesAccepted: null,
    framesDropped: null,
    captureCallbacks: null,
    captureErrors: null,
    callbackErrors: null,
    callbackOverflows: null,
    callbackStatusEvents: null,
    silentFrames: null,
    framesDelta: null,
    processedDelta: null,
    acceptedDelta: null,
    callbacksDelta: null,
    captureErrorsDelta: null,
    callbackErrorsDelta: null,
    overflowDelta: null,
    statusEventsDelta: null,
    silentFramesDelta: null,
    rms: null,
    peak: null,
    recentLevel: null,
    silent: null,
    lastFrameAt: null,
    lastFrameAgeMs: null,
    lastGeneratedAgeMs: null,
    lastRoutedAgeMs: null,
    lastEventAgeMs: null,
    recoveredFromDegraded: false,
    errorCode: "",
    observedAt: null,
    sources: {},
  };
  if (error) {
    const preserved = sample || empty;
    const ages = deriveAudioAgeSummary(
      preserved,
      now,
      localMonotonicNowMs,
    );
    return {
      ...base,
      available: preserved.available,
      endpointFound: preserved.reported,
      flow: "error",
      tone: "warn",
      headline: "音频遥测刷新失败",
      detail: sanitizeDiagnosticText(error, 120),
      status: preserved.status,
      backendState: preserved.backendState,
      source: preserved.source,
      backend: preserved.backend,
      device: preserved.device,
      running: preserved.running,
      active: preserved.active,
      streamActive: preserved.streamActive,
      framesCaptured: preserved.framesCaptured,
      framesProcessed: preserved.framesProcessed,
      framesAccepted: preserved.framesAccepted,
      framesDropped: preserved.framesDropped,
      captureCallbacks: preserved.captureCallbacks,
      captureErrors: preserved.captureErrors,
      callbackErrors: preserved.callbackErrors,
      callbackOverflows: preserved.callbackOverflows,
      callbackStatusEvents: preserved.callbackStatusEvents,
      silentFrames: preserved.silentFrames,
      framesDelta: preserved.framesDelta,
      processedDelta: preserved.processedDelta,
      acceptedDelta: preserved.acceptedDelta,
      callbacksDelta: preserved.callbacksDelta,
      captureErrorsDelta: preserved.captureErrorsDelta,
      callbackErrorsDelta: preserved.callbackErrorsDelta,
      overflowDelta: preserved.overflowDelta,
      statusEventsDelta: preserved.statusEventsDelta,
      silentFramesDelta: preserved.silentFramesDelta,
      rms: preserved.rms,
      peak: preserved.peak,
      recentLevel: normalizedAudioLevel(preserved),
      silent: preserved.silent,
      lastFrameAt: preserved.lastFrameAt,
      lastFrameAgeMs: ages.lastFrameAgeMs,
      lastGeneratedAgeMs: ages.lastGeneratedAgeMs,
      lastRoutedAgeMs: ages.lastRoutedAgeMs,
      lastEventAgeMs: ages.lastEventAgeMs,
      recoveredFromDegraded: false,
      errorCode: preserved.errorCode,
      observedAt: preserved.observedAt,
      sources: preserved.sources,
    };
  }
  if (!sample || !sample.available) {
    if (sample?.reported) {
      const unavailableBase: AudioDiagnosticsSnapshot = {
        ...base,
        endpointFound: true,
        status: sample.status,
        backendState: sample.backendState,
        source: sample.source,
        backend: sample.backend,
        device: sample.device,
        running: sample.running,
        active: sample.active,
        streamActive: sample.streamActive,
        framesCaptured: sample.framesCaptured,
        framesProcessed: sample.framesProcessed,
        framesAccepted: sample.framesAccepted,
        framesDropped: sample.framesDropped,
        captureCallbacks: sample.captureCallbacks,
        captureErrors: sample.captureErrors,
        callbackErrors: sample.callbackErrors,
        callbackOverflows: sample.callbackOverflows,
        callbackStatusEvents: sample.callbackStatusEvents,
        silentFrames: sample.silentFrames,
        framesDelta: sample.framesDelta,
        processedDelta: sample.processedDelta,
        acceptedDelta: sample.acceptedDelta,
        callbacksDelta: sample.callbacksDelta,
        captureErrorsDelta: sample.captureErrorsDelta,
        callbackErrorsDelta: sample.callbackErrorsDelta,
        overflowDelta: sample.overflowDelta,
        statusEventsDelta: sample.statusEventsDelta,
        silentFramesDelta: sample.silentFramesDelta,
        errorCode: sample.errorCode,
        observedAt: sample.observedAt,
        sources: sample.sources,
      };
      if (sample.status === "disabled") {
        return {
          ...unavailableBase,
          flow: "idle",
          tone: "neutral",
          headline: "音频采集未启用",
          detail: "当前运行实例未启用音频采集，设备探测与会话线索仍可用",
        };
      }
      if (sample.status === "error" || sample.errorCode) {
        return {
          ...unavailableBase,
          flow: "error",
          tone: "error",
          headline: "采集器异常",
          detail: sample.errorCode || sample.status,
        };
      }
      return {
        ...unavailableBase,
        flow: "unavailable",
        tone: "neutral",
        headline: "音频遥测暂不可用",
        detail: sample.status
          ? `遥测状态：${sample.status}`
          : "健康响应未启用音频遥测",
      };
    }
    return {
      ...base,
      errorCode: sample?.errorCode || "",
    };
  }

  const ages = deriveAudioAgeSummary(sample, now, localMonotonicNowMs);
  const lastFrameAgeMs = ages.lastFrameAgeMs;
  const recentLevel = normalizedAudioLevel(sample);
  const source = sample.source ? audioInputLabel(sample.source) : "";
  const parts = audioDetailParts(sample, lastFrameAgeMs, source);
  const baseDetail = parts.length
    ? parts.join(" · ")
    : "已读取音频遥测，但响应中没有可识别计数器或电平字段";
  const sourceOverview = audioSourceOverview(sample.sources);
  const detail = sourceOverview
    ? `${baseDetail}${baseDetail ? " · " : ""}${sourceOverview}`
    : baseDetail;
  const sourceSummary = summarizeAudioSources(sample.sources);
  const aggregateDegraded =
    sample.status === "degraded" || sample.backendState === "degraded";
  const degraded = aggregateDegraded || sourceSummary.degraded;
  const sourceIssueDetail = audioSourceIssueDetail(sourceSummary);
  const common = {
    ...base,
    available: true,
    endpointFound: true,
    status: sample.status,
    backendState: sample.backendState,
    source: sample.source,
    backend: sample.backend,
    device: sample.device,
    running: sample.running,
    active: sample.active,
    streamActive: sample.streamActive,
    framesCaptured: sample.framesCaptured,
    framesProcessed: sample.framesProcessed,
    framesAccepted: sample.framesAccepted,
    framesDropped: sample.framesDropped,
    captureCallbacks: sample.captureCallbacks,
    captureErrors: sample.captureErrors,
    callbackErrors: sample.callbackErrors,
    callbackOverflows: sample.callbackOverflows,
    callbackStatusEvents: sample.callbackStatusEvents,
    silentFrames: sample.silentFrames,
    framesDelta: sample.framesDelta,
    processedDelta: sample.processedDelta,
    acceptedDelta: sample.acceptedDelta,
    callbacksDelta: sample.callbacksDelta,
    captureErrorsDelta: sample.captureErrorsDelta,
    callbackErrorsDelta: sample.callbackErrorsDelta,
    overflowDelta: sample.overflowDelta,
    statusEventsDelta: sample.statusEventsDelta,
    silentFramesDelta: sample.silentFramesDelta,
    rms: sample.rms,
    peak: sample.peak,
    recentLevel,
    silent: sample.silent,
    lastFrameAt: sample.lastFrameAt,
    lastFrameAgeMs,
    lastGeneratedAgeMs: ages.lastGeneratedAgeMs,
    lastRoutedAgeMs: ages.lastRoutedAgeMs,
    lastEventAgeMs: ages.lastEventAgeMs,
    recoveredFromDegraded: false,
    errorCode: sample.errorCode,
    observedAt: sample.observedAt,
    detail,
    sources: sample.sources,
  };

  const hasTelemetry =
    sample.running !== null ||
    sample.active !== null ||
    sample.streamActive !== null ||
    sample.status !== "" ||
    sample.backendState !== "" ||
    Object.keys(sample.sources).length > 0 ||
    sample.framesCaptured !== null ||
    sample.framesProcessed !== null ||
    sample.framesAccepted !== null ||
    sample.framesDropped !== null ||
    sample.captureCallbacks !== null ||
    sample.captureErrors !== null ||
    sample.callbackErrors !== null ||
    sample.callbackOverflows !== null ||
    sample.callbackStatusEvents !== null ||
    sample.silentFrames !== null ||
    sample.framesDelta !== null ||
    sample.monotonicClock !== null ||
    sample.lastFrameGeneratedMonotonic !== null ||
    sample.lastFrameRoutedMonotonic !== null ||
    sample.lastEventMonotonic !== null ||
    sample.rms !== null ||
    sample.peak !== null ||
    sample.reportedLevel !== null ||
    lastFrameAgeMs !== null;
  if (!hasTelemetry) {
    return {
      ...common,
      flow: "unknown",
      tone: "neutral",
      headline: "已连接遥测接口",
    };
  }
  const framesMoved =
    (sample.framesDelta !== null && sample.framesDelta > 0) ||
    (sample.processedDelta !== null && sample.processedDelta > 0);
  const freshFrames =
    sample.active === true ||
    framesMoved ||
    (lastFrameAgeMs !== null && lastFrameAgeMs <= STALE_AUDIO_WINDOW_MS);
  const successfulCallbacks =
    (sample.callbacksDelta ?? 0) > 0 &&
    (sample.captureErrorsDelta ?? 0) === 0 &&
    (sample.callbackErrorsDelta ?? 0) === 0 &&
    (sample.overflowDelta ?? 0) === 0 &&
    (sample.statusEventsDelta ?? 0) === 0;
  const recoveredFromDegraded =
    degraded &&
    !sourceSummary.degraded &&
    sourceSummary.allFlowing &&
    freshFrames &&
    successfulCallbacks;
  const sourceDegradedDetail = [sourceIssueDetail, detail]
    .filter(Boolean)
    .join(" · ");
  if (
    sample.status === "error" ||
    sample.status === "failed"
  ) {
    return {
      ...common,
      flow: "error",
      tone: "error",
      headline: "采集器异常",
      detail: `${
        sample.errorCode ||
        sourceSummary.failed[0]?.errorCode ||
        sample.status ||
        "capture_error"
      }${sourceDegradedDetail ? ` · ${sourceDegradedDetail}` : ""}`,
    };
  }
  if (
    sample.running === false ||
    sample.status === "idle" ||
    sample.status === "stopped" ||
    sample.status === "paused"
  ) {
    return {
      ...common,
      flow: "idle",
      tone: "neutral",
      headline: "采集器未运行",
      detail: "开启实时翻译后采集器才会启动",
    };
  }
  if (sourceSummary.allFailed) {
    return {
      ...common,
      flow: "error",
      tone: "error",
      headline: "音频源采集失败",
      detail: sourceDegradedDetail || "所有音频输入源均处于 failed 状态",
    };
  }
  if (sample.backendState === "failed") {
    return {
      ...common,
      flow: "error",
      tone: "error",
      headline: "采集器异常",
      detail: `${
        sample.errorCode ||
        sourceSummary.failed[0]?.errorCode ||
        "capture_error"
      }${sourceDegradedDetail ? ` · ${sourceDegradedDetail}` : ""}`,
    };
  }
  if (
    sample.status === "stream_inactive" ||
    sample.streamActive === false
  ) {
    return {
      ...common,
      flow: "stalled",
      tone: "warn",
      headline: sourceSummary.degraded
        ? "部分音源降级 · 采集流未激活"
        : "采集流未激活",
      detail: sourceSummary.degraded
        ? sourceDegradedDetail
        : "运行实例存在，但输入流当前未处于活动状态",
    };
  }
  if (sample.errorCode && !freshFrames && !degraded) {
    return {
      ...common,
      flow: "error",
      tone: "error",
      headline: "采集器异常",
      detail: `${sample.errorCode}${detail ? ` · ${detail}` : ""}`,
    };
  }
  if (freshFrames) {
    if (sourceSummary.degraded) {
      return {
        ...common,
        flow: "flowing",
        tone: "warn",
        headline:
          sourceSummary.working.length > 0
            ? "部分音源降级 · 其余音频流仍在工作"
            : "部分音源降级 · 音频流仍在运行",
        detail: sourceDegradedDetail,
        recoveredFromDegraded: false,
      };
    }
    if (sample.silent === true) {
      return {
        ...common,
        flow: "silent",
        tone: "neutral",
        headline: "音频帧流入 · 当前静音",
        detail,
        recoveredFromDegraded,
      };
    }
    if (degraded && !recoveredFromDegraded) {
      return {
        ...common,
        flow: "flowing",
        tone: "warn",
        headline: "音频帧流入 · 采集降级",
        detail,
        recoveredFromDegraded: false,
      };
    }
    return {
      ...common,
      flow: "flowing",
      tone: "good",
      headline: "音频帧持续流入",
      recoveredFromDegraded,
      detail: recoveredFromDegraded
        ? `${detail}${detail ? " · " : ""}成功回调已恢复`
        : detail,
    };
  }
  if (sourceSummary.degraded) {
    return {
      ...common,
      flow: "stalled",
      tone: "warn",
      headline:
        sourceSummary.failed.length > 0
          ? "部分音源 failed · 采集降级"
          : "部分音源 stalled · 采集降级",
      detail: sourceDegradedDetail,
      recoveredFromDegraded: false,
    };
  }
  if (
    sample.running === true &&
    lastFrameAgeMs !== null &&
    lastFrameAgeMs > STALE_AUDIO_WINDOW_MS
  ) {
    return {
      ...common,
      flow: "stalled",
      tone: "warn",
      headline: "采集运行中，近期无新帧",
      detail: `${detail}${detail ? " · " : ""}观察是否发生设备占用或输入中断`,
    };
  }
  if (
    sample.running === true &&
    sample.framesDelta === 0 &&
    (sample.processedDelta === 0 || sample.processedDelta === null)
  ) {
    return {
      ...common,
      flow: "stalled",
      tone: "warn",
      headline: "采集运行中，本轮无新帧",
      detail: `${detail}${detail ? " · " : ""}观察是否发生设备占用或输入中断`,
    };
  }
  if (degraded && sample.running === true) {
    return {
      ...common,
      flow: "stalled",
      tone: "warn",
      headline: "采集运行中 · 状态降级",
      detail: detail || "采集链路出现状态事件或错误计数",
    };
  }
  if (
    sample.running === true ||
    sample.framesCaptured !== null ||
    sample.captureCallbacks !== null
  ) {
    return {
      ...common,
      flow: "unknown",
      tone: "neutral",
      headline: sample.running === true ? "采集器运行中" : "已读取采集计数",
      detail: detail || "等待下一轮计数确认音频帧流动",
    };
  }
  return {
    ...common,
    flow: "unknown",
    tone: "neutral",
    headline: "等待音频帧遥测",
  };
}

export function deriveCaptureDiagnostics({
  health,
  healthError,
  probe,
  probeError,
  settings,
}: Pick<
  DiagnosticsDerivationInput,
  "health" | "healthError" | "probe" | "probeError" | "settings"
>): CaptureDiagnostics {
  const inputMode = settings?.audioInput || "unknown";
  const inputDevice = settings?.inputDevice || "系统默认";
  const skippedAudioProbe =
    health?.fast === true || health?.audio_backend === "skipped";
  const backend = sanitizeDiagnosticText(
    probe?.backend ||
      (health?.audio_backend && health.audio_backend !== "skipped"
        ? health.audio_backend
        : "unknown"),
    48,
  );
  const loopbackStatus = !probe
    ? probeError
      ? "探测失败"
      : "未探测"
    : probe.loopbackAvailable
      ? `${probe.loopbackDeviceCount} 个可用`
      : "未检测到";
  const base: CaptureDiagnostics = {
    tone: "neutral",
    headline: "等待音频探测",
    detail: "正在读取本地音频设备状态",
    backend,
    inputMode,
    inputDevice,
    probeStatus: probe?.status || (probeError ? "error" : "unprobed"),
    loopbackStatus,
    errorCode: "",
    errorHint: "",
  };

  if (healthError) {
    return {
      ...base,
      tone: "error",
      headline: "后端音频状态不可用",
      detail: healthError,
    };
  }
  if (!health) return base;

  if (health.audio_error) {
    const errorCode = sanitizeDiagnosticCode(health.audio_error.code, 64);
    const errorHint = sanitizeDiagnosticText(health.audio_error.hint || "", 180);
    const permissionRelated = /permission|denied|privacy|授权|权限/i.test(
      `${errorCode} ${errorHint}`,
    );
    return {
      ...base,
      tone: "error",
      headline: permissionRelated ? "麦克风权限受限" : "麦克风采集中断",
      detail: errorHint ? `${errorCode} · ${errorHint}` : errorCode,
      errorCode,
      errorHint,
    };
  }

  const inputDeviceCount =
    Array.isArray(health.audio_devices) && health.audio_devices.length > 0
      ? health.audio_devices.length
      : probe?.inputDeviceCount || 0;
  const needsLoopback = inputMode === "system" || inputMode === "both";
  if (needsLoopback && probe && !probe.loopbackAvailable) {
    return {
      ...base,
      tone: "warn",
      headline: "系统音频回环缺失",
      detail: "系统声音不可用；会议中可先切换为“仅麦克风”",
    };
  }
  if (inputDeviceCount === 0) {
    if (skippedAudioProbe && !probe) {
      return {
        ...base,
        tone: "neutral",
        headline: "等待音频设备探测",
        detail: "健康快报已跳过设备枚举，等待慢速设备探测结果",
      };
    }
    return {
      ...base,
      tone: "warn",
      headline: "未发现音频输入设备",
      detail: "检查系统麦克风权限、静音键与已连接设备",
    };
  }
  return {
    ...base,
    tone: "good",
    headline: "音频设备探测正常",
    detail: `${audioInputLabel(inputMode)} · ${inputDevice} · ${inputDeviceCount} 个输入设备`,
  };
}

function selectEngineEvent(
  states: Record<string, EngineEvent> | undefined,
): { channel: string; event: EngineEvent | null } {
  if (!states) return { channel: "main", event: null };
  const entries = Object.entries(states);
  const main = states.main || null;
  const mainState = String(main?.state || "");
  if (main && ["ready", "connecting", "reconnecting"].includes(mainState)) {
    return { channel: "main", event: main };
  }
  const active = entries.find(([, event]) =>
    ["ready", "connecting", "reconnecting"].includes(String(event?.state || "")),
  );
  if (active) return { channel: active[0], event: active[1] };
  return { channel: "main", event: main || entries[0]?.[1] || null };
}

export function deriveConnectionDiagnostics({
  health,
  healthError,
  overlay,
  overlayError,
  socketPhase,
}: Pick<
  DiagnosticsDerivationInput,
  "health" | "healthError" | "overlay" | "overlayError" | "socketPhase"
>): ConnectionDiagnostics {
  const socketLabel = socketPhaseLabel(socketPhase);
  const engine = selectEngineEvent(health?.engine_states);
  const engineState = sanitizeDiagnosticCode(engine.event?.state || "idle", 40);
  const healthStatus = sanitizeDiagnosticCode(
    engine.event?.health_status || engineState,
    48,
  );
  const reason = sanitizeDiagnosticText(engine.event?.reason || "", 140);
  const retryAttempt = Math.max(
    0,
    Math.trunc(finiteNumber(engine.event?.reconnect_attempt) || 0),
  );
  const backoffSeconds = Math.max(
    0,
    finiteNumber(engine.event?.backoff_seconds) || 0,
  );
  const overlayVisible = overlay?.visible === true;
  const overlayRunning = overlay?.running === true;
  const overlayActive =
    overlayVisible && overlay?.realtime_enabled !== false;
  const overlayStopError = sanitizeDiagnosticText(
    overlay?.stop_error || "",
    100,
  );
  const needsSetup = health?.needs_setup === true;
  const realtimeActive =
    overlayActive ||
    ["connecting", "ready", "reconnecting"].includes(engineState);
  const base: ConnectionDiagnostics = {
    tone: "neutral",
    headline: "等待连接状态",
    detail: `被动状态通道 ${socketLabel}`,
    engineChannel: engine.channel,
    engineState,
    healthStatus,
    reason,
    retryAttempt,
    backoffSeconds,
    overlayActive,
    overlayVisible,
    overlayRunning,
    overlayStopError,
    socketPhase,
    socketLabel,
    needsSetup,
    realtimeActive,
  };

  if (healthError) {
    return {
      ...base,
      tone: "error",
      headline: "本地后端不可达",
      detail: healthError,
    };
  }
  if (!health) return base;

  if (needsSetup || reason === "needs_setup") {
    return {
      ...base,
      tone: "warn",
      headline: "API 尚未配置",
      detail: "配置有效 API Key 后才会建立上游连接",
    };
  }
  if (overlayStopError) {
    return {
      ...base,
      tone: "error",
      headline: "实时翻译停止异常",
      detail: `停止异常：${overlayStopError}`,
    };
  }
  if (engineState === "auth_error") {
    return {
      ...base,
      tone: "error",
      headline: "翻译服务鉴权失败",
      detail: reason || "检查 API Key、服务地址与账号权限",
    };
  }
  if (engineState === "quota_error") {
    return {
      ...base,
      tone: "error",
      headline: "限流或额度异常",
      detail: reason || "等待退避后观察连接是否恢复",
    };
  }
  if (engineState === "closed") {
    return {
      ...base,
      tone: "error",
      headline: "翻译连接已关闭",
      detail: reason || "重新开启实时翻译以恢复连接",
    };
  }
  if (
    engineState === "reconnecting" ||
    healthStatus.startsWith("reconnecting")
  ) {
    const retryText = retryAttempt > 0 ? `第 ${retryAttempt} 次` : "准备重连";
    const backoffText =
      backoffSeconds > 0 ? ` · 退避 ${backoffSeconds.toFixed(1)}s` : "";
    return {
      ...base,
      tone: "warn",
      headline: "翻译连接重连中",
      detail: `${retryText}${backoffText}${reason ? ` · ${reason}` : ""}`,
    };
  }
  if (engineState === "connecting") {
    return {
      ...base,
      tone: "neutral",
      headline: "正在连接翻译服务",
      detail: `被动状态通道 ${socketLabel}`,
    };
  }
  if (engineState === "ready") {
    if (healthStatus === "degraded_minimal_corpus") {
      return {
        ...base,
        tone: "warn",
        headline: "已连接 · 热词已降级",
        detail: `翻译仍可用 · 被动状态通道 ${socketLabel}`,
      };
    }
    return {
      ...base,
      tone: "good",
      headline: "翻译引擎已就绪",
      detail: reason
        ? `${reason} · 被动状态通道 ${socketLabel}`
        : `被动状态通道 ${socketLabel}`,
    };
  }
  if (!overlay && overlayError) {
    return {
      ...base,
      tone: "warn",
      headline: "无法读取实时翻译状态",
      detail: overlayError,
    };
  }
  if (overlayActive) {
    return {
      ...base,
      tone: "neutral",
      headline: "实时翻译已开启，等待连接",
      detail: `被动状态通道 ${socketLabel}`,
    };
  }
  return {
    ...base,
    tone: "neutral",
    headline: "实时翻译未启动",
    detail: `被动状态通道 ${socketLabel}`,
  };
}

export function deriveOutputDiagnostics(
  connection: ConnectionDiagnostics,
  session: SessionDiagnosticsSummary | null,
  now: number,
): OutputDiagnostics {
  const ageMs =
    session?.lastActivityAt === null || session?.lastActivityAt === undefined
      ? null
      : Math.max(0, Math.round(now - session.lastActivityAt));
  const entryCount = session?.entryCount || 0;
  const recent =
    entryCount > 0 &&
    ageMs !== null &&
    ageMs <= ACTIVE_OUTPUT_WINDOW_MS;
  const active =
    connection.realtimeActive ||
    ["connecting", "ready", "reconnecting"].includes(connection.engineState);

  if (!active) {
    return {
      tone: "neutral",
      headline: "实时链路未启动",
      detail:
        entryCount > 0
          ? `最近会话共 ${entryCount} 条，启动后继续监测`
          : "启动实时翻译后显示最近输出活动",
      entryCount,
      ageMs,
      recent,
    };
  }
  if (connection.tone === "error") {
    return {
      tone: "warn",
      headline: "连接异常，暂无法验证输出",
      detail: connection.headline,
      entryCount,
      ageMs,
      recent,
    };
  }
  if (connection.engineState !== "ready") {
    return {
      tone: "neutral",
      headline: "等待翻译连接就绪",
      detail: "连接就绪后显示字幕落盘活动时间",
      entryCount,
      ageMs,
      recent,
    };
  }
  if (recent) {
    return {
      tone: "good",
      headline: "文本输出活跃",
      detail: `最近 ${formatDurationShort(ageMs)}有字幕落盘 · 共 ${entryCount} 条`,
      entryCount,
      ageMs,
      recent,
    };
  }
  if (entryCount > 0) {
    return {
      tone: "warn",
      headline: "已连接，等待新的语音输入",
      detail: `最近输出 ${formatDurationShort(ageMs)}；若正在讲话请检查麦克风与输入设备`,
      entryCount,
      ageMs,
      recent,
    };
  }
  return {
    tone: "warn",
    headline: "已连接，尚无字幕输出",
    detail: "若正在讲话，请检查麦克风权限、输入设备和静音状态",
    entryCount,
    ageMs,
    recent,
  };
}

export function deriveDiagnostics(
  input: DiagnosticsDerivationInput,
): DiagnosticBundle {
  const capture = deriveCaptureDiagnostics(input);
  const audio = input.audio;
  const connection = deriveConnectionDiagnostics(input);
  const output = deriveOutputDiagnostics(connection, input.session, input.now);
  const audioSourceSummary = summarizeAudioSources(audio.sources);
  const audioNeedsAttention =
    audio.endpointFound &&
    (audio.flow === "error" ||
      audio.flow === "stalled" ||
      audio.tone === "warn");
  let captureStageValue = capture.headline;
  let captureStageTone = capture.tone;
  if (capture.tone !== "error" && capture.tone !== "warn") {
    if (audioNeedsAttention) {
      captureStageValue = audio.headline;
      captureStageTone = audio.tone;
    } else if (audio.flow === "flowing" || audio.flow === "silent") {
      captureStageValue = audio.headline;
      captureStageTone = audio.tone;
    }
  }
  const stages: DiagnosticFlowStage[] = [
    {
      id: "capture",
      label: "音频采集",
      value: captureStageValue,
      tone: captureStageTone,
    },
    {
      id: "connection",
      label: "翻译连接",
      value: connection.headline,
      tone: connection.tone,
    },
    {
      id: "output",
      label: "文本输出",
      value: output.headline,
      tone: output.tone,
    },
  ];

  let tone: DiagnosticTone = "neutral";
  let headline = "等待运行状态";
  let nextStep = "启动实时翻译后，本面板会自动更新链路线索。";

  if (capture.tone === "error") {
    tone = "error";
    headline = capture.headline;
    if (
      capture.errorCode.includes("permission") ||
      capture.errorHint.includes("权限")
    ) {
      nextStep = "进入系统隐私与安全性中的麦克风权限，允许应用访问后重新开启采集。";
    } else {
      nextStep = `检查输入设备与音频后端：${capture.errorCode || capture.headline}`;
    }
  } else if (audioNeedsAttention) {
    tone = audio.tone;
    headline = audio.headline;
    const degradedSources = [
      ...audioSourceSummary.failed,
      ...audioSourceSummary.stalled,
    ];
    if (degradedSources.length > 0) {
      const sourceText = degradedSources
        .map(
          (source) =>
            `${source.label} ${source.state}${
              source.errorCode ? `（${source.errorCode}）` : ""
            }`,
        )
        .join("、");
      nextStep = `${
        audioSourceSummary.allFailed ? "所有音源采集失败" : "部分音源异常"
      }（${sourceText}）：检查对应输入设备、占用与权限后重新切换音频输入，同时观察其余音源是否继续工作。`;
    } else if (audio.flow === "error") {
      nextStep = audio.errorCode
        ? `检查采集器异常：${audio.errorCode}`
        : "实时音频遥测刷新失败：先检查本地后端，同时继续观察设备探测与会话输出线索。";
    } else if (audio.flow === "stalled") {
      nextStep =
        "采集器仍在运行但近期没有新帧：检查输入设备占用、拔插、权限和系统默认麦克风。";
    } else {
      nextStep =
        "音频采集状态降级：检查输入设备、权限和最近状态事件，确认异常是否持续。";
    }
  } else if (connection.tone === "error") {
    tone = "error";
    headline = connection.headline;
    if (connection.engineState === "auth_error") {
      nextStep = "检查 API Key、服务地址与账号权限后重新连接。";
    } else if (connection.engineState === "quota_error") {
      nextStep = "服务限流或额度异常，观察退避时间与重连次数。";
    } else if (connection.overlayStopError) {
      nextStep = "先停止并重新开启实时翻译；若仍报错，查看下方事件时间线。";
    } else {
      nextStep = "确认本地后端进程仍在运行，然后点击“刷新”。";
    }
  } else if (connection.needsSetup) {
    tone = "warn";
    headline = "API 尚未配置";
    nextStep = "在设置页填入可用的 API Key 后开启实时翻译。";
  } else if (capture.tone === "warn") {
    tone = "warn";
    headline = capture.headline;
    if (capture.headline.includes("回环")) {
      nextStep = "系统声音需要回环设备；会议中可先切换到“仅麦克风”。";
    } else {
      nextStep = "检查系统默认麦克风、静音键与输入设备连接。";
    }
  } else if (connection.tone === "warn") {
    tone = "warn";
    headline = connection.headline;
    if (connection.engineState === "reconnecting") {
      nextStep = "观察重连次数与退避时间；持续失败时检查网络与 API 服务状态。";
    } else {
      nextStep = connection.detail;
    }
  } else if (output.tone === "warn") {
    tone = "warn";
    headline = output.headline;
    if (audio.flow === "silent") {
      nextStep =
        "实时遥测显示当前音频接近静音：检查麦克风静音键、系统输入音量和设备选择。";
    } else if (audio.flow === "flowing") {
      nextStep =
        "已检测到音频帧持续流入，但暂无新字幕：重点检查翻译连接、上游识别与会话输出。";
    } else {
      nextStep =
        "请讲一句话并观察“文本输出”；仍无变化时检查系统默认麦克风、静音键和输入权限。";
    }
  } else if (output.tone === "good") {
    tone = "good";
    headline = "链路近期活跃";
    nextStep = "近期有真实字幕输出线索；继续观察时间线定位间歇性问题。";
  } else if (connection.tone === "good") {
    tone = "good";
    headline = "翻译引擎已就绪";
    nextStep = "请讲一句话测试采集与输出，面板会自动记录活动时间。";
  } else if (input.health) {
    tone = "neutral";
    headline = "实时翻译未启动";
    nextStep = "在设置页打开“实时翻译”后，本面板会自动监测。";
  }

  return {
    tone,
    headline,
    nextStep,
    capture,
    audio,
    connection,
    output,
    stages,
  };
}

export function buildTransitionSnapshot(
  input: DiagnosticsDerivationInput & {
    bundle: DiagnosticBundle;
    errors: DiagnosticErrorMap;
  },
): DiagnosticTransitionSnapshot {
  const { bundle, session, errors } = input;
  const { capture, audio, connection, output } = bundle;
  const activeLabel = connection.realtimeActive ? "已开启" : "未开启";
  const lastActivityAt = session?.lastActivityAt ?? null;
  const errorMap: Record<string, string> = {};
  for (const [label, value] of Object.entries(errors)) {
    if (value) errorMap[label] = value;
  }
  return {
    socketPhase: input.socketPhase,
    socketLabel: socketPhaseLabel(input.socketPhase),
    captureKey: [
      capture.tone,
      capture.headline,
      capture.errorCode,
      capture.inputMode,
      capture.loopbackStatus,
    ].join("|"),
    captureLabel: capture.headline,
    captureTone: capture.tone,
    audioKey: [
      audio.flow,
      audio.tone,
      audio.headline,
      audio.backendState,
      audio.errorCode,
      audio.running,
      audio.active,
      audio.status,
      audio.streamActive,
      audio.recoveredFromDegraded,
      audio.framesDelta !== null && audio.framesDelta > 0 ? "moving" : "steady",
      audio.overflowDelta !== null && audio.overflowDelta > 0 ? "overflow" : "clean",
      audio.statusEventsDelta !== null && audio.statusEventsDelta > 0
        ? "status-event"
        : "stable",
      Object.entries(audio.sources)
        .sort(([left], [right]) => left.localeCompare(right))
        .map(
          ([id, source]) =>
            `${id}:${source.state}:${source.errorCode}${
              source.callbacksDelta !== null && source.callbacksDelta > 0
                ? ":moving"
                : ":steady"
            }`,
        )
        .join(","),
    ].join("|"),
    audioLabel: audio.headline,
    audioTone: audio.tone,
    engineKey: [
      connection.engineState,
      connection.healthStatus,
      connection.reason,
      connection.retryAttempt,
      connection.backoffSeconds,
      connection.overlayActive,
      connection.needsSetup,
      connection.overlayStopError,
    ].join("|"),
    engineLabel: connection.headline,
    engineTone: connection.tone,
    activeKey: `${connection.realtimeActive}|${connection.overlayActive}|${connection.engineState}`,
    activeLabel,
    activityKey: `${session?.available ? 1 : 0}|${session?.entryCount || 0}|${lastActivityAt ?? "none"}`,
    activityLabel:
      lastActivityAt === null
        ? "尚无会话输出"
        : `共 ${output.entryCount} 条，最近 ${formatDurationShort(output.ageMs)}`,
    activityAt: lastActivityAt,
    errors: errorMap,
  };
}

export function diffDiagnosticTransitions(
  previous: DiagnosticTransitionSnapshot | null,
  next: DiagnosticTransitionSnapshot,
  at: number,
  createId: () => string,
): DiagnosticTimelineEvent[] {
  if (!previous) {
    return [
      {
        id: createId(),
        at,
        tone: "neutral",
        title: "诊断面板已启动",
        detail: "仅被动读取状态与时间，不显示或保存字幕正文、音频或凭据。",
      },
    ];
  }

  const events: DiagnosticTimelineEvent[] = [];
  if (previous.socketPhase !== next.socketPhase) {
    const tone: DiagnosticTone =
      next.socketPhase === "open"
        ? "good"
        : next.socketPhase === "closed"
          ? "warn"
          : "neutral";
    events.push({
      id: createId(),
      at,
      tone,
      title: "被动状态通道",
      detail: `${previous.socketLabel} → ${next.socketLabel}`,
    });
  }
  if (previous.captureKey !== next.captureKey) {
    events.push({
      id: createId(),
      at,
      tone: next.captureTone,
      title: "音频采集变化",
      detail: `${previous.captureLabel} → ${next.captureLabel}`,
    });
  }
  if (previous.audioKey !== next.audioKey) {
    events.push({
      id: createId(),
      at,
      tone: next.audioTone,
      title: "实时音频流变化",
      detail: `${previous.audioLabel} → ${next.audioLabel}`,
    });
  }
  if (previous.engineKey !== next.engineKey) {
    events.push({
      id: createId(),
      at,
      tone: next.engineTone,
      title: "翻译连接变化",
      detail: `${previous.engineLabel} → ${next.engineLabel}`,
    });
  }
  if (previous.activeKey !== next.activeKey) {
    events.push({
      id: createId(),
      at,
      tone: next.activeLabel === "已开启" ? "good" : "neutral",
      title: "实时翻译状态",
      detail: next.activeLabel,
    });
  }
  if (
    previous.activityKey !== next.activityKey &&
    next.activityAt !== null
  ) {
    events.push({
      id: createId(),
      at,
      tone: "good",
      title: "检测到字幕输出活动",
      detail: next.activityLabel,
    });
  }

  const errorLabels = new Set([
    ...Object.keys(previous.errors),
    ...Object.keys(next.errors),
  ]);
  for (const label of errorLabels) {
    const before = previous.errors[label] || "";
    const after = next.errors[label] || "";
    if (before === after) continue;
    if (after) {
      events.push({
        id: createId(),
        at,
        tone: "error",
        title: "接口异常",
        detail: `${label}：${after}`,
      });
    } else {
      events.push({
        id: createId(),
        at,
        tone: "good",
        title: "接口恢复",
        detail: `${label} 已恢复`,
      });
    }
  }
  return events;
}

export function appendDiagnosticEvents(
  current: DiagnosticTimelineEvent[],
  additions: DiagnosticTimelineEvent[],
): DiagnosticTimelineEvent[] {
  if (!additions.length) return current;
  return [...additions.slice().reverse(), ...current].slice(
    0,
    MAX_DIAGNOSTIC_EVENTS,
  );
}

function sanitizeAudioSourceReport(
  sources: AudioSourceDiagnosticsMap,
): Record<string, Record<string, unknown>> {
  return Object.fromEntries(
    Object.entries(sources).map(([id, source]) => [
      sanitizeDiagnosticCode(id, 32),
      {
        id: sanitizeDiagnosticText(source.id, 32),
        label: sanitizeDiagnosticText(source.label, 32),
        state: sanitizeDiagnosticText(source.state, 24),
        errorCode: sanitizeDiagnosticText(source.errorCode, 80),
        callbacks: source.callbacks,
        callbacksDelta: source.callbacksDelta,
        callbackBytes: source.callbackBytes,
        droppedInputChunks: source.droppedInputChunks,
        droppedInputChunksDelta: source.droppedInputChunksDelta,
        framesIn: source.framesIn,
        framesInDelta: source.framesInDelta,
        lastCallbackMonotonic: source.lastCallbackMonotonic,
        lastErrorMonotonic: source.lastErrorMonotonic,
      },
    ]),
  );
}

export function buildDiagnosticReport(input: DiagnosticReportInput): Record<string, unknown> {
  const { bundle, session, settings, events, errors } = input;
  const sanitizeErrorMap = Object.fromEntries(
    Object.entries(errors)
      .filter(([, value]) => Boolean(value))
      .map(([key, value]) => [key, sanitizeDiagnosticText(value, 120)]),
  );
  return {
    schema: "harry-diagnostics-v1",
    generatedAt: new Date(input.generatedAt).toISOString(),
    privacy: {
      containsTranscriptText: false,
      containsCredentialValues: false,
      containsRawAudio: false,
    },
    overall: {
      tone: bundle.tone,
      headline: sanitizeDiagnosticText(bundle.headline, 120),
      nextStep: sanitizeDiagnosticText(bundle.nextStep, 220),
    },
    capture: {
      tone: bundle.capture.tone,
      headline: sanitizeDiagnosticText(bundle.capture.headline, 100),
      detail: sanitizeDiagnosticText(bundle.capture.detail, 180),
      backend: sanitizeDiagnosticText(bundle.capture.backend, 48),
      inputMode: sanitizeDiagnosticText(bundle.capture.inputMode, 32),
      inputDevice: sanitizeDiagnosticText(bundle.capture.inputDevice, 96),
      probeStatus: sanitizeDiagnosticText(bundle.capture.probeStatus, 48),
      loopbackStatus: sanitizeDiagnosticText(bundle.capture.loopbackStatus, 48),
      errorCode: sanitizeDiagnosticText(bundle.capture.errorCode, 64),
      errorHint: sanitizeDiagnosticText(bundle.capture.errorHint, 180),
    },
    audio: {
      available: bundle.audio.available,
      endpointFound: bundle.audio.endpointFound,
      flow: bundle.audio.flow,
      tone: bundle.audio.tone,
      headline: sanitizeDiagnosticText(bundle.audio.headline, 100),
      detail: sanitizeDiagnosticText(bundle.audio.detail, 220),
      status: sanitizeDiagnosticText(bundle.audio.status, 48),
      backendState: sanitizeDiagnosticText(bundle.audio.backendState, 24),
      source: sanitizeDiagnosticText(bundle.audio.source, 32),
      backend: sanitizeDiagnosticText(bundle.audio.backend, 48),
      device: sanitizeDiagnosticText(bundle.audio.device, 96),
      running: bundle.audio.running,
      active: bundle.audio.active,
      streamActive: bundle.audio.streamActive,
      framesCaptured: bundle.audio.framesCaptured,
      framesProcessed: bundle.audio.framesProcessed,
      framesAccepted: bundle.audio.framesAccepted,
      framesDropped: bundle.audio.framesDropped,
      captureCallbacks: bundle.audio.captureCallbacks,
      captureErrors: bundle.audio.captureErrors,
      callbackErrors: bundle.audio.callbackErrors,
      callbackOverflows: bundle.audio.callbackOverflows,
      callbackStatusEvents: bundle.audio.callbackStatusEvents,
      silentFrames: bundle.audio.silentFrames,
      framesDelta: bundle.audio.framesDelta,
      processedDelta: bundle.audio.processedDelta,
      acceptedDelta: bundle.audio.acceptedDelta,
      callbacksDelta: bundle.audio.callbacksDelta,
      captureErrorsDelta: bundle.audio.captureErrorsDelta,
      callbackErrorsDelta: bundle.audio.callbackErrorsDelta,
      overflowDelta: bundle.audio.overflowDelta,
      statusEventsDelta: bundle.audio.statusEventsDelta,
      silentFramesDelta: bundle.audio.silentFramesDelta,
      rms: bundle.audio.rms,
      peak: bundle.audio.peak,
      recentLevel: bundle.audio.recentLevel,
      silent: bundle.audio.silent,
      lastFrameAt:
        bundle.audio.lastFrameAt === null
          ? null
          : new Date(bundle.audio.lastFrameAt).toISOString(),
      lastFrameAgeMs: bundle.audio.lastFrameAgeMs,
      lastGeneratedAgeMs: bundle.audio.lastGeneratedAgeMs,
      lastRoutedAgeMs: bundle.audio.lastRoutedAgeMs,
      lastEventAgeMs: bundle.audio.lastEventAgeMs,
      recoveredFromDegraded: bundle.audio.recoveredFromDegraded,
      errorCode: sanitizeDiagnosticText(bundle.audio.errorCode, 80),
      observedAt:
        bundle.audio.observedAt === null
          ? null
          : new Date(bundle.audio.observedAt).toISOString(),
      sources: sanitizeAudioSourceReport(bundle.audio.sources),
    },
    connection: {
      tone: bundle.connection.tone,
      headline: sanitizeDiagnosticText(bundle.connection.headline, 100),
      detail: sanitizeDiagnosticText(bundle.connection.detail, 180),
      engineChannel: sanitizeDiagnosticText(bundle.connection.engineChannel, 32),
      engineState: sanitizeDiagnosticText(bundle.connection.engineState, 40),
      healthStatus: sanitizeDiagnosticText(bundle.connection.healthStatus, 48),
      reason: sanitizeDiagnosticText(bundle.connection.reason, 140),
      retryAttempt: bundle.connection.retryAttempt,
      backoffSeconds: bundle.connection.backoffSeconds,
      overlayActive: bundle.connection.overlayActive,
      overlayVisible: bundle.connection.overlayVisible,
      overlayRunning: bundle.connection.overlayRunning,
      overlayStopError: sanitizeDiagnosticText(bundle.connection.overlayStopError, 100),
      socketPhase: bundle.connection.socketPhase,
      socketLabel: sanitizeDiagnosticText(bundle.connection.socketLabel, 48),
      needsSetup: bundle.connection.needsSetup,
      realtimeActive: bundle.connection.realtimeActive,
    },
    output: {
      tone: bundle.output.tone,
      headline: sanitizeDiagnosticText(bundle.output.headline, 100),
      detail: sanitizeDiagnosticText(bundle.output.detail, 180),
      entryCount: bundle.output.entryCount,
      ageMs: bundle.output.ageMs,
      recent: bundle.output.recent,
    },
    session: session
      ? {
          available: session.available,
          entryCount: session.entryCount,
          lastActivityAt:
            session.lastActivityAt === null
              ? null
              : new Date(session.lastActivityAt).toISOString(),
          sinceLastActivityMs: session.sinceLastActivityMs,
          sourceLang: sanitizeDiagnosticText(session.sourceLang, 24),
          targetLang: sanitizeDiagnosticText(session.targetLang, 24),
          audioSource: sanitizeDiagnosticText(session.audioSource, 32),
        }
      : null,
    settings: settings
      ? {
          activeProvider: sanitizeDiagnosticText(settings.activeProvider, 48),
          activeModel: sanitizeDiagnosticText(settings.activeModel, 72),
          translationMode: sanitizeDiagnosticText(settings.translationMode, 32),
          sourceLang: sanitizeDiagnosticText(settings.sourceLang, 24),
          targetLang: sanitizeDiagnosticText(settings.targetLang, 24),
          audioInput: sanitizeDiagnosticText(settings.audioInput, 32),
          inputDevice: sanitizeDiagnosticText(settings.inputDevice, 96),
        }
      : null,
    socketPhase: input.socketPhase,
    events: events.slice(0, 20).map((event) => ({
      at: new Date(event.at).toISOString(),
      tone: event.tone,
      title: sanitizeDiagnosticText(event.title, 80),
      detail: sanitizeDiagnosticText(event.detail, 180),
    })),
    errors: sanitizeErrorMap,
    providerDiagnostics: input.providerDiagnostics
      ? {
          provider: sanitizeDiagnosticText(
            input.providerDiagnostics.provider,
            64,
          ),
          state: sanitizeDiagnosticText(input.providerDiagnostics.state, 48),
          eventTotal: input.providerDiagnostics.eventTotal,
          reconnectCount: input.providerDiagnostics.reconnectCount,
          pendingSegments: input.providerDiagnostics.pendingSegments,
          usageTotalSeconds: input.providerDiagnostics.usageTotalSeconds,
          usageTextSeconds: input.providerDiagnostics.usageTextSeconds,
          usageAudioTextSeconds:
            input.providerDiagnostics.usageAudioTextSeconds,
          usageComplete: input.providerDiagnostics.usageComplete,
          finishReceived: input.providerDiagnostics.finishReceived,
          finishTimedOut: input.providerDiagnostics.finishTimedOut,
          correctionEnabled: input.providerDiagnostics.correctionEnabled,
          correctionLlmCalls: input.providerDiagnostics.correctionLlmCalls,
          correctionNetworkRequests:
            input.providerDiagnostics.correctionNetworkRequests,
        }
      : null,
  };
}

export function buildDiagnosticReportText(input: DiagnosticReportInput): string {
  return JSON.stringify(buildDiagnosticReport(input), null, 2);
}
