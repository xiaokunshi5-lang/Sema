import type {
  AidgeCredentialStatus,
  ProviderTestResult,
} from "../../shared/types";

export interface AidgeCredentialDisplayState {
  idConfigured: boolean;
  secretConfigured: boolean;
  ready: boolean;
  idMask: string;
  missingLabels: string[];
}

export function describeAidgeCredentials(
  status: AidgeCredentialStatus | null | undefined,
  needsSetup: boolean,
): AidgeCredentialDisplayState {
  const legacyReady = !status && !needsSetup;
  const idConfigured = status
    ? Boolean(status.access_key_id_configured)
    : legacyReady;
  const secretConfigured = status
    ? Boolean(status.access_key_secret_configured)
    : legacyReady;
  const idMask = status?.access_key_id_mask?.trim() || "";
  const missingLabels: string[] = [];
  if (!idConfigured) missingLabels.push("AccessKey ID");
  if (!secretConfigured) missingLabels.push("AccessKey Secret");
  return {
    idConfigured,
    secretConfigured,
    ready: idConfigured && secretConfigured,
    idMask,
    missingLabels,
  };
}

export interface ProviderTestPresentation {
  tone: "success" | "error";
  title: string;
  detail: string;
  hint: string;
}

const TEST_FAILURE_FALLBACKS: Record<
  string,
  { title: string; hint: string }
> = {
  missing_api_key: {
    title: "凭据尚未填写完整",
    hint: "请先补齐并保存缺少的凭据，再点击连接测试。",
  },
  aidge_auth_failed: {
    title: "AccessKey 鉴权未通过",
    hint: "请确认 AccessKey ID 与 Secret 相互匹配，且账号已开通语音同传权限。",
  },
  aidge_quota_exceeded: {
    title: "服务已限流或额度不足",
    hint: "请检查阿里云账号余额、服务额度或稍后重试。",
  },
  aidge_connection_failed: {
    title: "无法连接阿里云实时同传服务",
    hint: "请检查网络、代理/防火墙、DNS 与系统时间后重试。",
  },
  aidge_connection_closed: {
    title: "连接在握手完成前被关闭",
    hint: "请稍后重试；若持续出现，请检查账号权限与阿里云服务状态。",
  },
  aidge_handshake_timeout: {
    title: "连接握手超时",
    hint: "请检查网络是否可达阿里云，或关闭代理后重试。",
  },
  aidge_probe_failed: {
    title: "本地连接测试未能完成",
    hint: "请确认阿里云 SDK 依赖完整且版本正确，然后重试。",
  },
  auth_failed: {
    title: "API Key 鉴权未通过",
    hint: "确认 Key 有效、已开通实时翻译模型权限；私有 MaaS Key 还需正确 Workspace。",
  },
  quota_exceeded: {
    title: "服务限流或额度不足",
    hint: "请检查阿里云账号余额、服务额度或稍后重试。",
  },
  handshake_failed: {
    title: "实时翻译会话握手未完成",
    hint: "请检查网络、代理、防火墙、DNS、系统时间后重试。",
  },
  provider_probe_not_implemented: {
    title: "该服务暂不支持连接测试",
    hint: "请切换到 Qwen 或双向实验服务后再试。",
  },
};

function formatLatency(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "";
  return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ms`;
}

export function describeProviderTest(
  result: ProviderTestResult | null,
): ProviderTestPresentation | null {
  if (!result) return null;
  if (result.ok) {
    const endpoint = result.routed_endpoint?.trim() || "";
    const latency = formatLatency(result.latency_ms);
    return {
      tone: "success",
      title:
        result.message?.trim() ||
        (result.provider === "aidge_bidirectional"
          ? "连接成功，实时会话握手已通过"
          : "鉴权与实时会话握手成功"),
      detail: [endpoint, latency].filter(Boolean).join(" · "),
      hint:
        result.hint?.trim() ||
        (result.provider === "aidge_bidirectional"
          ? "测试未发送音频；开始实时翻译时会沿用这组已保存的凭据。"
          : "测试未发送音频，也不发起翻译。"),
    };
  }
  const code = result.error_code || "";
  const fallback = TEST_FAILURE_FALLBACKS[code] || {
    title: "连接测试未通过",
    hint: "请检查上方凭据与网络状态后重试。",
  };
  return {
    tone: "error",
    title: result.message?.trim() || fallback.title,
    detail: code ? `错误码：${code}` : "",
    hint: result.hint?.trim() || fallback.hint,
  };
}
