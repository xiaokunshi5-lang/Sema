import { useLocale } from "../../i18n/Locale";
import type { ReactNode } from "react";
import { Eye, EyeOff, PlugZap, ShieldCheck } from "lucide-react";
import { useState } from "react";
import type {
  ProviderCatalog,
  ProviderTestResult,
  UserSettings,
} from "../../shared/types";
import {
  Select,
  SettingsField,
  SettingsSection,
} from "./Controls";

export function ProvidersPanel({
  headerAction,
  draft,
  catalog,
  apiKeyMask,
  needsSetup,
  realtimeActive,
  error,
  testState,
  testResult,
  onImmediate,
  onSaveSecret,
  onSaveAlibabaSecret,
  onTest,
}: {
  headerAction?: ReactNode;
  draft: UserSettings;
  catalog: ProviderCatalog | null;
  apiKeyMask: string;
  needsSetup: boolean;
  realtimeActive: boolean;
  error: string;
  testState: "idle" | "testing" | "success" | "error";
  testResult: ProviderTestResult | null;
  onImmediate: (patch: Partial<UserSettings>, debounceMs?: number) => void;
  onSaveSecret: (apiKey: string) => Promise<boolean>;
  onSaveAlibabaSecret: (id: string, secret: string) => Promise<boolean>;
  onTest: () => Promise<void>;
}) {
  const { t } = useLocale();
  const [apiKey, setApiKey] = useState("");
  const [revealKey, setRevealKey] = useState(false);
  const [secretMessage, setSecretMessage] = useState("");
  const [alibabaId, setAlibabaId] = useState("");
  const [alibabaSecret, setAlibabaSecret] = useState("");
  const isAlibaba = draft.active_provider === "aidge_bidirectional";
  const isLowCostRoute = draft.active_provider === "paraformer_qwen_mt";
  const providers = Object.values(catalog?.providers || {});
  const activeProvider =
    catalog?.providers[draft.active_provider] || providers[0] || null;

  const submitSecret = async () => {
    if (!apiKey.trim()) {
      setSecretMessage(t("输入新密钥后才能更新"));
      return;
    }
    const saved = await onSaveSecret(apiKey.trim());
    setSecretMessage(saved ? t("密钥已安全写入本机 .env") : t("密钥保存失败"));
    if (saved) setApiKey("");
  };

  const submitAlibabaKeys = async () => {
    if (!alibabaId.trim() || !alibabaSecret.trim()) {
      setSecretMessage(t("请同时填写 AccessKey ID 和 Secret"));
      return;
    }
    const saved = await onSaveAlibabaSecret(alibabaId.trim(), alibabaSecret.trim());
    setSecretMessage(
      saved
        ? t("阿里云密钥已安全写入本机 .env")
        : t("密钥保存失败"),
    );
    if (saved) { setAlibabaId(""); setAlibabaSecret(""); }
  };

  return (
    <div className="settings-panel-stack">
      {needsSetup ? (
        <div className="settings-notice" role="status">
          <ShieldCheck size={18} />
          <span>
            <strong>{t("尚未配置可用密钥")}</strong>
            <small>
              {isAlibaba
                ? t("填写阿里云 AccessKey ID 和 Secret，再运行握手测验。")
                : isLowCostRoute
                  ? t("填写 DashScope API Key 和 Workspace ID，再运行连通性检查。")
                  : t("填写后先更新密钥，再运行连通性测验。")}
            </small>
          </span>
        </div>
      ) : null}

      <SettingsSection
        headerAction={headerAction}
        title={t("实时翻译服务")}
        description={t("选择翻译引擎与模型，密钥只保存在本机。")}
      >
        <SettingsField
          label={t("翻译模式")}
          help={t("双向实验仅支持中英。服务提供商可切换一体式语音同传或低成本分段路线。")}
        >
          <Select
            ariaLabel={t("翻译模式")}
            value={draft.translation_mode}
            onChange={(mode) => {
              const currentProvider = catalog?.providers[draft.active_provider];
              const providerId =
                mode === "bidirectional"
                  ? currentProvider?.source_detection === "automatic_bidirectional"
                    ? draft.active_provider
                    : "aidge_bidirectional"
                  : "qwen";
              const provider = catalog?.providers[providerId];
              onImmediate({
                translation_mode: mode as "single" | "bidirectional",
                active_provider: providerId,
                provider: providerId,
                active_model: provider?.model || draft.active_model,
                model: provider?.model || draft.model,
              });
            }}
          >
            <option value="single">{t("单向翻译（Qwen）")}</option>
            <option value="bidirectional">{t("双向动态翻译（实验）")}</option>
          </Select>
        </SettingsField>

        <SettingsField
          label={t("服务提供商")}
          help={
            isLowCostRoute
              ? t("低成本路线：Paraformer 按音频时长识别，Qwen-MT-Flash 按文本量翻译；流式延迟可能略高。")
              : isAlibaba
                ? t("一体式中英双向语音同传实验路线。")
                : t("当前使用的翻译引擎")
          }
        >
          <Select
            ariaLabel={t("服务提供商")}
            value={draft.active_provider}
            onChange={(providerId) => {
              const provider = catalog?.providers[providerId];
              onImmediate({
                active_provider: providerId,
                provider: providerId,
                translation_mode:
                  catalog?.providers[providerId]?.source_detection === "automatic_bidirectional"
                    ? "bidirectional"
                    : "single",
                active_model: provider?.model || draft.active_model,
                model: provider?.model || draft.model,
              });
            }}
          >
            {(providers.length ? providers : [{ id: "qwen", label: "Qwen LiveTranslate" }]).map(
              (provider) => (
                <option
                  key={provider.id}
                  value={provider.id}
                  disabled={
                    "limitations" in provider &&
                    provider.limitations.includes("skeleton_only_until_provider_is_implemented")
                  }
                >
                  {provider.label}
                </option>
              ),
            )}
          </Select>
        </SettingsField>

        <SettingsField label={t("模型")} help={activeProvider?.source_detection === "automatic" ? t("源语种由模型自动识别") : undefined}>
          <Select
            ariaLabel={t("模型")}
            value={draft.active_model}
            onChange={(model) =>
              onImmediate({
                active_model: model,
                model,
              })
            }
          >
            <option value={activeProvider?.model || draft.active_model}>
              {activeProvider?.model || draft.active_model}
            </option>
          </Select>
        </SettingsField>

        {isAlibaba ? (
          <div className="settings-field-stack">
            <SettingsField
              label={t("阿里云 AccessKey ID")}
              help={t("仅保存在本机 .env，不会回传显示。")}
            >
              <input
                className="settings-input"
                aria-label={t("阿里云 AccessKey ID")}
                autoComplete="off"
                spellCheck={false}
                value={alibabaId}
                onChange={(event) => setAlibabaId(event.target.value)}
              />
            </SettingsField>
            <SettingsField
              label={t("阿里云 AccessKey Secret")}
              help={t("实验引擎使用官方 SDK 完成签名握手。")}
            >
              <input
                className="settings-input"
                aria-label={t("阿里云 AccessKey Secret")}
                autoComplete="new-password"
                spellCheck={false}
                type="password"
                value={alibabaSecret}
                onChange={(event) => setAlibabaSecret(event.target.value)}
              />
            </SettingsField>
            <button
              type="button"
              className="settings-button"
              onClick={() => void submitAlibabaKeys()}
            >
              {t("保存阿里云密钥")}
            </button>
            <p className="settings-inline-message">
              {t("实验模式仅支持中文与英文，并使用一条实时上游连接自动反向翻译。")}
            </p>
          </div>
        ) : (
          <SettingsField
            label="API Key"
            help={apiKeyMask ? t("当前：{0}", apiKeyMask) : t("当前未配置")}
          >
            <span className="settings-secret-row">
              <span className="settings-secret-input">
                <input
                  aria-label="API Key"
                  autoComplete="off"
                  spellCheck={false}
                  type={revealKey ? "text" : "password"}
                  placeholder={apiKeyMask || "sk-..."}
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                />
                <button
                  type="button"
                  className="settings-icon-button"
                  title={revealKey ? t("隐藏密钥") : t("显示输入")}
                  aria-label={revealKey ? t("隐藏密钥") : t("显示输入")}
                  onClick={() => setRevealKey((value) => !value)}
                >
                  {revealKey ? <EyeOff size={17} /> : <Eye size={17} />}
                </button>
              </span>
              <button
                type="button"
                className="settings-button"
                onClick={() => void submitSecret()}
              >
                {t("更新密钥")}
              </button>
            </span>
          </SettingsField>
        )}

        <SettingsField
          label="Workspace ID"
          help={t("仅私有 MaaS 地址需要填写")}
        >
          <input
            className="settings-input"
            aria-label="Workspace ID"
            autoComplete="off"
            spellCheck={false}
            value={draft.workspace_id}
            placeholder={t("业务空间 ID")}
            onChange={(event) =>
              onImmediate({ workspace_id: event.target.value }, 300)
            }
          />
        </SettingsField>

        <details className="settings-diagnostic-details">
          <summary>{t("服务目录说明")}</summary>
          <p>{t("双向实验有两条路线：Aidge 一体式同传，或 Paraformer 识别加 Qwen-MT-Flash 翻译。低成本路线使用 DashScope API Key 与 Workspace ID；实际费用按识别时长和翻译文本量分别计算。")}</p>
        </details>
      </SettingsSection>

      <SettingsSection
        title={t("连接诊断")}
        description={t("检查服务地址与密钥是否可用，不会发起翻译。")}
      >
        <div className="settings-action-row">
          <button
            type="button"
            className="settings-button settings-button--primary"
            disabled={testState === "testing" || needsSetup || realtimeActive}
            onClick={() => void onTest()}
          >
            <PlugZap size={17} />
            {testState === "testing" ? t("正在测验") : t("连通性测验")}
          </button>
          <div className="settings-test-result" aria-live="polite">
            {realtimeActive ? (
              <small>{t("实时翻译进行中，停止后可测验")}</small>
            ) : null}
            {testResult ? (
              <>
                <strong>{testResult.ok ? t("TLS 路由可用") : t("测验未通过")}</strong>
                <small>
                  {testResult.routed_endpoint}
                  {testResult.latency_ms !== null ? ` · ${testResult.latency_ms} ms` : ""}
                </small>
              </>
            ) : (
              <small>{t("尚未运行")}</small>
            )}
          </div>
        </div>
        {secretMessage ? <p className="settings-inline-message">{secretMessage}</p> : null}
        {error ? <p className="settings-inline-message is-error">{error}</p> : null}
        <details className="settings-diagnostic-details">
          <summary>{t("测验技术细节")}</summary>
          <p>{t("使用 certifi 根证书校验 TLS 路由；测验只验证连通性，不发送翻译内容。")}</p>
        </details>
      </SettingsSection>
    </div>
  );
}
