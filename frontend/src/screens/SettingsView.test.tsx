// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  launchOverlay,
  isOverlayRealtimeActive,
} from "../shared/apiClient";
import { resetBackendEndpointCache } from "../lib/backendBridge";
import type {
  ConfigResponse,
  EngineEvent,
  OverlayStatus,
  UserSettings,
} from "../shared/types";
import {
  configSyncOptions,
  fallbackUrlForLaunch,
  openBrowserFallback,
  SettingsView,
} from "./SettingsView";

const viewMocks = vi.hoisted(() => ({
  store: {} as Record<string, unknown>,
  statusProps: [] as Array<Record<string, unknown>>,
  sockets: [] as Array<{
    channel: string;
    options: {
      onPhase: (phase: string) => void;
      onEvent: (event: Record<string, unknown>) => void;
    };
  }>,
}));

vi.mock("../store/settingsStore", () => ({
  useSettingsStore: () => viewMocks.store,
}));

vi.mock("../shared/wsClient", () => ({
  ChannelSocket: class {
    private readonly channel: string;
    private readonly options: {
      onPhase: (phase: string) => void;
      onEvent: (event: Record<string, unknown>) => void;
    };

    constructor(
      channel: string,
      options: {
        onPhase: (phase: string) => void;
        onEvent: (event: Record<string, unknown>) => void;
      },
    ) {
      this.channel = channel;
      this.options = options;
      viewMocks.sockets.push({ channel, options });
    }

    connect() {
      this.options.onPhase("open");
    }

    close() {}
  },
  transcriptSessionRecorder: {
    count: 0,
    currentSessionId: "session-test",
  },
}));

vi.mock("../components/settings/AudioLanguagePanel", () => ({
  AudioLanguagePanel: () => null,
}));
vi.mock("../components/settings/GeneralDiagnosticsPanel", () => ({
  GeneralDiagnosticsPanel: () => null,
}));
vi.mock("../components/settings/GlossaryInsightsPanel", () => ({
  GlossaryInsightsPanel: () => null,
}));
vi.mock("../components/settings/PreviewStage", () => ({
  PreviewStage: () => null,
}));
vi.mock("../components/settings/ProvidersPanel", () => ({
  ProvidersPanel: () => null,
}));
vi.mock("../components/settings/SubtitlePanel", () => ({
  SubtitlePanel: () => null,
}));
vi.mock("../components/status/LanguageStatusCapsule", () => ({
  LanguageStatusCapsule: (props: Record<string, unknown>) => {
    viewMocks.statusProps.push(props);
    return null;
  },
}));

function fallbackHost(opened: Window | null) {
  return {
    open: vi.fn(
      (
        _url?: string | URL,
        _target?: string,
        _features?: string,
      ): Window | null => opened,
    ),
    location: { assign: vi.fn((_url: string) => undefined) },
  };
}

const BASE_SETTINGS: UserSettings = {
  active_provider: "qwen",
  translation_mode: "single",
  active_model: "qwen3.8-livetranslate-flash-realtime",
  provider: "qwen",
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
  summary_mode: "bailian",
  summary_model: "qwen-turbo",
  summary_min_words: 120,
  summary_min_interval_sec: 30,
  ui_appearance: { density: "comfortable", accent: "teal" },
  windows: [],
};

function config(needsSetup = false): ConfigResponse {
  return {
    settings: BASE_SETTINGS,
    user_settings: BASE_SETTINGS,
    key_mask: needsSetup ? "" : "sk-****test",
    api_key_masked: needsSetup ? "" : "sk-****test",
    needs_setup: needsSetup,
  };
}

function overlayStatus(
  overrides: Partial<OverlayStatus> = {},
): OverlayStatus {
  return {
    ok: true,
    service: "harry-translate",
    running: true,
    visible: false,
    realtime_enabled: false,
    registered: true,
    binary_available: true,
    control_url: "http://127.0.0.1:43210",
    ...overrides,
  };
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

type RouteResult = Response | Promise<Response>;
type RouteInput = RouteResult | RouteResult[];

function engineEvent(
  state = "idle",
  overrides: Partial<EngineEvent> = {},
): EngineEvent {
  return {
    type: "engine_state",
    state,
    health_status: state,
    reason: "",
    ...overrides,
  };
}

function healthResponse(main: EngineEvent = engineEvent()): Response {
  return jsonResponse({
    status: "ok",
    fast: true,
    port: 8123,
    engine_states: { main },
  });
}

function nextRoute(
  route: RouteInput | undefined,
  fallback: () => RouteResult,
): RouteResult {
  if (Array.isArray(route)) {
    const next = route.length > 1 ? route.shift() : route[0];
    return next ?? fallback();
  }
  return route ?? fallback();
}

function installFetch(options: {
  statuses?: OverlayStatus[];
  launch?: RouteInput;
  hide?: RouteInput;
  health?: RouteInput;
}): ReturnType<typeof vi.fn> {
  const statuses = [...(options.statuses || [overlayStatus()])];
  const launchRoutes = Array.isArray(options.launch)
    ? [...options.launch]
    : options.launch;
  const hideRoutes = Array.isArray(options.hide)
    ? [...options.hide]
    : options.hide;
  const healthRoutes = Array.isArray(options.health)
    ? [...options.health]
    : options.health;
  const fetchMock = vi.fn(
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const path = String(input);
      if (path.endsWith("/api/overlay/status")) {
        const next = statuses.length > 1 ? statuses.shift() : statuses[0];
        return Promise.resolve(jsonResponse(next || overlayStatus()));
      }
      if (path.endsWith("/api/session/latest")) {
        return Promise.resolve(jsonResponse({ ok: true, session: null }));
      }
      if (path.includes("/api/health") && path.includes("fast=true")) {
        return Promise.resolve(nextRoute(healthRoutes, () => healthResponse()));
      }
      if (path.endsWith("/api/overlay/launch")) {
        return Promise.resolve(
          nextRoute(launchRoutes, () =>
            jsonResponse({
              ok: true,
              action: "shown",
              running: true,
              visible: true,
              realtime_enabled: true,
            }),
          ),
        );
      }
      if (path.endsWith("/api/overlay/hide")) {
        return Promise.resolve(
          nextRoute(hideRoutes, () =>
            jsonResponse({
              ok: true,
              action: "hidden",
              running: true,
              visible: false,
              realtime_enabled: false,
            }),
          ),
        );
      }
      throw new Error(`unexpected_fetch:${init?.method || "GET"}:${path}`);
    },
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function installStore(needsSetup = false): void {
  viewMocks.store = {
    status: "ready",
    saveState: "idle",
    error: "",
    config: config(needsSetup),
    draft: BASE_SETTINGS,
    catalog: null,
    health: { port: 8123 },
    testState: "idle",
    testResult: null,
    init: vi.fn(),
    flush: vi.fn(),
    applyImmediate: vi.fn(),
    syncExternalSettings: vi.fn(),
    saveSecret: vi.fn().mockResolvedValue(true),
    runConnectionTest: vi.fn(),
  };
}

function installNativeRuntime(
  commandHandlers: Record<string, () => unknown | Promise<unknown>> = {},
): ReturnType<typeof vi.fn> {
  const invoke = vi.fn(async (command: string) => {
    if (Object.hasOwn(commandHandlers, command)) {
      return commandHandlers[command]();
    }
    if (command === "get_backend_endpoint") {
      return {
        host: "127.0.0.1",
        port: 8123,
        baseUrl: "http://127.0.0.1:8123",
        wsBaseUrl: "ws://127.0.0.1:8123",
        pid: 42,
      };
    }
    return undefined;
  });
  resetBackendEndpointCache();
  window.__TAURI_INTERNALS__ = {
    invoke: invoke as unknown as <T>(
      command: string,
      args?: Record<string, unknown>,
    ) => Promise<T>,
  };
  return invoke;
}

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function flushPromises(times = 4): Promise<void> {
  for (let index = 0; index < times; index += 1) {
    await Promise.resolve();
  }
}

async function renderSettings(): Promise<HTMLDivElement> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<SettingsView />);
    await flushPromises();
  });
  return container;
}

function realtimeSwitch(): HTMLButtonElement {
  const element = container?.querySelector<HTMLButtonElement>(
    'button[role="switch"][aria-label="实时翻译"]',
  );
  if (!element) throw new Error("realtime_switch_missing");
  return element;
}

function latestStatusProps(): Record<string, unknown> {
  const props = viewMocks.statusProps[viewMocks.statusProps.length - 1];
  if (!props) throw new Error("language_status_props_missing");
  return props;
}

function projectionMonitorSelect(): HTMLButtonElement {
  const element = container?.querySelector<HTMLButtonElement>(
    'button[aria-label="投屏屏幕"]',
  );
  if (!element) throw new Error("projection_monitor_select_missing");
  return element;
}

function projectionStartButton(): HTMLButtonElement {
  const element = Array.from(
    container?.querySelectorAll<HTMLButtonElement>("button") ?? [],
  ).find((button) => button.textContent?.includes("开始投屏"));
  if (!element) throw new Error("projection_start_button_missing");
  return element;
}

describe("settings config and overlay fallback", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("maps passive config metadata to settings-store options", () => {
    expect(
      configSyncOptions({
        needs_setup: false,
        key_mask: "sk-****ready",
      }),
    ).toEqual({
      needsSetup: false,
      keyMask: "sk-****ready",
    });
  });

  it("uses the backend fallback URL and defaults only for browser fallback", () => {
    expect(
      fallbackUrlForLaunch({
        action: "browser_fallback",
        fallback_url: "/custom-hud",
      }),
    ).toBe("/custom-hud");
    expect(
      fallbackUrlForLaunch({
        action: "browser_fallback",
      }),
    ).toBe("/hud?fallback=browser");
    expect(
      fallbackUrlForLaunch({
        action: "shown",
        fallback_url: "/must-not-open",
      }),
    ).toBeNull();
  });

  it("derives realtime activity from visible and explicit realtime state", () => {
    expect(
      isOverlayRealtimeActive({
        visible: true,
        realtime_enabled: true,
      }),
    ).toBe(true);
    expect(
      isOverlayRealtimeActive({
        visible: true,
      }),
    ).toBe(true);
    expect(
      isOverlayRealtimeActive({
        visible: true,
        realtime_enabled: false,
      }),
    ).toBe(false);
    expect(
      isOverlayRealtimeActive({
        visible: false,
        realtime_enabled: true,
      }),
    ).toBe(false);
  });

  it("really opens a new fallback window and hardens opener access", () => {
    const opened = {
      opener: {},
      focus: vi.fn(),
    } as unknown as Window;
    const host = fallbackHost(opened);

    expect(openBrowserFallback("/hud?fallback=browser", host)).toBe("new_tab");
    expect(host.open).toHaveBeenCalledWith(
      "/hud?fallback=browser",
      "harry-translate-browser-fallback",
    );
    expect(opened.opener).toBeNull();
    expect(host.location.assign).not.toHaveBeenCalled();
  });

  it("falls back to same-tab navigation when the popup is blocked", () => {
    const host = fallbackHost(null);

    expect(openBrowserFallback("/hud?fallback=browser", host)).toBe("same_tab");
    expect(host.location.assign).toHaveBeenCalledWith(
      "/hud?fallback=browser",
    );
  });

  it("preserves fallback_url in the launch API contract", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            ok: true,
            action: "browser_fallback",
            fallback_url: "/hud?fallback=browser",
            running: false,
            visible: false,
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        ),
      ),
    );

    const result = await launchOverlay();
    expect(result.action).toBe("browser_fallback");
    expect(result.fallback_url).toBe("/hud?fallback=browser");
  });
});

describe("SettingsView authoritative realtime switch", () => {
  beforeEach(() => {
    viewMocks.sockets.length = 0;
    viewMocks.statusProps.length = 0;
    installStore();
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
      await flushPromises(2);
    });
    container?.remove();
    root = null;
    container = null;
    delete window.__TAURI_INTERNALS__;
    resetBackendEndpointCache();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  it("renders exactly one realtime switch and no legacy action pair", async () => {
    installFetch({});
    const rendered = await renderSettings();

    const switches = rendered.querySelectorAll(
      'button[role="switch"][aria-label="实时翻译"]',
    );
    expect(switches).toHaveLength(1);
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(realtimeSwitch().disabled).toBe(false);
    expect(rendered.textContent).not.toContain("启动实时翻译");
    expect(rendered.textContent).not.toContain("隐藏暂停");
    expect(viewMocks.sockets).toHaveLength(1);
    expect(viewMocks.sockets[0].channel).toBe("config");
    expect(
      viewMocks.sockets.some((socket) => socket.channel === "main"),
    ).toBe(false);
  });

  it("exposes the settings navigation as an accessible tab set", async () => {
    installFetch({});
    const rendered = await renderSettings();

    const tabs = Array.from(rendered.querySelectorAll<HTMLElement>('[role="tab"]'));
    expect(tabs).toHaveLength(6);
    expect(tabs.map((tab) => tab.getAttribute("aria-selected"))).toEqual([
      "true",
      "false",
      "false",
      "false",
      "false",
      "false",
    ]);

    const audioTab = tabs.find((tab) => tab.textContent?.includes("声音与语言"));
    expect(audioTab).toBeDefined();
    await act(async () => {
      tabs[0].focus();
      tabs[0].dispatchEvent(
        new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
      );
      await flushPromises();
    });

    expect(
      rendered.querySelector('[role="tab"][aria-selected="true"]')?.textContent,
    ).toContain("声音与语言");
    expect(rendered.querySelector('[role="tabpanel"]')?.getAttribute("aria-label"))
      .toBe("声音与语言");
  });

  it("starts on the service page when setup is required and supports hash deep links", async () => {
    installStore(true);
    installFetch({});
    const needsSetupView = await renderSettings();
    expect(
      needsSetupView.querySelector('[role="tab"][aria-selected="true"]')
        ?.textContent,
    ).toContain("模型与服务");

    await act(async () => {
      root?.unmount();
      await flushPromises(2);
    });
    container?.remove();
    installStore(false);
    window.history.replaceState(null, "", "/#export");
    installFetch({});
    const deepLinkView = await renderSettings();
    expect(
      deepLinkView.querySelector('[role="tab"][aria-selected="true"]')
        ?.textContent,
    ).toContain("保存与导出");
    expect(
      deepLinkView.querySelector('[role="tabpanel"]')?.getAttribute("aria-label"),
    ).toBe("保存与导出");
    expect(deepLinkView.textContent).toContain("MD");

    const audioTab = Array.from(
      deepLinkView.querySelectorAll<HTMLButtonElement>('[role="tab"]'),
    ).find((tab) => tab.textContent?.includes("声音与语言"));
    expect(audioTab).toBeDefined();
    await act(async () => {
      audioTab?.focus();
      audioTab?.click();
      await flushPromises(2);
    });
    expect(window.location.hash).toBe("#audio");
  });

  it("keeps the switch unchanged while launch is pending", async () => {
    const launch = deferred<Response>();
    installFetch({
      statuses: [
        overlayStatus(),
        overlayStatus({ visible: true, realtime_enabled: true }),
      ],
      launch: launch.promise,
    });
    await renderSettings();

    await act(async () => {
      realtimeSwitch().click();
      await flushPromises(1);
    });

    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(realtimeSwitch().disabled).toBe(true);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBe("true");

    await act(async () => {
      launch.resolve(
        jsonResponse({
          ok: true,
          action: "shown",
          running: true,
          visible: true,
          realtime_enabled: true,
        }),
      );
      await flushPromises(6);
    });

    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
    expect(realtimeSwitch().disabled).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBeNull();
  });

  it("reconciles the real state and shows an alert after launch failure", async () => {
    installFetch({
      statuses: [overlayStatus(), overlayStatus()],
      launch: jsonResponse(
        { error: "control_failed", message: "原生控制失败" },
        502,
      ),
    });
    const rendered = await renderSettings();

    await act(async () => {
      realtimeSwitch().click();
      await flushPromises(6);
    });

    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(realtimeSwitch().disabled).toBe(false);
    const alert = rendered.querySelector('[role="alert"]');
    expect(alert?.id).toBe("realtime-switch-error");
    expect(rendered.querySelector(".settings-topbar")?.contains(alert!)).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-describedby")).toContain("realtime-switch-error");
    expect(alert?.textContent).toContain("原生控制失败");
    expect(alert?.textContent).toContain("已回退到关闭状态");
  });

  it("follows a passive overlay_status event without a page refresh", async () => {
    installFetch({});
    const rendered = await renderSettings();
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");

    await act(async () => {
      viewMocks.sockets[0].options.onEvent({
        type: "overlay_status",
        overlay: overlayStatus({
          visible: true,
          realtime_enabled: true,
        }),
      });
      await flushPromises(1);
    });

    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
    expect(rendered.textContent).toContain("实时翻译已开启");
  });

  it("disables launch with a clear reason when setup is incomplete", async () => {
    installStore(true);
    installFetch({});
    const rendered = await renderSettings();

    expect(realtimeSwitch().disabled).toBe(true);
    expect(rendered.textContent).toContain("配置密钥后可开启实时翻译");
  });

  it("turns off only after hide and the authoritative status agree", async () => {
    installFetch({
      statuses: [
        overlayStatus({ visible: true, realtime_enabled: true }),
        overlayStatus(),
      ],
      hide: jsonResponse({
        ok: true,
        action: "hidden",
        running: true,
        visible: false,
        realtime_enabled: false,
      }),
    });
    await renderSettings();
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");

    await act(async () => {
      realtimeSwitch().click();
      await flushPromises(6);
    });

    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(container?.textContent).toContain("已待机（悬浮窗已隐藏）");
  });

  it("opens the auxiliary monitor through Tauri without navigating settings", async () => {
    installFetch({});
    const invoke = installNativeRuntime();
    const rendered = await renderSettings();
    const initialUrl = window.location.href;

    const auxiliaryButton = Array.from(
      rendered.querySelectorAll<HTMLButtonElement>("button.settings-back--auxiliary"),
    ).find((button) => button.textContent?.includes("浏览器大屏"));
    expect(auxiliaryButton).not.toBeNull();
    expect(
      rendered.querySelector('a.settings-back--auxiliary'),
    ).toBeNull();

    await act(async () => {
      auxiliaryButton?.click();
      await flushPromises(2);
    });

    expect(invoke).toHaveBeenCalledWith(
      "open_auxiliary_monitor_in_browser",
      {},
    );
    expect(window.location.href).toBe(initialUrl);
  });

  it("routes the native exit button through the controlled quit command", async () => {
    installFetch({});
    const invoke = installNativeRuntime();
    vi.stubGlobal("confirm", vi.fn(() => true));
    const rendered = await renderSettings();

    const quitButton = Array.from(
      rendered.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.textContent?.includes("退出应用"));
    expect(quitButton).toBeDefined();

    await act(async () => {
      quitButton?.click();
      await flushPromises(3);
    });

    expect(invoke).toHaveBeenCalledWith("app_quit", {});
    expect(quitButton?.getAttribute("aria-busy")).toBe("true");
  });

  it.each([
    ["undefined", undefined],
    ["null", null],
  ])(
    "shows a recoverable projection error when native monitor data is %s",
    async (_label, monitorsPayload) => {
      installFetch({});
      installNativeRuntime({
        overlay_list_projection_monitors: () => monitorsPayload,
        overlay_get_projection_state: () => ({
          active: false,
          monitorId: null,
          fontScale: 1,
        }),
      });

      const rendered = await renderSettings();
      await act(async () => {
        await flushPromises(6);
      });

      expect(projectionMonitorSelect().disabled).toBe(true);
      expect(projectionStartButton().disabled).toBe(true);
      expect(rendered.querySelector('[role="alert"]')?.textContent).toContain(
        "无法读取显示器信息",
      );
    },
  );

  it("keeps projection monitor loading and empty states distinct", async () => {
    const monitors = deferred<unknown>();
    const projection = deferred<unknown>();
    installFetch({});
    installNativeRuntime({
      overlay_list_projection_monitors: () => monitors.promise,
      overlay_get_projection_state: () => projection.promise,
    });

    const rendered = await renderSettings();
    expect(projectionMonitorSelect().disabled).toBe(true);
    expect(rendered.querySelector('[role="status"]')?.textContent).toContain(
      "正在读取显示器",
    );
    expect(rendered.querySelector('[role="alert"]')).toBeNull();

    await act(async () => {
      monitors.resolve([]);
      projection.resolve({ active: false, monitorId: null, fontScale: 1 });
      await flushPromises(8);
    });
    expect(projectionMonitorSelect().disabled).toBe(true);
    expect(projectionStartButton().disabled).toBe(true);
    expect(rendered.querySelector('[role="status"]')).toBeNull();
    expect(rendered.querySelector('[role="alert"]')).toBeNull();

    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await flushPromises(8);
    });
    expect(projectionMonitorSelect().disabled).toBe(true);
  });

  it("enables projection controls for a valid native monitor list", async () => {
    installFetch({});
    installNativeRuntime({
      overlay_list_projection_monitors: () => [
        {
          id: "primary",
          name: "Built-in Display",
          width: 1920,
          height: 1080,
          scaleFactor: 2,
          primary: true,
        },
      ],
      overlay_get_projection_state: () => ({
        active: false,
        monitorId: null,
        fontScale: 1.25,
      }),
    });

    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(6);
    });

    expect(projectionMonitorSelect().disabled).toBe(false);
    expect(projectionStartButton().disabled).toBe(false);
    expect(rendered.querySelector('[role="alert"]')).toBeNull();
  });

  it("surfaces projection monitor rejection without crashing settings", async () => {
    installFetch({});
    installNativeRuntime({
      overlay_list_projection_monitors: () =>
        Promise.reject(new Error("monitor_enumeration_failed")),
      overlay_get_projection_state: () => ({
        active: false,
        monitorId: null,
        fontScale: 1,
      }),
    });

    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(6);
    });

    expect(projectionMonitorSelect().disabled).toBe(true);
    expect(rendered.querySelector('[role="alert"]')?.textContent).toContain(
      "monitor_enumeration_failed",
    );
  });

  it("updates ready connection state live from engine_state socket pushes", async () => {
    installFetch({
      statuses: [overlayStatus({ visible: true, realtime_enabled: true })],
      health: healthResponse(engineEvent("connecting")),
    });
    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(6);
    });

    expect(latestStatusProps().engineState).toBe("connecting");
    expect(rendered.textContent).toContain("正在连接");

    await act(async () => {
      viewMocks.sockets[0].options.onEvent({
        type: "engine_state",
        channel: "main",
        state: "ready",
        health_status: "connected",
        reason: "connected",
      });
      await flushPromises(2);
    });

    expect(latestStatusProps().engineState).toBe("ready");
    expect(latestStatusProps().healthStatus).toBe("connected");
    expect(rendered.textContent).toContain("实时翻译已开启 · 已连接");
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
  });

  it("shows reconnecting and error details with recovery from engine pushes", async () => {
    installFetch({
      statuses: [overlayStatus({ visible: true, realtime_enabled: true })],
      health: healthResponse(engineEvent("connecting")),
    });
    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(6);
    });

    await act(async () => {
      viewMocks.sockets[0].options.onEvent({
        type: "engine_state",
        channel: "main",
        engine_state: {
          state: "reconnecting",
          health_status: "reconnecting(backoff)",
          reason: "upstream_socket_closed",
          reconnect_attempt: 2,
          backoff_seconds: 1.5,
        },
      });
      await flushPromises(2);
    });

    expect(latestStatusProps().engineState).toBe("reconnecting");
    expect(latestStatusProps().healthStatus).toBe("reconnecting(backoff)");
    expect(latestStatusProps().backoffSeconds).toBe(1.5);
    expect(rendered.textContent).toContain("重连中");
    expect(rendered.textContent).toContain("1.5s 后重试");

    await act(async () => {
      viewMocks.sockets[0].options.onEvent({
        type: "engine_state",
        channel: "main",
        state: "auth_error",
        health_status: "auth_error",
        reason: "missing_api_key",
      });
      await flushPromises(2);
    });

    expect(latestStatusProps().engineState).toBe("auth_error");
    expect(rendered.textContent).toContain("实时翻译出错");
    expect(rendered.textContent).toContain("missing_api_key");
    expect(rendered.querySelector("#realtime-engine-error")?.textContent).toContain(
      "missing_api_key",
    );
    expect(realtimeSwitch().disabled).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
    expect(realtimeSwitch().getAttribute("aria-describedby")).toContain(
      "realtime-engine-error",
    );

    await act(async () => {
      viewMocks.sockets[0].options.onEvent({
        type: "engine_state",
        channel: "main",
        state: "ready",
        health_status: "connected",
        reason: "connected",
      });
      await flushPromises(2);
    });

    expect(latestStatusProps().engineState).toBe("ready");
    expect(rendered.querySelector("#realtime-engine-error")).toBeNull();
    expect(rendered.textContent).toContain("实时翻译已开启 · 已连接");
  });

  it("polls fast health after the config socket closes and cleans up timers", async () => {
    vi.useFakeTimers();
    const fetchMock = installFetch({
      statuses: [overlayStatus({ visible: true, realtime_enabled: true })],
      health: [
        healthResponse(engineEvent("connecting")),
        healthResponse(engineEvent("ready", { health_status: "connected" })),
        healthResponse(engineEvent("ready", { health_status: "connected" })),
      ],
    });
    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(6);
    });

    const healthCalls = () =>
      fetchMock.mock.calls.filter((call) =>
        String(call[0]).includes("/api/health?fast=true"),
      ).length;
    const initialHealthCalls = healthCalls();
    expect(initialHealthCalls).toBe(1);
    expect(latestStatusProps().engineState).toBe("connecting");

    await act(async () => {
      viewMocks.sockets[0].options.onPhase("closed");
      await vi.advanceTimersByTimeAsync(2_000);
      await flushPromises(8);
    });

    expect(healthCalls()).toBeGreaterThan(initialHealthCalls);
    expect(latestStatusProps().engineState).toBe("ready");
    expect(rendered.textContent).toContain("实时翻译已开启 · 已连接");

    const callsAfterReady = healthCalls();
    await act(async () => {
      root?.unmount();
      root = null;
      await flushPromises(2);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
      await flushPromises(4);
    });
    expect(healthCalls()).toBe(callsAfterReady);
  });

  it("locks rapid toggle clicks, surfaces the failure code, and allows retry", async () => {
    const firstLaunch = deferred<Response>();
    const fetchMock = installFetch({
      statuses: [
        overlayStatus(),
        overlayStatus(),
        overlayStatus({ visible: true, realtime_enabled: true }),
      ],
      launch: [
        firstLaunch.promise,
        jsonResponse({
          ok: true,
          action: "shown",
          running: true,
          visible: true,
          realtime_enabled: true,
        }),
      ],
      health: healthResponse(engineEvent("idle")),
    });
    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(4);
    });
    const launchCalls = () =>
      fetchMock.mock.calls.filter((call) =>
        String(call[0]).endsWith("/api/overlay/launch"),
      ).length;

    await act(async () => {
      const button = realtimeSwitch();
      button.click();
      button.click();
      await flushPromises(2);
    });

    expect(launchCalls()).toBe(1);
    expect(realtimeSwitch().disabled).toBe(true);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBe("true");
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(rendered.textContent).toContain("正在连接实时翻译");

    await act(async () => {
      firstLaunch.resolve(
        jsonResponse(
          { error: "control_failed", message: "原生控制失败" },
          502,
        ),
      );
      await flushPromises(8);
    });

    expect(realtimeSwitch().disabled).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBeNull();
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    const alert = rendered.querySelector("#realtime-switch-error");
    expect(alert?.textContent).toContain("原生控制失败");
    expect(alert?.textContent).toContain("control_failed");

    await act(async () => {
      realtimeSwitch().click();
      await flushPromises(10);
    });

    expect(launchCalls()).toBe(2);
    expect(realtimeSwitch().disabled).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBeNull();
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
    expect(rendered.querySelector("#realtime-switch-error")).toBeNull();
  });

  it("keeps starting locked until overlay status confirms, then unlocks", async () => {
    vi.useFakeTimers();
    installFetch({
      statuses: [
        overlayStatus(),
        overlayStatus(),
        overlayStatus({ visible: true, realtime_enabled: true }),
      ],
      launch: jsonResponse({
        ok: true,
        action: "starting",
        running: true,
        visible: false,
        realtime_enabled: false,
      }),
      health: healthResponse(engineEvent("idle")),
    });
    const rendered = await renderSettings();
    await act(async () => {
      await flushPromises(4);
    });

    await act(async () => {
      realtimeSwitch().click();
      await flushPromises(6);
    });

    expect(realtimeSwitch().disabled).toBe(true);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBe("true");
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("false");
    expect(rendered.textContent).toContain("正在连接实时翻译");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
      await flushPromises(10);
    });

    expect(realtimeSwitch().disabled).toBe(false);
    expect(realtimeSwitch().getAttribute("aria-busy")).toBeNull();
    expect(realtimeSwitch().getAttribute("aria-checked")).toBe("true");
    expect(rendered.textContent).toContain("实时翻译已开启 · 正在连接");
  });
});
