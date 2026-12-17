// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WindowsTitlebarControls } from "./WorkspaceChrome";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

let root: Root | null = null;
let container: HTMLDivElement | null = null;
let invoke: ReturnType<typeof vi.fn> = vi.fn();

function installWindowsRuntime(
  userAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
) {
  Object.defineProperty(window.navigator, "userAgent", {
    configurable: true,
    value: userAgent,
  });
  invoke = vi.fn(async () => undefined);
  window.__TAURI_INTERNALS__ = {
    invoke: invoke as unknown as <T>(
      command: string,
      args?: Record<string, unknown>,
    ) => Promise<T>,
  };
}

async function renderTitlebar() {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<WindowsTitlebarControls />);
  });
  return container;
}

describe("WindowsTitlebarControls", () => {
  beforeEach(() => {
    installWindowsRuntime();
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
    root = null;
    container = null;
    delete window.__TAURI_INTERNALS__;
    Reflect.deleteProperty(window.navigator, "userAgent");
    vi.restoreAllMocks();
  });

  it("keeps the drag region and native controls without duplicate titlebar branding", async () => {
    const rendered = await renderTitlebar();
    const titlebar = rendered.querySelector(".windows-titlebar");
    const drag = titlebar?.querySelector(".windows-titlebar__drag");

    expect(titlebar).not.toBeNull();
    expect(drag?.getAttribute("aria-label")).toBe("拖动窗口");
    expect(drag?.childElementCount).toBe(0);
    expect(drag?.textContent?.trim()).toBe("");
    expect(titlebar?.querySelector("[data-sema-brand-mark]")).toBeNull();
    expect(titlebar?.textContent).not.toContain("Sema");

    const actions = Array.from(
      titlebar?.querySelectorAll(".windows-titlebar__actions button") ?? [],
    );
    expect(actions.map((button) => button.getAttribute("aria-label"))).toEqual([
      "最小化",
      "最大化",
      "关闭窗口",
    ]);
  });

  it("keeps dragging and double-click maximize behavior", async () => {
    const rendered = await renderTitlebar();
    const drag =
      rendered.querySelector<HTMLButtonElement>(".windows-titlebar__drag");
    if (!drag) throw new Error("drag_region_missing");

    const pointerDown = new Event("pointerdown", { bubbles: true });
    Object.defineProperties(pointerDown, {
      button: { value: 0 },
      pointerType: { value: "mouse" },
      isPrimary: { value: true },
    });
    await act(async () => {
      drag.dispatchEvent(pointerDown);
    });
    expect(invoke).toHaveBeenCalledWith("settings_window_start_dragging");

    await act(async () => {
      drag.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    });
    expect(invoke).toHaveBeenCalledWith("settings_window_toggle_maximize");
    expect(
      rendered
        .querySelectorAll(".windows-titlebar__actions button")[1]
        ?.getAttribute("aria-label"),
    ).toBe("还原");
  });

  it("keeps native minimize and close commands", async () => {
    const rendered = await renderTitlebar();
    const buttons = rendered.querySelectorAll<HTMLButtonElement>(
      ".windows-titlebar__actions button",
    );

    await act(async () => buttons[0]?.click());
    expect(invoke).toHaveBeenCalledWith("settings_window_minimize");
    await act(async () => buttons[2]?.click());
    expect(invoke).toHaveBeenCalledWith("settings_window_close");
  });

  it("does not render outside the Windows Tauri window", async () => {
    Object.defineProperty(window.navigator, "userAgent", {
      configurable: true,
      value: "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)",
    });

    const rendered = await renderTitlebar();
    expect(rendered.querySelector(".windows-titlebar")).toBeNull();
  });
});