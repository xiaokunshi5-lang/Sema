import { useEffect, useId, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Bug,
  Check,
  Copy,
  FileText,
  Gauge,
  Mic2,
  Pause,
  Play,
  Radio,
  RefreshCw,
  ShieldCheck,
  Signal,
  X,
} from "lucide-react";
import {
  audioInputLabel,
  formatClockTime,
  formatDurationShort,
  translationModeLabel,
  type DiagnosticTone,
} from "./diagnosticsModel";
import {
  useDiagnosticsFeed,
  type DiagnosticsFeedOptions,
} from "./useDiagnosticsFeed";
import "./diagnostics.css";

export interface DiagnosticsPanelProps extends DiagnosticsFeedOptions {
  modal?: boolean;
  onClose?: () => void;
}

function toneText(tone: DiagnosticTone): string {
  if (tone === "good") return "正常";
  if (tone === "warn") return "注意";
  if (tone === "error") return "异常";
  return "等待";
}

export function DiagnosticsPanel({
  modal = false,
  onClose,
  pollMs,
  slowPollEvery,
  socketFactory,
  now,
  monotonicNow,
}: DiagnosticsPanelProps) {
  const feed = useDiagnosticsFeed({
    pollMs,
    slowPollEvery,
    socketFactory,
    now,
    monotonicNow,
  });
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">(
    "idle",
  );
  const titleId = useId();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const { bundle, session, settings, events, errors } = feed;
  const { audio, capture, connection, output } = bundle;
  const providerDiagnostics = feed.providerDiagnostics;

  useEffect(() => {
    if (modal) closeButtonRef.current?.focus();
  }, [modal]);

  const copyReport = async () => {
    try {
      if (
        typeof navigator === "undefined" ||
        !navigator.clipboard ||
        typeof navigator.clipboard.writeText !== "function"
      ) {
        throw new Error("clipboard_unavailable");
      }
      await navigator.clipboard.writeText(feed.reportText);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
  };

  const errorEntries = Object.entries(errors).filter(([, value]) =>
    Boolean(value),
  );
  const retryText =
    connection.retryAttempt > 0
      ? `第 ${connection.retryAttempt} 次${
          connection.backoffSeconds > 0
            ? ` · ${connection.backoffSeconds.toFixed(1)}s`
            : ""
        }`
      : "未触发";
  const overlayText = connection.overlayActive
    ? "已开启"
    : connection.overlayRunning
      ? "待机"
      : "未运行";
  const audioLevelPercent = Math.round((audio.recentLevel ?? 0) * 100);
  const audioRunningText =
    audio.status === "disabled"
      ? "未启用"
      : !audio.available
        ? "遥测不可用"
        : audio.running === true
          ? "运行中"
          : audio.running === false
            ? "未运行"
            : "未见状态";
  const audioStatusSuffix =
    audio.recoveredFromDegraded
      ? " · degraded（成功回调已恢复）"
      : audio.status && audio.status !== "reported"
        ? ` · ${audio.status}`
        : "";

  return (
    <section
      className={`harry-diagnostics${modal ? " is-modal" : ""}`}
      role={modal ? "dialog" : undefined}
      aria-modal={modal ? true : undefined}
      aria-labelledby={titleId}
      data-diagnostics-panel
      data-tone={bundle.tone}
    >
      <header className="harry-diagnostics__header">
        <div className="harry-diagnostics__title">
          <span className="harry-diagnostics__mark" aria-hidden="true">
            <Bug size={18} />
          </span>
          <span>
            <small>会议排障</small>
            <h1 id={titleId}>本地诊断</h1>
          </span>
        </div>
        <span
          className={`harry-diagnostics__status is-${bundle.tone}`}
          aria-live="polite"
        >
          <i aria-hidden="true" />
          {bundle.headline}
        </span>
        <div className="harry-diagnostics__actions">
          <button
            type="button"
            onClick={() => void feed.refreshNow()}
            disabled={feed.loading}
            aria-label="刷新诊断数据"
            title="立即刷新"
          >
            <RefreshCw
              size={15}
              className={feed.loading ? "is-spinning" : undefined}
              aria-hidden="true"
            />
            <span>刷新</span>
          </button>
          {feed.paused ? (
            <button
              type="button"
              onClick={feed.resume}
              aria-label="继续自动刷新"
              title="继续自动刷新"
            >
              <Play size={14} aria-hidden="true" />
              <span>继续</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={feed.pause}
              aria-label="暂停自动刷新"
              title="暂停自动刷新"
            >
              <Pause size={14} aria-hidden="true" />
              <span>暂停</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => void copyReport()}
            aria-label="复制脱敏诊断报告"
            title="复制不含正文、音频或凭据的诊断报告"
          >
            {copyState === "copied" ? (
              <Check size={15} aria-hidden="true" />
            ) : (
              <Copy size={15} aria-hidden="true" />
            )}
            <span>
              {copyState === "copied"
                ? "已复制"
                : copyState === "failed"
                  ? "复制失败"
                  : "复制报告"}
            </span>
          </button>
          {onClose ? (
            <button
              ref={closeButtonRef}
              type="button"
              className="harry-diagnostics__close"
              onClick={onClose}
              aria-label="关闭诊断面板"
              title="关闭诊断面板"
            >
              <X size={16} aria-hidden="true" />
            </button>
          ) : null}
          {!modal ? (
            <a
              className="harry-diagnostics__back"
              href="/settings"
              aria-label="返回设置"
            >
              返回设置
            </a>
          ) : null}
        </div>
      </header>

      <div
        className={`harry-diagnostics__advice is-${bundle.tone}`}
        role="status"
      >
        {bundle.tone === "error" || bundle.tone === "warn" ? (
          <AlertTriangle size={17} aria-hidden="true" />
        ) : (
          <ShieldCheck size={17} aria-hidden="true" />
        )}
        <span>
          <strong>下一步</strong>
          <span>{bundle.nextStep}</span>
        </span>
      </div>

      <div className="harry-diagnostics__body">
        <section aria-label="链路阶段">
          <ol className="harry-diagnostics__flow">
            {bundle.stages.map((stage, index) => (
              <li key={stage.id} data-tone={stage.tone}>
                <span className="harry-diagnostics__flow-index">
                  {index + 1}
                </span>
                <span>
                  <small>{stage.label}</small>
                  <strong>{stage.value}</strong>
                </span>
              </li>
            ))}
          </ol>
        </section>

        <div className="harry-diagnostics__grid">
          <section
            className="harry-diagnostics__card"
            data-audio-flow={audio.flow}
            data-audio-recovered={
              audio.recoveredFromDegraded ? "true" : "false"
            }
          >
            <header>
              <Activity size={16} aria-hidden="true" />
              <h2>实时音频流</h2>
              <span data-tone={audio.tone}>{toneText(audio.tone)}</span>
            </header>
            <p>{audio.detail}</p>
            <div
              className="harry-diagnostics__meter"
              role="meter"
              aria-label="音频输入电平"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={audioLevelPercent}
              aria-valuetext={
                audio.recentLevel === null
                  ? "未提供电平"
                  : `${audioLevelPercent}%`
              }
            >
              <span style={{ width: `${audioLevelPercent}%` }} />
            </div>
            <dl>
              <div>
                <dt>流状态</dt>
                <dd>{audio.headline}</dd>
              </div>
              <div>
                <dt>采集器</dt>
                <dd>
                  {audioRunningText}
                  {audioStatusSuffix}
                </dd>
              </div>
              <div>
                <dt>帧计数</dt>
                <dd>
                  {audio.framesCaptured !== null
                    ? `${audio.framesCaptured} 帧${
                        audio.framesDelta !== null && audio.framesDelta > 0
                          ? ` (+${audio.framesDelta})`
                          : ""
                      }`
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>路由帧</dt>
                <dd>
                  {audio.framesProcessed !== null
                    ? `${audio.framesProcessed} 帧`
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>接受帧</dt>
                <dd>
                  {audio.framesAccepted !== null
                    ? `${audio.framesAccepted} 帧${
                        audio.acceptedDelta !== null &&
                        audio.acceptedDelta > 0
                          ? ` (+${audio.acceptedDelta})`
                          : ""
                      }`
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>丢弃帧</dt>
                <dd>
                  {audio.framesDropped !== null
                    ? `${audio.framesDropped} 帧`
                    : "--"}
                </dd>
              </div>
              {audio.captureCallbacks !== null ||
              audio.captureErrors !== null ||
              audio.callbackErrors !== null ? (
                <div>
                  <dt>回调 / 采集错误</dt>
                  <dd>
                    {audio.captureCallbacks ?? "--"} /{" "}
                    {audio.captureErrors ?? "--"}
                    {audio.callbackErrors !== null &&
                    audio.callbackErrors > 0
                      ? ` · 回调错误 ${audio.callbackErrors}`
                      : ""}
                  </dd>
                </div>
              ) : null}
              {audio.callbackOverflows !== null ||
              audio.callbackStatusEvents !== null ? (
                <div>
                  <dt>溢出 / 状态事件</dt>
                  <dd>
                    {audio.callbackOverflows ?? "--"}
                    {audio.overflowDelta !== null && audio.overflowDelta > 0
                      ? ` (+${audio.overflowDelta})`
                      : ""}{" "}
                    / {audio.callbackStatusEvents ?? "--"}
                    {audio.statusEventsDelta !== null &&
                    audio.statusEventsDelta > 0
                      ? ` (+${audio.statusEventsDelta})`
                      : ""}
                  </dd>
                </div>
              ) : null}
              {audio.silentFrames !== null ? (
                <div>
                  <dt>静音帧</dt>
                  <dd>
                    {audio.silentFrames} 帧
                    {audio.silentFramesDelta !== null &&
                    audio.silentFramesDelta > 0
                      ? ` (+${audio.silentFramesDelta})`
                      : ""}
                  </dd>
                </div>
              ) : null}
              {audio.rms !== null || audio.peak !== null ? (
                <div>
                  <dt>RMS / 峰值</dt>
                  <dd>
                    {audio.rms ?? "--"} / {audio.peak ?? "--"}
                  </dd>
                </div>
              ) : null}
              <div>
                <dt>最近生成</dt>
                <dd>
                  {audio.available
                    ? formatDurationShort(audio.lastGeneratedAgeMs)
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>最近路由</dt>
                <dd>
                  {audio.available
                    ? formatDurationShort(audio.lastRoutedAgeMs)
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>最近事件</dt>
                <dd>
                  {audio.available
                    ? formatDurationShort(audio.lastEventAgeMs)
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>后端 / 设备</dt>
                <dd>
                  {audio.backend || "--"}
                  {audio.source ? ` · ${audioInputLabel(audio.source)}` : ""}
                  {audio.device ? ` · ${audio.device}` : ""}
                </dd>
              </div>
            </dl>
            {audio.errorCode ? (
              <div className="harry-diagnostics__inline-error" role="alert">
                <strong>{audio.errorCode}</strong>
                <span>{audio.detail}</span>
              </div>
            ) : null}
            <p className="harry-diagnostics__note">
              优先读取健康快照中的音频遥测，缺失时回退可选接口；仅显示计数、电平与时间，不保存原始音频数据。
            </p>
          </section>

          <section className="harry-diagnostics__card">
            <header>
              <Mic2 size={16} aria-hidden="true" />
              <h2>采集健康</h2>
              <span data-tone={capture.tone}>{toneText(capture.tone)}</span>
            </header>
            <p>{capture.detail}</p>
            <dl>
              <div>
                <dt>输入模式</dt>
                <dd>{audioInputLabel(capture.inputMode)}</dd>
              </div>
              <div>
                <dt>输入设备</dt>
                <dd>{capture.inputDevice || "系统默认"}</dd>
              </div>
              <div>
                <dt>音频后端</dt>
                <dd>{capture.backend}</dd>
              </div>
              <div>
                <dt>回环探测</dt>
                <dd>{capture.loopbackStatus}</dd>
              </div>
              <div>
                <dt>探测状态</dt>
                <dd>{capture.probeStatus}</dd>
              </div>
            </dl>
            {capture.errorCode ? (
              <div className="harry-diagnostics__inline-error" role="alert">
                <strong>{capture.errorCode}</strong>
                <span>{capture.errorHint || capture.detail}</span>
              </div>
            ) : null}
          </section>

          <section className="harry-diagnostics__card">
            <header>
              <Signal size={16} aria-hidden="true" />
              <h2>连接状态</h2>
              <span data-tone={connection.tone}>
                {toneText(connection.tone)}
              </span>
            </header>
            <p>{connection.detail}</p>
            <dl>
              <div>
                <dt>引擎</dt>
                <dd>
                  {connection.engineState} · {connection.healthStatus}
                </dd>
              </div>
              <div>
                <dt>实时翻译</dt>
                <dd>
                  {connection.realtimeActive ? "已开启" : "未开启"} · 浮窗
                  {overlayText}
                </dd>
              </div>
              <div>
                <dt>状态通道</dt>
                <dd>{connection.socketLabel}</dd>
              </div>
              <div>
                <dt>重连</dt>
                <dd>{retryText}</dd>
              </div>
            </dl>
          </section>

          <section className="harry-diagnostics__card">
            <header>
              <Gauge size={16} aria-hidden="true" />
              <h2>翻译计量与关闭</h2>
              <span
                data-tone={providerDiagnostics ? "good" : "neutral"}
              >
                {providerDiagnostics ? "已读取" : "等待"}
              </span>
            </header>
            <p>
              仅展示上游计量与关闭握手计数，用于定位断句尾段、重连和额外模型调用。
            </p>
            <dl>
              <div>
                <dt>服务 / 状态</dt>
                <dd>
                  {providerDiagnostics?.provider || "--"} ·{" "}
                  {providerDiagnostics?.state || "--"}
                </dd>
              </div>
              <div>
                <dt>上游输入音频</dt>
                <dd>
                  {providerDiagnostics &&
                  providerDiagnostics.usageTotalSeconds !== null
                    ? `${providerDiagnostics.usageTotalSeconds} 秒 · TEXT ${
                        providerDiagnostics.usageTextSeconds ?? 0
                      } / AUDIO_TEXT ${
                        providerDiagnostics.usageAudioTextSeconds ?? 0
                      }`
                    : "--"}
                </dd>
              </div>
              <div>
                <dt>未定稿 / 重连</dt>
                <dd>
                  {providerDiagnostics?.pendingSegments ?? "--"} /{" "}
                  {providerDiagnostics?.reconnectCount ?? "--"}
                </dd>
              </div>
              <div>
                <dt>结束排空</dt>
                <dd>
                  {providerDiagnostics?.finishTimedOut === true
                    ? "SessionFinished 超时"
                    : providerDiagnostics?.finishReceived === true
                      ? "已收到 SessionFinished"
                      : "等待或空闲"}
                  {" · "}
                  用量
                  {providerDiagnostics?.usageComplete === true
                    ? "完整"
                    : providerDiagnostics?.usageComplete === false
                      ? "不完整"
                      : "未知"}
                </dd>
              </div>
              <div>
                <dt>静默纠错</dt>
                <dd>
                  {providerDiagnostics?.correctionEnabled === true
                    ? `开启 · LLM ${
                        providerDiagnostics.correctionLlmCalls ?? 0
                      } 次 / 请求 ${
                        providerDiagnostics.correctionNetworkRequests ?? 0
                      } 次`
                    : providerDiagnostics?.correctionEnabled === false
                      ? "已关闭"
                      : "--"}
                </dd>
              </div>
            </dl>
          </section>

          <section className="harry-diagnostics__card">
            <header>
              <Radio size={16} aria-hidden="true" />
              <h2>文本输出线索</h2>
              <span data-tone={output.tone}>{toneText(output.tone)}</span>
            </header>
            <p>{output.detail}</p>
            <dl>
              <div>
                <dt>会话条目</dt>
                <dd>
                  {session?.available ? `${output.entryCount} 条` : "无记录"}
                </dd>
              </div>
              <div>
                <dt>最近活动</dt>
                <dd>{formatDurationShort(output.ageMs)}</dd>
              </div>
              <div>
                <dt>会话语言</dt>
                <dd>
                  {session?.sourceLang || "--"} → {session?.targetLang || "--"}
                </dd>
              </div>
              <div>
                <dt>音频来源</dt>
                <dd>
                  {session?.audioSource
                    ? audioInputLabel(session.audioSource)
                    : "--"}
                </dd>
              </div>
            </dl>
            <p className="harry-diagnostics__note">
              仅保留会话条目数与活动时间，用于间接判断采集、翻译和文本落盘链路是否持续流动。
            </p>
          </section>
        </div>

        <section className="harry-diagnostics__card harry-diagnostics__config">
          <header>
            <FileText size={16} aria-hidden="true" />
            <h2>当前配置摘要</h2>
            <span data-tone={settings ? "good" : feed.loading ? "neutral" : "warn"}>
              {settings ? "已读取" : feed.loading ? "读取中" : "不可用"}
            </span>
          </header>
          {settings ? (
            <dl>
              <div>
                <dt>服务 / 模型</dt>
                <dd>
                  {settings.activeProvider} · {settings.activeModel}
                </dd>
              </div>
              <div>
                <dt>翻译模式</dt>
                <dd>{translationModeLabel(settings.translationMode)}</dd>
              </div>
              <div>
                <dt>语言方向</dt>
                <dd>
                  {settings.sourceLang} → {settings.targetLang}
                </dd>
              </div>
              <div>
                <dt>采集模式</dt>
                <dd>{audioInputLabel(settings.audioInput)}</dd>
              </div>
            </dl>
          ) : (
            <p>
              {errors["配置读取"] || "配置元数据暂不可用，等待下一次刷新。"}
            </p>
          )}
          <p className="harry-diagnostics__note">
            仅展示服务、模型、方向与输入设备摘要；API Key、Workspace 和凭据字段不会进入界面或报告。
          </p>
        </section>

        <section
          className="harry-diagnostics__timeline"
          aria-label="诊断事件时间线"
        >
          <header>
            <h2>最近事件</h2>
            <span>
              {events.length} 条 ·{" "}
              {feed.updatedAt
                ? `更新于 ${formatClockTime(feed.updatedAt)}`
                : "等待首次刷新"}
            </span>
          </header>
          {events.length > 0 ? (
            <ol>
              {events.map((event) => (
                <li key={event.id} data-tone={event.tone}>
                  <time dateTime={new Date(event.at).toISOString()}>
                    {formatClockTime(event.at)}
                  </time>
                  <i aria-hidden="true" />
                  <span>
                    <strong>{event.title}</strong>
                    <span>{event.detail}</span>
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <p>等待状态变化事件。</p>
          )}
        </section>

        {errorEntries.length > 0 ? (
          <section className="harry-diagnostics__errors" aria-label="接口异常">
            <strong>接口线索</strong>
            <ul>
              {errorEntries.map(([label, value]) => (
                <li key={label}>
                  <span>{label}</span>
                  <code>{value}</code>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        <details className="harry-diagnostics__report">
          <summary>查看脱敏诊断报告</summary>
          <pre data-testid="diagnostic-report">{feed.reportText}</pre>
        </details>
      </div>

      <footer className="harry-diagnostics__footer">
        <span>
          <ShieldCheck size={14} aria-hidden="true" />
          仅保存在当前内存，不展示或保存字幕正文、音频数据或凭据；遵循单一上游会话，零连接不推流。
        </span>
        <span>
          {feed.paused
            ? "轮询已暂停"
            : feed.loading
              ? "正在刷新"
              : "自动刷新中"}
        </span>
      </footer>
    </section>
  );
}
