import { describe, expect, it } from "vitest";
import type { UserSettings } from "../../shared/types";
import { BUILD_EDITION } from "../../shared/buildEdition";
import {
  buildAudioDiagnosticsSample,
  buildDiagnosticReport,
  buildDiagnosticReportText,
  buildSafeSettingsSummary,
  buildSessionDiagnostics,
  buildTransitionSnapshot,
  deriveAudioDiagnostics,
  deriveDiagnostics,
  diagnosticErrorMessage,
  diffDiagnosticTransitions,
  sanitizeDiagnosticText,
  unavailableAudioSample,
  type DiagnosticErrorMap,
  type DiagnosticHealth,
} from "./diagnosticsModel";

const NOW = Date.parse("2026-12-16T12:00:00.000Z");

function settings(overrides: Partial<UserSettings> = {}): UserSettings {
  return {
    active_provider: "qwen",
    active_model: "qwen3.8-livetranslate-flash-realtime",
    provider: "qwen",
    translation_mode: "bidirectional",
    model: "qwen3.8-livetranslate-flash-realtime",
    source_lang: "auto",
    target_lang: "zh",
    audio_input: "microphone",
    input_device: null,
    audio_device: null,
    workspace_id: "",
    font_size: 18,
    source_font_size: 15,
    target_font_size: 18,
    subtitle_emphasis: "translation_primary",
    bilingual_layout_order: "source_top",
    glossary_enabled: true,
    glossary_wire_budget_bytes: 4096,
    overlay_window_mode: "single",
    overlay_immersive: false,
    overlay_click_through: true,
    background_opacity: 35,
    subtitle_display_mode: "bilingual",
    subtitle_color: "#FFFFFF",
    mic_subtitle_color: "#FFD54F",
    system_subtitle_color: "#4FD1C5",
    subtitle_alignment: "left",
    line_height_multiplier: 1.32,
    show_subtitle_dividers: true,
    visible_subtitle_count: 3,
    is_overlay_locked: false,
    correction_enabled: true,
    correction_mode: "llm",
    correction_model: "qwen-turbo",
    correction_gap_ms: 1500,
    summary_enabled: false,
    ui_appearance: { density: "comfortable", accent: "teal" },
    windows: [],
    ...overrides,
  };
}

function readyHealth(
  overrides: Partial<DiagnosticHealth> = {},
): DiagnosticHealth {
  return {
    status: "ok",
    port: 8123,
    python_version: "3.12.8",
    audio_backend: "sounddevice",
    audio_devices: [
      { name: "Built-in Microphone", index: 0, channels: 1 },
      { name: "Conference Microphone", index: 1, channels: 2 },
    ],
    audio_error: null,
    env_exists: true,
    needs_setup: false,
    key_mask: "sk-MASK-CANARY-1234",
    permission_hint: "",
    build_edition: BUILD_EDITION,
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
    ...overrides,
  };
}

function activeOverlay() {
  return {
    ok: true,
    running: true,
    visible: true,
    realtime_enabled: true,
  };
}

function noErrors(overrides: Partial<DiagnosticErrorMap> = {}): DiagnosticErrorMap {
  return {
    健康接口: "",
    设备探测: "",
    实时状态: "",
    会话记录: "",
    配置读取: "",
    音频遥测: "",
    ...overrides,
  };
}

function audioBundlePayload() {
  return {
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
    },
  };
}

describe("diagnostics privacy and sanitization", () => {
  it("extracts only session counts and timing without retaining transcript text", () => {
    const payload = {
      ok: true,
      session: {
        id: "session-private",
        created_at: new Date(NOW - 10_000).toISOString(),
        clientSavedAt: NOW - 100,
        source_lang: "en",
        target_lang: "zh",
        audio_source: "microphone",
        entries: [
          {
            sent_id: 1,
            source: "TRANSCRIPT_SOURCE_CANARY",
            target: "TRANSCRIPT_TARGET_CANARY",
            end_ms: 7000,
          },
          {
            sent_id: 2,
            source: "SECOND_SOURCE_CANARY",
            target: "SECOND_TARGET_CANARY",
            end_ms: 8200,
          },
        ],
        summary_items: [{ text: "SUMMARY_CANARY" }],
      },
    };

    const summary = buildSessionDiagnostics(payload, NOW);
    expect(summary.available).toBe(true);
    expect(summary.entryCount).toBe(2);
    expect(summary.lastActivityAt).toBe(NOW - 1800);
    expect(summary.sinceLastActivityMs).toBe(1800);
    expect(JSON.stringify(summary)).not.toMatch(
      /TRANSCRIPT|SECOND_SOURCE|SECOND_TARGET|SUMMARY_CANARY/,
    );
  });

  it("redacts credential-like values and converts network errors to safe codes", () => {
    const sanitized = sanitizeDiagnosticText(
      "Authorization: Bearer SECRET_TOKEN_CANARY? token=QUERY_CANARY sk-SECRET-CANARY12345\nsecond line https://host.local/path?code=URL_CANARY",
      160,
    );
    expect(sanitized).not.toContain("SECRET_TOKEN_CANARY");
    expect(sanitized).not.toContain("QUERY_CANARY");
    expect(sanitized).not.toContain("sk-SECRET");
    expect(sanitized).not.toContain("URL_CANARY");
    expect(sanitized).not.toContain("\n");
    expect(sanitized).toContain("[redacted]");
    expect(diagnosticErrorMessage(new TypeError("Failed to fetch"))).toBe(
      "network_unavailable",
    );
    expect(
      diagnosticErrorMessage({
        status: 500,
        code: "token=ERROR_CODE_CANARY",
      }),
    ).not.toContain("ERROR_CODE_CANARY");
  });

  it("builds a sanitized report without body text, raw input, workspace or credential values", () => {
    const userSettings = settings({
      workspace_id: "WORKSPACE_CANARY",
      active_model: "qwen3.8-max",
    });
    const safeSettings = buildSafeSettingsSummary(userSettings);
    const session = buildSessionDiagnostics(
      {
        session: {
          created_at: new Date(NOW - 5000).toISOString(),
          entries: [
            {
              end_ms: 4500,
              source: "TRANSCRIPT_SOURCE_CANARY",
              target: "TRANSCRIPT_TARGET_CANARY",
            },
          ],
        },
      },
      NOW,
    );
    const audioPayload = {
      ...audioBundlePayload(),
      raw_audio: "RAW_AUDIO_CANARY",
      transcript: "TRANSCRIPT_AUDIO_CANARY",
    };
    const audio = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(audioPayload, NOW),
      NOW,
    );
    const health = readyHealth({
      key_mask: "sk-MASK-CANARY-1234",
      engine_states: {
        main: {
          type: "engine_state",
          state: "ready",
          health_status: "connected",
          reason: "Bearer REASON_TOKEN_CANARY",
        },
      },
    });
    const bundle = deriveDiagnostics({
      health,
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session,
      settings: safeSettings,
      audio,
      socketPhase: "open",
      now: NOW,
    });
    const errors = noErrors({ 音频遥测: "token=ERROR_TOKEN_CANARY" });
    const first = buildTransitionSnapshot({
      health,
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session,
      settings: safeSettings,
      audio,
      socketPhase: "open",
      now: NOW,
      bundle,
      errors,
    });
    const events = diffDiagnosticTransitions(
      null,
      first,
      NOW,
      () => "event-1",
    );
    const reportText = buildDiagnosticReportText({
      generatedAt: NOW,
      bundle,
      session,
      settings: safeSettings,
      socketPhase: "open",
      events,
      errors,
    });
    const report = buildDiagnosticReport({
      generatedAt: NOW,
      bundle,
      session,
      settings: safeSettings,
      socketPhase: "open",
      events,
      errors,
    }) as {
      privacy: Record<string, boolean>;
      audio: { framesCaptured: number };
      errors: Record<string, string>;
    };

    expect(reportText).not.toMatch(
      /TRANSCRIPT|RAW_AUDIO|WORKSPACE_CANARY|MASK-CANARY|REASON_TOKEN_CANARY|ERROR_TOKEN_CANARY/,
    );
    expect(report.privacy.containsTranscriptText).toBe(false);
    expect(report.privacy.containsCredentialValues).toBe(false);
    expect(report.privacy.containsRawAudio).toBe(false);
    expect(report.audio.framesCaptured).toBe(4200);
    expect(report.errors["音频遥测"]).not.toContain("ERROR_TOKEN_CANARY");
  });
});

describe("optional audio diagnostics normalization", () => {
  it("shows privacy-safe per-source capture health for dual-source audio", () => {
    const sample = buildAudioDiagnosticsSample(
      {
        available: true,
        backend: "dual-source",
        status: "running",
        backend_details: {
          sources: {
            microphone: { state: "active", dropped_input_chunks: 2 },
            system: { state: "stalled", dropped_input_chunks: 0 },
          },
        },
      },
      NOW,
    );

    expect(sample.backend).toContain("麦克风 active 丢帧 2");
    expect(sample.backend).toContain("系统声音 stalled 丢帧 0");
    expect(sample.backend).not.toContain("device_name");
    expect(sample.sources.microphone).toMatchObject({
      state: "active",
      droppedInputChunks: 2,
    });
    expect(sample.sources.system).toMatchObject({
      state: "stalled",
      droppedInputChunks: 0,
    });
    const snapshot = deriveAudioDiagnostics(sample, NOW);
    expect(snapshot.tone).toBe("warn");
    expect(snapshot.recoveredFromDegraded).toBe(false);
    expect(snapshot.sources.system.state).toBe("stalled");
  });

  it.each([
    ["failed", "loopback_missing"],
    ["stalled", "system_capture_stalled"],
  ])(
    "keeps a %s source degraded while the other source keeps flowing",
    (sourceState, sourceError) => {
      const payload = (frameCount: number, callbackCount: number) => ({
        available: true,
        status: "degraded",
        running: true,
        stream_active: true,
        backend: "dual-source",
        capture_callbacks: callbackCount,
        capture_bytes: callbackCount * 3200,
        silent_frames: 0,
        callback_status_events: 1,
        callback_overflows: 0,
        callback_errors: 0,
        capture_errors: 1,
        frames_generated: frameCount,
        frames_routed: frameCount,
        frames_accepted: frameCount,
        frames_dropped: 0,
        last_frame_age_ms: 100,
        last_error_code: "system_audio_failed",
        backend_details: {
          state: "degraded",
          active_sources: ["microphone"],
          failed_sources: sourceState === "failed" ? ["system"] : [],
          stalled_sources: sourceState === "stalled" ? ["system"] : [],
          sources: {
            microphone: {
              state: "active",
              callbacks: callbackCount,
              callback_bytes: callbackCount * 3200,
              dropped_input_chunks: 0,
              frames_in: frameCount,
              error_code: null,
            },
            system: {
              state: sourceState,
              callbacks: 0,
              callback_bytes: 0,
              dropped_input_chunks: 0,
              frames_in: 0,
              error_code: sourceError,
            },
          },
        },
      });
      const first = buildAudioDiagnosticsSample(
        payload(100, 10),
        NOW - 3_000,
      );
      const second = buildAudioDiagnosticsSample(payload(160, 14), NOW, first);
      const snapshot = deriveAudioDiagnostics(second, NOW);

      expect(snapshot.sources.system).toMatchObject({
        state: sourceState,
        errorCode: sourceError,
      });
      expect(snapshot.sources.microphone).toMatchObject({
        state: "active",
        callbacksDelta: 4,
        framesInDelta: 60,
      });
      expect(snapshot.flow).toBe("flowing");
      expect(snapshot.tone).toBe("warn");
      expect(snapshot.recoveredFromDegraded).toBe(false);
      expect(snapshot.headline).toContain("降级");
      expect(snapshot.detail).toContain(sourceState);
      expect(snapshot.detail).toContain(sourceError);

      const bundle = deriveDiagnostics({
        health: readyHealth(),
        healthError: "",
        probe: null,
        probeError: "",
        overlay: activeOverlay(),
        overlayError: "",
        session: buildSessionDiagnostics(
          {
            session: {
              created_at: new Date(NOW - 4_000).toISOString(),
              entries: [{ end_ms: 3000 }],
            },
          },
          NOW,
        ),
        settings: buildSafeSettingsSummary(settings({ audio_input: "both" })),
        audio: snapshot,
        socketPhase: "open",
        now: NOW,
      });
      expect(bundle.tone).toBe("warn");
      expect(bundle.headline).toBe(snapshot.headline);
      expect(bundle.stages[0]).toMatchObject({
        id: "capture",
        tone: "warn",
      });
      expect(bundle.nextStep).toContain(sourceError);

      const report = buildDiagnosticReport({
        generatedAt: NOW,
        bundle,
        session: null,
        settings: null,
        socketPhase: "open",
        events: [],
        errors: noErrors(),
      }) as {
        audio: {
          backendState: string;
          sources: Record<
            string,
            { state: string; errorCode: string; callbacksDelta: number | null }
          >;
        };
      };
      expect(report.audio.backendState).toBe("degraded");
      expect(report.audio.sources.system).toMatchObject({
        state: sourceState,
        errorCode: sourceError,
      });
      expect(report.audio.sources.microphone.callbacksDelta).toBe(4);
    },
  );

  it("recovers degraded dual-source audio once every structured source is active", () => {
    const payload = (frameCount: number, callbackCount: number) => ({
      available: true,
      status: "degraded",
      running: true,
      stream_active: true,
      backend: "dual-source",
      capture_callbacks: callbackCount,
      callback_status_events: 1,
      callback_overflows: 0,
      callback_errors: 0,
      capture_errors: 1,
      frames_generated: frameCount,
      frames_routed: frameCount,
      last_frame_age_ms: 100,
      backend_details: {
        state: "running",
        active_sources: ["microphone", "system"],
        sources: {
          microphone: {
            state: "active",
            callbacks: callbackCount,
            frames_in: frameCount,
          },
          system: {
            state: "active",
            callbacks: callbackCount,
            frames_in: frameCount,
          },
        },
      },
    });
    const first = buildAudioDiagnosticsSample(
      payload(100, 10),
      NOW - 3_000,
    );
    const recovered = buildAudioDiagnosticsSample(
      payload(160, 14),
      NOW,
      first,
    );
    const snapshot = deriveAudioDiagnostics(recovered, NOW);

    expect(snapshot.flow).toBe("flowing");
    expect(snapshot.tone).toBe("good");
    expect(snapshot.recoveredFromDegraded).toBe(true);
    expect(snapshot.sources.microphone.state).toBe("active");
    expect(snapshot.sources.system.state).toBe("active");
  });

  it.each([
    ["callbacks and frames", 0, 0],
    ["callbacks", 0, 20],
    ["frames", 1, 0],
  ])(
    "keeps dual-source audio degraded when an active source has no %s movement",
    (_label, callbacksAdvance, framesAdvance) => {
      const payload = (
        microphoneFrames: number,
        microphoneCallbacks: number,
        systemFrames: number,
        systemCallbacks: number,
      ) => ({
        available: true,
        status: "degraded",
        running: true,
        stream_active: true,
        backend: "dual-source",
        capture_callbacks: microphoneCallbacks + systemCallbacks,
        callback_status_events: 1,
        callback_overflows: 0,
        callback_errors: 0,
        capture_errors: 1,
        frames_generated: microphoneFrames + systemFrames,
        frames_routed: microphoneFrames + systemFrames,
        last_frame_age_ms: 100,
        backend_details: {
          state: "running",
          active_sources: ["microphone", "system"],
          sources: {
            microphone: {
              state: "active",
              callbacks: microphoneCallbacks,
              frames_in: microphoneFrames,
            },
            system: {
              state: "active",
              callbacks: systemCallbacks,
              frames_in: systemFrames,
            },
          },
        },
      });
      const first = buildAudioDiagnosticsSample(
        payload(100, 10, 80, 8),
        NOW - 3_000,
      );
      const second = buildAudioDiagnosticsSample(
        payload(160, 14, 80 + framesAdvance, 8 + callbacksAdvance),
        NOW,
        first,
      );
      const snapshot = deriveAudioDiagnostics(second, NOW);

      expect(snapshot.sources.microphone).toMatchObject({
        state: "active",
        callbacksDelta: 4,
        framesInDelta: 60,
      });
      expect(snapshot.sources.system.state).toBe("active");
      expect(snapshot.flow).toBe("flowing");
      expect(snapshot.tone).toBe("warn");
      expect(snapshot.recoveredFromDegraded).toBe(false);
      expect(snapshot.headline).toContain("降级");
    },
  );

  it("reports an error when every structured audio source has failed", () => {
    const snapshot = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(
        {
          available: true,
          status: "stream_inactive",
          running: true,
          stream_active: false,
          backend: "dual-source",
          backend_details: {
            state: "failed",
            failed_sources: ["microphone", "system"],
            sources: {
              microphone: {
                state: "failed",
                error_code: "mic_permission_denied",
              },
              system: {
                state: "failed",
                error_code: "loopback_missing",
              },
            },
          },
        },
        NOW,
      ),
      NOW,
    );

    expect(snapshot.flow).toBe("error");
    expect(snapshot.tone).toBe("error");
    expect(snapshot.headline).toBe("音频源采集失败");
    expect(snapshot.recoveredFromDegraded).toBe(false);
    expect(snapshot.sources.microphone.state).toBe("failed");
    expect(snapshot.sources.system.state).toBe("failed");
  });

  it("degrades neutrally when the endpoint is unavailable", () => {
    const snapshot = deriveAudioDiagnostics(null, NOW, "", true);
    expect(snapshot.available).toBe(false);
    expect(snapshot.endpointFound).toBe(false);
    expect(snapshot.flow).toBe("unavailable");
    expect(snapshot.tone).toBe("neutral");
    expect(snapshot.headline).toContain("不可用");
  });

  it("parses safe frame, level and recency fields from nested payloads", () => {
    const sample = buildAudioDiagnosticsSample(audioBundlePayload(), NOW);
    const snapshot = deriveAudioDiagnostics(sample, NOW + 200);
    expect(snapshot.available).toBe(true);
    expect(snapshot.flow).toBe("flowing");
    expect(snapshot.tone).toBe("good");
    expect(snapshot.framesCaptured).toBe(4200);
    expect(snapshot.framesDropped).toBe(2);
    expect(snapshot.rms).toBe(780);
    expect(snapshot.peak).toBe(2400);
    expect(snapshot.lastFrameAgeMs).toBe(320);
    expect(snapshot.recentLevel).toBeGreaterThan(0);
    expect(snapshot.device).toBe("Conference Microphone");
    expect(JSON.stringify(snapshot)).not.toMatch(/CANARY|raw_audio|transcript/i);
  });

  it("maps the backend health snapshot counters and disabled state", () => {
    const first = buildAudioDiagnosticsSample(
      {
        available: true,
        status: "running",
        running: true,
        backend: "sounddevice",
        stream_active: true,
        capture_callbacks: 10,
        capture_bytes: 16000,
        silent_frames: 1,
        callback_errors: 0,
        capture_errors: 0,
        frames_generated: 120,
        frames_routed: 120,
        frames_accepted: 120,
        frames_dropped: 0,
        last_error_code: null,
      },
      NOW,
    );
    expect(first.status).toBe("running");
    expect(first.streamActive).toBe(true);
    expect(first.framesCaptured).toBe(120);
    expect(first.framesProcessed).toBe(120);
    expect(first.captureCallbacks).toBe(10);
    expect(deriveAudioDiagnostics(first, NOW).flow).toBe("unknown");

    const second = buildAudioDiagnosticsSample(
      {
        available: true,
        status: "running",
        running: true,
        backend: "sounddevice",
        stream_active: true,
        capture_callbacks: 12,
        capture_bytes: 19200,
        silent_frames: 2,
        callback_errors: 0,
        capture_errors: 0,
        frames_generated: 180,
        frames_routed: 180,
        frames_accepted: 180,
        frames_dropped: 0,
        last_error_code: null,
      },
      NOW + 3000,
      first,
    );
    expect(second.framesDelta).toBe(60);
    expect(second.processedDelta).toBe(60);
    expect(second.silent).toBe(false);
    expect(deriveAudioDiagnostics(second, NOW + 3000).flow).toBe("flowing");

    const disabled = buildAudioDiagnosticsSample(
      {
        available: false,
        status: "disabled",
        running: false,
        backend: "",
        stream_active: false,
        frames_generated: 0,
      },
      NOW,
    );
    const disabledSnapshot = deriveAudioDiagnostics(disabled, NOW);
    expect(disabledSnapshot.endpointFound).toBe(true);
    expect(disabledSnapshot.flow).toBe("idle");
    expect(disabledSnapshot.headline).toBe("音频采集未启用");
  });

  it("derives monotonic ages from a sampled local monotonic clock", () => {
    const firstPayload = {
      available: true,
      status: "running",
      running: true,
      backend: "sounddevice",
      stream_active: true,
      capture_callbacks: 5,
      capture_bytes: 8000,
      silent_frames: 0,
      callback_status_events: 1,
      callback_overflows: 2,
      callback_errors: 0,
      capture_errors: 0,
      frames_generated: 120,
      frames_routed: 119,
      frames_accepted: 118,
      frames_dropped: 1,
      last_callback_monotonic: 110.0,
      last_status_monotonic: 109.5,
      last_overflow_monotonic: 109.8,
      last_capture_error_monotonic: null,
      last_frame_generated_monotonic: 110.0,
      last_frame_routed_monotonic: 109.99,
      last_event_monotonic: 110.0,
      last_error_code: null,
    };
    const first = buildAudioDiagnosticsSample(firstPayload, NOW, null, 1000);
    expect(first.monotonicClock?.confirmed).toBe(false);
    expect(first.framesAccepted).toBe(118);
    expect(first.callbackOverflows).toBe(2);
    expect(first.callbackStatusEvents).toBe(1);
    const firstSnapshot = deriveAudioDiagnostics(first, NOW, "", true, 1000);
    expect(firstSnapshot.lastGeneratedAgeMs).toBeNull();
    expect(firstSnapshot.lastRoutedAgeMs).toBeNull();
    expect(firstSnapshot.lastEventAgeMs).toBeNull();

    const second = buildAudioDiagnosticsSample(
      {
        ...firstPayload,
        capture_callbacks: 8,
        frames_generated: 140,
        frames_routed: 138,
        frames_accepted: 137,
        frames_dropped: 2,
        last_callback_monotonic: 113.0,
        last_frame_generated_monotonic: 113.0,
        last_frame_routed_monotonic: 112.98,
        last_event_monotonic: 113.0,
      },
      NOW,
      first,
      4000,
    );
    expect(second.monotonicClock?.confirmed).toBe(true);
    expect(second.framesDelta).toBe(20);
    expect(second.acceptedDelta).toBe(19);
    expect(second.callbacksDelta).toBe(3);
    const sampled = deriveAudioDiagnostics(second, NOW, "", true, 4000);
    expect(sampled.lastGeneratedAgeMs).toBe(0);
    expect(sampled.lastRoutedAgeMs).toBe(20);
    expect(sampled.lastEventAgeMs).toBe(0);

    const later = deriveAudioDiagnostics(second, NOW, "", true, 5500);
    expect(later.lastGeneratedAgeMs).toBe(1500);
    expect(later.lastRoutedAgeMs).toBe(1520);
    expect(later.lastEventAgeMs).toBe(1500);
  });

  it("recovers degraded status after successful callbacks and prefers idle over stale errors", () => {
    const degradedPayload = {
      available: true,
      status: "degraded",
      running: true,
      backend: "sounddevice",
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
    const degraded = buildAudioDiagnosticsSample(
      degradedPayload,
      NOW,
      null,
      1000,
    );
    const degradedSnapshot = deriveAudioDiagnostics(
      degraded,
      NOW,
      "",
      true,
      1000,
    );
    expect(degradedSnapshot.flow).toBe("stalled");
    expect(degradedSnapshot.tone).toBe("warn");

    const recovered = buildAudioDiagnosticsSample(
      {
        ...degradedPayload,
        capture_callbacks: 9,
        silent_frames: 0,
        capture_errors: 1,
        callback_errors: 0,
        callback_overflows: 0,
        callback_status_events: 1,
        frames_generated: 140,
        frames_routed: 139,
        frames_accepted: 138,
        frames_dropped: 1,
        last_callback_monotonic: 113.0,
        last_frame_generated_monotonic: 113.0,
        last_frame_routed_monotonic: 112.99,
        last_event_monotonic: 113.0,
      },
      NOW,
      degraded,
      4000,
    );
    const recoveredSnapshot = deriveAudioDiagnostics(
      recovered,
      NOW,
      "",
      true,
      4000,
    );
    expect(recoveredSnapshot.flow).toBe("flowing");
    expect(recoveredSnapshot.tone).toBe("good");
    expect(recoveredSnapshot.recoveredFromDegraded).toBe(true);
    expect(recoveredSnapshot.headline).toBe("音频帧持续流入");

    const idle = buildAudioDiagnosticsSample(
      {
        ...degradedPayload,
        status: "idle",
        running: false,
        stream_active: false,
        capture_callbacks: 9,
        capture_errors: 1,
        callback_errors: 0,
        callback_overflows: 0,
        callback_status_events: 1,
        frames_generated: 140,
        frames_routed: 139,
        frames_accepted: 138,
        frames_dropped: 1,
        last_callback_monotonic: 113.0,
        last_frame_generated_monotonic: 113.0,
        last_frame_routed_monotonic: 112.99,
        last_event_monotonic: 113.0,
        last_error_code: "mic_device_lost",
      },
      NOW,
      recovered,
      7000,
    );
    const idleSnapshot = deriveAudioDiagnostics(
      idle,
      NOW,
      "",
      true,
      7000,
    );
    expect(idleSnapshot.flow).toBe("idle");
    expect(idleSnapshot.tone).toBe("neutral");
    expect(idleSnapshot.headline).toBe("采集器未运行");
    expect(idleSnapshot.errorCode).toBe("mic_device_lost");
  });

  it("classifies silent, stalled and errored capture states", () => {
    const silent = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(
        {
          audio: {
            running: true,
            source: "microphone",
            rms: 0,
            last_frame_age_ms: 120,
          },
        },
        NOW,
      ),
      NOW,
    );
    expect(silent.flow).toBe("silent");
    expect(silent.silent).toBe(true);

    const stalled = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(
        {
          audio: {
            running: true,
            source: "microphone",
            rms: 600,
            last_frame_age_ms: 9000,
          },
        },
        NOW,
      ),
      NOW,
    );
    expect(stalled.flow).toBe("stalled");
    expect(stalled.tone).toBe("warn");
    expect(stalled.headline).toContain("无新帧");

    const errored = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(
        {
          audio: {
            status: "error",
            running: false,
            error: { code: "mic_device_lost" },
          },
        },
        NOW,
      ),
      NOW,
    );
    expect(errored.flow).toBe("error");
    expect(errored.tone).toBe("error");
    expect(errored.errorCode).toBe("mic_device_lost");
  });
});

describe("diagnostics localization", () => {
  const recentSession = () =>
    buildSessionDiagnostics(
      {
        session: {
          created_at: new Date(NOW - 4000).toISOString(),
          entries: [{ end_ms: 3000, source: "ignored", target: "ignored" }],
        },
      },
      NOW,
    );

  it("distinguishes flowing audio with missing text from a healthy end-to-end chain", () => {
    const audio = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(audioBundlePayload(), NOW),
      NOW,
    );
    const missingText = deriveDiagnostics({
      health: readyHealth(),
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session: buildSessionDiagnostics({ ok: true, session: null }, NOW),
      settings: buildSafeSettingsSummary(settings()),
      audio,
      socketPhase: "open",
      now: NOW,
    });
    expect(missingText.tone).toBe("warn");
    expect(missingText.output.tone).toBe("warn");
    expect(missingText.nextStep).toContain("音频帧持续流入");

    const healthy = deriveDiagnostics({
      health: readyHealth(),
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session: recentSession(),
      settings: buildSafeSettingsSummary(settings()),
      audio,
      socketPhase: "open",
      now: NOW,
    });
    expect(healthy.tone).toBe("good");
    expect(healthy.headline).toBe("链路近期活跃");
    expect(healthy.output.headline).toBe("文本输出活跃");
  });

  it("tells the operator to check mute or input level when frames arrive but audio is silent", () => {
    const audio = deriveAudioDiagnostics(
      buildAudioDiagnosticsSample(
        {
          audio: {
            running: true,
            source: "microphone",
            rms: 0,
            last_frame_age_ms: 100,
          },
        },
        NOW,
      ),
      NOW,
    );
    const result = deriveDiagnostics({
      health: readyHealth(),
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session: buildSessionDiagnostics({ ok: true, session: null }, NOW),
      settings: buildSafeSettingsSummary(settings()),
      audio,
      socketPhase: "open",
      now: NOW,
    });
    expect(result.tone).toBe("warn");
    expect(result.nextStep).toContain("接近静音");
  });

  it("keeps an optional telemetry transport failure from replacing a healthy diagnosis", () => {
    const audio = deriveAudioDiagnostics(
      unavailableAudioSample(),
      NOW,
      "audio_diagnostics_http_503",
      true,
    );
    const result = deriveDiagnostics({
      health: readyHealth(),
      healthError: "",
      probe: null,
      probeError: "",
      overlay: activeOverlay(),
      overlayError: "",
      session: recentSession(),
      settings: buildSafeSettingsSummary(settings()),
      audio,
      socketPhase: "open",
      now: NOW,
    });
    expect(audio.flow).toBe("error");
    expect(audio.endpointFound).toBe(false);
    expect(result.tone).toBe("good");
    expect(result.headline).toBe("链路近期活跃");
  });
});
