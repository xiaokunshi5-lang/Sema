import { useLocale, type Message } from "../../i18n/Locale";
import type { ReactNode } from "react";
import { AlertTriangle, ArrowRight, Info, Mic2, Radio } from "lucide-react";
import { useEffect, useState } from "react";
import { getAudioDevices, selectAudioInput } from "../../shared/apiClient";
import type {
  AudioInputMode,
  AudioInputProbe,
  HealthResponse,
  LanguageCode,
  ProviderCatalog,
  UserSettings,
} from "../../shared/types";
import {
  Select,
  SettingsField,
  SettingsSection,
} from "./Controls";

const LANGUAGE_NAMES: Record<LanguageCode, Message> = {
  auto: "自动识别",
  zh: "中文",
  en: "英语",
  fr: "法语",
  es: "西班牙语",
  it: "意大利语",
  ja: "日语",
  ko: "韩语",
  de: "德语",
};

export function AudioLanguagePanel({
  headerAction,
  draft,
  catalog,
  health,
  onImmediate,
  onExternalSettings,
  isWindows,
}: {
  headerAction?: ReactNode;
  draft: UserSettings;
  catalog: ProviderCatalog | null;
  health: HealthResponse | null;
  onImmediate: (patch: Partial<UserSettings>, debounceMs?: number) => void;
  onExternalSettings: (settings: UserSettings) => void;
  isWindows: boolean;
}) {
  const { t } = useLocale();
  const provider =
    catalog?.providers[draft.active_provider] ||
    Object.values(catalog?.providers || {})[0] ||
    null;
  const sources = provider?.source_languages || [
    "auto",
    "zh",
    "en",
    "fr",
    "es",
    "it",
    "ja",
    "ko",
    "de",
  ];
  const targets = provider?.target_languages || sources.filter((item) => item !== "auto");
  const isBidirectional = draft.translation_mode === "bidirectional";
  const devices = health?.audio_devices || [];
  const microphoneDevices = isWindows ? devices.filter((device) => !device.is_loopback) : devices;
  const [audioProbe, setAudioProbe] = useState<AudioInputProbe | null>(null);
  const [audioSwitchState, setAudioSwitchState] = useState<
    "idle" | "switching"
  >("idle");
  const [audioFeedback, setAudioFeedback] = useState<{
    status: string;
    hint: string;
  } | null>(null);

  useEffect(() => {
    let active = true;
    getAudioDevices()
      .then((result) => {
        if (active) setAudioProbe(result);
      })
      .catch(() => {
        if (active) setAudioProbe(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const audioStatus = audioFeedback?.status || audioProbe?.status || "unavailable";
  const loopbackMissing = audioStatus === "loopback_missing";
  const systemStatus = audioSwitchState === "switching"
    ? { tone: "pending", label: t("正在切换") }
    : audioStatus === "available"
      ? { tone: "ready", label: t("可用") }
      : loopbackMissing
        ? { tone: "warning", label: t("缺少回环设备") }
        : audioStatus === "request_failed"
          ? { tone: "error", label: t("切换失败") }
          : { tone: "pending", label: t("等待探测") };
  const loopbackHint =
    audioFeedback?.hint ||
    audioProbe?.hint ||
    (isWindows
      ? t("未检测到 WASAPI 回环。请在 Windows 声音设置中启用播放设备后重试。")
      : t("未检测到 BlackHole 2ch。安装后请在音频 MIDI 设置中创建多输出设备。"));

  const changeAudioInput = async (mode: AudioInputMode) => {
    setAudioSwitchState("switching");
    setAudioFeedback(null);
    try {
      const result = await selectAudioInput(mode);
      if (result.settings) onExternalSettings(result.settings);
      setAudioFeedback({
        status: result.status,
        hint: result.hint || "",
      });
      setAudioProbe((current) => ({
        backend: current?.backend || "sounddevice",
        status: result.status,
        loopback_available: result.status === "available",
        loopback_devices: current?.loopback_devices || [],
        input_devices: current?.input_devices || [],
        hint: result.hint || current?.hint || "",
      }));
    } catch (error) {
      setAudioFeedback({
        status: "request_failed",
        hint: error instanceof Error ? error.message : "request_failed",
      });
    } finally {
      setAudioSwitchState("idle");
    }
  };

  return (
    <div className="settings-panel-stack">
      <SettingsSection
        headerAction={headerAction}
        title={t("声音输入")}
        description={isWindows
          ? t("选择麦克风或默认播放设备的 WASAPI 回环。")
          : t("选择麦克风或系统回环输入；缺少 BlackHole 2ch 时会安全回退麦克风。")}
      >
        <SettingsField label={t("麦克风设备")} help={t("留空时使用系统默认输入设备")}>
          <Select
            ariaLabel={t("麦克风设备")}
            value={draft.input_device || ""}
            onChange={(value) =>
              onImmediate({
                input_device: value || null,
                audio_device: value || null,
              })
            }
          >
            <option value="">{isWindows ? t("自动选择") : t("系统默认设备")}</option>
            {microphoneDevices.map((device, index) => (
              <option key={`${device.name}-${device.index ?? index}`} value={device.name}>
                {device.name}
                {device.channels ? ` · ${device.channels} ch` : ""}
              </option>
            ))}
          </Select>
        </SettingsField>
        <SettingsField label={t("音频输入模式")} help={t("系统声音需要可用的回环设备")}>
          <Select
            ariaLabel={t("音频输入模式")}
            value={draft.audio_input}
            disabled={audioSwitchState === "switching"}
            onChange={(value) => void changeAudioInput(value as AudioInputMode)}
          >
            <option value="microphone">{t("仅麦克风")}</option>
            <option value="system">{t("仅系统声音")}</option>
            <option value="both">{t("麦克风 + 系统声音")}</option>
          </Select>
        </SettingsField>
        <ul className="settings-audio-status" aria-label={t("音源状态")} aria-live="polite">
          <li data-status={health?.audio_error ? "warning" : health ? "ready" : "pending"}>
            <Mic2 size={16} aria-hidden="true" />
            <strong>{t("麦克风")}</strong>
            <span>{health?.audio_error ? t("需要检查权限") : health ? t("可用") : t("等待探测")}</span>
          </li>
          <li data-status={systemStatus.tone}>
            <Radio size={16} aria-hidden="true" />
            <strong>{t("系统声音")}</strong>
            <span>{systemStatus.label}</span>
          </li>
        </ul>
        {health?.audio_error ? (
          <div className="settings-notice is-warning">
            <AlertTriangle size={18} />
            <span>
              <strong>{health.audio_error.code}</strong>
              <small>{health.audio_error.hint}</small>
            </span>
          </div>
        ) : null}
        {loopbackMissing ? (
          <div className="settings-notice is-warning">
            <AlertTriangle size={18} />
            <span>
              <strong>loopback_missing</strong>
              <small>{loopbackHint}</small>
              {isWindows ? (
                <ol className="settings-notice-steps">
                  <li>{t("打开 Windows「设置」→「系统」→「声音」。")}</li>
                  <li>{t("启用并选择要捕获的默认输出设备。")}</li>
                  <li>{t("返回本页重新探测。")}</li>
                </ol>
              ) : (
                <ol className="settings-notice-steps">
                  <li>{t("安装 BlackHole 2ch（终端可执行：brew install blackhole-2ch）。")}</li>
                  <li>{t("打开 macOS「音频 MIDI 设置」。")}</li>
                  <li>{t("左下角点「+」创建「多输出设备」，勾选 BlackHole 2ch。")}</li>
                  <li>{t("在系统声音输出中切换到该多输出设备。")}</li>
                  <li>{t("返回本页重新探测。")}</li>
                </ol>
              )}
            </span>
          </div>
        ) : null}
        {audioFeedback?.status === "request_failed" ? (
          <div className="settings-notice is-warning">
            <AlertTriangle size={18} />
            <span>
              <strong>{t("音频输入切换失败")}</strong>
              <small>{audioFeedback.hint}</small>
            </span>
          </div>
        ) : null}
        <details className="settings-diagnostic-details">
          <summary>{t("音频后端详情")}</summary>
          <p>{t("音频后端：")}{health?.audio_backend || t("尚未探测")}；{isWindows
              ? t("系统声音通过 WASAPI 回环采集，缺少回环设备时回退麦克风。")
              : t("系统声音通过回环设备采集，缺少 BlackHole 2ch 时回退麦克风。")}
          </p>
        </details>
      </SettingsSection>

      <SettingsSection
        title={t("语言方向")}
        description={
          isBidirectional
            ? t("实验模式自动识别中英说话语种，并为每句字幕选择相反方向。")
            : t("选择字幕的源语言与目标语言。")
        }
      >
        {isBidirectional ? (
          <div className="settings-notice" role="status">
            <Info size={18} aria-hidden="true" />
            <span>
              <small>
                {t("实验模式自动识别中英说话语种，并为每句字幕选择相反方向。")}
              </small>
            </span>
          </div>
        ) : null}
        <SettingsField
          label={t("源语言")}
          help={
            isBidirectional
              ? t("双向模式自动检测中文或英文。")
              : t("自动时由模型判断源语种")
          }
        >
          <Select
            ariaLabel={t("源语言")}
            value={draft.source_lang}
            disabled={isBidirectional}
            onChange={(value) =>
              onImmediate({ source_lang: value as LanguageCode })
            }
          >
            {sources.map((language) => (
              <option key={language} value={language}>
                {t(LANGUAGE_NAMES[language])}
                {language === "auto" ? t("（自动）") : ` · ${language}`}
              </option>
            ))}
          </Select>
        </SettingsField>
        <SettingsField label={t("目标语言")}>
          <Select
            ariaLabel={t("目标语言")}
            value={draft.target_lang}
            disabled={isBidirectional}
            onChange={(value) =>
              onImmediate({
                target_lang: value as Exclude<LanguageCode, "auto">,
              })
            }
          >
            {targets.map((language) => (
              <option key={language} value={language}>
                {t(LANGUAGE_NAMES[language])} · {language}
              </option>
            ))}
          </Select>
        </SettingsField>
        <div className="settings-language-route" role="group" aria-label={t("当前语言方向")}>
          {isBidirectional ? (
            <>
              <span>{t("中文")}</span>
              <ArrowRight
                size={16}
                role="img"
                aria-label={t("双向翻译")}
              />
              <strong>{t("英语")}</strong>
              <small>{t("自动双向")}</small>
            </>
          ) : (
            <>
              <span>{t(LANGUAGE_NAMES[draft.source_lang])}</span>
              <ArrowRight size={16} role="img" aria-label={t("翻译为")} />
              <strong>{t(LANGUAGE_NAMES[draft.target_lang])}</strong>
            </>
          )}
        </div>
        <details className="settings-diagnostic-details">
          <summary>{t("语言支持详情")}</summary>
          <p>{t("语言目录来自 R06 已注册实时引擎的能力矩阵；Qwen 3.8 由模型自动识别源语种。")}</p>
        </details>
      </SettingsSection>
    </div>
  );
}
