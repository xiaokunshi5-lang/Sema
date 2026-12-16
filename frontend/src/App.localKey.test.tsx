// @vitest-environment jsdom

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const accountGateRender = vi.hoisted(() =>
  vi.fn(({ children }: { children: ReactNode }) => (
    <div data-testid="account-gate">{children}</div>
  )),
);

vi.mock("./shared/buildEdition", () => ({
  BUILD_EDITION: "local_key",
  IS_ACCOUNT_EDITION: false,
  DEFAULT_BUILD_EDITION: "account",
  normalizeBuildEdition: (value?: string | null) =>
    value === "local_key" ? "local_key" : "account",
}));
vi.mock("./components/AccountGate", () => ({
  AccountGate: accountGateRender,
}));
vi.mock("./components/diagnostics/DiagnosticsPanel", () => ({
  DiagnosticsPanel: () => <main data-testid="diagnostics-route" />,
}));
vi.mock("./components/diagnostics/DiagnosticsDock", () => ({
  DiagnosticsDock: () => null,
}));
vi.mock("./screens/MonitorScreens", () => ({
  MonitorScreens: () => <main data-testid="monitor-page" />,
}));
vi.mock("./screens/SettingsView", () => ({
  SettingsView: () => <main data-testid="settings-page" />,
}));
vi.mock("./windows/overlay/OverlayWindow", () => ({
  OverlayWindow: () => <main data-testid="overlay-page" />,
}));
vi.mock("./components/summary/SummaryWidget", () => ({
  SummaryWindow: () => <main data-testid="summary-page" />,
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
  container?.remove();
  container = null;
}

describe("local_key build without account service", () => {
  afterEach(async () => {
    await cleanupRender();
    accountGateRender.mockClear();
    window.history.replaceState({}, "", "/");
  });

  it.each([
    ["/", "monitor-page"],
    ["/settings", "settings-page"],
    ["/diagnostics", "diagnostics-route"],
  ])("skips AccountGate at %s", async (path, expectedTestId) => {
    const rendered = await renderAt(path);
    expect(rendered.querySelector(`[data-testid="${expectedTestId}"]`)).toBeTruthy();
    expect(rendered.querySelector('[data-testid="account-gate"]')).toBeNull();
    expect(accountGateRender).not.toHaveBeenCalled();
  });

  it("keeps the HUD overlay outside the account gate", async () => {
    const rendered = await renderAt("/hud");
    expect(rendered.querySelector('[data-testid="overlay-page"]')).toBeTruthy();
    expect(accountGateRender).not.toHaveBeenCalled();
  });
});
