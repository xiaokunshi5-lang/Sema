import type { ReactNode } from "react";
import { AlertTriangle, Mic2, Radio } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getAudioDevices, selectAudioInput } from "../../shared/apiClient";
import type {
  AudioInputMode,
  AudioInputProbe,
  AudioInputSelectionResponse,
  HealthResponse,
  LanguageCode,
  ProviderCatalog,
  UserSettings,
} from "../../shared/types";
import {
  captureRestartFailureMessage,
  parseCaptureRestartResult,
  useSettingsStore,
} from "../../store/settingsStore";
import {
  Select,
  SettingsField,
  SettingsSection,
} from "./Controls";

type AudioSelectionWithRestart = AudioInputSelectionResponse & {
  capture_restart?: unknown;
};

const LANGUAGE_NAMES: Record<LanguageCode, string> = {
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
}: {
  headerAction?: ReactNode;
  draft: UserSettings;
  catalog: ProviderCatalog | null;
  health: HealthResponse | null;
  onImmediate: (patch: Partial<UserSettings>, debounceMs?: number) => void;
  onExternalSettings: (settings: UserSettings) => void;
}) {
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
  const [audioProbe, setAudioProbe] = useState<AudioInputProbe | null>(null);
  const inputDevices = audioProbe?.input_devices || [];
  const [audioProbeBusy, setAudioProbeBusy] = useState(false);
  const [audioSwitchState, setAudioSwitchState] = useState<
    "idle" | "switching"
  >("idle");
  const [audioFeedback, setAudioFeedback] = useState<{
    status: string;
    hint: string;
  } | null>(null);
  const settingsStore = useSettingsStore();
  const storedCaptureRestartFailure =
    settingsStore.captureRestartFailure ?? null;

  const refreshAudioProbe = useCallback(async () => {
    setAudioProbeBusy(true);
    setAudioFeedback(null);
    try {
      setAudioProbe(await getAudioDevices());
    } catch {
      setAudioProbe(null);
    } finally {
      setAudioProbeBusy(false);
    }
  }, []);

  useEffect(() => {
    void refreshAudioProbe();
  }, [refreshAudioProbe]);

  const activeCaptureRestartFailure = storedCaptureRestartFailure;
  const audioStatus = audioFeedback?.status || audioProbe?.status || "unavailable";
  const windowsAudioBackend = (audioProbe?.backend || "").includes("soundcard");
  const loopbackMissing = audioStatus === "loopback_missing";
  const probeNeedsAttention =
    !audioProbeBusy &&
    (audioStatus === "probe_timeout" || audioStatus === "unavailable");
  const systemStatus = audioSwitchState === "switching"
    ? { tone: "pending", label: "正在切换" }
    : audioProbeBusy
      ? { tone: "pending", label: "正在探测" }
    : activeCaptureRestartFailure
      ? { tone: "error", label: "采集重启失败" }
      : audioStatus === "available"
        ? { tone: "ready", label: "可用" }
        : loopbackMissing
          ? { tone: "warning", label: "缺少回环设备" }
          : audioStatus === "probe_timeout"
            ? { tone: "warning", label: "探测超时" }
            : audioStatus === "unavailable"
              ? { tone: "error", label: "探测失败" }
          : audioStatus === "request_failed"
            ? { tone: "error", label: "切换失败" }
            : { tone: "pending", label: "等待探测" };
  const loopbackHint =
    audioFeedback?.hint ||
    audioProbe?.hint ||
    (windowsAudioBackend
      ? "未检测到立体声混音或可用的系统回环输出。"
      : "未检测到 BlackHole 2ch。安装后请在音频 MIDI 设置中创建多输出设备。");
  const microphoneStatus = activeCaptureRestartFailure
    ? { tone: "error", label: "采集重启失败" }
    : health?.audio_error
      ? { tone: "warning", label: "需要检查权限" }
      : health
        ? { tone: "ready", label: "可用" }
        : { tone: "pending", label: "等待探测" };
  const captureRestartDetail = activeCaptureRestartFailure
    ? captureRestartFailureMessage(activeCaptureRestartFailure).replace(
        /^采集重启失败：/,
        "",
      )
    : "";

  const changeAudioInput = async (mode: AudioInputMode) => {
    setAudioSwitchState("switching");
    setAudioFeedback(null);
    try {
      const result =
        (await selectAudioInput(mode)) as AudioSelectionWithRestart;
      const captureRestart = parseCaptureRestartResult(result.capture_restart);
      if (result.settings) onExternalSettings(result.settings);
      if (captureRestart) {
        settingsStore.reportCaptureRestart?.(captureRestart);
      }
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
        title="声音输入"
        description="选择麦克风、系统声音或双音源；设备不可用时会说明原因并保留你的选择。"
      >
        <SettingsField label="麦克风设备" help="留空时使用系统默认输入设备">
          <Select
            ariaLabel="麦克风设备"
            value={draft.input_device || ""}
            onChange={(value) =>
              onImmediate({
                input_device: value || null,
                audio_device: value || null,
              })
            }
          >
            <option value="">系统默认设备</option>
            {inputDevices.map((device, index) => (
              <option key={`${device.name}-${device.index ?? index}`} value={device.name}>
                {device.name}
                {device.channels ? ` · ${device.channels} ch` : ""}
              </option>
            ))}
          </Select>
        </SettingsField>
        <SettingsField
          label="音频输入模式"
          help="系统声音优先使用 WASAPI 回环；Windows 上可回退到已启用的立体声混音。"
        >
          <Select
            ariaLabel="音频输入模式"
            value={draft.audio_input}
            disabled={audioSwitchState === "switching"}
            onChange={(value) => void changeAudioInput(value as AudioInputMode)}
          >
            <option value="microphone">仅麦克风</option>
            <option value="system">仅系统声音</option>
            <option value="both">麦克风 + 系统声音</option>
          </Select>
        </SettingsField>
        <ul className="settings-audio-status" aria-label="音源状态" aria-live="polite">
          <li data-status={microphoneStatus.tone}>
            <Mic2 size={16} aria-hidden="true" />
            <strong>麦克风</strong>
            <span>{microphoneStatus.label}</span>
          </li>
          <li data-status={systemStatus.tone}>
            <Radio size={16} aria-hidden="true" />
            <strong>系统声音</strong>
            <span>{systemStatus.label}</span>
          </li>
        </ul>
        <div>
          <button
            type="button"
            className="settings-button settings-button--quiet"
            disabled={audioProbeBusy || audioSwitchState === "switching"}
            onClick={() => void refreshAudioProbe()}
          >
            {audioProbeBusy ? "正在重新探测…" : "重新探测设备"}
          </button>
        </div>
        {activeCaptureRestartFailure ? (
          <div
            className="settings-notice is-warning"
            role="alert"
            data-capture-restart-failure="true"
          >
            <AlertTriangle size={18} />
            <span>
              <strong>采集重启失败</strong>
              <small>{captureRestartDetail}</small>
            </span>
          </div>
        ) : null}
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
              <strong>缺少系统回环输入</strong>
              <small>{loopbackHint}</small>
              {windowsAudioBackend ? (
                <ol className="settings-notice-steps">
                  <li>打开 Windows「声音设置 → 更多声音设置 → 录制」。</li>
                  <li>在空白处右键勾选「显示禁用的设备」，启用「立体声混音」。</li>
                  <li>确认默认播放设备是当前使用的扬声器或耳机。</li>
                  <li>返回本页点击「重新探测设备」后重新选择。</li>
                </ol>
              ) : (
                <ol className="settings-notice-steps">
                  <li>安装 BlackHole 2ch（终端可执行：brew install blackhole-2ch）。</li>
                  <li>打开 macOS「音频 MIDI 设置」。</li>
                  <li>左下角点「+」创建「多输出设备」，勾选 BlackHole 2ch。</li>
                  <li>在系统声音输出中切换到该多输出设备。</li>
                  <li>返回本页点击「重新探测设备」。</li>
                </ol>
              )}
            </span>
          </div>
        ) : null}
        {probeNeedsAttention ? (
          <div className="settings-notice is-warning">
            <AlertTriangle size={18} />
            <span>
              <strong>
                {audioStatus === "probe_timeout" ? "音频设备探测超时" : "音频设备探测失败"}
              </strong>
              <small>{loopbackHint}</small>
              <small>模式选择会保留；检查设备和权限后可重新探测或重试切换。</small>
            </span>
          </div>
        ) : null}
        {audioFeedback?.status === "request_failed" ? (
          <div className="settings-notice is-warning">
            <AlertTriangle size={18} />
            <span>
              <strong>音频输入切换失败</strong>
              <small>{audioFeedback.hint}</small>
            </span>
          </div>
        ) : null}
        <details className="settings-diagnostic-details">
          <summary>音频后端详情</summary>
          <p>
            音频后端：{health?.audio_backend || "尚未探测"}；系统声音优先走 WASAPI 回环，Windows 不可用时回退到立体声混音。当前模式为
            {draft.audio_input === "microphone"
              ? "仅麦克风"
              : draft.audio_input === "system"
                ? "仅系统声音"
                : "麦克风 + 系统声音"}
            。
          </p>
        </details>
      </SettingsSection>

      <SettingsSection
        title="语言方向"
        description={isBidirectional ? "实验模式自动识别中英说话语种，并为每句字幕选择相反方向。" : "选择字幕的源语言与目标语言。"}
      >
        <SettingsField label="源语言" help={isBidirectional ? "双向模式自动检测中文或英文。" : "自动时由模型判断源语种"}>
          <Select
            ariaLabel="源语言"
            value={draft.source_lang}
            disabled={isBidirectional}
            onChange={(value) =>
              onImmediate({ source_lang: value as LanguageCode })
            }
          >
            {sources.map((language) => (
              <option key={language} value={language}>
                {LANGUAGE_NAMES[language]}
                {language === "auto" ? "（自动）" : ` · ${language}`}
              </option>
            ))}
          </Select>
        </SettingsField>
        <SettingsField label="目标语言">
          <Select
            ariaLabel="目标语言"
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
                {LANGUAGE_NAMES[language]} · {language}
              </option>
            ))}
          </Select>
        </SettingsField>
        <div className="settings-language-route" aria-label="当前语言方向">
          {isBidirectional ? (
            <><span>中文</span><i /><strong>English</strong><small>自动双向</small></>
          ) : (
            <><span>{LANGUAGE_NAMES[draft.source_lang]}</span><i /><strong>{LANGUAGE_NAMES[draft.target_lang]}</strong></>
          )}
        </div>
        <details className="settings-diagnostic-details">
          <summary>语言支持详情</summary>
          <p>语言目录来自 R06 已注册实时引擎的能力矩阵；Qwen 3.8 由模型自动识别源语种。</p>
        </details>
      </SettingsSection>
    </div>
  );
}
