// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "../../i18n/Locale";
import type {
  ProviderCatalog,
  UserSettings,
} from "../../shared/types";
import { AudioLanguagePanel } from "./AudioLanguagePanel";
import { ProvidersPanel } from "./ProvidersPanel";

vi.mock("../../shared/apiClient", () => ({
  getAudioDevices: vi.fn().mockResolvedValue({
    backend: "sounddevice",
    status: "available",
    loopback_available: true,
    loopback_devices: [],
    input_devices: [],
    hint: "",
  }),
  selectAudioInput: vi.fn(),
}));

const DRAFT = {
  active_provider: "aidge_bidirectional",
  active_model: "aidge-livetranslate",
  provider: "aidge_bidirectional",
  translation_mode: "bidirectional",
  model: "aidge-livetranslate",
  source_lang: "auto",
  target_lang: "en",
  audio_input: "microphone",
  input_device: null,
  workspace_id: "",
} as UserSettings;

const CATALOG: ProviderCatalog = {
  schema_version: 1,
  default_provider: "qwen",
  providers: {
    qwen: {
      id: "qwen",
      label: "Qwen LiveTranslate",
      engine: "qwen",
      model: "qwen3.8-livetranslate-flash-realtime",
      default: true,
      connection_rpm: 60,
      source_detection: "automatic",
      source_languages: ["auto", "zh", "en"],
      target_languages: ["zh", "en"],
      output_modalities: ["text"],
      limitations: [],
    },
    aidge_bidirectional: {
      id: "aidge_bidirectional",
      label: "Alibaba Cloud Aidge",
      engine: "aidge",
      model: "aidge-livetranslate",
      default: false,
      connection_rpm: 60,
      source_detection: "automatic",
      source_languages: ["zh", "en"],
      target_languages: ["zh", "en"],
      output_modalities: ["text"],
      limitations: [],
    },
  },
};

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function render(element: React.ReactNode): Promise<HTMLDivElement> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<LocaleProvider>{element}</LocaleProvider>);
    await Promise.resolve();
  });
  return container;
}

function expectNoChineseCopy(rendered: HTMLDivElement) {
  expect(rendered.textContent || "").not.toMatch(/[\u4e00-\u9fff]/);
}

describe("bidirectional settings localization", () => {
  beforeEach(() => {
    localStorage.setItem("harry.interface-language", "en");
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
    root = null;
    container = null;
    localStorage.removeItem("harry.interface-language");
  });

  it("renders the bilingual mode explanation and language route in English", async () => {
    const rendered = await render(
      <AudioLanguagePanel
        draft={DRAFT}
        catalog={CATALOG}
        health={null}
        onImmediate={() => undefined}
        onExternalSettings={() => undefined}
        isWindows={false}
      />,
    );

    expect(rendered.textContent).toContain(
      "Experimental mode detects whether each speaker is using Chinese or English and translates each caption in the opposite direction.",
    );
    expect(rendered.textContent).toContain("Automatic bidirectional");
    expect(rendered.querySelector('[aria-label="Bidirectional translation"]')).not.toBeNull();
    expectNoChineseCopy(rendered);
  });

  it("disables provider connectivity probes during live translation", async () => {
    const rendered = await render(
      <ProvidersPanel
        draft={DRAFT}
        catalog={CATALOG}
        apiKeyMask=""
        needsSetup={false}
        realtimeActive
        error=""
        testState="idle"
        testResult={null}
        onImmediate={() => undefined}
        onSaveSecret={async () => true}
        onSaveAlibabaSecret={async () => true}
        onTest={async () => undefined}
      />,
    );
    const button = Array.from(rendered.querySelectorAll("button")).find(
      (candidate) => candidate.textContent?.includes("Test connection"),
    );
    expect(button?.disabled).toBe(true);
    expect(rendered.textContent).toContain(
      "Stop live translation before testing the connection.",
    );
  });

  it("renders Alibaba Cloud mode controls and guidance in English", async () => {
    const rendered = await render(
      <ProvidersPanel
        draft={DRAFT}
        catalog={CATALOG}
        apiKeyMask=""
        needsSetup
        realtimeActive={false}
        error=""
        testState="idle"
        testResult={null}
        onImmediate={() => undefined}
        onSaveSecret={async () => true}
        onSaveAlibabaSecret={async () => true}
        onTest={async () => undefined}
      />,
    );

    expect(rendered.textContent).toContain("Translation mode");
    expect(rendered.textContent).toContain(
      "Experimental mode supports Chinese and English only and uses one live upstream connection to translate in the opposite direction.",
    );
    expect(rendered.textContent).toContain("Save Alibaba Cloud credentials");
    expectNoChineseCopy(rendered);
  });
});
