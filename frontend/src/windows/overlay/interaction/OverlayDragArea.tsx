import type { ReactNode } from "react";
import { useLocale } from "../../../i18n/Locale";
import { shouldStartOverlayDrag } from "./overlayContentDrag";
import { invokeOverlayStartDrag } from "./resizeIpc";

interface OverlayDragAreaProps {
  disabled?: boolean;
  onBrowserDragDelta?: (dx: number, dy: number) => void;
  children: ReactNode;
}

export function OverlayDragArea({
  disabled = false,
  onBrowserDragDelta,
  children,
}: OverlayDragAreaProps) {
  const { t } = useLocale();

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (disabled || event.button !== 0) {
      return;
    }
    if (event.pointerType === "touch" && event.isPrimary === false) {
      return;
    }
    if (
      !shouldStartOverlayDrag(
        event.target,
        event.button,
        event.pointerType || "mouse",
      )
    ) {
      return;
    }

    event.preventDefault();
    void invokeOverlayStartDrag();

    if (!onBrowserDragDelta) {
      return;
    }

    const pointerId = event.pointerId;
    let lastX = event.screenX;
    let lastY = event.screenY;
    const target = event.currentTarget;
    try {
      target.setPointerCapture?.(pointerId);
    } catch {
      // Window-level listeners still track the drag without pointer capture.
    }

    const handleMove = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerId !== pointerId) return;
      const dx = moveEvent.screenX - lastX;
      const dy = moveEvent.screenY - lastY;
      lastX = moveEvent.screenX;
      lastY = moveEvent.screenY;
      if (dx !== 0 || dy !== 0) {
        onBrowserDragDelta(dx, dy);
      }
    };

    const handleUp = (upEvent: PointerEvent) => {
      if (upEvent.pointerId !== pointerId) return;
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
      window.removeEventListener("pointercancel", handleUp);
      try {
        if (target.hasPointerCapture?.(pointerId)) {
          target.releasePointerCapture(pointerId);
        }
      } catch {
        // The pointer may already have been released by the browser.
      }
    };

    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
    window.addEventListener("pointercancel", handleUp);
  };

  return (
    <div
      className="overlay-drag-surface"
      data-tauri-drag-region={!disabled ? "" : undefined}
      onPointerDown={handlePointerDown}
    >
      {!disabled ? (
        <div
          className="overlay-touch-drag-handle"
          data-overlay-touch-drag=""
          role="img"
          aria-label={t("拖动悬浮窗")}
          title={t("拖动悬浮窗")}
        />
      ) : null}
      {children}
    </div>
  );
}
