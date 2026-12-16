import { useEffect, useRef, useState } from "react";
import { Bug } from "lucide-react";
import {
  DiagnosticsPanel,
  type DiagnosticsPanelProps,
} from "./DiagnosticsPanel";

export interface DiagnosticsDockProps {
  placement?: "settings" | "monitor";
  defaultOpen?: boolean;
  panelProps?: Omit<DiagnosticsPanelProps, "modal" | "onClose">;
}

export function DiagnosticsDock({
  placement = "monitor",
  defaultOpen = false,
  panelProps,
}: DiagnosticsDockProps) {
  const [open, setOpen] = useState(defaultOpen);
  const launcherRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const shortcut =
        event.code === "KeyD" &&
        event.shiftKey &&
        event.altKey &&
        (event.ctrlKey || event.metaKey);
      if (shortcut) {
        event.preventDefault();
        setOpen((current) => !current);
        return;
      }
      if (event.key === "Escape" && open) {
        event.preventDefault();
        setOpen(false);
        launcherRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open]);

  const closePanel = () => {
    setOpen(false);
    launcherRef.current?.focus();
  };

  return (
    <>
      <button
        ref={launcherRef}
        type="button"
        className={`harry-diagnostics-launcher is-${placement}`}
        aria-label="打开本地诊断面板"
        aria-haspopup="dialog"
        aria-expanded={open}
        title="打开本地诊断面板（Ctrl/⌘ + Shift + Alt + D）"
        onClick={() => setOpen(true)}
      >
        <Bug size={15} aria-hidden="true" />
        <span>诊断</span>
      </button>
      {open ? (
        <div
          className="harry-diagnostics-backdrop"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closePanel();
          }}
        >
          <div className="harry-diagnostics-backdrop__inner">
            <DiagnosticsPanel
              {...panelProps}
              modal
              onClose={closePanel}
            />
          </div>
        </div>
      ) : null}
    </>
  );
}
