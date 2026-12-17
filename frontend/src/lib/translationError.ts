import type { Translate } from "../i18n/Locale";
import type { EngineEvent } from "../shared/types";

export function formatTranslationError(event: EngineEvent, t: Translate): string {
  const detail = `${event.code || ""} ${event.message || ""}`;
  if (detail.includes("AllocationQuota.FreeTierOnly")) {
    return t(
      "百炼仅分配了免费额度，免费额度已用完。请为 Qwen-MT 配置按量付费额度或可用的 Workspace 资源。错误码：{0}",
      "AllocationQuota.FreeTierOnly",
    );
  }

  const httpStatus = detail.match(/dashscope_http_(\d{3})/)?.[1];
  if (httpStatus) {
    return t(
      "翻译服务返回 HTTP {0}。请检查模型额度分配、API Key 和 Workspace 配置。",
      httpStatus,
    );
  }

  return t("实时翻译遇到问题，请查看连接详情。");
}
