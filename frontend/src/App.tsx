import { MonitorScreens } from "./screens/MonitorScreens";
import { SettingsView } from "./screens/SettingsView";
import { SummaryWindow } from "./components/summary/SummaryWidget";
import { OverlayWindow } from "./windows/overlay/OverlayWindow";
import { DiagnosticsDock } from "./components/diagnostics/DiagnosticsDock";
import { DiagnosticsPanel } from "./components/diagnostics/DiagnosticsPanel";

export default function App() {
  const path = window.location.pathname.replace(/\/+$/, "") || "/";
  const search = new URLSearchParams(window.location.search);
  if (search.get("window") === "summary") {
    return <SummaryWindow />;
  }
  if (
    path === "/diagnostics" ||
    search.get("window") === "diagnostics" ||
    search.get("diagnostics") === "1"
  ) {
    return (
      <main className="harry-diagnostics-page">
        <DiagnosticsPanel />
      </main>
    );
  }
  if (path === "/hud") {
    return <OverlayWindow />;
  }
  if (path === "/settings") {
    return (
      <>
        <SettingsView />
        <DiagnosticsDock placement="settings" />
      </>
    );
  }
  return (
    <>
      <MonitorScreens />
      <DiagnosticsDock placement="monitor" />
    </>
  );
}
