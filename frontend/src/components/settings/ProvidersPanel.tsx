import type { ReactNode } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  LoaderCircle,
  PlugZap,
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
  aidgeCredentials,
  needsSetup,
  saveState,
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
  aidgeCredentials: AidgeCredentialStatus | null;
  needsSetup: boolean;
  saveState: "idle" | "saving" | "saved" | "error";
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
}) {
  const [apiKey, setApiKey] = useState("");
  const [revealKey, setRevealKey] = useState(false);
  const [secretMessage, setSecretMessage] = useState("");
  const [alibabaId, setAlibabaId] = useState("");
  const [alibabaSecret, setAlibabaSecret] = useState("");
  const [revealAlibabaSecret, setRevealAlibabaSecret] = useState(false);
  const isAlibaba = draft.active_provider === "aidge_bidirectional";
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
  const prerequisitesMet = isAlibaba
    ? credentials.ready && !needsSetup
    : !needsSetup;

  const submitSecret = async () => {
    if (!apiKey.trim()) {
      setSecretMessage("输入新密钥后才能更新");
      return;
    }
    const saved = await onSaveSecret(apiKey.trim());
    setSecretMessage(saved ? "密钥已安全写入本机 .env" : "密钥保存失败");
    if (saved) setApiKey("");
  };

  const submitAlibabaKeys = async () => {
    const enteredId = alibabaId.trim();
    const enteredSecret = alibabaSecret.trim();
    if (!enteredId && !enteredSecret) {
      setSecretMessage(
        credentials.ready
          ? "两项凭据均已保存；如需更换，请输入新的 AccessKey ID 或 Secret。"
          : `尚未填写：${missingCredentialText}。请输入后再保存。`,
      );
      return;
    }
    const savedStatus = await onSaveAlibabaSecret(enteredId, enteredSecret);
    if (!savedStatus) {
      setSecretMessage("保存失败，请查看下方错误提示后重试。");
      return;
    }
    if (enteredId) setAlibabaId("");
    if (enteredSecret) setAlibabaSecret("");
    const nextState = describeAidgeCredentials(savedStatus, false);
    setSecretMessage(
      nextState.ready
        ? "两项凭据均已安全保存到本机。请点击下方“测试连接”。"
        : `本次填写项已保存，还缺：${nextState.missingLabels.join("、")}。`,
    );
  };

  return (
    <div className="settings-panel-stack">
      {isAlibaba ? (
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
                  ? "双向实验凭据已填入完整"
                  : `双向实验还差 ${credentials.missingLabels.length} 项：${missingCredentialText}`}
              </strong>
              <small>
                {credentials.ready
                  ? "凭据已保存在本机。请点击“测试连接”确认鉴权与实时会话握手，成功后才表示服务可用。"
                  : "需要填写阿里云 AccessKey ID 与 AccessKey Secret；两项只保存在本机 .env，不会写入设置文件或回传明文。"}
              </small>
            </span>
          </div>

          <dl
            className="settings-credential-checklist"
            aria-label="双向实验凭据填写状态"
          >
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
                    <strong>已填入</strong>
                    {credentials.idMask ? (
                      <code>{credentials.idMask}</code>
                    ) : null}
                  </>
                ) : (
                  <strong>未填写</strong>
                )}
              </dd>
            </div>
            <div
              className={
                credentials.secretConfigured ? "is-done" : "is-missing"
              }
            >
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
                    <strong>已填入</strong>
                    <span>已隐藏 · 不回传</span>
                  </>
                ) : (
                  <strong>未填写</strong>
                )}
              </dd>
            </div>
          </dl>

          {credentials.ready ? null : (
            <div className="settings-credential-guide__steps">
              <strong>接下来怎么做</strong>
              <ol>
                <li>
                  在阿里云控制台创建 AccessKey，并确认账号已开通实时语音同传服务。
                </li>
                <li>
                  在下方填写 {missingCredentialText}，然后点击“保存阿里云密钥”。
                  {credentials.idConfigured || credentials.secretConfigured
                    ? "已填入的那一项可以留空，不会覆盖原值。"
                    : ""}
                </li>
                <li>
                  两项都显示“已填入”后，点击“测试连接”检查鉴权与实时会话握手。
                </li>
              </ol>
            </div>
          )}
        </div>
      ) : needsSetup ? (
        <div className="settings-notice" role="status">
          <ShieldCheck size={18} />
          <span>
            <strong>尚未配置可用密钥</strong>
            <small>填写后先更新密钥，再运行连通性测验。</small>
          </span>
        </div>
      ) : null}

      <SettingsSection
        headerAction={headerAction}
        title="实时翻译服务"
        description="选择翻译引擎与模型，密钥只保存在本机。"
      >
        <SettingsField label="翻译模式" help="双向模式为实验功能，仅支持中英对话。">
          <Select ariaLabel="翻译模式" value={draft.translation_mode} onChange={(mode) => {
            const providerId = mode === "bidirectional" ? "aidge_bidirectional" : "qwen";
            const provider = catalog?.providers[providerId];
            onImmediate({
              translation_mode: mode as "single" | "bidirectional",
              active_provider: providerId,
              provider: providerId,
              active_model: provider?.model || draft.active_model,
              model: provider?.model || draft.model,
              ...(providerId === "aidge_bidirectional"
                ? { source_lang: "auto" as const, target_lang: "zh" as const }
                : {}),
            });
          }}>
            <option value="single">单向翻译（Qwen）</option>
            <option value="bidirectional">双向动态翻译（实验）</option>
          </Select>
        </SettingsField>

        <SettingsField label="服务提供商" help="当前使用的翻译引擎">
          <Select
            ariaLabel="服务提供商"
            value={draft.active_provider}
            onChange={(providerId) => {
              const provider = catalog?.providers[providerId];
              onImmediate({
                active_provider: providerId,
                provider: providerId,
                translation_mode: providerId === "aidge_bidirectional" ? "bidirectional" : "single",
                active_model: provider?.model || draft.active_model,
                model: provider?.model || draft.model,
                ...(providerId === "aidge_bidirectional"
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

        <SettingsField label="模型" help={activeProvider?.source_detection === "automatic" ? "源语种由模型自动识别" : undefined}>
          <Select
            ariaLabel="模型"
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
          <div className="settings-field-stack settings-aidge-fields">
            <div className="settings-aidge-fields__heading">
              <strong>双向实验凭据</strong>
              <small>
                已填入的项会显示状态；更新时只需填写要更换的项，另一项留空即可。
              </small>
            </div>
            <SettingsField
              label="阿里云 AccessKey ID"
              help={
                credentials.idConfigured
                  ? `当前已填入${
                      credentials.idMask ? `：${credentials.idMask}` : ""
                    }；留空不会修改。`
                  : "当前未填写；请输入阿里云 AccessKey ID。"
              }
            >
              <input
                className="settings-input"
                aria-label="阿里云 AccessKey ID"
                autoComplete="off"
                spellCheck={false}
                placeholder={
                  credentials.idConfigured
                    ? "已保存，输入新的 ID 可更换"
                    : "请输入 AccessKey ID"
                }
                value={alibabaId}
                onChange={(event) => {
                  setAlibabaId(event.target.value);
                  setSecretMessage("");
                }}
              />
            </SettingsField>
            <SettingsField
              label="阿里云 AccessKey Secret"
              help={
                credentials.secretConfigured
                  ? "当前已填入并隐藏；留空不会修改，也不会回传显示。"
                  : "当前未填写；实验引擎使用它完成官方 SDK 签名握手。"
              }
            >
              <span className="settings-secret-row">
                <span className="settings-secret-input">
                  <input
                    aria-label="阿里云 AccessKey Secret"
                    type={revealAlibabaSecret ? "text" : "password"}
                    autoComplete="new-password"
                    spellCheck={false}
                    placeholder={
                      credentials.secretConfigured
                        ? "已保存，输入新的 Secret 可更换"
                        : "请输入 AccessKey Secret"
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
                    title={revealAlibabaSecret ? "隐藏输入" : "显示输入"}
                    aria-label={
                      revealAlibabaSecret ? "隐藏 AccessKey Secret" : "显示 AccessKey Secret"
                    }
                    onClick={() =>
                      setRevealAlibabaSecret((value) => !value)
                    }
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
                {saving ? "正在保存" : "保存阿里云密钥"}
              </button>
              <small>
                {credentials.ready
                  ? "两项均已保存；只改一项时，另一项可留空。"
                  : `待填写：${missingCredentialText}`}
              </small>
            </div>
            {secretMessage ? (
              <p
                className="settings-inline-message"
                role="status"
                aria-live="polite"
              >
                {secretMessage}
              </p>
            ) : null}
            <p className="settings-inline-message">
              实验模式仅支持中文与英文，并使用一条实时上游连接自动反向翻译。AccessKey
              不会出现在浏览器回显或调试接口中。
            </p>
          </div>
        ) : (
          <SettingsField label="API Key" help={apiKeyMask ? `当前：${apiKeyMask}` : "当前未配置"}>
            <span className="settings-secret-row">
              <span className="settings-secret-input">
                <input aria-label="API Key" autoComplete="off" spellCheck={false} type={revealKey ? "text" : "password"} placeholder={apiKeyMask || "sk-..."} value={apiKey} onChange={(event) => setApiKey(event.target.value)} />
                <button type="button" className="settings-icon-button" title={revealKey ? "隐藏密钥" : "显示输入"} aria-label={revealKey ? "隐藏密钥" : "显示输入"} onClick={() => setRevealKey((value) => !value)}>{revealKey ? <EyeOff size={17} /> : <Eye size={17} />}</button>
              </span>
              <button type="button" className="settings-button" onClick={() => void submitSecret()}>更新密钥</button>
            </span>
          </SettingsField>
        )}

        <SettingsField
          label="Workspace ID"
          help="仅私有 MaaS 地址需要填写"
        >
          <input
            className="settings-input"
            aria-label="Workspace ID"
            autoComplete="off"
            spellCheck={false}
            value={draft.workspace_id}
            placeholder="业务空间 ID"
            onChange={(event) =>
              onImmediate({ workspace_id: event.target.value }, 300)
            }
          />
        </SettingsField>

        <details className="settings-diagnostic-details">
          <summary>服务目录说明</summary>
          <p>服务与模型列表来自 R06 能力目录；Workspace ID 仅用于私有 MaaS 域名。</p>
        </details>
      </SettingsSection>

      <SettingsSection
        title="连接诊断"
        description={
          isAlibaba
            ? "使用已保存的 AccessKey 测试鉴权与实时会话握手，不会发送音频或发起翻译。"
            : "检查服务地址与密钥是否可用，不会发起翻译。"
        }
      >
        <div className="settings-action-row">
          <button
            type="button"
            className="settings-button settings-button--primary"
            disabled={
              testState === "testing" || !prerequisitesMet || saving
            }
            onClick={() => void onTest()}
          >
            {testState === "testing" ? (
              <LoaderCircle size={17} className="spin" aria-hidden="true" />
            ) : (
              <PlugZap size={17} aria-hidden="true" />
            )}
            {testState === "testing"
              ? "正在测试连接"
              : isAlibaba
                ? "测试连接"
                : "连通性测验"}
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
                {testPresentation.detail ? (
                  <small>{testPresentation.detail}</small>
                ) : null}
                {testPresentation.hint ? (
                  <small>{testPresentation.hint}</small>
                ) : null}
              </>
            ) : isAlibaba && !credentials.ready ? (
              <>
                <strong>等待补齐凭据</strong>
                <small>
                  还缺 {missingCredentialText}，保存后即可测试连接。
                </small>
              </>
            ) : (
              <small>尚未运行</small>
            )}
          </div>
        </div>
        {!isAlibaba && secretMessage ? (
          <p className="settings-inline-message">{secretMessage}</p>
        ) : null}
        {error ? <p className="settings-inline-message is-error">{error}</p> : null}
        <details className="settings-diagnostic-details">
          <summary>测试技术细节</summary>
          {isAlibaba ? (
            <>
              <p>
                测试会使用当前已保存的 AccessKey 调用官方 SDK，完成鉴权并等待
                SessionUpdate 握手，随后立即关闭测试会话；不发送任何音频。
              </p>
              {visibleTestResult?.handshake_stage ? (
                <p>握手阶段：{visibleTestResult.handshake_stage}</p>
              ) : null}
              {visibleTestResult?.upstream_error_code ? (
                <p>上游错误码：{visibleTestResult.upstream_error_code}</p>
              ) : null}
            </>
          ) : (
            <p>
              使用 certifi 根证书校验 TLS 路由；测验只验证连通性，不发送翻译内容。
            </p>
          )}
        </details>
      </SettingsSection>
    </div>
  );
}
