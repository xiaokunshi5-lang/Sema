// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetBackendEndpointCache } from "../../lib/backendBridge";
import type { ChannelSocketOptions } from "../../shared/wsClient";
import { DiagnosticsDock } from "./DiagnosticsDock";
import { DiagnosticsPanel } from "./DiagnosticsPanel";
import type { DiagnosticsSocketFactory } from "./useDiagnosticsFeed";

const NOW = Date.parse("2026-12-16T12:00:00.000Z");

const SETTINGS = {
  active_provider: "qwen",
  active_model: "qwen3.8-max",
  provider: "qwen",
  model: "qwen3.8-max",
  translation_mode: "bidirectional",
  source_lang: "zh",
  target_lang: "en",
  audio_input: "microphone",
  input_device: "Conference Microphone",
  workspace_id: "WORKSPACE_CANARY",
};

const HEALTH = {
  status: "ok",
  fast: true,
  port: 8123,
  python_version: "3.12.8",
  audio_backend: "skipped",
  audio_devices: [],
  audio_error: null,
  env_exists: true,
  needs_setup: false,
  key_mask: "sk-MASK-CANARY-1234",
  permission_hint: "",
  engine_states: {
    main: {
      type: "engine_state",
      state: "ready",
      health_status: "connected",
      reason: "",
      reconnect_attempt: 0,
      backoff_seconds: 0,
    },
  },
  engine_diagnostics: {
    main: {
      provider: "aidge_bidirectional",
      state: "ready",
      event_total: 120,
      reconnect_count: 1,
      segments: { pending: 0 },
      usage: {
        total_input_audio_seconds: 37,
        by_type: { TEXT: 12, AUDIO_TEXT: 0 },
      },
      finish: {
        received: true,
        timed_out: false,
        usage_complete: true,
      },
    },
  },
  correction_diagnostics: {
    enabled: false,
    mode: "llm",
    model: "qwen-turbo",
    llm_call_count: 0,
    network_request_count: 0,
    patches_emitted: 0,
  },
};

const OVERLAY = {
  ok: true,
  running: true,
  visible: true,
  realtime_enabled: true,
};

const PROBE = {
  backend: "sounddevice",
  status: "available",
  loopback_available: true,
  loopback_devices: [{ name: "BlackHole 2ch", index: 2 }],
  input_devices: [{ name: "Conference Microphone", index: 1 }],
  hint: "",
};

const SESSION = {
  ok: true,
  session: {
    id: "session-private",
    created_at: new Date(NOW - 10_000).toISOString(),
    clientSavedAt: NOW - 200,
    source_lang: "zh",
    target_lang: "en",
    audio_source: "microphone",
    entries: [
      {
        sent_id: 1,
        source: "TRANSCRIPT_SOURCE_CANARY",
        target: "TRANSCRIPT_TARGET_CANARY",
        end_ms: 8200,
      },
      {
        sent_id: 2,
        source: "SECOND_TRANSCRIPT_CANARY",
        target: "SECOND_TARGET_CANARY",
        end_ms: 9000,
      },
    ],
    summary_items: [{ text: "SUMMARY_CANARY" }],
  },
};

const AUDIO_DIAGNOSTICS = {
  ok: true,
  available: true,
  audio: {
    running: true,
    active: true,
    source: "microphone",
    backend: "sounddevice",
    device: { name: "Conference Microphone" },
    frames_captured: 4200,
    frames_dropped: 2,
    rms: 780,
    peak: 2400,
    last_frame_age_ms: 120,
    last_error: null,
  },
  raw_audio: "RAW_AUDIO_CANARY",
  transcript: "TRANSCRIPT_AUDIO_CANARY",
};

function exactAudioDiagnostics(
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    available: true,
    status: "running",
    running: true,
    backend: "sounddevice",
    stream_active: true,
    capture_callbacks: 10,
    capture_bytes: 16000,
    silent_frames: 1,
    callback_status_events: 1,
    callback_overflows: 2,
    callback_errors: 0,
    capture_errors: 0,
    frames_generated: 120,
    frames_routed: 118,
    frames_accepted: 117,
    frames_dropped: 1,
    last_callback_monotonic: 110.0,
    last_status_monotonic: 109.5,
    last_overflow_monotonic: 109.8,
    last_capture_error_monotonic: null,
    last_frame_generated_monotonic: 110.0,
    last_frame_routed_monotonic: 109.99,
    last_event_monotonic: 110.0,
    last_error_code: null,
    ...overrides,
  };
}

const FORBIDDEN_CANARIES = [
  "TRANSCRIPT_SOURCE_CANARY",
  "TRANSCRIPT_TARGET_CANARY",
  "SECOND_TRANSCRIPT_CANARY",
  "SECOND_TARGET_CANARY",
  "SUMMARY_CANARY",
  "TRANSCRIPT_AUDIO_CANARY",
  "RAW_AUDIO_CANARY",
  "sk-MASK-CANARY-1234",
  "sk-API-CANARY-5678",
  "WORKSPACE_CANARY",
  "sk-EVENT-MASK-CANARY",
  "sk-EVENT-API-CANARY",
];

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function installFetch(
  options: {
    audioEndpoint?: boolean;
    healthAudioDiagnostics?: unknown | (() => unknown);
  } = {},
) {
  const audioEndpoint = options.audioEndpoint !== false;
  const calls: Array<{ path: string; method: string }> = [];
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const pathname = new URL(String(input), "http://localhost").pathname;
      calls.push({ path: pathname, method: init?.method || "GET" });
      if (pathname === "/api/health") {
        const provided =
          typeof options.healthAudioDiagnostics === "function"
            ? (options.healthAudioDiagnostics as () => unknown)()
            : options.healthAudioDiagnostics;
        return jsonResponse(
          provided === undefined
            ? HEALTH
            : { ...HEALTH, audio_diagnostics: provided },
        );
      }
      if (pathname === "/api/overlay/status") return jsonResponse(OVERLAY);
      if (pathname === "/api/session/latest") return jsonResponse(SESSION);
      if (pathname === "/api/audio/devices") return jsonResponse(PROBE);
      if (pathname === "/api/config") {
        return jsonResponse({
          settings: SETTINGS,
          user_settings: SETTINGS,
          key_mask: "sk-API-CANARY-5678",
          api_key_masked: "sk-API-CANARY-5678",
          needs_setup: false,
        });
      }
      if (pathname === "/api/diagnostics/audio") {
        if (!audioEndpoint) {
          return jsonResponse({ error: "not_found" }, 404);
        }
        return jsonResponse(AUDIO_DIAGNOSTICS);
      }
      throw new Error(`unexpected_fetch:${pathname}`);
    },
  );
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

function createFakeSocketFactory() {
  let options: ChannelSocketOptions | null = null;
  const connect = vi.fn(() => {
    options?.onPhase("connecting");
    options?.onPhase("open");
  });
  const close = vi.fn();
  const socketFactory: DiagnosticsSocketFactory = (nextOptions) => {
    options = nextOptions;
    return { connect, close };
  };
  return {
    socketFactory,
    connect,
    close,
    emitEvent: (event: Parameters<ChannelSocketOptions["onEvent"]>[0]) => {
      options?.onEvent(event);
    },
    emitPhase: (phase: Parameters<ChannelSocketOptions["onPhase"]>[0]) => {
      options?.onPhase(phase);
    },
  };
}

function installClipboard() {
  const descriptor = Object.getOwnPropertyDescriptor(
    window.navigator,
    "clipboard",
  );
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(window.navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  return {
    writeText,
    restore: () => {
      if (descriptor) {
        Object.defineProperty(window.navigator, "clipboard", descriptor);
      } else {
        Reflect.deleteProperty(window.navigator, "clipboard");
      }
    },
  };
}

async function settle(times = 8): Promise<void> {
  for (let index = 0; index < times; index += 1) {
    await Promise.resolve();
  }
}

let root: Root | null = null;
let container: HTMLDivElement | null = null;
let restoreClipboard: (() => void) | null = null;

async function renderNode(node: React.ReactNode): Promise<HTMLDivElement> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(node);
    await settle();
  });
  return container;
}

function panelProps(
  socketFactory: DiagnosticsSocketFactory,
  monotonicNow?: () => number,
) {
  return {
    pollMs: 60_000,
    slowPollEvery: 1,
    socketFactory,
    now: () => NOW,
    monotonicNow,
  };
}

describe("DiagnosticsPanel", () => {
  beforeEach(() => {
    resetBackendEndpointCache();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => root?.unmount());
      root = null;
    }
    container?.remove();
    container = null;
    restoreClipboard?.();
    restoreClipboard = null;
    vi.unstubAllGlobals();
    resetBackendEndpointCache();
  });

  it("shows audio flow and privacy-safe clues without exposing text, raw input or secrets", async () => {
    const { fetchMock } = installFetch();
    const sockets = createFakeSocketFactory();
    const clipboard = installClipboard();
    restoreClipboard = clipboard.restore;

    const surface = await renderNode(
      <DiagnosticsPanel {...panelProps(sockets.socketFactory)} />,
    );

    expect(surface.querySelectorAll("audio")).toHaveLength(0);
    expect(surface.textContent).toContain("实时音频流");
    expect(surface.textContent).toContain("音频帧持续流入");
    expect(surface.textContent).toContain("4200 帧");
    expect(surface.textContent).toContain("2 帧");
    expect(surface.textContent).toContain("780 / 2400");
    expect(surface.textContent).toContain("Conference Microphone");
    expect(surface.textContent).toContain("翻译引擎已就绪");
    expect(surface.textContent).toContain("文本输出活跃");
    expect(surface.textContent).toContain("双向翻译");
    expect(surface.textContent).toContain("qwen3.8-max");
    expect(surface.textContent).toContain("被动状态通道");
    expect(surface.textContent).toContain("单一上游会话");
    expect(surface.textContent).toContain("零连接不推流");
    expect(surface.textContent).toContain("翻译计量与关闭");
    expect(surface.textContent).toContain("37 秒");
    expect(surface.textContent).toContain("已收到 SessionFinished");
    expect(surface.textContent).toContain("已关闭");

    const reportText =
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
      "";
    expect(reportText).not.toBe("");
    for (const canary of FORBIDDEN_CANARIES) {
      expect(surface.textContent).not.toContain(canary);
      expect(reportText).not.toContain(canary);
    }
    const report = JSON.parse(reportText) as {
      privacy: Record<string, boolean>;
      audio: { framesCaptured: number; flow: string };
      output: { entryCount: number };
      providerDiagnostics: {
        usageTotalSeconds: number;
        finishTimedOut: boolean;
        correctionEnabled: boolean;
      };
    };
    expect(report.privacy).toEqual({
      containsTranscriptText: false,
      containsCredentialValues: false,
      containsRawAudio: false,
    });
    expect(report.audio.framesCaptured).toBe(4200);
    expect(report.audio.flow).toBe("flowing");
    expect(report.output.entryCount).toBe(2);
    expect(report.providerDiagnostics.usageTotalSeconds).toBe(37);
    expect(report.providerDiagnostics.finishTimedOut).toBe(false);
    expect(report.providerDiagnostics.correctionEnabled).toBe(false);

    const copyButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="复制脱敏诊断报告"]',
    );
    expect(copyButton).toBeTruthy();
    await act(async () => {
      copyButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(clipboard.writeText).toHaveBeenCalledTimes(1);
    const copied = String(clipboard.writeText.mock.calls[0][0]);
    for (const canary of FORBIDDEN_CANARIES) {
      expect(copied).not.toContain(canary);
    }
    expect(copied).toContain("harry-diagnostics-v1");
    expect(surface.textContent).toContain("已复制");

    await act(async () => {
      sockets.emitEvent({
        type: "config_updated",
        settings: {
          ...SETTINGS,
          active_model: "qwen3.8-max-high",
          audio_input: "both",
        },
        key_mask: "sk-EVENT-MASK-CANARY",
        api_key_masked: "sk-EVENT-API-CANARY",
      } as unknown as Parameters<ChannelSocketOptions["onEvent"]>[0]);
      sockets.emitPhase("closed");
      await settle();
    });
    expect(surface.textContent).toContain("qwen3.8-max-high");
    expect(surface.textContent).toContain("已断开");
    expect(surface.textContent).not.toContain("sk-EVENT-MASK-CANARY");
    expect(surface.textContent).not.toContain("sk-EVENT-API-CANARY");

    const audioCallsBefore = fetchMock.mock.calls.filter(([input]) =>
      String(input).includes("/api/diagnostics/audio"),
    ).length;
    const refreshButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="刷新诊断数据"]',
    );
    expect(refreshButton).toBeTruthy();
    await act(async () => {
      refreshButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    const audioCallsAfter = fetchMock.mock.calls.filter(([input]) =>
      String(input).includes("/api/diagnostics/audio"),
    ).length;
    expect(audioCallsAfter).toBeGreaterThan(audioCallsBefore);
  });

  it("requests fast health, parses the exact audio snapshot and ages monotonic timestamps", async () => {
    let mono = 1000;
    const snapshots = [
      exactAudioDiagnostics(),
      exactAudioDiagnostics({
        capture_callbacks: 14,
        capture_bytes: 22400,
        silent_frames: 2,
        callback_status_events: 1,
        callback_overflows: 2,
        frames_generated: 180,
        frames_routed: 176,
        frames_accepted: 174,
        frames_dropped: 2,
        last_callback_monotonic: 113.0,
        last_frame_generated_monotonic: 113.0,
        last_frame_routed_monotonic: 112.98,
        last_event_monotonic: 113.0,
      }),
    ];
    let healthReads = 0;
    const { fetchMock } = installFetch({
      healthAudioDiagnostics: () => {
        const index = Math.min(healthReads, snapshots.length - 1);
        healthReads += 1;
        return snapshots[index];
      },
    });
    const sockets = createFakeSocketFactory();
    const surface = await renderNode(
      <DiagnosticsPanel
        {...panelProps(sockets.socketFactory, () => mono)}
      />,
    );

    const healthCalls = () =>
      fetchMock.mock.calls.filter(
        ([input]) =>
          new URL(String(input), "http://localhost").pathname ===
          "/api/health",
      );
    expect(healthCalls().length).toBeGreaterThan(0);
    for (const [input] of healthCalls()) {
      expect(
        new URL(String(input), "http://localhost").searchParams.get("fast"),
      ).toBe("1");
    }
    expect(
      fetchMock.mock.calls.filter(([input]) =>
        String(input).includes("/api/diagnostics/audio"),
      ),
    ).toHaveLength(0);
    expect(surface.textContent).toContain("117 帧");
    expect(surface.textContent).toContain("2 / 1");

    const refreshButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="刷新诊断数据"]',
    );
    mono = 4000;
    await act(async () => {
      refreshButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(surface.textContent).toContain("音频帧持续流入");
    expect(surface.textContent).toContain("180 帧 (+60)");
    expect(surface.textContent).toContain("174 帧 (+57)");
    expect(
      fetchMock.mock.calls.filter(([input]) =>
        String(input).includes("/api/diagnostics/audio"),
      ),
    ).toHaveLength(0);

    let report = JSON.parse(
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
        "{}",
    ) as {
      audio: {
        endpointFound: boolean;
        status: string;
        framesCaptured: number;
        framesProcessed: number;
        framesAccepted: number;
        acceptedDelta: number;
        framesDelta: number;
        callbackOverflows: number;
        callbackStatusEvents: number;
        captureCallbacks: number;
        lastGeneratedAgeMs: number | null;
        lastRoutedAgeMs: number | null;
        lastEventAgeMs: number | null;
      };
    };
    expect(report.audio.endpointFound).toBe(true);
    expect(report.audio.status).toBe("running");
    expect(report.audio.framesCaptured).toBe(180);
    expect(report.audio.framesProcessed).toBe(176);
    expect(report.audio.framesAccepted).toBe(174);
    expect(report.audio.acceptedDelta).toBe(57);
    expect(report.audio.framesDelta).toBe(60);
    expect(report.audio.captureCallbacks).toBe(14);
    expect(report.audio.callbackOverflows).toBe(2);
    expect(report.audio.callbackStatusEvents).toBe(1);
    expect(report.audio.lastGeneratedAgeMs).toBe(0);
    expect(report.audio.lastRoutedAgeMs).toBe(20);
    expect(report.audio.lastEventAgeMs).toBe(0);

    mono = 9000;
    await act(async () => {
      refreshButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    report = JSON.parse(
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
        "{}",
    ) as typeof report;
    expect(report.audio.lastGeneratedAgeMs).toBe(5000);
    expect(report.audio.lastRoutedAgeMs).toBe(5020);
    expect(report.audio.lastEventAgeMs).toBe(5000);
    for (const [input] of healthCalls()) {
      expect(
        new URL(String(input), "http://localhost").searchParams.get("fast"),
      ).toBe("1");
    }
  });

  it("recovers degraded telemetry after successful callbacks and classifies idle before stale errors", async () => {
    let mono = 1000;
    const degradedBase = {
      status: "degraded",
      running: true,
      stream_active: true,
      capture_callbacks: 5,
      capture_bytes: 8000,
      silent_frames: 0,
      callback_status_events: 1,
      callback_overflows: 0,
      callback_errors: 0,
      capture_errors: 1,
      frames_generated: 120,
      frames_routed: 119,
      frames_accepted: 118,
      frames_dropped: 1,
      last_callback_monotonic: 110.0,
      last_status_monotonic: 110.2,
      last_overflow_monotonic: null,
      last_capture_error_monotonic: 110.2,
      last_frame_generated_monotonic: 110.0,
      last_frame_routed_monotonic: 109.98,
      last_event_monotonic: 110.2,
      last_error_code: "mic_device_lost",
    };
    const recoveredBase = {
      ...degradedBase,
      capture_callbacks: 9,
      capture_bytes: 14400,
      frames_generated: 140,
      frames_routed: 139,
      frames_accepted: 138,
      last_callback_monotonic: 113.0,
      last_frame_generated_monotonic: 113.0,
      last_frame_routed_monotonic: 112.99,
      last_event_monotonic: 113.0,
    };
    const snapshots = [
      exactAudioDiagnostics(degradedBase),
      exactAudioDiagnostics(recoveredBase),
      exactAudioDiagnostics({
        ...recoveredBase,
        status: "idle",
        running: false,
        stream_active: false,
      }),
    ];
    let healthReads = 0;
    installFetch({
      healthAudioDiagnostics: () => {
        const index = Math.min(healthReads, snapshots.length - 1);
        healthReads += 1;
        return snapshots[index];
      },
    });
    const sockets = createFakeSocketFactory();
    const surface = await renderNode(
      <DiagnosticsPanel
        {...panelProps(sockets.socketFactory, () => mono)}
      />,
    );
    const audioCard = () =>
      surface.querySelector<HTMLElement>("[data-audio-flow]") as HTMLElement;
    expect(audioCard().dataset.audioFlow).toBe("stalled");

    const refreshButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="刷新诊断数据"]',
    );
    mono = 4000;
    await act(async () => {
      refreshButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(audioCard().dataset.audioFlow).toBe("flowing");
    expect(audioCard().dataset.audioRecovered).toBe("true");
    expect(surface.textContent).toContain("音频帧持续流入");
    expect(surface.textContent).toContain("成功回调已恢复");
    let report = JSON.parse(
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
        "{}",
    ) as {
      audio: {
        status: string;
        flow: string;
        recoveredFromDegraded: boolean;
        lastGeneratedAgeMs: number | null;
        lastRoutedAgeMs: number | null;
        lastEventAgeMs: number | null;
      };
    };
    expect(report.audio.status).toBe("degraded");
    expect(report.audio.flow).toBe("flowing");
    expect(report.audio.recoveredFromDegraded).toBe(true);
    expect(report.audio.lastGeneratedAgeMs).toBe(200);
    expect(report.audio.lastRoutedAgeMs).toBe(210);
    expect(report.audio.lastEventAgeMs).toBe(200);

    mono = 7000;
    await act(async () => {
      refreshButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(audioCard().dataset.audioFlow).toBe("idle");
    expect(audioCard().dataset.audioRecovered).toBe("false");
    expect(surface.textContent).toContain("采集器未运行");
    expect(surface.textContent).not.toContain("采集器异常");
    report = JSON.parse(
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
        "{}",
    ) as typeof report;
    expect(report.audio.status).toBe("idle");
    expect(report.audio.flow).toBe("idle");
  });

  it("degrades gracefully when the optional audio diagnostics endpoint is unavailable", async () => {
    installFetch({ audioEndpoint: false });
    const sockets = createFakeSocketFactory();
    const surface = await renderNode(
      <DiagnosticsPanel {...panelProps(sockets.socketFactory)} />,
    );

    expect(surface.textContent).toContain("实时音频遥测不可用");
    expect(surface.textContent).toContain("音频设备探测正常");
    expect(surface.textContent).toContain("文本输出活跃");
    expect(surface.querySelector('[aria-label="接口异常"]')).toBeNull();
    expect(
      surface.querySelector<HTMLElement>("[data-diagnostics-panel]")?.dataset
        .tone,
    ).toBe("good");

    const reportText =
      surface.querySelector('[data-testid="diagnostic-report"]')?.textContent ||
      "";
    const report = JSON.parse(reportText) as {
      audio: { available: boolean; endpointFound: boolean; flow: string };
      errors: Record<string, string>;
    };
    expect(report.audio.available).toBe(false);
    expect(report.audio.endpointFound).toBe(false);
    expect(report.audio.flow).toBe("unavailable");
    expect(report.errors["音频遥测"]).toBeUndefined();
  });

  it("keeps polling and pausing available for conference troubleshooting", async () => {
    const { fetchMock } = installFetch();
    const sockets = createFakeSocketFactory();
    const surface = await renderNode(
      <DiagnosticsPanel {...panelProps(sockets.socketFactory)} />,
    );

    const pauseButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="暂停自动刷新"]',
    );
    expect(pauseButton).toBeTruthy();
    await act(async () => {
      pauseButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(surface.textContent).toContain("轮询已暂停");
    const resumeButton = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="继续自动刷新"]',
    );
    await act(async () => {
      resumeButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(surface.textContent).toContain("自动刷新中");
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("/api/diagnostics/audio"),
      ),
    ).toBe(true);
  });
});

describe("DiagnosticsDock", () => {
  beforeEach(() => {
    resetBackendEndpointCache();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => root?.unmount());
      root = null;
    }
    container?.remove();
    container = null;
    vi.unstubAllGlobals();
    resetBackendEndpointCache();
  });

  it("opens from the deliberate launcher, closes on Escape and toggles via shortcut", async () => {
    const { fetchMock } = installFetch();
    const sockets = createFakeSocketFactory();
    const surface = await renderNode(
      <DiagnosticsDock
        placement="settings"
        panelProps={panelProps(sockets.socketFactory)}
      />,
    );

    expect(fetchMock).not.toHaveBeenCalled();
    expect(surface.querySelector("[data-diagnostics-panel]")).toBeNull();
    const launcher = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="打开本地诊断面板"]',
    );
    expect(launcher).toBeTruthy();
    expect(launcher?.getAttribute("aria-expanded")).toBe("false");

    await act(async () => {
      launcher?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await settle();
    });
    expect(surface.querySelector('[role="dialog"]')).toBeTruthy();
    expect(launcher?.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement?.getAttribute("aria-label")).toBe(
      "关闭诊断面板",
    );

    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "Escape",
          code: "Escape",
          bubbles: true,
        }),
      );
    });
    expect(surface.querySelector("[data-diagnostics-panel]")).toBeNull();
    expect(document.activeElement).toBe(launcher);

    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "d",
          code: "KeyD",
          ctrlKey: true,
          shiftKey: true,
          altKey: true,
          bubbles: true,
        }),
      );
      await settle();
    });
    expect(surface.querySelector('[role="dialog"]')).toBeTruthy();

    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "d",
          code: "KeyD",
          ctrlKey: true,
          shiftKey: true,
          altKey: true,
          bubbles: true,
        }),
      );
    });
    expect(surface.querySelector("[data-diagnostics-panel]")).toBeNull();
  });
});
