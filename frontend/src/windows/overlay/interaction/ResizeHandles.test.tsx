// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ResizeHandles } from "./ResizeHandles";

function pointerEvent(
  type: string,
  props: Record<string, unknown>,
): Event {
  const event = new Event(type, { bubbles: true, cancelable: true });
  for (const [key, value] of Object.entries(props)) {
    Object.defineProperty(event, key, { configurable: true, value });
  }
  return event;
}

let root: Root | null = null;
let container: HTMLDivElement | null = null;

describe("ResizeHandles", () => {
  beforeEach(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
      true;
    vi.useFakeTimers();
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
    root = null;
    container = null;
    delete window.__TAURI_INTERNALS__;
    delete (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean })
      .IS_REACT_ACT_ENVIRONMENT;
    vi.useRealTimers();
  });

  it("coalesces pointer moves and commits only after the final resize finishes", async () => {
    const resolvers: Array<() => void> = [];
    const invoke = vi.fn(
      (command: string, args?: Record<string, unknown>) => {
        if (command === "overlay_resize") {
          return new Promise((resolve) => {
            resolvers.push(() => resolve({ ...args }));
          });
        }
        return Promise.resolve(null);
      },
    );
    window.__TAURI_INTERNALS__ = {
      invoke: invoke as unknown as <T>(
        command: string,
        args?: Record<string, unknown>,
      ) => Promise<T>,
    };
    const onResizeDelta = vi.fn();
    const onResizeCommit = vi.fn();

    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => {
      root?.render(
        <ResizeHandles
          onResizeDelta={onResizeDelta}
          onResizeCommit={onResizeCommit}
        />,
      );
      await Promise.resolve();
    });
    const handle = container.querySelector<HTMLElement>(
      '[data-resize-edge="se"]',
    );
    expect(handle).not.toBeNull();

    await act(async () => {
      handle?.dispatchEvent(
        pointerEvent("pointerdown", {
          button: 0,
          pointerId: 7,
          screenX: 100,
          screenY: 200,
        }),
      );
      handle?.dispatchEvent(
        pointerEvent("pointermove", {
          pointerId: 7,
          screenX: 112,
          screenY: 208,
        }),
      );
      handle?.dispatchEvent(
        pointerEvent("pointermove", {
          pointerId: 7,
          screenX: 126,
          screenY: 221,
        }),
      );
      vi.advanceTimersByTime(16);
      await Promise.resolve();
    });

    expect(onResizeDelta).toHaveBeenCalledWith("se", 26, 21);
    expect(invoke).toHaveBeenCalledWith("overlay_resize", {
      edge: "se",
      dx: 26,
      dy: 21,
    });

    await act(async () => {
      handle?.dispatchEvent(
        pointerEvent("pointermove", {
          pointerId: 7,
          screenX: 136,
          screenY: 231,
        }),
      );
      vi.advanceTimersByTime(20);
      await Promise.resolve();
    });
    expect(
      invoke.mock.calls.filter(([command]) => command === "overlay_resize"),
    ).toHaveLength(1);

    await act(async () => {
      handle?.dispatchEvent(
        pointerEvent("pointerup", {
          pointerId: 7,
          screenX: 136,
          screenY: 231,
        }),
      );
      await Promise.resolve();
    });
    expect(onResizeCommit).not.toHaveBeenCalled();

    await act(async () => {
      resolvers.shift()?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      vi.advanceTimersByTime(16);
      await Promise.resolve();
    });
    expect(invoke).toHaveBeenCalledWith("overlay_resize", {
      edge: "se",
      dx: 10,
      dy: 10,
    });
    expect(onResizeCommit).not.toHaveBeenCalled();

    await act(async () => {
      resolvers.shift()?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(onResizeCommit).toHaveBeenCalledTimes(1);
  });
});
