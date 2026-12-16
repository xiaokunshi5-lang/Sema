import { useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { useLocale } from "../../i18n/Locale";

const storagePrefix = "sema.settings.layout.";
const ranges = {
  sidebar: { min: 12, max: 25, initial: 17 },
  preview: { min: 27, max: 45, initial: 36 },
};

type Split = keyof typeof ranges;

function readRatio(split: Split) {
  const { min, max, initial } = ranges[split];
  try {
    const value = Number(localStorage.getItem(storagePrefix + split));
    if (value >= min && value <= max) return value;
  } catch {
    // The layout still works when local persistence is unavailable.
  }
  if (split === "sidebar") {
    const width = Number(new URLSearchParams(location.search).get("sidebarWidth"));
    if (width >= 152 && width <= 264) return Math.min(max, Math.max(min, width / innerWidth * 100));
  }
  return initial;
}

export function useSettingsSplit(split: Split) {
  const [ratio, setRatio] = useState(() => readRatio(split));
  const { min, max, initial } = ranges[split];
  const drag = useRef<{ id: number; x: number; ratio: number; width: number } | null>(null);
  const sign = split === "sidebar" ? 1 : -1;

  function resize(value: number, persist = false) {
    const next = Math.min(max, Math.max(min, Math.round(value * 10) / 10));
    setRatio(next);
    if (persist) {
      try {
        localStorage.setItem(storagePrefix + split, String(next));
      } catch {
        // Keep the in-memory size if localStorage cannot be written.
      }
    }
  }

  function move(event: PointerEvent<HTMLDivElement>, finish = false) {
    const start = drag.current;
    if (!start || start.id !== event.pointerId) return;
    resize(start.ratio + sign * (event.clientX - start.x) * 100 / start.width, finish);
    if (finish) drag.current = null;
  }

  return {
    style: { [`--settings-${split}-ratio`]: `${ratio}%` } as CSSProperties,
    handle: {
      "aria-valuemin": min,
      "aria-valuemax": max,
      "aria-valuenow": ratio,
      "aria-valuetext": `${ratio}%`,
      onPointerDown(event: PointerEvent<HTMLDivElement>) {
        if (event.button !== 0 || drag.current) return;
        const container = event.currentTarget.parentElement;
        if (!container?.clientWidth) return;
        event.preventDefault();
        event.currentTarget.focus({ preventScroll: true });
        event.currentTarget.setPointerCapture(event.pointerId);
        const pane = document.getElementById(`settings-${split}`);
        const actualRatio = pane ? pane.getBoundingClientRect().width * 100 / container.clientWidth : ratio;
        drag.current = { id: event.pointerId, x: event.clientX, ratio: actualRatio, width: container.clientWidth };
      },
      onPointerMove(event: PointerEvent<HTMLDivElement>) { move(event); },
      onPointerUp(event: PointerEvent<HTMLDivElement>) { move(event, true); },
      onLostPointerCapture(event: PointerEvent<HTMLDivElement>) {
        if (drag.current?.id !== event.pointerId) return;
        drag.current = null;
        resize(readRatio(split));
      },
      onDoubleClick() { resize(initial, true); },
      onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
        const step = event.shiftKey ? 3 : 1;
        const sizes: Record<string, number> = {
          ArrowLeft: ratio - sign * step,
          ArrowRight: ratio + sign * step,
          Home: min,
          End: max,
          Enter: initial,
        };
        if (!Object.hasOwn(sizes, event.key)) return;
        event.preventDefault();
        resize(sizes[event.key], true);
      },
    },
  };
}

export function SettingsSplitHandle({ split, handle }: { split: Split; handle: ReturnType<typeof useSettingsSplit>["handle"] }) {
  const { t } = useLocale();
  return (
    <div
      id={`settings-${split}-resize`}
      className={`settings-split-handle settings-${split}-resize`}
      role="separator"
      aria-label={t(split === "sidebar" ? "调整设置侧栏宽度" : "调整字幕预览宽度")}
      aria-orientation="vertical"
      aria-controls={`settings-${split}`}
      title={t("拖动调整宽度，双击恢复默认")}
      tabIndex={0}
      {...handle}
    />
  );
}
