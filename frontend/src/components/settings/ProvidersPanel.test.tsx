// @vitest-environment jsdom

import { act, type ChangeEvent, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AidgeCredentialStatus,
  ProviderTestResult,
  UserSettings,
} from "../../shared/types";
import { ProvidersPanel } from "./ProvidersPanel";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

vi.mock("./Controls", async () => {
  const { createElement } = await import("react");
  return {
    SettingsSection: (props: {
      title: string;
      description?: string;
      headerAction?: ReactNode;
      children?: ReactNode;
    }) =>
      createElement(
        "section",
        null,
        createElement("h2", null, props.title),
        props.description ? createElement("p", null, props.description) : null,
        props.headerAction,
        props.children,
      ),
    SettingsField: (props: {
      label: string;
      help?: string;
      children?: ReactNode;
    }) =>
      createElement(
        "label",
        null,
        createElement("strong", null, props.label),
        props.help ? createElement("small", null, props.help) : null,
        props.children,
      ),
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

const BIDIRECTIONAL_DRAFT = {
  active_provider: "aidge_bidirectional",
  provider: "aidge_bidirectional",
  translation_mode: "bidirectional",
  active_model: "RealtimeSpeechTranslation",
  model: "RealtimeSpeechTranslation",
  source_lang: "auto",
  target_lang: "zh",
  workspace_id: "",
} as UserSettings;

const MISSING_CREDENTIALS: AidgeCredentialStatus = {
  access_key_id_configured: false,
  access_key_secret_configured: false,
  access_key_id_mask: "",
  access_key_secret_mask: "",
  ready: false,
  missing_fields: ["access_key_id", "access_key_secret"],
};

const READY_CREDENTIALS: AidgeCredentialStatus = {
  access_key_id_configured: true,
  access_key_secret_configured: true,
  access_key_id_mask: "LTAI****7654",
  access_key_secret_mask: "********",
  ready: true,
  missing_fields: [],
};

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function flushPromises(times = 5): Promise<void> {
  for (let index = 0; index < times; index += 1) {
    await Promise.resolve();
  }
}

async function renderPanel(
  overrides: {
    aidgeCredentials?: AidgeCredentialStatus;
    needsSetup?: boolean;
    accountManaged?: boolean;
    accountKeyLabel?: string;
    accountCredentialProvider?: string;
    testState?: "idle" | "testing" | "success" | "error";
    testResult?: ProviderTestResult | null;
    onSaveAlibabaSecret?: (
      id: string,
      secret: string,
    ) => Promise<AidgeCredentialStatus | null>;
    onTest?: () => Promise<void>;
  } = {},
): Promise<HTMLDivElement> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const props = {
    draft: BIDIRECTIONAL_DRAFT,
    catalog: null,
    apiKeyMask: "",
    aidgeCredentials: overrides.aidgeCredentials ?? MISSING_CREDENTIALS,
    needsSetup: overrides.needsSetup ?? true,
    saveState: "idle" as const,
    error: "",
    testState: overrides.testState ?? ("idle" as const),
    testResult: overrides.testResult ?? null,
    onImmediate: vi.fn(),
    onSaveSecret: vi.fn().mockResolvedValue(true),
    onSaveAlibabaSecret:
      overrides.onSaveAlibabaSecret ?? vi.fn().mockResolvedValue(null),
    onTest: overrides.onTest ?? vi.fn().mockResolvedValue(undefined),
    accountManaged: overrides.accountManaged ?? false,
    accountKeyLabel: overrides.accountKeyLabel ?? "",
    accountCredentialProvider: overrides.accountCredentialProvider ?? "",
  };
  await act(async () => {
    root?.render(<ProvidersPanel {...props} />);
    await flushPromises();
  });
  return container;
}

function testConnectionButton(): HTMLButtonElement {
  const button = Array.from(container?.querySelectorAll("button") || []).find(
    (candidate) => candidate.textContent?.includes("测试连接"),
  );
  if (!button) throw new Error("test_connection_button_missing");
  return button;
}

function changeInput(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  if (!setter) throw new Error("input_value_setter_missing");
  setter.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
  root = null;
  container = null;
});

describe("ProvidersPanel experimental bidirectional guidance", () => {
  it("shows missing fields, step guidance, and keeps test disabled", async () => {
    const view = await renderPanel();
    const text = view.textContent || "";
    expect(text).toContain("双向实验还差 2 项");
    expect(text).toContain("接下来怎么做");
    expect(text).toContain("还缺 AccessKey ID、AccessKey Secret");
    expect(testConnectionButton().disabled).toBe(true);
  });

  it("shows masked saved credentials and runs a successful handshake test", async () => {
    const onTest = vi.fn().mockResolvedValue(undefined);
    const view = await renderPanel({
      aidgeCredentials: READY_CREDENTIALS,
      needsSetup: false,
      testState: "success",
      testResult: {
        ok: true,
        provider: "aidge_bidirectional",
        routed_endpoint: "Aidge 实时语音同传（会话握手成功）",
        latency_ms: 84.2,
        error_code: null,
        message: "连接成功，鉴权与实时会话握手已通过",
        hint: "测试未发送音频。",
      },
      onTest,
    });
    const text = view.textContent || "";
    expect(text).toContain("双向实验凭据已填入完整");
    expect(text).toContain("LTAI****7654");
    expect(text).toContain("已隐藏 · 不回传");
    expect(text).toContain("84.2 ms");
    expect(testConnectionButton().disabled).toBe(false);
    await act(async () => {
      testConnectionButton().click();
      await flushPromises();
    });
    expect(onTest).toHaveBeenCalledTimes(1);
  });

  it("saves only the newly typed credential and confirms both are ready", async () => {
    const onSaveAlibabaSecret = vi.fn().mockResolvedValue(READY_CREDENTIALS);
    const view = await renderPanel({
      aidgeCredentials: {
        ...MISSING_CREDENTIALS,
        access_key_id_configured: true,
        access_key_id_mask: "LTAI****7654",
        missing_fields: ["access_key_secret"],
      },
      onSaveAlibabaSecret,
    });
    const secretInput = view.querySelector<HTMLInputElement>(
      'input[aria-label="阿里云 AccessKey Secret"]',
    );
    const saveButton = Array.from(view.querySelectorAll("button")).find(
      (candidate) => candidate.textContent?.includes("保存阿里云密钥"),
    );
    if (!secretInput || !saveButton) throw new Error("secret_form_missing");
    await act(async () => {
      changeInput(secretInput, "example-secret-value");
      await flushPromises(2);
    });
    await act(async () => {
      saveButton.click();
      await flushPromises(8);
    });
    expect(onSaveAlibabaSecret).toHaveBeenCalledWith("", "example-secret-value");
    expect(view.textContent).toContain("两项凭据均已安全保存到本机");
  });

  it("keeps account-managed credentials unchanged", async () => {
    const view = await renderPanel({
      accountManaged: true,
      accountKeyLabel: "备用来源",
      needsSetup: false,
    });
    expect(view.textContent).toContain("翻译凭据由测试账号统一托管");
    expect(view.textContent).toContain("当前密钥来源");
    expect(view.textContent).toContain("备用来源");
    expect(view.textContent).toContain("自动同步");
    expect(view.textContent).not.toContain("双向实验还差");
  });

  it("labels an account-managed bidirectional AccessKey source", async () => {
    const view = await renderPanel({
      accountManaged: true,
      accountCredentialProvider: "aidge_bidirectional",
      accountKeyLabel: "双向实验来源",
      needsSetup: false,
    });
    expect(view.textContent).toContain("阿里云双向 AccessKey");
    expect(view.textContent).toContain("AccessKey ID / Secret");
    expect(view.textContent).toContain("双向实验来源");
    expect(view.textContent).toContain("自动同步");
    expect(view.textContent).not.toContain("DashScope Key");
  });
});
