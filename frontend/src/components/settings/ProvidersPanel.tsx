import { useLocale } from "../../i18n/Locale";
import type { ReactNode } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  LoaderCircle,
  PlugZap,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
import type {
  AidgeCredentialStatus,
  ProviderCatalog,
  ProviderTestResult,
  UserSettings,
} from "../../shared/types";
import {
  describeAidgeCredentials,
  describeProviderTest,
} from "./bidirectionalModel";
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
  aidgeCredentials = null,
  needsSetup,
  saveState = "idle",
  error,
  testState,
  testResult,
  onImmediate,
  onSaveSecret,
  onSaveAlibabaSecret,
  onTest,
  accountManaged = false,
  accountKeyLabel = "",
  accountCredentialProvider = "",
}: {
  headerAction?: ReactNode;
  draft: UserSettings;
  catalog: ProviderCatalog | null;
  apiKeyMask: string;
  aidgeCredentials?: AidgeCredentialStatus | null;
  needsSetup: boolean;
  saveState?: "idle" | "saving" | "saved" | "error";
  error: string;
  testState: "idle" | "testing" | "success" | "error";
  testResult: ProviderTestResult | null;
  onImmediate: (patch: Partial<UserSettings>, debounceMs?: number) => void;
  onSaveSecret: (apiKey: string) => Promise<boolean>;
  onSaveAlibabaSecret: (
    id: string,
    secret: string,
  ) => Promise<AidgeCredentialStatus | null>;
  onTest: () => Promise<void>;
  accountManaged?: boolean;
  accountKeyLabel?: string;
  accountCredentialProvider?: string;
}) {
  const { t } = useLocale();
  const [apiKey, setApiKey] = useState("");
  const [revealKey, setRevealKey] = useState(false);
  const [secretMessage, setSecretMessage] = useState("");
  const [alibabaId, setAlibabaId] = useState("");
  const [alibabaSecret, setAlibabaSecret] = useState("");
  const [revealAlibabaSecret, setRevealAlibabaSecret] = useState(false);
  const isAlibaba = draft.active_provider === "aidge_bidirectional";
  const isLowCostRoute = draft.active_provider === "paraformer_qwen_mt";
  const manualAlibaba = isAlibaba && !accountManaged;
  const accountProvider = accountCredentialProvider || draft.active_provider;
  const accountUsesAlibaba =
    accountManaged && accountProvider === "aidge_bidirectional";
  const accountCredentialLabel = accountUsesAlibaba
    ? t("阿里云双向 AccessKey")
    : t("DashScope API Key");
  const providers = Object.values(catalog?.providers || {});
  const activeProvider =
    catalog?.providers[draft.active_provider] || providers[0] || null;
  const credentials = describeAidgeCredentials(
    aidgeCredentials,
    needsSetup,
  );
  const saving = saveState === "saving";
  const missingCredentialText = credentials.missingLabels.join("、");
  const visibleTestResult =
    testResult?.provider === draft.active_provider ? testResult : null;
  const testPresentation = describeProviderTest(visibleTestResult);
  const prerequisitesMet = manualAlibaba
    ? credentials.ready && !needsSetup
    : !needsSetup;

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
    const enteredId = alibabaId.trim();
    const enteredSecret = alibabaSecret.trim();
    if (!enteredId && !enteredSecret) {
      setSecretMessage(
        credentials.ready
          ? t("两项凭据均已保存；如需更换，请输入新的 AccessKey ID 或 Secret。")
          : t("尚未填写：{0}。请输入后再保存。", missingCredentialText),
      );
      return;
    }
    const savedStatus = await onSaveAlibabaSecret(enteredId, enteredSecret);
    if (!savedStatus) {
      setSecretMessage(t("保存失败，请查看下方错误提示后重试。"));
      return;
    }
    if (enteredId) setAlibabaId("");
    if (enteredSecret) setAlibabaSecret("");
    const nextState = describeAidgeCredentials(savedStatus, false);
    setSecretMessage(
      nextState.ready
        ? t("两项凭据均已安全保存到本机。请点击下方“测试连接”。")
        : t("本次填写项已保存，还缺：{0}。", nextState.missingLabels.join("、")),
    );
  };

  return (
    <div className="settings-panel-stack">
      {manualAlibaba ? (
        <div
          className={`settings-credential-guide ${
            credentials.ready ? "is-ready" : "is-incomplete"
          }`}
          role="status"
          aria-live="polite"
        >
          <div className="settings-credential-guide__head">
            {credentials.ready ? (
              <CheckCircle2 size={20} aria-hidden="true" />
            ) : (
              <AlertCircle size={20} aria-hidden="true" />
            )}
            <span>
              <strong>
                {credentials.ready
                  ? t("双向实验凭据已填入完整")
                  : t(
                      "双向实验还差 {0} 项：{1}",
                      credentials.missingLabels.length,
                      missingCredentialText,
                    )}
              </strong>
              <small>
                {credentials.ready
                  ? t("凭据已保存在本机。请点击“测试连接”确认鉴权与实时会话握手，成功后才表示服务可用。")
                  : t("需要填写阿里云 AccessKey ID 与 AccessKey Secret；两项只保存在本机 .env，不会写入设置文件或回传明文。")}
              </small>
            </span>
          </div>
          <dl className="settings-credential-checklist" aria-label="双向实验凭据填写状态">
            <div className={credentials.idConfigured ? "is-done" : "is-missing"}>
              <dt>
                {credentials.idConfigured ? (
                  <CheckCircle2 size={15} aria-hidden="true" />
                ) : (
                  <AlertCircle size={15} aria-hidden="true" />
                )}
                AccessKey ID
              </dt>
              <dd>
                {credentials.idConfigured ? (
                  <>
                    <strong>{t("已填入")}</strong>
                    {credentials.idMask ? <code>{credentials.idMask}</code> : null}
                  </>
                ) : (
                  <strong>{t("未填写")}</strong>
                )}
              </dd>
            </div>
            <div className={credentials.secretConfigured ? "is-done" : "is-missing"}>
              <dt>
                {credentials.secretConfigured ? (
                  <CheckCircle2 size={15} aria-hidden="true" />
                ) : (
                  <AlertCircle size={15} aria-hidden="true" />
                )}
                AccessKey Secret
              </dt>
              <dd>
                {credentials.secretConfigured ? (
                  <>
                    <strong>{t("已填入")}</strong>
                    <span>{t("已隐藏 · 不回传")}</span>
                  </>
                ) : (
                  <strong>{t("未填写")}</strong>
                )}
              </dd>
            </div>
          </dl>
          {credentials.ready ? null : (
            <div className="settings-credential-guide__steps">
              <strong>{t("接下来怎么做")}</strong>
              <ol>
                <li>{t("在阿里云控制台创建 AccessKey，并确认账号已开通实时语音同传服务。")}</li>
                <li>
                  {t("在下方填写 {0}，然后点击“保存阿里云密钥”。", missingCredentialText)}
                  {credentials.idConfigured || credentials.secretConfigured
                    ? t("已填入的那一项可以留空，不会覆盖原值。")
                    : ""}
                </li>
                <li>{t("两项都显示“已填入”后，点击“测试连接”检查鉴权与实时会话握手。")}</li>
              </ol>
            </div>
          )}
        </div>
      ) : accountManaged ? (
        <div className="settings-notice settings-notice--managed" role="status">
          <ShieldCheck size={18} />
          <span>
            <strong>{t("翻译凭据由测试账号统一托管")}</strong>
            <small>
              {t(
                "登录后已自动载入管理员分配的 {0}；音频由本机直连阿里云。",
                accountCredentialLabel,
              )}
            </small>
          </span>
        </div>
      ) : needsSetup ? (
        <div className="settings-notice" role="status">
          <ShieldCheck size={18} />
          <span>
            <strong>{t("尚未配置可用密钥")}</strong>
            <small>{t("填写后先更新密钥，再运行连通性测验。")}</small>
          </span>
        </div>
      ) : null}

      <SettingsSection
        headerAction={headerAction}
        title={t("实时翻译服务")}
        description={
          accountManaged
            ? t("专属测试账号模式：引擎与密钥由管理员统一管理，本机负责直连阿里云。")
            : t("选择翻译引擎与模型，密钥只保存在本机。")
        }
      >
        <SettingsField
          label={t("翻译模式")}
          help={t("双向模式为实验功能，仅支持中英对话。")}
        >
          <Select
            ariaLabel={t("翻译模式")}
            value={draft.translation_mode || "single"}
            disabled={accountManaged}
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
                ...(provider?.source_detection === "automatic_bidirectional"
                  ? { source_lang: "auto" as const, target_lang: "zh" as const }
                  : {}),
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
              : t("当前使用的翻译引擎")
          }
        >
          <Select
            ariaLabel={t("服务提供商")}
            value={draft.active_provider}
            disabled={accountManaged}
            onChange={(providerId) => {
              const provider = catalog?.providers[providerId];
              onImmediate({
                active_provider: providerId,
                provider: providerId,
                translation_mode:
                  provider?.source_detection === "automatic_bidirectional"
                    ? "bidirectional"
                    : "single",
                active_model: provider?.model || draft.active_model,
                model: provider?.model || draft.model,
                ...(provider?.source_detection === "automatic_bidirectional"
                  ? { source_lang: "auto" as const, target_lang: "zh" as const }
                  : {}),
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

        {accountManaged ? (
          <div className="settings-managed-credentials">
            <div className="settings-managed-credentials__row">
              <span>
                <strong>{t("当前密钥来源")}</strong>
                <small>
                  {accountKeyLabel || t("测试账号默认来源")}
                  {apiKeyMask ? ` · ${apiKeyMask}` : ""}
                </small>
              </span>
              <span className="settings-managed-key-pill">
                <RefreshCw size={14} aria-hidden="true" />
                {t("自动同步")}
              </span>
            </div>
            <p className="settings-managed-credentials__hint">
              <ShieldCheck size={14} aria-hidden="true" />
              {t("管理员在云端切换来源后，客户端会自动拉取当前启用的凭据。")}
            </p>
            <div className="settings-managed-credentials__row">
              <span>
                <strong>
                  {accountUsesAlibaba ? "AccessKey ID / Secret" : "Workspace ID"}
                </strong>
                <small>
                  {accountUsesAlibaba
                    ? t("由管理员加密托管，本机仅在内存中持有")
                    : t("密钥需要私有 MaaS 时，由测试账号自动下发")}
                </small>
              </span>
              <span className="settings-managed-key-pill">
                <ShieldCheck size={15} aria-hidden="true" />
                {t("账号托管")}
              </span>
            </div>
          </div>
        ) : manualAlibaba ? (
          <div className="settings-field-stack settings-aidge-fields">
            <div className="settings-aidge-fields__heading">
              <strong>{t("双向实验凭据")}</strong>
              <small>{t("已填入的项会显示状态；更新时只需填写要更换的项，另一项留空即可。")}</small>
            </div>
            <SettingsField
              label={t("阿里云 AccessKey ID")}
              help={
                credentials.idConfigured
                  ? credentials.idMask
                    ? t("当前已填入：{0}；留空不会修改。", credentials.idMask)
                    : t("当前已填入；留空不会修改。")
                  : t("当前未填写；请输入阿里云 AccessKey ID。")
              }
            >
              <input
                className="settings-input"
                aria-label={t("阿里云 AccessKey ID")}
                autoComplete="off"
                spellCheck={false}
                placeholder={
                  credentials.idConfigured
                    ? t("已保存，输入新的 ID 可更换")
                    : t("请输入 AccessKey ID")
                }
                value={alibabaId}
                onChange={(event) => {
                  setAlibabaId(event.target.value);
                  setSecretMessage("");
                }}
              />
            </SettingsField>
            <SettingsField
              label={t("阿里云 AccessKey Secret")}
              help={
                credentials.secretConfigured
                  ? t("当前已填入并隐藏；留空不会修改，也不会回传显示。")
                  : t("当前未填写；实验引擎使用它完成官方 SDK 签名握手。")
              }
            >
              <span className="settings-secret-row">
                <span className="settings-secret-input">
                  <input
                    aria-label={t("阿里云 AccessKey Secret")}
                    type={revealAlibabaSecret ? "text" : "password"}
                    autoComplete="new-password"
                    spellCheck={false}
                    placeholder={
                      credentials.secretConfigured
                        ? t("已保存，输入新的 Secret 可更换")
                        : t("请输入 AccessKey Secret")
                    }
                    value={alibabaSecret}
                    onChange={(event) => {
                      setAlibabaSecret(event.target.value);
                      setSecretMessage("");
                    }}
                  />
                  <button
                    type="button"
                    className="settings-icon-button"
                    title={revealAlibabaSecret ? t("隐藏密钥") : t("显示输入")}
                    aria-label={revealAlibabaSecret ? t("隐藏密钥") : t("显示输入")}
                    onClick={() => setRevealAlibabaSecret((value) => !value)}
                  >
                    {revealAlibabaSecret ? (
                      <EyeOff size={17} />
                    ) : (
                      <Eye size={17} />
                    )}
                  </button>
                </span>
              </span>
            </SettingsField>
            <div className="settings-aidge-save-row">
              <button
                type="button"
                className="settings-button"
                disabled={saving}
                aria-busy={saving || undefined}
                onClick={() => void submitAlibabaKeys()}
              >
                {saving ? (
                  <LoaderCircle size={15} className="spin" aria-hidden="true" />
                ) : null}
                {saving ? t("正在保存") : t("保存阿里云密钥")}
              </button>
              <small>
                {credentials.ready
                  ? t("两项均已保存；只改一项时，另一项可留空。")
                  : t("待填写：{0}", missingCredentialText)}
              </small>
            </div>
            {secretMessage ? (
              <p className="settings-inline-message" role="status" aria-live="polite">
                {secretMessage}
              </p>
            ) : null}
            <p className="settings-inline-message">
              {t("实验模式仅支持中文与英文，并使用一条实时上游连接自动反向翻译。")}
              {" "}{t("AccessKey 不会出现在浏览器回显或调试接口中。")}
            </p>
          </div>
        ) : (
          <>
            <SettingsField label="API Key" help={apiKeyMask ? t("当前：{0}", apiKeyMask) : t("当前未配置")}>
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
                <button type="button" className="settings-button" onClick={() => void submitSecret()}>{t("更新密钥")}</button>
              </span>
            </SettingsField>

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
          </>
        )}

        <details className="settings-diagnostic-details">
          <summary>{t("服务目录说明")}</summary>
          <p>{t("服务与模型列表来自 R06 能力目录；Workspace ID 仅用于私有 MaaS 域名。")}</p>
        </details>
      </SettingsSection>

      <SettingsSection
        title={t("连接诊断")}
        description={
          manualAlibaba
            ? t("使用已保存的 AccessKey 测试鉴权与实时会话握手，不会发送音频或发起翻译。")
            : t("测试会进行真实会话鉴权握手，不会发送音频或发起翻译。")
        }
      >
        <div className="settings-action-row">
          <button
            type="button"
            className="settings-button settings-button--primary"
            disabled={testState === "testing" || !prerequisitesMet || saving}
            onClick={() => void onTest()}
          >
            {testState === "testing" ? (
              <LoaderCircle size={17} className="spin" aria-hidden="true" />
            ) : (
              <PlugZap size={17} aria-hidden="true" />
            )}
            {testState === "testing"
              ? manualAlibaba
                ? t("正在测试连接")
                : t("正在测验")
              : manualAlibaba
                ? t("测试连接")
                : t("连通性测验")}
          </button>
          <div
            className={`settings-test-result${
              testPresentation ? ` is-${testPresentation.tone}` : ""
            }`}
            role="status"
            aria-live="polite"
          >
            {testPresentation ? (
              <>
                <strong>{testPresentation.title}</strong>
                {testPresentation.detail ? <small>{testPresentation.detail}</small> : null}
                {testPresentation.hint ? <small>{testPresentation.hint}</small> : null}
              </>
            ) : manualAlibaba && !credentials.ready ? (
              <>
                <strong>{t("等待补齐凭据")}</strong>
                <small>{t("还缺 {0}，保存后即可测试连接。", missingCredentialText)}</small>
              </>
            ) : (
              <small>{t("尚未运行")}</small>
            )}
          </div>
        </div>
        {!manualAlibaba && secretMessage ? (
          <p className="settings-inline-message">{secretMessage}</p>
        ) : null}
        {error ? <p className="settings-inline-message is-error">{error}</p> : null}
        <details className="settings-diagnostic-details">
          <summary>{t("测验技术细节")}</summary>
          {manualAlibaba ? (
            <>
              <p>{t("测试会使用当前已保存的 AccessKey 调用官方 SDK，完成鉴权并等待 SessionUpdate 握手，随后立即关闭测试会话；不发送任何音频。")}</p>
              {visibleTestResult?.handshake_stage ? (
                <p>{t("握手阶段：{0}", visibleTestResult.handshake_stage)}</p>
              ) : null}
              {visibleTestResult?.upstream_error_code ? (
                <p>{t("上游错误码：{0}", visibleTestResult.upstream_error_code)}</p>
              ) : null}
            </>
          ) : (
            <>
              <p>{t("使用 certifi 根证书建立 WSS 鉴权会话，收到 session.updated 后立即关闭；测验不发送音频。")}</p>
              {visibleTestResult?.handshake_stage ? (
                <p>{t("握手阶段：{0}", visibleTestResult.handshake_stage)}</p>
              ) : null}
              {visibleTestResult?.upstream_error_code ? (
                <p>{t("上游错误码：{0}", visibleTestResult.upstream_error_code)}</p>
              ) : null}
            </>
          )}
        </details>
      </SettingsSection>
    </div>
  );
}
