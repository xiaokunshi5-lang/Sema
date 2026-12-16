import { useLocale, type Message } from "../../../i18n/Locale";
import { invokeOverlayResize, type ResizeEdge } from "./resizeIpc";

const RESIZE_FLUSH_MS = 16;

const EDGES: Array<{ edge: ResizeEdge; label: Message }> = [
  { edge: "n", label: "上边缘缩放" },
  { edge: "s", label: "下边缘缩放" },
  { edge: "e", label: "右边缘缩放" },
  { edge: "w", label: "左边缘缩放" },
  { edge: "ne", label: "右上角缩放" },
  { edge: "nw", label: "左上角缩放" },
  { edge: "se", label: "右下角缩放" },
  { edge: "sw", label: "左下角缩放" },
];

interface ResizeHandlesProps {
  disabled?: boolean;
  onResizeDelta?: (edge: ResizeEdge, dx: number, dy: number) => void;
  onResizeCommit?: () => void;
}

export function ResizeHandles({
  disabled = false,
  onResizeDelta,
  onResizeCommit,
}: ResizeHandlesProps) {
  const { t } = useLocale();
  if (disabled) {
    return null;
  }

  const startResize = (
    edge: ResizeEdge,
    event: React.PointerEvent<HTMLDivElement>,
  ) => {
    if (event.button !== 0) return;
    if (event.pointerType === "touch" && event.isPrimary === false) return;
    event.preventDefault();
    event.stopPropagation();

    const target = event.currentTarget;
    const pointerId = event.pointerId;
    try {
      target.setPointerCapture?.(pointerId);
    } catch {
      // Window resize still works when pointer capture is unavailable.
    }
    let lastX = event.screenX;
    let lastY = event.screenY;
    let pendingDx = 0;
    let pendingDy = 0;
    let frame: number | null = null;
    let inFlight = false;
    let commitRequested = false;

    const commit = () => {
      onResizeCommit?.();
    };

    const flush = () => {
      frame = null;
      if (inFlight) return;
      if (pendingDx === 0 && pendingDy === 0) {
        if (commitRequested) {
          commitRequested = false;
          commit();
        }
        return;
      }
      const dx = pendingDx;
      const dy = pendingDy;
      pendingDx = 0;
      pendingDy = 0;
      onResizeDelta?.(edge, dx, dy);
      inFlight = true;
      void invokeOverlayResize(edge, dx, dy)
        .catch(() => null)
        .finally(() => {
          inFlight = false;
          if (pendingDx !== 0 || pendingDy !== 0) {
            schedule();
          } else if (commitRequested) {
            commitRequested = false;
            commit();
          }
        });
    };

    const schedule = () => {
      if (frame !== null || inFlight) return;
      frame = window.setTimeout(() => {
        frame = null;
        flush();
      }, RESIZE_FLUSH_MS);
    };

    const onMove = (moveEvent: PointerEvent) => {
      const dx = moveEvent.screenX - lastX;
      const dy = moveEvent.screenY - lastY;
      lastX = moveEvent.screenX;
      lastY = moveEvent.screenY;
      if (dx === 0 && dy === 0) return;
      pendingDx += dx;
      pendingDy += dy;
      schedule();
    };

    const finish = () => {
      target.removeEventListener("pointermove", onMove);
      target.removeEventListener("pointerup", finish);
      target.removeEventListener("pointercancel", finish);
      if (frame !== null) {
        window.clearTimeout(frame);
        frame = null;
      }
      try {
        if (target.hasPointerCapture?.(pointerId)) {
          target.releasePointerCapture?.(pointerId);
        }
      } catch {
        // The pointer may already have been released by the browser.
      }
      commitRequested = true;
      if (!inFlight) {
        if (pendingDx !== 0 || pendingDy !== 0) {
          flush();
        } else {
          commitRequested = false;
          commit();
        }
      }
    };

    target.addEventListener("pointermove", onMove);
    target.addEventListener("pointerup", finish);
    target.addEventListener("pointercancel", finish);
  };

  return (
    <>
      {EDGES.map(({ edge, label }) => (
        <div
          key={edge}
          data-resize-edge={edge}
          aria-label={t(label)}
          className={`overlay-resize-handle overlay-resize-handle--${edge}`}
          onPointerDown={(event) => startResize(edge, event)}
        />
      ))}
    </>
  );
}
