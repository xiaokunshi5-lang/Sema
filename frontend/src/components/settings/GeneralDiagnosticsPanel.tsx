import type { ReactNode } from "react";
import {
  Gauge,
  LockKeyhole,
  Server,
  TerminalSquare,
} from "lucide-react";
import type { HealthResponse } from "../../shared/types";
import { SettingsSection } from "./Controls";

export function GeneralDiagnosticsPanel({
  headerAction,
  health,
  needsSetup,
}: {
  headerAction?: ReactNode;
  health: HealthResponse | null;
  needsSetup: boolean;
}) {
  return (
    <div className="settings-panel-stack">
      <SettingsSection
        headerAction={headerAction}
        title="运行诊断"
        description="本地 Sidecar 的运行状态。"
      >
        <div className="settings-diagnostic-overview">
          <dl className="settings-diagnostic-metrics" aria-label="运行环境">
            <div className="settings-diagnostic-metric">
              <dt><Server size={15} aria-hidden="true" />本地端口</dt>
              <dd>{health?.port || "—"}</dd>
            </div>
            <div className="settings-diagnostic-metric">
              <dt><TerminalSquare size={15} aria-hidden="true" />Python</dt>
              <dd>{health?.python_version || "—"}</dd>
            </div>
            <div className="settings-diagnostic-metric">
              <dt><LockKeyhole size={15} aria-hidden="true" />TLS</dt>
              <dd>certifi 校验</dd>
            </div>
            <div className="settings-diagnostic-metric">
              <dt><Gauge size={15} aria-hidden="true" />云端状态</dt>
              <dd>{needsSetup ? "未配置" : "由 WS 驱动"}</dd>
            </div>
          </dl>
          <dl className="settings-diagnostic-environment" aria-label="本地配置">
            <div>
              <dt>音频后端</dt>
              <dd>{health?.audio_backend || "unavailable"}</dd>
            </div>
            <div>
              <dt>环境文件</dt>
              <dd>{health?.env_exists ? ".env · 0600" : "缺失"}</dd>
            </div>
            <div>
              <dt>API Key</dt>
              <dd>{health?.key_mask || "未配置"}</dd>
            </div>
          </dl>
        </div>
      </SettingsSection>
    </div>
  );
}
