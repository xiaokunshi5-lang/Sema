// @vitest-environment jsdom

import { act, type ChangeEvent, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AudioInputProbe,
  HealthResponse,
  UserSettings,
} from "../../shared/types";
import { useSettingsStore } from "../../store/settingsStore";
import { AudioLanguagePanel } from "./AudioLanguagePanel";

const api = vi.hoisted(() => ({
  getAudioDevices: vi.fn(),
  selectAudioInput: vi.fn(),
}));

vi.mock("../../shared/apiClient", () => ({
  getAudioDevices: api.getAudioDevices,
  selectAudioInput: api.selectAudioInput,
}));

vi.mock("./Controls", async () => {
  const { createElement } = await import("react");
  return {
    SettingsSection: (props: {
      children?: ReactNode;
      headerAction?: ReactNode;
    }) => createElement("section", null, props.headerAction, props.children),
    SettingsField: (props: {
      label: string;
      children?: ReactNode;
    }) => createElement("label", null, props.label, props.children),
    Select: (props: {
      ariaLabel?: string;
      value: string | number;
      onChange: (value: string) => void;
      disabled?: boolean;
      children?: ReactNode;
    }) =>
      createElement(
        "select",
        {
          "aria-label": props.ariaLabel,
          value: String(props.value),
          disabled: props.disabled,
          onChange: (event: ChangeEvent<HTMLSelectElement>) =>
            props.onChange(event.target.value),
        },
        props.children,
      ),
  };
});

const DRAFT = {
  active_provider: "qwen",
  translation_mode: "single",
  source_lang: "auto",
  target_lang: "zh",
  audio_input: "microphone",
  input_device: null,
} as UserSettings;

const HEALTH = {
  status: "ok",
  port: 8123,
  python_version: "3.12",
  audio_backend: "sounddevice",
  audio_devices: [],
  audio_error: null,
  env_exists: true,
  needs_setup: false,
  key_mask: "",
  permission_hint: "",
} as HealthResponse;

const PROBE: AudioInputProbe = {
  backend: "sounddevice",
  status: "available",
  loopback_available: true,
  loopback_devices: [],
  input_devices: [],
  hint: "",
};

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function flushPromises(times = 4): Promise<void> {
  for (let index = 0; index < times; index += 1) {
    await Promise.resolve();
  }
}

async function renderPanel(
  onExternalSettings = vi.fn(),
): Promise<HTMLDivElement> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(
      <AudioLanguagePanel
        draft={DRAFT}
        catalog={null}
        health={HEALTH}
        onImmediate={vi.fn()}
        onExternalSettings={onExternalSettings}
      />,
    );
    await flushPromises();
  });
  return container;
}

function audioModeSelect(): HTMLSelectElement {
  const select = container?.querySelector<HTMLSelectElement>(
    'select[aria-label="音频输入模式"]',
  );
  if (!select) throw new Error("audio_mode_select_missing");
  return select;
}

async function chooseAudioMode(mode: string): Promise<void> {
  await act(async () => {
    const select = audioModeSelect();
    select.value = mode;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await flushPromises(6);
  });
}

describe("AudioLanguagePanel capture restart feedback", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getAudioDevices.mockResolvedValue(PROBE);
    useSettingsStore.setState({
      status: "ready",
      saveState: "idle",
      error: "",
      captureRestartFailure: null,
      draft: DRAFT,
    });
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
    root = null;
    container = null;
  });

  it("shows capture restart failure instead of available after switching input", async () => {
    const onExternalSettings = vi.fn();
    api.selectAudioInput.mockResolvedValue({
      ok: true,
      status: "available",
      hint: "",
      settings: { ...DRAFT, audio_input: "both" },
      capture_restart: {
        ok: false,
        status: "mic_permission_denied",
        hint: "检查麦克风权限后重试。",
      },
    });
    await renderPanel(onExternalSettings);

    await chooseAudioMode("both");

    expect(api.selectAudioInput).toHaveBeenCalledWith("both");
    expect(onExternalSettings).toHaveBeenCalledWith({
      ...DRAFT,
      audio_input: "both",
    });
    const status = container?.querySelector(
      '[aria-label="音源状态"]',
    )?.textContent;
    expect(status).toContain("采集重启失败");
    expect(status).not.toContain("可用");
    const alert = container?.querySelector(
      '[role="alert"][data-capture-restart-failure="true"]',
    );
    expect(alert?.textContent).toContain("采集重启失败");
    expect(alert?.textContent).toContain("mic_permission_denied");
    expect(alert?.textContent).toContain("检查麦克风权限后重试。");
    expect(useSettingsStore.getState().saveState).toBe("error");
    expect(useSettingsStore.getState().error).toContain("采集重启失败");
  });

  it("surfaces a stored restart failure and clears it after a successful retry", async () => {
    useSettingsStore.setState({
      saveState: "error",
      error: "采集重启失败：usb_device_busy · 请重新选择设备。",
      captureRestartFailure: {
        ok: false,
        status: "usb_device_busy",
        hint: "请重新选择设备。",
      },
    });
    api.selectAudioInput.mockResolvedValue({
      ok: true,
      status: "available",
      hint: "",
      settings: { ...DRAFT, audio_input: "system" },
      capture_restart: { ok: true, status: "restarted" },
    });
    await renderPanel();

    expect(
      container?.querySelector(
        '[role="alert"][data-capture-restart-failure="true"]',
      )?.textContent,
    ).toContain("usb_device_busy");
    expect(
      container?.querySelector('[aria-label="音源状态"]')?.textContent,
    ).not.toContain("可用");

    await chooseAudioMode("system");

    expect(
      container?.querySelector(
        '[role="alert"][data-capture-restart-failure="true"]',
      ),
    ).toBeNull();
    expect(
      container?.querySelector('[aria-label="音源状态"]')?.textContent,
    ).toContain("可用");
    expect(useSettingsStore.getState().saveState).toBe("saved");
    expect(useSettingsStore.getState().error).toBe("");
    expect(useSettingsStore.getState().captureRestartFailure).toBeNull();
  });

  it("keeps the requested mode when the selected system source needs setup", async () => {
    const onExternalSettings = vi.fn();
    api.getAudioDevices.mockResolvedValue({
      ...PROBE,
      backend: "soundcard+sounddevice",
      status: "loopback_missing",
      loopback_available: false,
      hint: "未找到可用的 Windows 立体声混音。",
    });
    api.selectAudioInput.mockResolvedValue({
      ok: false,
      status: "loopback_missing",
      hint: "未找到可用的 Windows 立体声混音。",
      settings: { ...DRAFT, audio_input: "system" },
      capture_restart: { ok: true, status: "unchanged" },
    });
    await renderPanel(onExternalSettings);

    await chooseAudioMode("system");

    expect(onExternalSettings).toHaveBeenCalledWith({
      ...DRAFT,
      audio_input: "system",
    });
    expect(container?.textContent).toContain("缺少系统回环输入");
    expect(container?.textContent).toContain("启用「立体声混音」");
    expect(container?.textContent).not.toContain("brew install blackhole");
  });

  it("re-probes devices without disabling any input mode", async () => {
    api.getAudioDevices
      .mockResolvedValueOnce({
        ...PROBE,
        backend: "soundcard+sounddevice",
        status: "loopback_missing",
        loopback_available: false,
        hint: "缺少回环输入。",
      })
      .mockResolvedValueOnce({
        ...PROBE,
        backend: "soundcard+sounddevice",
        status: "available",
        loopback_available: true,
        hint: "",
      });
    await renderPanel();

    expect(audioModeSelect().disabled).toBe(false);
    expect(
      Array.from(audioModeSelect().options).map((option) => option.value),
    ).toEqual(["microphone", "system", "both"]);

    const refreshButton = Array.from(container?.querySelectorAll("button") ?? []).find(
      (button) => button.textContent?.includes("重新探测设备"),
    );
    expect(refreshButton).toBeTruthy();
    await act(async () => {
      refreshButton?.click();
      await flushPromises(6);
    });

    expect(api.getAudioDevices).toHaveBeenCalledTimes(2);
    expect(
      container?.querySelector('[aria-label="音源状态"]')?.textContent,
    ).toContain("可用");
  });

  it("lists microphone choices from filtered probe input_devices only", async () => {
    api.getAudioDevices.mockResolvedValue({
      ...PROBE,
      input_devices: [
        { name: "Built-in Microphone", index: 1, channels: 1 },
        { name: "USB Microphone", index: 3, channels: 2 },
      ],
      loopback_devices: [
        { name: "BlackHole 2ch", index: 9, channels: 2 },
      ],
    });

    await renderPanel();

    const options = Array.from(
      container?.querySelectorAll<HTMLOptionElement>(
        'select[aria-label="麦克风设备"] option',
      ) ?? [],
    ).map((option) => ({
      value: option.value,
      label: option.textContent,
    }));
    expect(options).toEqual([
      { value: "", label: "系统默认设备" },
      { value: "Built-in Microphone", label: "Built-in Microphone · 1 ch" },
      { value: "USB Microphone", label: "USB Microphone · 2 ch" },
    ]);
    expect(options.some((option) => option.value === "BlackHole 2ch")).toBe(
      false,
    );
  });
});
