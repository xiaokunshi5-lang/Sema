// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../../App";

vi.mock("./DiagnosticsPanel", () => ({
  DiagnosticsPanel: () => <main data-testid="diagnostics-route" />,
}));
vi.mock("../../screens/MonitorScreens", () => ({
  MonitorScreens: () => <main data-testid="monitor-page" />,
}));
vi.mock("../../screens/SettingsView", () => ({
  SettingsView: () => <main data-testid="settings-page" />,
}));
vi.mock("../../windows/overlay/OverlayWindow", () => ({
  OverlayWindow: () => <main data-testid="overlay-page" />,
}));
vi.mock("../summary/SummaryWidget", () => ({
  SummaryWindow: () => <main data-testid="summary-page" />,
}));
vi.mock("../AccountGate", () => ({
  AccountGate: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function renderAt(path: string): Promise<HTMLDivElement> {
  window.history.replaceState({}, "", path);
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<App />);
    await Promise.resolve();
  });
  return container;
}

async function cleanupRender(): Promise<void> {
  if (root) {
    await act(async () => root?.unmount());
    root = null;
  }
  if (container) {
    container.remove();
    container = null;
  }
}

describe("diagnostics route entrypoint", () => {
  afterEach(async () => {
    await cleanupRender();
    window.history.replaceState({}, "", "/");
  });

  it("serves the standalone diagnostics view at /diagnostics and query aliases", async () => {
    const direct = await renderAt("/diagnostics");
    expect(direct.querySelector('[data-testid="diagnostics-route"]')).toBeTruthy();
    expect(direct.querySelector('[data-testid="settings-page"]')).toBeNull();

    await cleanupRender();

    const query = await renderAt("/settings?window=diagnostics");
    expect(query.querySelector('[data-testid="diagnostics-route"]')).toBeTruthy();
    expect(query.querySelector('[data-testid="settings-page"]')).toBeNull();

    await cleanupRender();

    const flag = await renderAt("/?diagnostics=1");
    expect(flag.querySelector('[data-testid="diagnostics-route"]')).toBeTruthy();
  });

  it("adds the deliberate launcher on settings without adding controls to HUD", async () => {
    const settings = await renderAt("/settings");
    expect(settings.querySelector('[data-testid="settings-page"]')).toBeTruthy();
    expect(
      settings.querySelector('button[aria-label="打开本地诊断面板"]'),
    ).toBeTruthy();

    await cleanupRender();

    const hud = await renderAt("/hud");
    expect(hud.querySelector('[data-testid="overlay-page"]')).toBeTruthy();
    expect(hud.querySelector('button[aria-label="打开本地诊断面板"]')).toBeNull();
  });
});
