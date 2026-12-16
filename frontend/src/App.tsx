import type { ReactNode } from "react";
import { MonitorScreens } from "./screens/MonitorScreens";
import { SettingsView } from "./screens/SettingsView";
import { SummaryWindow } from "./components/summary/SummaryWidget";
import { OverlayWindow } from "./windows/overlay/OverlayWindow";
import { AccountGate } from "./components/AccountGate";
import { DiagnosticsDock } from "./components/diagnostics/DiagnosticsDock";
import { DiagnosticsPanel } from "./components/diagnostics/DiagnosticsPanel";
import { IS_ACCOUNT_EDITION } from "./shared/buildEdition";

import { LocaleProvider } from "./i18n/Locale";

export default function App() {
  return <LocaleProvider><RoutedWindow /></LocaleProvider>;
}

function RoutedWindow() {
  const path = window.location.pathname.replace(/\/+$/, "") || "/";
  const search = new URLSearchParams(window.location.search);
  const gate = (content: ReactNode) =>
    IS_ACCOUNT_EDITION ? <AccountGate>{content}</AccountGate> : <>{content}</>;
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
        {gate(
          <DiagnosticsPanel />
        )}
      </main>
    );
  }
  if (path === "/settings") {
    return (
      gate(
        <>
          <SettingsView />
          <DiagnosticsDock placement="settings" />
        </>
      )
    );
  }
  if (path === "/hud") {
    return <OverlayWindow />;
  }
  return (
    gate(
      <>
        <MonitorScreens />
        <DiagnosticsDock placement="monitor" />
      </>
    )
  );
}
