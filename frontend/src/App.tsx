import { MonitorScreens } from "./screens/MonitorScreens";
import { SettingsView } from "./screens/SettingsView";
import { SummaryWindow } from "./components/summary/SummaryWidget";
import { OverlayWindow } from "./windows/overlay/OverlayWindow";
import { AccountGate } from "./components/AccountGate";
import { DiagnosticsDock } from "./components/diagnostics/DiagnosticsDock";
import { DiagnosticsPanel } from "./components/diagnostics/DiagnosticsPanel";

import { LocaleProvider } from "./i18n/Locale";

export default function App() {
  return <LocaleProvider><RoutedWindow /></LocaleProvider>;
}

function RoutedWindow() {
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
        <AccountGate>
          <DiagnosticsPanel />
        </AccountGate>
      </main>
    );
  }
  if (path === "/settings") {
    return (
      <AccountGate>
        <>
          <SettingsView />
          <DiagnosticsDock placement="settings" />
        </>
      </AccountGate>
    );
  }
  if (path === "/hud") {
    return <OverlayWindow />;
  }
  return (
    <AccountGate>
      <>
        <MonitorScreens />
        <DiagnosticsDock placement="monitor" />
      </>
    </AccountGate>
  );
}
