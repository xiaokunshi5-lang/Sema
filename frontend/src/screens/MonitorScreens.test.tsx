// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HealthResponse, UserSettings } from "../shared/types";
import { MonitorScreens } from "./MonitorScreens";

class FakeWebSocket extends EventTarget {
  static instances: FakeWebSocket[] = [];
  readonly url: string;
  closed = false;

  constructor(url: string) {
    super();
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    this.dispatchEvent(new Event("close"));
  }
}

const SETTINGS: UserSettings = {
  active_provider: "qwen",
  translation_mode: "single",
  active_model: "qwen3.8-livetranslate-flash-realtime",
  provider: "qwen",
  model: "qwen3.8-livetranslate-flash-realtime",
  source_lang: "auto",
  target_lang: "zh",
  audio_input: "both",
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
  hud_geometry: {
    x: 200,
    y: 120,
    width: 580,
    height: 240,
    mode: "expanded",
    locked: false,
  },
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
};

let root: Root | null = null;
let container: HTMLDivElement | null = null;

function health(needsSetup = false): HealthResponse {
  return {
    status: "ok",
    port: 8123,
    python_version: "3.12",
    audio_backend: "sounddevice",
    audio_devices: [],
    audio_error: null,
    env_exists: true,
    needs_setup: needsSetup,
    key_mask: "sk-****test",
    permission_hint: "",
  };
}

function jsonResponse(payload: unknown): Response {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

async function settle() {
  for (let index = 0; index < 6; index += 1) {
    await Promise.resolve();
  }
}

async function renderMonitor(options: {
  needsSetup?: boolean;
  failInitialLoad?: boolean;
  path?: string;
} = {}) {
  const needsSetup = options.needsSetup === true;
  window.history.replaceState({}, "", options.path || "/");
  let failLoad = options.failInitialLoad === true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (failLoad) throw new Error("request_failed");
      if (url.includes("/api/health")) return jsonResponse(health(needsSetup));
      return jsonResponse({
        settings: SETTINGS,
        user_settings: SETTINGS,
        key_mask: "sk-****test",
        api_key_masked: "sk-****test",
        needs_setup: needsSetup,
      });
    }),
  );
  vi.stubGlobal("WebSocket", FakeWebSocket);
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<MonitorScreens />);
    await settle();
  });
  return {
    surface: container,
    allowLoad: () => {
      failLoad = false;
    },
  };
}

async function emitSocketEvent(socket: FakeWebSocket, payload: unknown) {
  await act(async () => {
    socket.dispatchEvent(
      new MessageEvent("message", { data: JSON.stringify(payload) }),
    );
    await settle();
  });
}

describe("MonitorScreens broadcast workspace", () => {
  beforeEach(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
      true;
    FakeWebSocket.instances = [];
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
    root = null;
    container = null;
    window.history.replaceState({}, "", "/");
    delete (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean })
      .IS_REACT_ACT_ENVIRONMENT;
    vi.unstubAllGlobals();
  });

  it("renders the live subtitle pipeline with recent context and local display controls", async () => {
    const { surface } = await renderMonitor();
    expect(surface.querySelector("h1")?.textContent).toBe("实时同传控制台");
    expect(surface.querySelector(".monitor-caption-frame__header")).not.toBeNull();
    expect(FakeWebSocket.instances).toHaveLength(1);
    const socket = FakeWebSocket.instances[0];

    await act(async () => {
      socket.dispatchEvent(new Event("open"));
    });
    await emitSocketEvent(socket, {
      type: "engine_state",
      state: "ready",
      health_status: "connected",
    });
    await emitSocketEvent(socket, {
      type: "subtitle.final",
      sent_id: 1,
      source_text: "Good morning.",
      target_text: "早上好。",
      is_final: true,
      window_id: "main",
    });
    await emitSocketEvent(socket, {
      type: "subtitle.final",
      sent_id: 2,
      source_text: "Welcome everyone.",
      target_text: "欢迎各位。",
      is_final: true,
      window_id: "main",
    });
    await emitSocketEvent(socket, {
      type: "subtitle",
      sent_id: 3,
      source_text: "Today we will review the roadmap.",
      target_text: "今天我们将回顾路线图。",
      is_final: false,
      window_id: "main",
    });

    expect(surface.textContent).toContain("早上好。");
    expect(surface.textContent).toContain("欢迎各位。");
    expect(surface.textContent).toContain("今天我们将回顾路线图。");
    expect(surface.querySelector(".broadcast-context-count")?.textContent).toContain(
      "3 条上下文",
    );
    expect(surface.querySelector(".broadcast-live")?.getAttribute("data-tone")).toBe(
      "ready",
    );
    expect(
      (surface.querySelector(".overlay-subtitle-line--target") as HTMLElement)
        .style.fontSize,
    ).toBe("27px");

    const translationButton = Array.from(
      surface.querySelectorAll<HTMLButtonElement>(".broadcast-mode-control button"),
    ).find((button) => button.textContent === "译文");
    await act(async () => translationButton?.click());
    expect(surface.textContent).toContain("欢迎各位。");
    expect(surface.textContent).not.toContain("Welcome everyone.");

    const blackBackdrop = surface.querySelector<HTMLButtonElement>(
      'button[aria-label="纯黑背景"]',
    );
    await act(async () => blackBackdrop?.click());
    expect(surface.querySelector(".broadcast-frame")?.getAttribute("data-backdrop")).toBe(
      "black",
    );
  });

  it("offers setup guidance instead of opening a dead subtitle socket", async () => {
    const { surface } = await renderMonitor({ needsSetup: true });
    expect(surface.textContent).toContain("先完成翻译服务配置");
    expect(surface.textContent).toContain("前往设置");
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("recovers from a failed configuration load without refreshing the page", async () => {
    const { surface, allowLoad } = await renderMonitor({ failInitialLoad: true });
    expect(surface.textContent).toContain("无法读取大屏配置");
    const retry = Array.from(surface.querySelectorAll<HTMLButtonElement>("button")).find(
      (button) => button.textContent?.includes("重新加载"),
    );
    expect(retry).toBeDefined();

    allowLoad();
    await act(async () => {
      retry?.click();
      await settle();
    });
    expect(surface.textContent).not.toContain("无法读取大屏配置");
    expect(FakeWebSocket.instances).toHaveLength(1);

    const socket = FakeWebSocket.instances[0];
    await act(async () => socket.dispatchEvent(new Event("open")));
    await emitSocketEvent(socket, {
      type: "engine_state",
      state: "ready",
      health_status: "connected",
    });
    expect(surface.textContent).toContain("已连接，等待第一句字幕");
  });

  it("expands the presentation canvas and exits with Escape", async () => {
    const { surface } = await renderMonitor();
    const fullscreen = surface.querySelector<HTMLButtonElement>("#monitor-fullscreen");
    expect(fullscreen?.textContent).toContain("全屏");

    await act(async () => {
      fullscreen?.click();
      await settle();
    });
    const frame = surface.querySelector(".broadcast-frame");
    expect(frame?.getAttribute("data-expanded")).toBe("true");
    expect(surface.querySelector(".broadcast-exit-hint")?.textContent).toContain(
      "Esc",
    );

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
      await settle();
    });
    expect(frame?.getAttribute("data-expanded")).toBeNull();
    expect(surface.querySelector(".broadcast-footer")).not.toBeNull();
  });
});
